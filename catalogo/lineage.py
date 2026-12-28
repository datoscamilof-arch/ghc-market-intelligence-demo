"""Preview and append-only invalidation of decisions derived from human reviews."""
import hashlib
import json


def source_review(conn, product_id, alias):
    row = conn.execute(
        "SELECT v.id FROM alias_evidence e JOIN reviews v ON v.id=e.review_id "
        "JOIN records r ON r.id=v.record_id JOIN products p ON p.id=v.product_id "
        "WHERE e.origin='Usuario' AND e.product_id=? AND e.name=? AND r.original=e.name "
        "AND v.product_id=e.product_id AND v.decision IN ('Aceptada','Nuevo') "
        "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id) "
        "AND (p.status IS NULL OR p.status<>'Archivado') ORDER BY v.id DESC LIMIT 1",
        (product_id, alias)).fetchone()
    return row[0] if row else None


def plan(conn, roots):
    roots = sorted(set(roots))
    seen, frontier = set(roots), list(roots)
    while frontier:
        parent = frontier.pop()
        for row in conn.execute('SELECT derived_review_id FROM review_dependencies WHERE source_review_id=?', (parent,)):
            if row[0] not in seen:
                seen.add(row[0])
                frontier.append(row[0])
    affected = []
    for review in sorted(seen - set(roots)):
        row = conn.execute(
            "SELECT v.id AS review_id,v.record_id,v.product_id,r.original,r.batch_id,b.filename "
            "FROM reviews v JOIN records r ON r.id=v.record_id JOIN batches b ON b.id=r.batch_id "
            "WHERE v.id=? AND v.decision IN ('Aceptada','Nuevo') "
            "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id)", (review,)).fetchone()
        if row:
            affected.append(dict(row))
    # Older automatic links have no recorded source. Treat links to the same
    # master as potentially affected and request review conservatively.
    products = {r[0] for root in roots for r in conn.execute('SELECT product_id FROM reviews WHERE id=?', (root,)) if r[0]}
    for product in sorted(products):
        for row in conn.execute(
            "SELECT v.id AS review_id,v.record_id,v.product_id,r.original,r.batch_id,b.filename "
            "FROM alias_evidence e JOIN reviews v ON v.id=e.review_id JOIN records r ON r.id=v.record_id "
            "JOIN batches b ON b.id=r.batch_id LEFT JOIN review_dependencies d ON d.derived_review_id=v.id "
            "WHERE e.origin='Algoritmo' AND v.product_id=? AND d.derived_review_id IS NULL "
            "AND v.decision IN ('Aceptada','Nuevo') "
            "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id)", (product,)):
            if row['review_id'] not in seen:
                seen.add(row['review_id'])
                affected.append({**dict(row), 'legacy': True})
    affected.sort(key=lambda r: r['review_id'])
    token = hashlib.sha256(json.dumps([roots, affected], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {'roots': roots, 'affected': affected, 'token': token}


def group_plan(conn, action):
    row = conn.execute('SELECT details,anchor_id FROM group_actions WHERE id=?', (action,)).fetchone()
    if not row or conn.execute('SELECT 1 FROM group_undos WHERE action_id=?', (action,)).fetchone():
        raise ValueError('La decisión no existe o ya fue deshecha.')
    preview = plan(conn, json.loads(row[0]).get('reviews', []))
    preview['records'] = [dict(r) for r in conn.execute(
        'SELECT id AS record_id,original,batch_id FROM records WHERE id=? OR id IN '
        '(SELECT record_id FROM group_members WHERE action_id=?) ORDER BY id', (row['anchor_id'], action))]
    preview['token'] = hashlib.sha256(json.dumps([action, preview], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return preview


def invalidate(conn, db, preview, expected):
    if expected != preview['token']:
        raise ValueError('Los registros afectados cambiaron. Revise de nuevo el impacto.')
    for item in preview['affected']:
        conn.execute("INSERT INTO reviews(record_id,decision) VALUES (?,'Pendiente')", (item['record_id'],))
        db.audit(conn, 'revisión', item['review_id'], 'Enviar a revisión por origen deshecho',
                 before=item, after={'decision': 'Pendiente'})


def archive_plan(conn, product):
    row = conn.execute('SELECT id,name,status FROM products WHERE id=?', (product,)).fetchone()
    if not row or row['status'] == 'Archivado':
        raise ValueError('El producto no existe o ya está archivado.')
    records = [dict(r) for r in conn.execute(
        "SELECT v.id AS review_id,v.record_id,r.original,r.batch_id FROM reviews v "
        "JOIN records r ON r.id=v.record_id WHERE v.product_id=? AND v.decision IN ('Aceptada','Nuevo') "
        "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id) ORDER BY v.id", (product,))]
    preview = plan(conn, [r['review_id'] for r in records])
    preview.update(product=dict(row), records=records)
    preview['token'] = hashlib.sha256(json.dumps(preview, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return preview


def archive_master(db, product, expected):
    with db.connection() as conn:
        preview = archive_plan(conn, product)
        if expected != preview['token']:
            raise ValueError('El impacto cambió. Revise de nuevo los registros.')
        for item in [*preview['records'], *preview['affected']]:
            conn.execute("INSERT INTO reviews(record_id,decision) VALUES (?,'Pendiente')", (item['record_id'],))
            db.audit(conn, 'revisión', item['review_id'], 'Revisión por archivo de maestro', before=item,
                     after={'decision': 'Pendiente'})
        conn.execute("UPDATE products SET status='Archivado' WHERE id=?", (product,))
        db.audit(conn, 'producto', product, 'Archivar', before=preview['product'], after={'status': 'Archivado'})


def derived_plan(conn, review):
    row = conn.execute(
        "SELECT v.id AS review_id,v.record_id,r.original,r.batch_id FROM reviews v "
        "JOIN records r ON r.id=v.record_id JOIN alias_evidence e ON e.review_id=v.id "
        "WHERE v.id=? AND e.origin='Algoritmo' AND v.decision IN ('Aceptada','Nuevo') "
        "AND v.id=(SELECT MAX(w.id) FROM reviews w WHERE w.record_id=v.record_id)", (review,)).fetchone()
    if not row:
        raise ValueError('La asociación reutilizada ya no está vigente.')
    preview = plan(conn, [review])
    preview['record'] = dict(row)
    preview['token'] = hashlib.sha256(json.dumps(preview, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return preview


def invalidate_derived(db, review, expected):
    with db.connection() as conn:
        preview = derived_plan(conn, review)
        if expected != preview['token']:
            raise ValueError('El impacto cambió. Revise de nuevo los registros.')
        for item in [preview['record'], *preview['affected']]:
            conn.execute("INSERT INTO reviews(record_id,decision) VALUES (?,'Pendiente')", (item['record_id'],))
            db.audit(conn, 'revisión', item['review_id'], 'Invalidar asociación reutilizada', before=item,
                     after={'decision': 'Pendiente'})
