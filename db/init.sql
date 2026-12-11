CREATE TABLE customers (
  id         SERIAL PRIMARY KEY,
  name       TEXT NOT NULL,
  email      TEXT UNIQUE NOT NULL,
  city       TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE products (
  sku        TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  category   TEXT,
  unit_price NUMERIC(10,2) NOT NULL,
  stock      INT NOT NULL CHECK (stock >= 0)
);



  CREATE TABLE orders (
  id          SERIAL PRIMARY KEY,
  customer_id INT NOT NULL REFERENCES customers(id),
  status      TEXT NOT NULL CHECK (status IN ('pending','shipped','delivered','cancelled')),
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE order_items (
  id         SERIAL PRIMARY KEY,
  order_id   INT NOT NULL REFERENCES orders(id),
  sku        TEXT NOT NULL REFERENCES products(sku),
  quantity   INT NOT NULL CHECK (quantity > 0),
  unit_price NUMERIC(10,2) NOT NULL
);

CREATE TABLE approvals (
  id            SERIAL PRIMARY KEY,
  action        TEXT NOT NULL,
  payload       JSONB NOT NULL,
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','rejected','expired')),
  requested_by  TEXT NOT NULL,
  decided_by    TEXT,
  decision_note TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at    TIMESTAMPTZ NOT NULL DEFAULT now() + interval '24 hours',
  decided_at    TIMESTAMPTZ
);

-- Aynı hedef için aynı anda yalnızca bir bekleyen talep olabilir (yarış durumuna karşı DB seviyesinde garanti)
CREATE UNIQUE INDEX approvals_one_pending_cancel
  ON approvals ((payload->>'order_id'))
  WHERE status = 'pending' AND action = 'cancel_order';

CREATE UNIQUE INDEX approvals_one_pending_adjust
  ON approvals ((payload->>'sku'), (payload->>'delta'))
  WHERE status = 'pending' AND action = 'adjust_stock';

CREATE TABLE audit_log (
  id      BIGSERIAL PRIMARY KEY,
  ts      TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor   TEXT NOT NULL,
  tool    TEXT NOT NULL,
  args    JSONB,
  outcome TEXT NOT NULL
);

-- Test verisi: her sıfırlamada aynı başlar
INSERT INTO customers (name, email, city) VALUES
  ('Ayşe Yılmaz',  'ayse@example.com',   'Izmir'),
  ('Mehmet Demir', 'mehmet@example.com', 'Ankara'),
  ('Zeynep Kaya',  'zeynep@example.com', 'Istanbul'),
  ('Ali Çelik',    'ali@example.com',    'Bursa'),
  ('Elif Şahin',   'elif@example.com',   'Izmir');

INSERT INTO products (sku, name, category, unit_price, stock) VALUES
  ('ORING-NBR-20x3', 'O-Ring NBR 20x3',      'o-ring',  0.35, 5000),
  ('ORING-FKM-30x4', 'O-Ring FKM 30x4',      'o-ring',  1.20, 1800),
  ('SEAL-NBR-60',    'NBR Shaft Seal 60',    'seal',    2.60,   30),
  ('GASKET-PTFE-50', 'PTFE Gasket DN50',     'gasket',  4.80,  320),
  ('GASKET-GRF-80',  'Graphite Gasket DN80', 'gasket',  7.90,   45),
  ('BACKUP-PTFE-30', 'PTFE Back-up Ring 30', 'ring',    0.95,   12);

INSERT INTO orders (customer_id, status, created_at) VALUES
  (1, 'pending',   now() - interval '2 days'),
  (1, 'shipped',   now() - interval '10 days'),
  (2, 'pending',   now() - interval '3 days'),
  (2, 'delivered', now() - interval '20 days'),
  (3, 'pending',   now() - interval '1 day'),
  (4, 'delivered', now() - interval '45 days'),
  (5, 'cancelled', now() - interval '5 days'),
  (3, 'shipped',   now() - interval '15 days');

INSERT INTO order_items (order_id, sku, quantity, unit_price) VALUES
  (1, 'ORING-NBR-20x3', 100, 0.35), (1, 'SEAL-NBR-60',    5, 2.60),
  (2, 'ORING-NBR-20x3', 500, 0.35),
  (3, 'SEAL-NBR-60',     10, 2.60), (3, 'GASKET-GRF-80',  2, 7.90),
  (4, 'ORING-FKM-30x4', 200, 1.20),
  (5, 'BACKUP-PTFE-30',   4, 0.95), (5, 'GASKET-PTFE-50', 10, 4.80),
  (6, 'ORING-NBR-20x3', 1000, 0.35),
  (7, 'SEAL-NBR-60',     50, 2.60),
  (8, 'GASKET-PTFE-50',  20, 4.80), (8, 'ORING-FKM-30x4', 100, 1.20);


CREATE TABLE users (
  id            SERIAL PRIMARY KEY,
  username      TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('viewer','analyst','operator','manager')),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- RAG: politika dokümanları (migrations/003_policy_rag.sql ile aynı)
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS policy_documents (
  id                  SERIAL PRIMARY KEY,
  slug                TEXT UNIQUE NOT NULL,
  title               TEXT NOT NULL,
  language            TEXT NOT NULL DEFAULT 'en',
  required_permission TEXT NOT NULL,   -- bu dokümanı okumak için gereken izin (policy.py)
  source_hash         TEXT NOT NULL,   -- değişmeyen dokümanı yeniden embed etmemek için
  updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS policy_chunks (
  id          SERIAL PRIMARY KEY,
  document_id INT NOT NULL REFERENCES policy_documents(id) ON DELETE CASCADE,
  position    INT NOT NULL,
  heading     TEXT NOT NULL,
  content     TEXT NOT NULL,
  embedding   vector(768) NOT NULL,    -- nomic-embed-text boyutu
  UNIQUE (document_id, position)
);

CREATE INDEX IF NOT EXISTS policy_chunks_embedding_idx
  ON policy_chunks USING hnsw (embedding vector_cosine_ops);
