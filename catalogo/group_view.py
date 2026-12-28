import json
import re

import pandas as pd
import streamlit as st

from .group_export import workbook
from .group_store import blocked_pairs, decide, undo, undo_review
from .groups import build_groups
from .validators import guess_column, load_file
from .views import batches
from .standardizer import plain


def sync_selection(selection_key, widget_key, ident):
    selected = set(st.session_state.get(selection_key, []))
    if st.session_state[widget_key]:
        selected.add(ident)
    else:
        selected.discard(ident)
    st.session_state[selection_key] = sorted(selected)


@st.cache_data(show_spinner=False, max_entries=8)
def proposals(records, words, rejected):
    return build_groups(records, words, rejected)


def upload(db):
    file = st.file_uploader("Cargar Excel o CSV", type=["xlsx", "xls", "csv"],
                            key=f'catalog_upload_{st.session_state.get("screen_epoch", 0)}')
    if not file:
        return
    try:
        content = file.getvalue()
        sheets = load_file(file.name, content)
        sheet = st.selectbox("Hoja", list(sheets)) if len(sheets) > 1 else next(iter(sheets))
        frame = sheets[sheet]
        if frame.empty:
            st.warning("La hoja está vacía.")
            return
        columns = [c for c in frame.columns if str(c).strip().casefold() != "clave_control_no_importar"]
        name = st.selectbox("Columna de nombres", columns, index=columns.index(guess_column(frame))
                            if guess_column(frame) in columns else 0)
        refs = [None, *[c for c in columns if c != name]]
        # Match column words, so «Categoria_referencial» is not treated as a SKU.
        guess = next((c for c in refs[1:] if {'REFERENCIA', 'SKU'} & set(re.split(r'[^A-Z0-9]+', plain(c)))), None)
        ref = st.selectbox("Referencia o SKU (opcional)", refs, index=refs.index(guess),
                           format_func=lambda c: "Sin referencia" if c is None else str(c))
        st.caption(f"{len(frame)} registros encontrados.")
        if st.button("Analizar catálogo", type="primary"):
            clean_frame = frame.drop(columns=[c for c in frame.columns if str(c).strip().casefold() == "clave_control_no_importar"])
            ident = db.import_batch(file.name, sheet, name, clean_frame, content, reference_column=ref)
            st.session_state["ui_active_batch"] = ident
            st.rerun()
    except ValueError as exc:
        st.error(str(exc))


def show(db):
    st.title("Limpieza inteligente")
    st.caption("Revisa grupos de candidatos y confirma únicamente los productos equivalentes.")
    with st.expander("1 · Importar archivo", expanded=not bool(batches(db))):
        upload(db)
    items = batches(db)
    if not items:
        st.info("Importa un archivo para comenzar.")
        return
    labels = {b["id"]: b["filename"] for b in items}
    preferred = st.session_state.get("group_batch")
    batch = st.selectbox("Archivo de trabajo", list(labels),
                         index=list(labels).index(preferred) if preferred in labels else 0,
                         format_func=lambda i: f"{i} · {labels[i]}", key="batch_picker_" + str(preferred))
    records = db.records(batch)
    with st.spinner("Preparando grupos técnicos…"):
        groups = proposals(records, db.dictionary(), blocked_pairs(db))
    actions = db.query("SELECT a.*,u.id AS undone FROM group_actions a JOIN records r ON r.id=a.anchor_id "
                       "LEFT JOIN group_undos u ON u.action_id=a.id WHERE r.batch_id=? ORDER BY a.id DESC", (batch,))
    active = [a for a in actions if not a["undone"]]
    resolved = sum(r["decision"] in ("Aceptada", "Nuevo", "Rechazada") for r in records)
    cols = st.columns(4)
    for col, label, val in zip(cols, ("Registros", "Grupos pendientes", "Maestros", "Avance"),
                               (len(records), sum(bool(g["members"]) for g in groups), len(db.products()),
                                f"{resolved / len(records) * 100:.1f}%" if records else "0%")):
        col.metric(label, val)
    st.progress(resolved / len(records) if records else 0)
    st.caption(f"Grupos con decisiones vigentes: {len(active)} · Iguales: {sum(a['kind']=='Iguales' for a in active)}"
               f" · Similares distintos: {sum(a['kind']=='Similares' for a in active)}"
               f" · Rechazos: {sum(a['kind']=='Rechazadas' for a in active)}")
    st.caption(f"Equivalencias confirmadas: {sum(r['decision']=='Aceptada' for r in records)}")
    st.caption(f"Registros sin clasificar: {len(records)-resolved} · Referencias sin candidatos: "
               f"{sum(not g['members'] for g in groups)}. Los grupos son propuestas y pueden solaparse.")
    st.subheader("2 · Revisar grupos")
    status = st.selectbox("Estado", ["Pendientes", "Revisados"])
    if status == "Revisados":
        st.dataframe(pd.DataFrame([{ "Grupo": a["id"], "Decisión": a["kind"], "Fecha": a["created"],
                                      "Deshecha": bool(a["undone"])} for a in actions]))
        st.dataframe(pd.DataFrame([{"Original": r["original"], "Decisión": r["decision"]} for r in records
                                   if r["decision"] not in (None, "Pendiente")]))
    family = st.selectbox("Familia", ["Todas", *sorted({g["family"] for g in groups if g["family"]})])
    filter_mode = st.selectbox("Filtrar grupos", ["Con candidatos revisables", "Todos los pendientes",
                                                  "Similitud alta", "Dudosos", "Con diferencias técnicas"])
    def matches(g):
        checks = [m["assessment"] for m in g["members"] + g.get("excluded", [])]
        return ((family == "Todas" or g["family"] == family) and
                (filter_mode == "Todos los pendientes" or
                 filter_mode == "Con candidatos revisables" and any(c["reviewable"] for c in checks) or
                 filter_mode == "Similitud alta" and any(c["eligible"] and c["score"] >= 90 for c in checks) or
                 filter_mode == "Dudosos" and any(c["reviewable"] and not c["eligible"] for c in checks) or
                 filter_mode == "Con diferencias técnicas" and any(not c["reviewable"] for c in checks)))
    visible = [g for g in groups if matches(g)] if status == "Pendientes" else []
    if visible:
        by_id = {g["id"]: g for g in visible}
        epoch = st.session_state.get("group_epoch", 0)
        next_id = st.session_state.pop("group_next", None)
        index = list(by_id).index(next_id) if next_id in by_id else 0
        gid = st.selectbox("Grupo", list(by_id), index=index, key=f"group_picker_{batch}_{epoch}",
                           format_func=lambda i: f"{i} · {by_id[i]['anchor']['original'][:65]} · {len(by_id[i]['members'])+1} registros")
        group = by_id[gid]
        anchor = group["anchor"]
        st.markdown(f"**Referencia** · {anchor['original']}")
        st.caption(f"Grupo {gid} · Familia: {group['family'] or 'Sin identificar'} · Pendiente · "
                   f"{group.get('direct_pairs', 0)} pares contrastados directamente")
        st.write("El registro de referencia se incluye al confirmar una decisión.")
        members = group["members"]
        if members:
            left, right = st.columns(2)
            select_all = left.button("Seleccionar compatibles")
            deselect = right.button("Deseleccionar todos")
            selection_key = f"selection_{batch}_{gid}_{epoch}"
            chosen = set(st.session_state.get(selection_key, []))
            if select_all:
                chosen = {m["record"]["id"] for m in members if m["assessment"]["eligible"]}
            elif deselect:
                chosen.clear()
            st.session_state[selection_key] = sorted(chosen)
            page_size = 50
            pages = (len(members) + page_size - 1) // page_size
            page = int(st.number_input("Página de candidatos", 1, pages, 1,
                                       key=f"page_{batch}_{gid}_{epoch}")) if pages > 1 else 1
            for m in members[(page - 1) * page_size:page * page_size]:
                r, c = m["record"], m["assessment"]
                label = f"{r['original']} · {c['score']}% textual"
                key = f"member_{batch}_{gid}_{epoch}_{r['id']}"
                if select_all or deselect or key not in st.session_state:
                    st.session_state[key] = r["id"] in chosen
                st.checkbox(label, key=key, on_change=sync_selection,
                            args=(selection_key, key, r["id"]))
                with st.expander("Detalles · " + str(r["id"])):
                    st.write(c["reason"])
                    st.json({"Atributos": c["attributes"], "Diferencias": c["differences"], "Faltantes": c["missing"],
                             "Referencia coincidente": c["reference"], "Categoría compatible": bool(group["type"] and
                             c["attributes"].get("Familia") == c["candidate_attributes"].get("Familia"))})
            selected = [m for m in members if m["record"]["id"] in chosen]
            st.caption(f"{len(selected)} candidatos seleccionados de {len(members)}.")
        else:
            selected = []
            st.info("No hay otros candidatos próximos para esta referencia.")
        excluded_selected = []
        if group.get("excluded"):
            with st.expander("Comparaciones excluidas · no equivalentes propuestas"):
                for m in group["excluded"]:
                    r, c = m["record"], m["assessment"]
                    st.caption(c["reason"])
                    st.json(c["differences"] or c["missing"])
                    if st.checkbox(f"Comparar {r['original']}", key=f"excluded_{batch}_{gid}_{r['id']}"):
                        excluded_selected.append(m)
        ids = [m["record"]["id"] for m in selected + excluded_selected]
        can_equal = bool(selected) and not excluded_selected and all(m["assessment"]["reviewable"] for m in selected)
        st.caption("El porcentaje expresa similitud textual. Las diferencias técnicas bloquean la unión.")
        if selected and any(not m["assessment"]["eligible"] for m in selected) and can_equal:
            st.warning("Hay diferencias de redacción. Confirma solo si verificaste que describen el mismo producto.")
        confirm = st.checkbox("He verificado los registros seleccionados", key=f"verified_{batch}_{gid}_{epoch}")
        cols = st.columns(3)
        choice = None
        if cols[0].button("Son el mismo producto", disabled=not (can_equal and confirm), type="primary"):
            choice = "Iguales"
        if cols[1].button("Similares, diferentes", disabled=not (bool(ids) and confirm)):
            choice = "Similares"
        if cols[2].button("Rechazar coincidencia", disabled=not bool(ids)):
            choice = "Rechazadas"
        try:
            if choice:
                decide(db, anchor["id"], ids, choice)
                st.session_state["group_epoch"] = epoch + 1
                st.rerun()
            if st.button("Crear maestro solo para la referencia"):
                decide(db, anchor["id"], [], "Iguales")
                st.session_state["group_epoch"] = epoch + 1
                st.rerun()
        except ValueError as exc:
            st.error(str(exc))
        if st.button("Dejar pendiente y pasar al siguiente"):
            st.session_state["group_epoch"] = epoch + 1
            # Rotate the list through a cursor to avoid returning to the same first group.
            st.session_state["group_next"] = visible[(list(by_id).index(gid) + 1) % len(visible)]["id"]
            st.rerun()
    else:
        st.info("No hay grupos para este filtro. Seleccione Todos los pendientes para revisar registros individuales.")
    with st.expander("Historial y deshacer"):
        if actions:
            st.dataframe(pd.DataFrame(actions)[["id", "kind", "created", "undone"]])
            undoable = [a["id"] for a in actions if not a["undone"]]
            if undoable:
                action = st.selectbox("Decisión de grupo", undoable)
                if st.button("Deshacer decisión de grupo"):
                    try:
                        undo(db, action)
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        legacy = db.query("SELECT v.* FROM reviews v JOIN records r ON r.id=v.record_id WHERE r.batch_id=? "
                          "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id) "
                          "AND v.decision<>'Pendiente' ORDER BY v.id DESC", (batch,))
        if legacy:
            rid = st.selectbox("Revisión individual anterior", [v["id"] for v in legacy])
            if st.button("Deshacer revisión individual"):
                try:
                    undo_review(db, rid)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
    st.subheader("3 · Descargar")
    st.download_button("Descargar Excel completo", workbook(db, batch), "revision_catalogo.xlsx")
