PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS batches (
 id INTEGER PRIMARY KEY, filename TEXT NOT NULL, sheet TEXT NOT NULL,
 product_column TEXT NOT NULL, reference_column TEXT, original_file BLOB, created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 demo INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS records (
 id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES batches(id),
 row_number INTEGER NOT NULL, original TEXT NOT NULL, payload TEXT NOT NULL,
 normalized TEXT NOT NULL, attributes TEXT NOT NULL, issues TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS records_batch ON records(batch_id);
CREATE TABLE IF NOT EXISTS products (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT, family TEXT, subcategory TEXT,
 brand TEXT, reference TEXT, material TEXT, dimensions TEXT, sterility TEXT,
 gauge TEXT, packaging TEXT, capacity TEXT, created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 status TEXT NOT NULL DEFAULT 'Por validar'
);
CREATE TABLE IF NOT EXISTS aliases (
 id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
 name TEXT NOT NULL, record_id INTEGER REFERENCES records(id),
 UNIQUE(product_id,name)
);
CREATE TABLE IF NOT EXISTS reviews (
 id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id),
 product_id INTEGER REFERENCES products(id), decision TEXT NOT NULL
 CHECK(decision IN ('Aceptada','Rechazada','Pendiente','Nuevo')),
 created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS reviews_record ON reviews(record_id,id);
CREATE TABLE IF NOT EXISTS dictionary (
 id INTEGER PRIMARY KEY, source TEXT NOT NULL UNIQUE, target TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('Lingüística','Comercial','Referencia técnica'))
);
CREATE TABLE IF NOT EXISTS audit (
 id INTEGER PRIMARY KEY, entity TEXT NOT NULL, entity_id INTEGER, action TEXT NOT NULL,
 before_json TEXT, after_json TEXT,
 created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS group_actions (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('Iguales','Similares','Rechazadas')),
 anchor_id INTEGER NOT NULL REFERENCES records(id), anchor_key TEXT NOT NULL,
 details TEXT NOT NULL, created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS group_members (
 action_id INTEGER NOT NULL REFERENCES group_actions(id), record_id INTEGER NOT NULL REFERENCES records(id),
 name_key TEXT NOT NULL, product_id INTEGER REFERENCES products(id), PRIMARY KEY(action_id,record_id)
);
CREATE TABLE IF NOT EXISTS group_undos (
 id INTEGER PRIMARY KEY, action_id INTEGER NOT NULL UNIQUE REFERENCES group_actions(id),
 created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS alias_evidence (
 id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id), name TEXT NOT NULL,
 origin TEXT NOT NULL CHECK(origin IN ('Usuario','Externo','Migración','Algoritmo')),
 review_id INTEGER REFERENCES reviews(id),
 created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS evidence_product ON alias_evidence(product_id,origin);
CREATE TABLE IF NOT EXISTS review_dependencies (
 derived_review_id INTEGER PRIMARY KEY REFERENCES reviews(id),
 source_review_id INTEGER NOT NULL REFERENCES reviews(id),
 created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 CHECK(derived_review_id <> source_review_id)
);
CREATE INDEX IF NOT EXISTS dependency_source ON review_dependencies(source_review_id);
