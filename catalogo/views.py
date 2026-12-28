import json
import sqlite3
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from .db import FIELDS
from .demo import demo_csv
from .reports import LABELS, REPORTS, excel, report_frame, snapshot
from .standardizer import attributes
from .validators import guess_column, load_file


def batches(db):
    return db.query("SELECT id,filename,sheet,product_column,created,demo FROM batches ORDER BY id DESC")


def batch_filter(db):
    items = batches(db)
    names = {r["id"]: f'{r["id"]} · {r["filename"]}' for r in items}
    return st.selectbox("Lote de importación", [None, *names], format_func=lambda x: "Todos los lotes" if x is None else names[x])


def dashboard(db):
    st.header("Panel ejecutivo")
    batch = batch_filter(db)
    category = st.selectbox("Categoría del catálogo", ["Todas", *sorted({p["category"] for p in db.products() if p["category"]})])
    records, products, reviews, suggestions = snapshot(db, batch)
    if category != "Todas":
        ids = {p["id"] for p in products if p["category"] == category}
        relevant = {v["record_id"] for v in reviews if v["product_id"] in ids}
        relevant.update(s["Registro"] for s in suggestions if s["Producto"] in ids)
        records = [r for r in records if r["id"] in relevant]
        suggestions = [s for s in suggestions if s["Registro"] in relevant]
        products = [p for p in products if p["id"] in ids]
    if not records and not products:
        st.info("Todavía no hay datos. Importe un archivo desde Centro de datos o cargue la demostración ficticia.")
        return
    accepted = sum(r["decision"] in ("Aceptada", "Nuevo") for r in records)
    rejected = sum(r["decision"] == "Rechazada" for r in records)
    pending = len(records) - accepted - rejected
    issues = sum(bool(json.loads(r["issues"])) for r in records)
    duplicates = sum(s["Nivel"] in ("Similitud alta", "Similitud media") for s in suggestions)
    cols = st.columns(4)
    for col, label, val in zip(cols, ["Registros importados", "Productos maestros", "Posibles duplicados", "Pendientes"],
                               [len(records), len(products), duplicates, pending]):
        col.metric(label, val)
    cols = st.columns(4)
    for col, label, val in zip(cols, ["Aceptadas", "Rechazadas", "Registros con problemas", "Revisados"],
                               [accepted, rejected, issues, f"{(accepted + rejected) / len(records) * 100:.1f}%" if records else "0%"]):
        col.metric(label, val)
    chart = pd.DataFrame({"Estado": ["Aceptadas", "Rechazadas", "Pendientes"], "Registros": [accepted, rejected, pending]})
    st.plotly_chart(px.bar(chart, x="Estado", y="Registros", color="Estado",
                           color_discrete_sequence=["#087F8C", "#335C81", "#91B9C5"]), use_container_width=True)
    if suggestions:
        levels = pd.Series([s["Nivel"] for s in suggestions]).value_counts().rename_axis("Nivel").reset_index(name="Registros")
        st.plotly_chart(px.bar(levels, x="Nivel", y="Registros", color_discrete_sequence=["#087F8C"]), use_container_width=True)


def data_center(db):
    st.header("Centro de datos")
    st.caption("Los archivos originales se conservan en el lote. Límite de 20 MB.")
    if st.button("Importar demostración ficticia · 180 registros"):
        content = demo_csv()
        frame = load_file("demo_ficticia.csv", content)["CSV"]
        ident = db.import_batch("demo_ficticia.csv", "CSV", "Nombre producto", frame, content, demo=True)
        st.success(f"Lote ficticio {ident} importado.")
    file = st.file_uploader("Archivo XLSX, XLS o CSV", type=["xlsx", "xls", "csv"])
    if file:
        try:
            content = file.getvalue()
            sheets = load_file(file.name, content)
            sheet = st.selectbox("Hoja", list(sheets))
            frame = sheets[sheet]
            column = st.selectbox("Columna de nombres de productos", list(frame.columns),
                                  index=list(frame.columns).index(guess_column(frame)))
            st.metric("Registros", len(frame))
            st.dataframe(frame.head(50), use_container_width=True)
            if st.button("Registrar lote", disabled=frame.empty):
                ident = db.import_batch(file.name, sheet, column, frame, content)
                st.success(f"Lote {ident} guardado.")
        except ValueError as exc:
            st.error(str(exc))
    st.subheader("Historial de lotes")
    items = batches(db)
    if items:
        st.dataframe(pd.DataFrame(items).rename(columns={"filename": "Archivo", "sheet": "Hoja",
                     "product_column": "Columna", "created": "Fecha", "demo": "Demo ficticia"}), use_container_width=True)
        ident = st.selectbox("Consultar lote", [r["id"] for r in items])
        records = db.records(ident)
        st.dataframe(pd.DataFrame([{"Fila": r["row_number"], "Original": r["original"],
                                    "Normalizado": r["normalized"], "Problemas": ", ".join(json.loads(r["issues"]))}
                                   for r in records]), use_container_width=True)
        original = db.query("SELECT original_file,filename FROM batches WHERE id=?", (ident,))[0]
        if original["original_file"]:
            st.download_button("Descargar archivo original", original["original_file"], original["filename"])
    else:
        st.info("No hay lotes importados.")


def cleaning(db):
    st.header("Limpieza inteligente")
    batch = batch_filter(db)
    st.caption("La similitud textual no representa una probabilidad estadística. Las diferencias técnicas impiden aceptar un vínculo.")
    cols = st.columns(3)
    high = cols[0].slider("Umbral alto", 0, 100, 90)
    medium = cols[1].slider("Umbral medio", 0, 100, 75)
    low = cols[2].slider("Umbral mínimo", 0, 100, 55)
    if not high >= medium >= low:
        st.warning("Los umbrales deben cumplir alto ≥ medio ≥ mínimo.")
        return
    records = db.records(batch)
    if not records:
        st.info("Importe un lote para iniciar la revisión.")
        return
    by_id = {r["id"]: r for r in records}
    pending = st.checkbox("Mostrar solo pendientes", value=True)
    ids = [r["id"] for r in records if not pending or r["decision"] in (None, "Pendiente")]
    if not ids:
        st.success("No hay registros pendientes.")
        return
    ident = st.selectbox("Registro a revisar", ids, format_func=lambda i: f'{i} · {by_id[i]["original"][:90]}')
    record = by_id[ident]
    st.write("**Original**", record["original"])
    st.write("**Normalizado**", record["normalized"])
    st.json(json.loads(record["attributes"]))
    evaluated = db.suggest(record, (high, medium, low))
    choices = [c for c in evaluated if c["eligible"] and
               (c["score"] >= low or c["reference"] or c["commercial"] or c["alias_match"])]
    excluded = [c for c in evaluated if not c["eligible"]]
    if excluded:
        with st.expander("Candidatos excluidos por falta de compatibilidad"):
            st.dataframe(pd.DataFrame([{"Producto": c["name"], "Motivo": c["reason"],
                                       "Diferencias": str(c["differences"]), "Faltantes": str(c["missing"])}
                                      for c in excluded[:20]]))
    products = db.products()
    names = {p["id"]: p["name"] for p in products}
    if choices:
        options = [c["product_id"] for c in choices]
        target = st.selectbox("Producto maestro candidato", options, format_func=lambda i: names[i])
        choice = next(c for c in choices if c["product_id"] == target)
        st.metric("Similitud textual", f'{choice["score"]}%')
        st.write(choice["level"])
        st.caption(f'Motivo · {choice["reason"]}. La puntuación textual es {choice["score"]}%.')
        st.json({"Atributos candidato": choice["candidate_attributes"], "Diferencias": choice["differences"]})
        if choice["differences"]:
            st.warning("Hay diferencias técnicas explícitas.")
        left, right = st.columns(2)
        if left.button("Aceptar coincidencia", disabled=bool(choice["differences"])):
            try:
                db.review(ident, "Aceptada", target)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        if right.button("Rechazar coincidencia"):
            db.review(ident, "Rechazada", target)
            st.rerun()
    else:
        st.info("Sin candidatos disponibles.")
    if st.button("Crear producto maestro con este registro", disabled=not bool(record["normalized"])):
        attrs = json.loads(record["attributes"])
        mapping = {"Material": "material", "Dimensiones": "dimensions", "Esterilidad": "sterility",
                   "Calibre": "gauge", "Presentación": "packaging", "Marca": "brand", "Referencia": "reference",
                   "Capacidad": "capacity"}
        values = {field: attrs[label] for label, field in mapping.items() if label in attrs}
        product = db.save_product({**values, "name": record["normalized"], "status": "Por validar"})
        db.review(ident, "Nuevo", product)
        st.rerun()
    if st.button("Dejar pendiente"):
        db.review(ident, "Pendiente")
        st.rerun()
    with st.expander("Historial de decisiones"):
        st.dataframe(pd.DataFrame(db.query("SELECT * FROM reviews WHERE record_id=? ORDER BY id DESC", (ident,))))


def catalog(db):
    from . import lineage
    st.header("Catálogo maestro")
    products = db.products()
    search = st.text_input("Buscar por nombre o referencia")
    categories = sorted({p["category"] for p in products if p["category"]})
    category = st.selectbox("Categoría", ["Todas", *categories])
    filtered = [p for p in products if (category == "Todas" or p["category"] == category)
                and search.casefold() in (p["name"] + " " + (p["reference"] or "")).casefold()]
    st.dataframe(pd.DataFrame(filtered).rename(columns=LABELS), use_container_width=True)
    by_id = {p["id"]: p for p in products}
    ident = st.selectbox("Producto", [None, *by_id], format_func=lambda i: "Crear nuevo" if i is None else by_id[i]["name"])
    current = by_id.get(ident, {})
    with st.form("product_form"):
        values = {field: st.text_input(LABELS[field], value=current.get(field) or ("Por validar" if field == "status" else ""))
                  for field in FIELDS}
        if st.form_submit_button("Guardar producto"):
            try:
                db.save_product(values, ident)
                st.success("Producto guardado.")
            except ValueError as exc:
                st.error(str(exc))
    if ident:
        if current.get('status') != 'Archivado':
            with db.connection() as conn:
                impact = lineage.archive_plan(conn, ident)
            with st.expander('Archivar producto maestro'):
                st.warning('Archivar impedirá reutilizar este maestro. Los registros afectados volverán a pendientes.')
                st.dataframe(pd.DataFrame(impact['records'] + impact['affected']), hide_index=True)
                confirmed = st.checkbox('He revisado los registros afectados', key=f'archive_confirm_{ident}')
                if st.button('Confirmar archivo del maestro', disabled=not confirmed):
                    try:
                        lineage.archive_master(db, ident, impact['token'])
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        st.subheader("Nombres alternativos y registros de origen")
        st.dataframe(pd.DataFrame(db.query("SELECT a.name AS nombre,r.id AS registro,r.batch_id AS lote FROM aliases a "
                     "LEFT JOIN records r ON r.id=a.record_id WHERE a.product_id=?", (ident,))))
        st.subheader("Procedencia de alias")
        st.dataframe(pd.DataFrame(db.query("SELECT name AS nombre,origin AS procedencia,review_id AS revisión,created AS fecha "
                                            "FROM alias_evidence WHERE product_id=? ORDER BY id DESC", (ident,))))
        with st.form("external_alias"):
            alias = st.text_input("Alias externo sin confirmar")
            if st.form_submit_button("Registrar alias externo"):
                try:
                    db.register_alias(ident, alias)
                    st.success("Alias registrado sin confirmar.")
                except ValueError as exc:
                    st.error(str(exc))
        st.subheader("Historial de modificaciones")
        st.dataframe(pd.DataFrame(db.query("SELECT * FROM audit WHERE entity='producto' AND entity_id=? ORDER BY id DESC", (ident,))))


def dictionary_view(db):
    st.header("Diccionario de equivalencias")
    st.caption("Solo las equivalencias lingüísticas intervienen en la normalización. Las comerciales y referencias técnicas se registran por separado.")
    entries = db.dictionary()
    st.dataframe(pd.DataFrame(entries), use_container_width=True)
    by_id = {r["id"]: r for r in entries}
    ident = st.selectbox("Equivalencia", [None, *by_id], format_func=lambda i: "Nueva" if i is None else by_id[i]["source"])
    entry = by_id.get(ident, {})
    kinds = ["Lingüística", "Comercial", "Referencia técnica"]
    with st.form("dictionary_form"):
        source = st.text_input("Origen", entry.get("source", ""))
        target = st.text_input("Destino", entry.get("target", ""))
        kind = st.selectbox("Tipo", kinds, index=kinds.index(entry.get("kind", kinds[0])))
        if st.form_submit_button("Guardar equivalencia"):
            try:
                db.save_dictionary(source, target, kind, ident)
                st.success("Equivalencia guardada.")
            except (ValueError, sqlite3.IntegrityError) as exc:
                st.error(str(exc))
    if ident:
        st.warning(f"Eliminar {entry['source']} → {entry['target']} cambiará futuras normalizaciones.")
        confirmed = st.checkbox('He revisado la eliminación', key=f'delete_dictionary_{ident}')
        if st.button('Confirmar eliminación', disabled=not confirmed):
            db.delete_dictionary(ident)
            st.rerun()


def reports(db):
    st.header("Reportes")
    batch = batch_filter(db)
    kind = st.selectbox("Tipo de reporte", REPORTS)
    frame = report_frame(db, kind, batch)
    st.dataframe(frame, use_container_width=True)
    st.download_button("Descargar Excel", excel(frame), f"reporte_{REPORTS.index(kind)+1}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
