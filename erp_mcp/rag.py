"""Politika dokümanları için RAG: parçalama, embedding, erişim kontrollü arama.

Erişim kontrolü SORGUDA uygulanır: yetkisiz parçalar veritabanından hiç çıkmaz, bu yüzden
modele ulaşamaz. Modelden "bunu gösterme" demesini beklemeyiz.

    python -m erp_mcp.rag ingest                      # docs/policies altındaki dokümanları yükle
    python -m erp_mcp.rag search "refund window" --role viewer
"""
import argparse
import hashlib
import os
import re
from pathlib import Path

from . import db, embeddings, policy
from .services import ValidationError

DEFAULT_DOCS_DIR = Path(__file__).resolve().parent.parent / "docs" / "policies"
CHUNK_MAX_CHARS = 1200
QUERY_MAX_CHARS = 500
MAX_RESULTS = 10

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)


# --- Okuma ve parçalama (saf Python) -------------------------------------------
def parse_document(text: str) -> tuple[dict, str]:
    """'---' ile çevrili basit 'anahtar: değer' başlığını ve gövdeyi ayırır."""
    match = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if not match:
        raise ValueError("Document must start with a '---' front matter block.")
    meta = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    for required in ("title", "required_permission"):
        if not meta.get(required):
            raise ValueError(f"Front matter is missing '{required}'.")
    if meta["required_permission"] not in policy.ALL_PERMISSIONS:
        raise ValueError(f"Unknown permission '{meta['required_permission']}'.")
    return meta, match.group(2)


def chunk_body(body: str, max_chars: int = CHUNK_MAX_CHARS) -> list[tuple[str, str]]:
    """'## Başlık' bölümlerine ayırır; uzun bölümleri paragraf sınırından böler.

    Döner: [(başlık, metin), ...]. Başlık parçayla birlikte saklanır, böylece cevapta
    kaynak gösterilebilir.
    """
    sections: list[tuple[str, list[str]]] = []
    for line in body.replace("\r\n", "\n").splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif sections:
            sections[-1][1].append(line)
        # ilk '## ' başlığından önceki metin (belge başlığı) atlanır

    chunks = []
    for heading, lines in sections:
        text = "\n".join(lines).strip()
        if not text:
            continue
        current = ""
        for paragraph in re.split(r"\n\s*\n", text):
            if current and len(current) + len(paragraph) + 2 > max_chars:
                chunks.append((heading, current))
                current = paragraph
            else:
                current = f"{current}\n\n{paragraph}" if current else paragraph
        if current:
            chunks.append((heading, current))
    return chunks


# --- Yükleme ---------------------------------------------------------------------
def ingest(conn, docs_dir: Path | None = None) -> dict:
    """Klasördeki dokümanları günceller. Değişmeyenleri atlar, silinenleri veritabanından kaldırır.

    Commit çağırana aittir. Embedding yazma işleminden önce hesaplanır: servis çökerse
    veritabanında yarım doküman kalmaz.
    """
    docs_dir = Path(docs_dir or os.environ.get("POLICY_DOCS_DIR") or DEFAULT_DOCS_DIR)
    files = sorted(docs_dir.glob("*.md"))
    if not files:
        raise ValueError(f"No .md documents found in {docs_dir}.")

    report = {"added": [], "updated": [], "unchanged": [], "removed": []}
    for path in files:
        raw = path.read_text(encoding="utf-8")
        meta, body = parse_document(raw)
        slug = path.stem
        # Model değişirse içerik aynı olsa bile yeniden embedding gerekir.
        source_hash = hashlib.sha256(f"{embeddings.model_name()}\n{raw}".encode()).hexdigest()
        existing = conn.execute(
            "SELECT id, source_hash FROM policy_documents WHERE slug = %s", (slug,)
        ).fetchone()
        if existing and existing["source_hash"] == source_hash:
            report["unchanged"].append(slug)
            continue

        chunks = chunk_body(body)
        if not chunks:
            raise ValueError(f"Document '{slug}' has no '## ' sections.")
        vectors = embeddings.embed(
            [f"{meta['title']} - {heading}\n{text}" for heading, text in chunks], kind="document"
        )
        row = conn.execute(
            "INSERT INTO policy_documents (slug, title, language, required_permission, source_hash) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, language = EXCLUDED.language, "
            "required_permission = EXCLUDED.required_permission, "
            "source_hash = EXCLUDED.source_hash, updated_at = now() RETURNING id",
            (slug, meta["title"], meta.get("language", "en"), meta["required_permission"], source_hash),
        ).fetchone()
        conn.execute("DELETE FROM policy_chunks WHERE document_id = %s", (row["id"],))
        for position, ((heading, text), vector) in enumerate(zip(chunks, vectors, strict=True)):
            conn.execute(
                "INSERT INTO policy_chunks (document_id, position, heading, content, embedding) "
                "VALUES (%s, %s, %s, %s, %s::vector)",
                (row["id"], position, heading, text, embeddings.to_pgvector(vector)),
            )
        report["updated" if existing else "added"].append(slug)

    stale = conn.execute(
        "DELETE FROM policy_documents WHERE NOT (slug = ANY(%s)) RETURNING slug",
        ([p.stem for p in files],),
    ).fetchall()
    report["removed"] = [r["slug"] for r in stale]
    return report


# --- Arama -----------------------------------------------------------------------
def search(conn, query: str, permissions: set, limit: int = 4) -> list[dict]:
    """Çağıranın izinlerine uygun doküman parçalarını benzerlik sırasıyla döner."""
    query = (query or "").strip()
    if not query:
        raise ValidationError("query must not be empty.")
    if len(query) > QUERY_MAX_CHARS:
        raise ValidationError(f"query must be at most {QUERY_MAX_CHARS} characters.")
    limit = max(1, min(int(limit), MAX_RESULTS))
    min_score = float(os.environ.get("RAG_MIN_SCORE", "0"))

    vector = embeddings.to_pgvector(embeddings.embed([query], kind="query")[0])
    rows = conn.execute(
        "SELECT d.slug, d.title, c.heading, c.content, "
        "       1 - (c.embedding <=> %s::vector) AS score "
        "FROM policy_chunks c JOIN policy_documents d ON d.id = c.document_id "
        "WHERE d.required_permission = ANY(%s) "
        "ORDER BY c.embedding <=> %s::vector, c.id "
        "LIMIT %s",
        (vector, sorted(permissions), vector, limit),
    ).fetchall()
    return [
        {
            "document": r["title"],
            "slug": r["slug"],
            "section": r["heading"],
            "score": round(float(r["score"]), 3),
            "text": r["content"],
        }
        for r in rows
        if r["score"] >= min_score
    ]


# --- CLI -------------------------------------------------------------------------
def _main() -> None:
    parser = argparse.ArgumentParser(description="Policy RAG tools")
    sub = parser.add_subparsers(dest="command", required=True)
    p_ingest = sub.add_parser("ingest", help="Load policy documents into the database")
    p_ingest.add_argument("--dir", type=Path, default=None)
    p_search = sub.add_parser("search", help="Search as a given role (for demos and debugging)")
    p_search.add_argument("query")
    p_search.add_argument("--role", default="viewer")
    p_search.add_argument("--limit", type=int, default=4)
    args = parser.parse_args()

    try:
        with db.connect() as conn:
            if args.command == "ingest":
                print(ingest(conn, args.dir))
            else:
                permissions = policy.permissions_for(args.role)
                for hit in search(conn, args.query, permissions, args.limit):
                    print(f"[{hit['score']:.3f}] {hit['document']} > {hit['section']}")
                    print(f"    {hit['text'][:160].replace(chr(10), ' ')}...")
    except embeddings.EmbeddingError as exc:
        raise SystemExit(f"Embedding failed: {exc}") from None


if __name__ == "__main__":
    _main()
