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