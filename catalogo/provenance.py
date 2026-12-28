"""Explicit evidence is separate from alias text and from inferred reviews."""


def record_evidence(conn, product, name, origin, review=None):
    if origin not in {"Usuario", "Externo", "Migración", "Algoritmo"}:
        raise ValueError("Procedencia inválida.")
    if origin == "Usuario" and review is None:
        raise ValueError("La confirmación humana requiere una revisión explícita.")
    conn.execute("INSERT INTO alias_evidence(product_id,name,origin,review_id) VALUES (?,?,?,?)",
                 (product, name, origin, review))


def confirmed_aliases(conn):
    return [dict(r) for r in conn.execute(
        "SELECT DISTINCT e.product_id,e.name FROM alias_evidence e JOIN reviews v ON v.id=e.review_id "
        "JOIN records r ON r.id=v.record_id JOIN products p ON p.id=e.product_id "
        "WHERE e.origin='Usuario' AND v.product_id=e.product_id AND v.decision IN ('Aceptada','Nuevo') "
        "AND r.original=e.name AND (p.status IS NULL OR p.status<>'Archivado') "
        "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id) "
        "AND EXISTS (SELECT 1 FROM aliases a WHERE a.product_id=e.product_id AND a.name=e.name)"
    )]


def context_for(conn, batch):
    from .matcher import safe_references
    import json
    records = [dict(r) for r in conn.execute("SELECT original,attributes FROM records WHERE batch_id=?", (batch,))]
    products = [dict(r) for r in conn.execute("SELECT * FROM products WHERE status IS NULL OR status<>'Archivado'")]
    return safe_references(records + products)
