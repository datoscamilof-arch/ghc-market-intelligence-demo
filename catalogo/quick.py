import json

import pandas as pd
import streamlit as st
from rapidfuzz import fuzz, process

from .matcher import candidates
from .validators import guess_column, load_file
from .views import batches

ATTRIBUTE_FIELDS = {"Material": "material", "Dimensiones": "dimensions", "Esterilidad": "sterility",
                    "Calibre": "gauge", "Presentación": "packaging", "Marca": "brand", "Referencia": "reference",
                    "Capacidad": "capacity"}


def product_values(record):
    attrs = json.loads(record["attributes"])
    return {"name": record["normalized"], "status": "Por validar",
            **{field: attrs[label] for label, field in ATTRIBUTE_FIELDS.items() if label in attrs}}


def show(db):
    st.title("Homologar productos")
    st.caption("1. Sube tu archivo · 2. Revisa las sugerencias · 3. Confirma y descarga")
    file = st.file_uploader("Subir Excel o CSV", type=["xlsx", "xls", "csv"])
    if file:
        try:
            content = file.getvalue()
            sheets = load_file(file.name, content)
            sheet = st.selectbox("Hoja", list(sheets)) if len(sheets) > 1 else next(iter(sheets))
            frame = sheets[sheet]
            if frame.empty:
                st.warning("La hoja está vacía.")
            else:
                column = st.selectbox("Columna del nombre", list(frame.columns),
                                      index=list(frame.columns).index(guess_column(frame)))
                ref_guess = next((c for c in frame.columns if any(w in str(c).upper() for w in ("REFERENCIA", "REF", "SKU"))), None)
                options = [None, *[c for c in frame.columns if c != column]]
                reference = st.selectbox("Columna de referencia (opcional)", options,
                                         index=options.index(ref_guess) if ref_guess in options else 0,
                                         format_func=lambda x: "Sin referencia" if x is None else str(x))
                st.dataframe(frame.head(5), use_container_width=True)
                if st.button("Procesar archivo", type="primary"):
                    ident = db.import_batch(file.name, sheet, column, frame, content, reference_column=reference)
                    st.session_state["quick_batch"] = ident
                    st.success("Archivo procesado. Ya puedes revisar las sugerencias.")
        except ValueError as exc:
            st.error(str(exc))
    items = batches(db)
    if not items:
        st.info("Sube un archivo para comenzar. Si aún no tienes catálogo, puedes crear maestros desde tus propios registros.")
        return
    labels = {r["id"]: r["filename"] for r in items}
    ids = list(labels)
    preferred = st.session_state.get("quick_batch")
    batch = st.selectbox("Archivo procesado", ids, index=ids.index(preferred) if preferred in ids else 0,
                         format_func=lambda i: f"{i} · {labels[i]}", key="quick_select_batch_" + str(preferred))
    records = db.records(batch)
    if not records:
        return
    done = sum(r["decision"] in ("Aceptada", "Rechazada", "Nuevo") for r in records)
    st.progress(done / len(records), text=f"{done} de {len(records)} registros revisados")
    pending = st.checkbox("Mostrar pendientes", value=True)
    visible = [r for r in records if not pending or r["decision"] in (None, "Pendiente")]
    if not visible:
        st.success("Revisión terminada.")
    else:
        by_id = {r["id"]: r for r in visible}
        ident = st.selectbox("Registro", list(by_id), format_func=lambda i: f'{i} · {by_id[i]["original"][:80]}')
        record = by_id[ident]
        st.write("**Nombre original**", record["original"])
        st.caption("Normalizado · " + record["normalized"])
        choices = [c for c in db.suggest(record) if c["eligible"] and
                   (c["score"] >= 55 or c["reference"] or c["commercial"] or c["alias_match"])]
        if choices:
            by_product = {c["product_id"]: c for c in choices}
            target = st.selectbox("Sugerencia del catálogo", list(by_product),
                                  format_func=lambda i: f'{by_product[i]["name"]} · {by_product[i]["score"]}%')
            choice = by_product[target]
            st.caption(choice["reason"] + " · El porcentaje mide similitud textual.")
            if choice["differences"]:
                st.warning("Hay diferencias técnicas. No se puede vincular este producto.")
                st.json(choice["differences"])
            col1, col2 = st.columns(2)
            if col1.button("Aceptar sugerencia", type="primary", disabled=bool(choice["differences"])):
                try:
                    db.review(ident, "Aceptada", target)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
            if col2.button("Rechazar sugerencia"):
                db.review(ident, "Rechazada", target)
                st.rerun()
        else:
            st.caption("No hay sugerencias en el catálogo para este registro.")
        if st.button("Crear producto nuevo", disabled=not bool(record["normalized"])):
            product = db.save_product(product_values(record))
            db.review(ident, "Nuevo", product)
            st.rerun()
        with st.expander("Similares dentro del archivo", expanded=not bool(choices)):
            others = {r["id"]: r for r in records if r["id"] != ident and r["normalized"]
                      and r["decision"] in (None, "Pendiente")}
            close = process.extract(record["normalized"], {i: r["normalized"] for i, r in others.items()},
                                    scorer=fuzz.ratio, limit=10, score_cutoff=55)
            ref = json.loads(record["attributes"]).get("Referencia")
            matching = {i for _, _, i in close}
            if ref:
                matching.update(i for i, r in others.items() if json.loads(r["attributes"]).get("Referencia") == ref)
            pseudo = [{"id": i, **product_values(others[i])} for i in matching]
            similar = candidates(record["original"], pseudo, source_attributes=json.loads(record["attributes"]))[:5]
            if similar:
                options = {c["product_id"]: c for c in similar}
                other = st.selectbox("Nombre parecido", list(options),
                                     format_func=lambda i: f'{others[i]["original"]} · {options[i]["score"]}%')
                conflict = not options[other]["eligible"]
                if conflict:
                    st.caption(options[other]["reason"])
                if st.button("Crear maestro con ese nombre y vincular ambos", disabled=conflict):
                    product = db.save_product(product_values(others[other]))
                    db.review(other, "Nuevo", product)
                    db.review(ident, "Aceptada", product)
                    st.rerun()
            else:
                st.caption("No se encontraron nombres similares entre los pendientes.")
        if st.button("Dejar pendiente"):
            db.review(ident, "Pendiente")
            st.rerun()
    from .reports import excel, report_frame
    st.download_button("Descargar resultado Excel", excel(report_frame(db, "Registros normalizados", batch)),
                       "productos_normalizados.xlsx")
