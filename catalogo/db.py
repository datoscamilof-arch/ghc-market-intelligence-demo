import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .matcher import candidates
from .standardizer import normalize
from .validators import inspect_rows

FIELDS = ("name", "category", "family", "subcategory", "brand", "reference", "material",
          "dimensions", "sterility", "gauge", "packaging", "capacity", "status")


def dump(value):
    return json.dumps(value, ensure_ascii=False, default=str)


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            if "reference_column" not in {r[1] for r in db.execute("PRAGMA table_info(batches)")}:
                db.execute("ALTER TABLE batches ADD COLUMN reference_column TEXT")
            if "capacity" not in {r[1] for r in db.execute("PRAGMA table_info(products)")}:
                db.execute("ALTER TABLE products ADD COLUMN capacity TEXT")
            if not db.execute("SELECT 1 FROM migrations WHERE name='initial'").fetchone():
                db.executemany("INSERT OR IGNORE INTO dictionary(source,target,kind) VALUES (?,?,?)", [
                    ("ESTERIL", "ESTÉRIL", "Lingüística"), ("CM", "CENTÍMETROS", "Lingüística")
                ])
                db.execute("INSERT INTO migrations VALUES ('initial')")
        self.migrate_legacy()
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM migrations WHERE name='alias_provenance_v1'").fetchone():
                db.execute("INSERT INTO alias_evidence(product_id,name,origin) "
                           "SELECT product_id,name,'Migración' FROM aliases")
                db.execute("INSERT INTO migrations VALUES ('alias_provenance_v1')")
            if not db.execute("SELECT 1 FROM migrations WHERE name='alias_group_evidence_v1'").fetchone():
                # Prior group confirmations have an explicit user action and review IDs.
                for action in db.execute("SELECT a.details FROM group_actions a LEFT JOIN group_undos u ON u.action_id=a.id "
                                         "WHERE a.kind='Iguales' AND u.id IS NULL").fetchall():
                    for review_id in json.loads(action[0]).get("reviews", []):
                        row = db.execute("SELECT v.id,v.product_id,r.original FROM reviews v JOIN records r ON r.id=v.record_id "
                                         "WHERE v.id=? AND v.decision IN ('Aceptada','Nuevo') "
                                         "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id) "
                                         "AND EXISTS (SELECT 1 FROM aliases a WHERE a.product_id=v.product_id AND a.name=r.original)",
                                         (review_id,)).fetchone()
                        if row:
                            db.execute("INSERT INTO alias_evidence(product_id,name,origin,review_id) VALUES (?,?,'Usuario',?)",
                                       (row["product_id"], row["original"], row["id"]))
                db.execute("INSERT INTO migrations VALUES ('alias_group_evidence_v1')")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def query(self, sql, params=()):
        with self.connection() as db:
            return [dict(row) for row in db.execute(sql, params)]

    @staticmethod
    def audit(db, entity, ident, action, before=None, after=None):
        db.execute("INSERT INTO audit(entity,entity_id,action,before_json,after_json) VALUES (?,?,?,?,?)",
                   (entity, ident, action, dump(before), dump(after)))

    def migrate_legacy(self):
        legacy = self.path.with_name("catalog.sqlite3")
        if not legacy.exists() or self.query("SELECT 1 FROM migrations WHERE name='legacy'"):
            return
        old = sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            tables = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            with self.connection() as db:
                mapping = {}
                if "catalog" in tables:
                    for ident, name in old.execute("SELECT id,name FROM catalog"):
                        new = db.execute("INSERT INTO products(name) VALUES (?)", (name,)).lastrowid
                        mapping[ident] = new
                        self.audit(db, "producto", new, "Migración", after={"name": name})
                if "aliases" in tables:
                    for name, ident in old.execute("SELECT key,catalog_id FROM aliases"):
                        if ident in mapping:
                            db.execute("INSERT OR IGNORE INTO aliases(product_id,name) VALUES (?,?)", (mapping[ident], name))
                db.execute("INSERT INTO migrations VALUES ('legacy')")
        finally:
            old.close()

    def dictionary(self):
        return self.query("SELECT * FROM dictionary ORDER BY source")

    def save_dictionary(self, source, target, kind, ident=None):
        if not source.strip() or not target.strip() or kind not in {"Lingüística", "Comercial", "Referencia técnica"}:
            raise ValueError("Complete origen, destino y tipo válido.")
        if kind == "Lingüística":
            from .matcher import compare
            import re
            from .standardizer import plain
            _, left, right, differences = compare(source, target)
            numbers = lambda text: re.findall(r"\d+", plain(text))
            if differences or numbers(source) != numbers(target) or (
                ("Esterilidad" in left or "Esterilidad" in right) and left.get("Esterilidad") != right.get("Esterilidad")
            ):
                raise ValueError("Una equivalencia lingüística no puede cambiar atributos técnicos.")
        with self.connection() as db:
            before = dict(db.execute("SELECT * FROM dictionary WHERE id=?", (ident,)).fetchone()) if ident else None
            if ident:
                db.execute("UPDATE dictionary SET source=?,target=?,kind=? WHERE id=?", (source.strip(), target.strip(), kind, ident))
            else:
                ident = db.execute("INSERT INTO dictionary(source,target,kind) VALUES (?,?,?)", (source.strip(), target.strip(), kind)).lastrowid
            self.audit(db, "diccionario", ident, "Guardar", before, dict(source=source, target=target, kind=kind))

    def delete_dictionary(self, ident):
        with self.connection() as db:
            before = db.execute("SELECT * FROM dictionary WHERE id=?", (ident,)).fetchone()
            db.execute("DELETE FROM dictionary WHERE id=?", (ident,))
            self.audit(db, "diccionario", ident, "Eliminar", dict(before) if before else None)

    def import_batch(self, filename, sheet, column, frame, content, demo=False, reference_column=None):
        if frame.empty or column not in frame.columns:
            raise ValueError("Seleccione una columna de una hoja con registros.")
        if any(str(c).strip().casefold() == "clave_control_no_importar" for c in (column, reference_column)):
            raise ValueError("La clave de control se reserva exclusivamente para evaluación.")
        rows = inspect_rows(frame, column, self.dictionary())
        if reference_column and reference_column in frame.columns:
            for row, ref in zip(rows, frame[reference_column]):
                attrs = json.loads(row["attributes"])
                if str(ref).strip():
                    attrs["Referencia"] = str(ref).strip().upper()
                row["attributes"] = dump(attrs)
        with self.connection() as db:
            batch = db.execute("INSERT INTO batches(filename,sheet,product_column,reference_column,original_file,demo) VALUES (?,?,?,?,?,?)",
                               (filename, sheet, str(column), reference_column, content, int(demo))).lastrowid
            db.executemany("INSERT INTO records(batch_id,row_number,original,payload,normalized,attributes,issues) VALUES (?,?,?,?,?,?,?)",
                           [(batch, r["row_number"], r["original"], r["payload"], r["normalized"], r["attributes"], r["issues"]) for r in rows])
            self.audit(db, "lote", batch, "Importar", after={"filename": filename, "rows": len(rows)})
            from .group_store import apply_learned
            apply_learned(db, self, batch)
        return batch

    def products(self):
        return self.query("SELECT * FROM products ORDER BY name,id")

    def register_alias(self, product_id, name, origin="Externo"):
        from .provenance import record_evidence
        if origin not in {"Externo", "Algoritmo"} or not normalize(name):
            raise ValueError("Indique un nombre y una procedencia válida.")
        with self.connection() as db:
            db.execute("INSERT OR IGNORE INTO aliases(product_id,name) VALUES (?,?)", (product_id, name.strip()))
            record_evidence(db, product_id, name.strip(), origin)
            self.audit(db, "alias", product_id, "Registrar sin confirmar",
                       after={"name": name.strip(), "origin": origin})

    def save_product(self, values, ident=None):
        values = {k: str(values.get(k) or "").strip() for k in FIELDS}
        if not values["name"]:
            raise ValueError("El nombre es obligatorio.")
        with self.connection() as db:
            before = None
            if ident:
                row = db.execute("SELECT * FROM products WHERE id=?", (ident,)).fetchone()
                if not row:
                    raise ValueError("Producto inexistente.")
                before = dict(row)
                if values['status'] == 'Archivado' and before['status'] != 'Archivado':
                    raise ValueError('Use la opción de archivo con revisión del impacto.')
                db.execute("UPDATE products SET " + ",".join(k + "=?" for k in FIELDS) + " WHERE id=?",
                           (*values.values(), ident))
            else:
                ident = db.execute("INSERT INTO products(" + ",".join(FIELDS) + ") VALUES (" + ",".join("?" for _ in FIELDS) + ")",
                                   tuple(values.values())).lastrowid
            self.audit(db, "producto", ident, "Editar" if before else "Crear", before, values)
        return ident

    def records(self, batch=None):
        return self.query("SELECT r.*, (SELECT decision FROM reviews v WHERE v.record_id=r.id ORDER BY v.id DESC LIMIT 1) AS decision "
                          "FROM records r WHERE (? IS NULL OR r.batch_id=?) ORDER BY r.id", (batch, batch))

    def suggest(self, record, thresholds=(90, 75, 55)):
        rejected = {r["product_id"] for r in self.query("SELECT product_id FROM reviews WHERE record_id=? AND decision='Rechazada'", (record["id"],))}
        products = [p for p in self.products() if p["id"] not in rejected and p["status"] != "Archivado"]
        from .provenance import context_for
        from .provenance import confirmed_aliases
        with self.connection() as conn:
            safe = context_for(conn, record["batch_id"])
            approved = confirmed_aliases(conn)
        return candidates(record["original"], products, self.dictionary(), approved, thresholds,
                          json.loads(record["attributes"]), safe)

    def review(self, record_id, decision, product_id=None):
        if decision not in {"Aceptada", "Rechazada", "Pendiente", "Nuevo"}:
            raise ValueError("Decisión inválida.")
        if decision in {"Aceptada", "Rechazada", "Nuevo"} and not product_id:
            raise ValueError("Seleccione un producto.")
        with self.connection() as db:
            record = db.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
            if not record:
                raise ValueError("Registro inexistente.")
            if decision in {"Aceptada", "Nuevo"}:
                product = db.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
                if not product:
                    raise ValueError("Producto inexistente.")
                if product["status"] == "Archivado":
                    raise ValueError("El producto está archivado.")
                from .matcher import assess
                from .provenance import context_for
                with self.connection() as context_conn:
                    safe = context_for(context_conn, record["batch_id"])
                assessment = assess(record["original"], dict(product), self.dictionary(), json.loads(record["attributes"]), safe_refs=safe)
                if decision == "Aceptada" and not assessment["eligible"]:
                    raise ValueError(assessment["reason"] + ". Revise el producto maestro.")
                if decision == "Nuevo" and (normalize(product["name"], self.dictionary()) != record["normalized"]
                                            or assessment["differences"]):
                    raise ValueError("El nuevo maestro debe conservar el nombre y los atributos del registro.")
                db.execute("INSERT OR IGNORE INTO aliases(product_id,name,record_id) VALUES (?,?,?)",
                           (product_id, record["original"], record_id))
            if decision in {"Rechazada", "Pendiente"}:
                db.execute("DELETE FROM aliases WHERE name=? AND product_id IN "
                           "(SELECT product_id FROM reviews WHERE record_id=?) AND NOT EXISTS "
                           "(SELECT 1 FROM reviews v JOIN records r ON r.id=v.record_id "
                           "WHERE r.original=aliases.name AND v.product_id=aliases.product_id "
                           "AND v.decision IN ('Aceptada','Nuevo') AND v.record_id<>? "
                           "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id))",
                           (record["original"], record_id, record_id))
            ident = db.execute("INSERT INTO reviews(record_id,product_id,decision) VALUES (?,?,?)",
                               (record_id, product_id, decision)).lastrowid
            if decision in ("Aceptada", "Nuevo"):
                from .provenance import record_evidence
                record_evidence(db, product_id, record["original"], "Usuario", ident)
            self.audit(db, "revisión", ident, decision, after={"record_id": record_id, "product_id": product_id})
