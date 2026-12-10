-- 002: onay taleplerine son kullanma süresi (TTL) ekler.
-- Mevcut veritabanında bir kez çalıştırın. Yeni kurulumlarda db/init.sql zaten bunu içerir.
BEGIN;

ALTER TABLE approvals
  ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ NOT NULL DEFAULT now() + interval '24 hours';

ALTER TABLE approvals DROP CONSTRAINT IF EXISTS approvals_status_check;
ALTER TABLE approvals
  ADD CONSTRAINT approvals_status_check
  CHECK (status IN ('pending','approved','rejected','expired'));

COMMIT;
