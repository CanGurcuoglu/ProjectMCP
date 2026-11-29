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

INSERT INTO customers (name, email, city) VALUES
  ('Ayşe Yılmaz', 'ayse@example.com', 'Izmir'),
  ('Mehmet Demir', 'mehmet@example.com', 'Ankara');

INSERT INTO products (sku, name, category, unit_price, stock) VALUES
  ('ORING-NBR-20x3', 'O-Ring NBR 20x3', 'o-ring', 0.35, 5000),
  ('SEAL-NBR-60', 'NBR Shaft Seal 60', 'seal', 2.60, 30);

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

INSERT INTO orders (customer_id, status) VALUES
  (1, 'pending'), (1, 'shipped'), (2, 'pending'), (2, 'delivered');

INSERT INTO order_items (order_id, sku, quantity, unit_price) VALUES
  (1, 'ORING-NBR-20x3', 100, 0.35),
  (1, 'SEAL-NBR-60', 5, 2.60),
  (2, 'ORING-NBR-20x3', 500, 0.35),
  (3, 'SEAL-NBR-60', 10, 2.60),
  (4, 'ORING-NBR-20x3', 200, 0.35);

CREATE TABLE approvals (
  id            SERIAL PRIMARY KEY,
  action        TEXT NOT NULL,
  payload       JSONB NOT NULL,
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','rejected')),
  requested_by  TEXT NOT NULL,
  decided_by    TEXT,
  decision_note TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  decided_at    TIMESTAMPTZ
);

CREATE TABLE audit_log (
  id      BIGSERIAL PRIMARY KEY,
  ts      TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor   TEXT NOT NULL,
  tool    TEXT NOT NULL,
  args    JSONB,
  outcome TEXT NOT NULL
);