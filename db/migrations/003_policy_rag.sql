-- 003: politika dokümanları için RAG (pgvector).
-- Mevcut veritabanında bir kez çalıştırın. Yeni kurulumlarda db/init.sql zaten bunu içerir.
-- Veritabanı imajı pgvector içermelidir (docker-compose.yml: pgvector/pgvector:pg16).
-- Ardından dokümanları yükleyin: python -m erp_mcp.rag ingest
BEGIN;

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

COMMIT;
