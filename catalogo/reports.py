import io
import json

import pandas as pd

from .matcher import candidates

LABELS = {
    "name": "Nombre estandarizado", "category": "Categoría", "family": "Familia",
    "subcategory": "Subcategoría", "brand": "Marca", "reference": "Referencia",
    "material": "Material", "dimensions": "Dimensiones", "sterility": "Esterilidad",
    "gauge": "Calibre", "packaging": "Presentación", "capacity": "Capacidad", "status": "Estado de validación",
    "created": "Fecha de creación", "id": "ID"
}


def excel(frame):
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name="Datos")
        for row in writer.sheets["Datos"]:
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
    return out.getvalue()


def snapshot(db, batch=None):
    records = db.records(batch)
    products = [p for p in db.products() if p["status"] != "Archivado"]
    from .provenance import confirmed_aliases, context_for
    with db.connection() as conn:
        aliases = confirmed_aliases(conn)
        safe = context_for(conn, batch) if batch is not None else set()
    dictionary = db.dictionary()
    reviews = db.query("SELECT * FROM reviews")
    rejected = {}
    for r in reviews:
        if r["decision"] == "Rechazada":
            rejected.setdefault(r["record_id"], set()).add(r["product_id"])
    cache = {}
    suggestions = []
    for r in records:
        key = (r["original"], r["attributes"])
        if key not in cache:
            cache[key] = candidates(key[0], products, dictionary, aliases, source_attributes=json.loads(key[1]), safe_refs=safe)
        choices = [c for c in cache[key] if c["eligible"] and
                   (c["score"] >= 55 or c["reference"] or c["commercial"] or c["alias_match"]) and
                   c["product_id"] not in rejected.get(r["id"], set())]
        if choices:
            c = choices[0]
            suggestions.append({"Registro": r["id"], "Lote": r["batch_id"], "Original": key[0],
                                "Candidato": c["name"], "Producto": c["product_id"],
                                "Similitud": c["score"], "Nivel": c["level"],
                                "Diferencias": json.dumps(c["differences"], ensure_ascii=False)})
    return records, products, reviews, suggestions


def report_frame(db, kind, batch=None):
    if kind == "Catálogo maestro":
        return pd.DataFrame(db.products()).rename(columns=LABELS)
    if kind == "Diccionario de equivalencias":
        return pd.DataFrame(db.dictionary()).rename(columns={"source": "Origen", "target": "Destino", "kind": "Tipo"})
    if kind == "Coincidencias sugeridas":
        return pd.DataFrame(snapshot(db, batch)[3])
    records = db.records(batch)
    if kind == "Registros originales":
        return pd.DataFrame([{"Registro": r["id"], "Lote": r["batch_id"], "Fila": r["row_number"],
                              "Nombre original": r["original"], **{f"Origen · {k}": v for k, v in json.loads(r["payload"]).items()}}
                             for r in records])
    if kind == "Registros normalizados":
        return pd.DataFrame([{"Registro": r["id"], "Lote": r["batch_id"], "Original": r["original"],
                              "Normalizado": r["normalized"], **json.loads(r["attributes"]),
                              "Decisión": r["decision"] or "Pendiente"} for r in records])
    if kind in {"Coincidencias aceptadas", "Coincidencias rechazadas"}:
        decision = "Aceptada" if kind.endswith("aceptadas") else "Rechazada"
        ids = {r["id"]: r for r in records}
        return pd.DataFrame([{"Registro": v["record_id"], "Original": ids[v["record_id"]]["original"],
                              "Producto": v["product_id"], "Decisión": v["decision"], "Fecha": v["created"]}
                             for v in db.query("SELECT * FROM reviews") if v["decision"] == decision and v["record_id"] in ids])
    if kind == "Calidad de datos":
        return pd.DataFrame([{"Registro": r["id"], "Lote": r["batch_id"], "Original": r["original"],
                              "Problemas": ", ".join(json.loads(r["issues"]))} for r in records])
    raise ValueError("Reporte desconocido.")


REPORTS = ("Registros originales", "Registros normalizados", "Catálogo maestro", "Coincidencias sugeridas",
           "Coincidencias aceptadas", "Coincidencias rechazadas", "Diccionario de equivalencias", "Calidad de datos")
