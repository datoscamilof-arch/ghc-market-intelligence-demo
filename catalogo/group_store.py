"""Transactional group decisions and append-only reversals."""
import json

from .db import dump
from .groups import as_product, pair_checker
from .matcher import assess
from .provenance import confirmed_aliases, context_for, record_evidence
from .standardizer import normalize
from . import lineage


def rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params)]


def dictionary(conn):
    return rows(conn, "SELECT * FROM dictionary ORDER BY source")


def blocked_pairs(db):
    result = db.query("SELECT r.original AS anchor,s.original AS member FROM group_actions a JOIN group_members m ON m.action_id=a.id "
                      "JOIN records r ON r.id=a.anchor_id JOIN records s ON s.id=m.record_id "
                      "LEFT JOIN group_undos u ON u.action_id=a.id WHERE u.id IS NULL "
                      "AND a.kind IN ('Rechazadas','Similares')")
    words = db.dictionary()
    return [(normalize(r["anchor"], words), normalize(r["member"], words)) for r in result]


def pending_record(conn, ident):
    found = rows(conn, "SELECT * FROM records WHERE id=?", (ident,))
    if not found:
        raise ValueError("Registro inexistente.")
    latest = conn.execute("SELECT decision FROM reviews WHERE record_id=? ORDER BY id DESC LIMIT 1", (ident,)).fetchone()
    if latest and latest[0] != "Pendiente":
        raise ValueError("Un registro ya fue resuelto. Actualice los grupos.")
    return found[0]


def get_master(conn, db, record, words, safe=None):
    key = normalize(record["original"], words)
    approved = {(a["product_id"], a["name"]) for a in confirmed_aliases(conn)}
    matches = [p for p in rows(conn, "SELECT p.*,a.name AS alias FROM aliases a JOIN products p ON p.id=a.product_id "
                                    "WHERE p.status<>'Archivado' OR p.status IS NULL")
               if (p["id"], p["alias"]) in approved]
    safe = context_for(conn, record["batch_id"]) if safe is None else safe
    ids = {p["id"] for p in matches if normalize(p["alias"], words) == key and
           assess(record["original"], p, words, json.loads(record["attributes"]), safe_refs=safe,
                  confirmed_alias=True)["reviewable"]}
    if len(ids) > 1:
        raise ValueError("Hay varios maestros previos para este nombre. Revise el catálogo.")
    if ids:
        return ids.pop()
    values = as_product(record)
    fields = {k: v for k, v in values.items() if k not in ("id", "name")}
    fields = {"name": normalize(record["original"], words), "status": "Por validar", **fields}
    names = list(fields)
    ident = conn.execute("INSERT INTO products(" + ",".join(names) + ") VALUES (" +
                         ",".join("?" for _ in names) + ")", tuple(fields.values())).lastrowid
    db.audit(conn, "producto", ident, "Crear desde grupo", after=fields)
    return ident


def link(conn, db, record, product_id, words, decision="Aceptada", origin="Usuario", safe_refs=()):
    product = rows(conn, "SELECT * FROM products WHERE id=?", (product_id,))[0]
    approved = any(a["product_id"] == product_id and normalize(a["name"], words) == normalize(record["original"], words)
                   for a in confirmed_aliases(conn))
    check = assess(record["original"], product, words, json.loads(record["attributes"]),
                   safe_refs=safe_refs, confirmed_alias=approved)
    if decision == "Aceptada" and not check["reviewable"]:
        raise ValueError(check["reason"])
    if decision == "Nuevo" and check["differences"]:
        raise ValueError("El maestro nuevo no conserva los atributos del registro.")
    conn.execute("INSERT OR IGNORE INTO aliases(product_id,name,record_id) VALUES (?,?,?)",
                 (product_id, record["original"], record["id"]))
    review = conn.execute("INSERT INTO reviews(record_id,product_id,decision) VALUES (?,?,?)",
                          (record["id"], product_id, decision)).lastrowid
    record_evidence(conn, product_id, record["original"], origin, review)
    db.audit(conn, "revisión", review, decision, after={"record_id": record["id"], "product_id": product_id})
    return review


def decide(db, anchor_id, selected, kind):
    if kind not in {"Iguales", "Similares", "Rechazadas"}:
        raise ValueError("Decisión desconocida.")
    selected = list(dict.fromkeys(i for i in selected if i != anchor_id))
    if not selected and kind != "Iguales":
        raise ValueError("Seleccione al menos un candidato.")
    with db.connection() as conn:
        words = dictionary(conn)
        anchor = pending_record(conn, anchor_id)
        safe = context_for(conn, anchor["batch_id"])
        members = [pending_record(conn, i) for i in selected]
        anchor_key = normalize(anchor["original"], words)
        keys = [normalize(r["original"], words) for r in members]
        prior = blocked_pairs(db)
        forbidden = {frozenset(p) for p in prior}
        if any(frozenset((anchor_key, k)) in forbidden for k in keys):
            raise ValueError("Esta relación fue descartada previamente. Deshaga la decisión para revisarla.")
        action = conn.execute("INSERT INTO group_actions(kind,anchor_id,anchor_key,details) VALUES (?,?,?,?)",
                              (kind, anchor_id, anchor_key, "{}")).lastrowid
        previous_max = conn.execute("SELECT COALESCE(MAX(id),0) FROM products").fetchone()[0]
        entries = []
        if kind == "Iguales":
            from itertools import combinations
            compare_ids = pair_checker([anchor, *members], words, safe)
            all_ids = [anchor_id, *selected]
            name_keys = {r["id"]: normalize(r["original"], words) for r in [anchor, *members]}
            for a, b in combinations(all_ids, 2):
                if not compare_ids(a, b)["reviewable"]:
                    raise ValueError("Hay candidatos incompatibles entre sí.")
                if frozenset((name_keys[a], name_keys[b])) in forbidden:
                    raise ValueError("Una relación entre candidatos fue rechazada previamente.")
            master = get_master(conn, db, anchor, words, safe)
            product = rows(conn, "SELECT * FROM products WHERE id=?", (master,))[0]
            # Every member is checked directly against the anchor and the chosen master.
            for r in members:
                check = assess(r["original"], as_product(anchor), words, json.loads(r["attributes"]), safe_refs=safe)
                if not check["reviewable"]:
                    raise ValueError("Un candidato tiene diferencias o datos técnicos insuficientes.")
            anchor_review = link(conn, db, anchor, master, words, "Nuevo" if product["name"] == normalize(anchor["original"], words) else "Aceptada", safe_refs=safe)
            entries.append((anchor, master, anchor_review))
            for r in members:
                entries.append((r, master, link(conn, db, r, master, words, safe_refs=safe)))
        elif kind == "Similares":
            all_records = [anchor, *members]
            masters = [get_master(conn, db, r, words, safe) for r in all_records]
            if len(set(masters)) != len(masters):
                raise ValueError("Los registros ya comparten un maestro. Revise primero el catálogo.")
            for r, master in zip(all_records, masters):
                product = rows(conn, "SELECT * FROM products WHERE id=?", (master,))[0]
                decision = "Nuevo" if product["name"] == normalize(r["original"], words) else "Aceptada"
                entries.append((r, master, link(conn, db, r, master, words, decision, safe_refs=safe)))
        else:
            entries = [(r, None, None) for r in members]
        for r, product, _ in entries:
            conn.execute("INSERT INTO group_members(action_id,record_id,name_key,product_id) VALUES (?,?,?,?)",
                         (action, r["id"], normalize(r["original"], words), product))
        created = [r[0] for r in conn.execute("SELECT id FROM products WHERE id>?", (previous_max,))]
        details = {"reviews": [v for _, _, v in entries if v], "records": [r["id"] for r, _, _ in entries],
                   "created_products": created}
        conn.execute("UPDATE group_actions SET details=? WHERE id=?", (dump(details), action))
        db.audit(conn, "grupo", action, kind, after=details)
    return action


def undo(db, action, expected=None):
    with db.connection() as conn:
        found = rows(conn, "SELECT * FROM group_actions WHERE id=?", (action,))
        if not found or conn.execute("SELECT 1 FROM group_undos WHERE action_id=?", (action,)).fetchone():
            raise ValueError("La decisión no existe o ya fue deshecha.")
        details = json.loads(found[0]["details"])
        preview = lineage.group_plan(conn, action)
        if expected is None:
            expected = preview['token']
        lineage.invalidate(conn, db, preview, expected)
        for review_id in details["reviews"]:
            review = rows(conn, "SELECT * FROM reviews WHERE id=?", (review_id,))[0]
            latest = conn.execute("SELECT MAX(id) FROM reviews WHERE record_id=?", (review["record_id"],)).fetchone()[0]
            if latest != review_id:
                raise ValueError("Hay decisiones posteriores sobre estos registros.")
        for review_id in details["reviews"]:
            review = rows(conn, "SELECT * FROM reviews WHERE id=?", (review_id,))[0]
            record = rows(conn, "SELECT * FROM records WHERE id=?", (review["record_id"],))[0]
            conn.execute("INSERT INTO reviews(record_id,decision) VALUES (?,'Pendiente')", (record["id"],))
            conn.execute("DELETE FROM aliases WHERE product_id=? AND name=? AND NOT EXISTS "
                         "(SELECT 1 FROM reviews v JOIN records r ON r.id=v.record_id WHERE r.original=? "
                         "AND v.product_id=? AND v.decision IN ('Aceptada','Nuevo') "
                         "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id))",
                         (review["product_id"], record["original"], record["original"], review["product_id"]))
        for product in details.get("created_products", []):
            in_use = conn.execute("SELECT 1 FROM reviews v WHERE v.product_id=? AND v.decision IN ('Aceptada','Nuevo') "
                                  "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id) LIMIT 1",
                                  (product,)).fetchone()
            if not in_use:
                before = rows(conn, "SELECT * FROM products WHERE id=?", (product,))[0]
                conn.execute("UPDATE products SET status='Archivado' WHERE id=?", (product,))
                db.audit(conn, "producto", product, "Archivar por deshacer", before, {"status": "Archivado"})
        conn.execute("INSERT INTO group_undos(action_id) VALUES (?)", (action,))
        db.audit(conn, "grupo", action, "Deshacer", after={"action_id": action})


def apply_learned(conn, db, batch):
    words = dictionary(conn)
    approved = confirmed_aliases(conn)
    products = {p["id"]: p for p in rows(conn, "SELECT * FROM products")}
    aliases = [{**products[a["product_id"]], "alias": a["name"]} for a in approved]
    safe = context_for(conn, batch)
    by_name = {}
    for p in aliases:
        by_name.setdefault(normalize(p["alias"], words), {})[p["id"]] = p
    for r in rows(conn, "SELECT * FROM records WHERE batch_id=?", (batch,)):
        matches = by_name.get(normalize(r["original"], words), {})
        valid = [p for p in matches.values() if assess(r["original"], p, words, json.loads(r["attributes"]),
                                                      safe_refs=safe, confirmed_alias=True)["reviewable"]]
        if len(valid) == 1:
            source = lineage.source_review(conn, valid[0]['id'], valid[0]['alias'])
            if source is None:
                continue
            derived = link(conn, db, r, valid[0]["id"], words, origin="Algoritmo", safe_refs=safe)
            conn.execute('INSERT INTO review_dependencies(derived_review_id,source_review_id) VALUES (?,?)',
                         (derived, source))
            db.audit(conn, 'revisión', derived, 'Reutilizar confirmación', after={'source_review_id': source})


def undo_review(db, review_id, expected=None):
    with db.connection() as conn:
        found = rows(conn, "SELECT * FROM reviews WHERE id=?", (review_id,))
        if not found:
            raise ValueError("Revisión inexistente.")
        review = found[0]
        latest = conn.execute("SELECT MAX(id) FROM reviews WHERE record_id=?", (review["record_id"],)).fetchone()[0]
        if latest != review_id or review["decision"] == "Pendiente":
            raise ValueError("Solo se puede deshacer la última decisión vigente.")
        for action in rows(conn, "SELECT details FROM group_actions"):
            if review_id in json.loads(action["details"]).get("reviews", []):
                raise ValueError("Deshaga esta decisión desde el grupo completo.")
        preview = lineage.plan(conn, [review_id])
        lineage.invalidate(conn, db, preview, expected if expected is not None else preview['token'])
        record = rows(conn, "SELECT * FROM records WHERE id=?", (review["record_id"],))[0]
        conn.execute("INSERT INTO reviews(record_id,decision) VALUES (?,'Pendiente')", (record["id"],))
        conn.execute("DELETE FROM aliases WHERE product_id=? AND name=? AND NOT EXISTS "
                     "(SELECT 1 FROM reviews v JOIN records r ON r.id=v.record_id WHERE r.original=? "
                     "AND v.product_id=? AND v.decision IN ('Aceptada','Nuevo') "
                     "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id))",
                     (review["product_id"], record["original"], record["original"], review["product_id"]))
        db.audit(conn, "revisión", review_id, "Deshacer", after={"record_id": record["id"]})
