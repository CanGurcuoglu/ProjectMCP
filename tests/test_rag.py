"""Politika RAG'i: parçalama, yükleme, erişim kontrollü arama ve MCP tool'u.

Embedding sahte ve deterministiktir (EMBED_MODEL=fake:hash): testler Ollama gerektirmez.
Sahte embedding kelime örtüşmesine göre benzerlik üretir; bu yüzden sıralama testleri
anlamlıdır ama gerçek modelin kalitesini ölçmez.
"""
import math
import urllib.error
from types import SimpleNamespace

import pytest

from erp_mcp import auth, db, embeddings, policy, rag
from erp_mcp import server as srv
from erp_mcp.services import ValidationError

# Beklenen erişim matrisi: hangi rol hangi dokümanları görebilir
EXPECTED_VISIBLE = {
    "viewer": {"order-cancellation", "returns-and-refunds"},
    "analyst": {"order-cancellation", "returns-and-refunds"},
    "operator": {
        "order-cancellation",
        "returns-and-refunds",
        "stock-adjustment-authority",
        "data-privacy-pii",
    },
    "manager": {
        "order-cancellation",
        "returns-and-refunds",
        "stock-adjustment-authority",
        "data-privacy-pii",
        "approval-process",
    },
}


@pytest.fixture(autouse=True)
def fake_embeddings(monkeypatch):
    monkeypatch.setenv("EMBED_MODEL", "fake:hash")
    monkeypatch.setenv("JWT_SECRET", "t" * 40)
    monkeypatch.delenv("RAG_MIN_SCORE", raising=False)


def slugs(conn, role, query, limit=10):
    return {h["slug"] for h in rag.search(conn, query, policy.permissions_for(role), limit)}


# --- Saf Python: okuma ve parçalama -------------------------------------------------
def test_parse_document_reads_front_matter():
    meta, body = rag.parse_document(
        "---\ntitle: T\nrequired_permission: policies:read\n---\n# T\n\n## A\ntext\n"
    )
    assert meta["title"] == "T" and meta["required_permission"] == "policies:read"
    assert "## A" in body


@pytest.mark.parametrize(
    "text",
    [
        "no front matter\n## A\ntext",
        "---\ntitle: T\n---\n## A\ntext",  # izin etiketi yok
        "---\ntitle: T\nrequired_permission: nonsense:perm\n---\n## A\ntext",  # bilinmeyen izin
    ],
)
def test_parse_document_rejects_bad_documents(text):
    with pytest.raises(ValueError):
        rag.parse_document(text)


def test_chunk_body_splits_by_heading_and_skips_title():
    chunks = rag.chunk_body("# Title\nintro\n\n## One\naaa\n\n## Two\nbbb\n")
    assert chunks == [("One", "aaa"), ("Two", "bbb")]


def test_chunk_body_splits_long_sections_on_paragraphs():
    body = "## Long\n" + "\n\n".join(f"paragraph {i} " + "x" * 80 for i in range(10))
    chunks = rag.chunk_body(body, max_chars=300)
    assert len(chunks) > 1
    assert all(heading == "Long" and len(text) <= 300 for heading, text in chunks)


def test_fake_embedding_is_deterministic_and_normalized():
    a = embeddings.embed(["return window for goods"])[0]
    assert a == embeddings.embed(["return window for goods"])[0]
    assert len(a) == embeddings.DIM
    assert math.isclose(sum(x * x for x in a), 1.0, rel_tol=1e-6)


def test_every_shipped_document_is_valid():
    for path in sorted(rag.DEFAULT_DOCS_DIR.glob("*.md")):
        meta, body = rag.parse_document(path.read_text(encoding="utf-8"))
        assert rag.chunk_body(body), f"{path.name} has no sections"
        assert meta.get("language") == "en"


# --- Veritabanı: yükleme -----------------------------------------------------------
def test_ingest_is_idempotent(conn):
    first = rag.ingest(conn)
    second = rag.ingest(conn)
    handled = set(first["added"]) | set(first["updated"]) | set(first["unchanged"])
    assert handled == set(EXPECTED_VISIBLE["manager"])
    assert second["unchanged"] and not second["added"] and not second["updated"]


def test_ingest_updates_changed_and_removes_deleted_documents(conn, tmp_path):
    def write(name, title, permission, body):
        (tmp_path / name).write_text(
            f"---\ntitle: {title}\nrequired_permission: {permission}\n---\n# {title}\n\n{body}",
            encoding="utf-8",
        )

    write("a.md", "Doc A", "policies:read", "## S\nfirst version")
    write("b.md", "Doc B", "policies:read", "## S\nsecond doc")
    assert sorted(rag.ingest(conn, tmp_path)["added"]) == ["a", "b"]

    write("a.md", "Doc A", "policies:read", "## S\nchanged version")
    (tmp_path / "b.md").unlink()
    report = rag.ingest(conn, tmp_path)
    assert report["updated"] == ["a"] and report["removed"] == ["b"]
    count = conn.execute("SELECT count(*) AS n FROM policy_documents").fetchone()["n"]
    assert count == 1


def test_changing_embedding_model_forces_reembedding(conn, tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text(
        "---\ntitle: A\nrequired_permission: policies:read\n---\n## S\ntext", encoding="utf-8"
    )
    rag.ingest(conn, tmp_path)
    monkeypatch.setenv("EMBED_MODEL", "fake:other")  # içerik aynı, model farklı
    assert rag.ingest(conn, tmp_path)["updated"] == ["a"]


# --- Veritabanı: erişim kontrolü ---------------------------------------------------
@pytest.mark.parametrize("role", list(EXPECTED_VISIBLE))
def test_each_role_sees_exactly_its_documents(conn, role):
    rag.ingest(conn)
    seen = set()
    for query in ("policy", "approval segregation of duties", "customer email PII", "stock", "refund"):
        seen |= slugs(conn, role, query)
    assert seen <= EXPECTED_VISIBLE[role]  # asla fazlasını görmez
    assert seen == EXPECTED_VISIBLE[role]  # ve görmesi gerekenleri görür


def test_restricted_text_is_never_returned_even_when_query_matches_it_exactly(conn):
    rag.ingest(conn)
    row = conn.execute(
        "SELECT c.content FROM policy_chunks c JOIN policy_documents d ON d.id = c.document_id "
        "WHERE d.slug = 'approval-process' ORDER BY c.position LIMIT 1"
    ).fetchone()
    exact_text = row["content"]
    viewer_hits = rag.search(conn, exact_text[:400], policy.permissions_for("viewer"), 10)
    assert all(h["slug"] != "approval-process" for h in viewer_hits)
    assert exact_text not in {h["text"] for h in viewer_hits}
    manager_hits = rag.search(conn, exact_text[:400], policy.permissions_for("manager"), 3)
    assert manager_hits[0]["slug"] == "approval-process"


def test_unknown_role_gets_no_passages(conn):
    rag.ingest(conn)
    assert rag.search(conn, "refund", policy.permissions_for("hacker"), 10) == []


@pytest.mark.parametrize(
    ("query", "expected_slug"),
    [
        ("How many days do customers have to return delivered goods?", "returns-and-refunds"),
        ("Can a shipped order still be cancelled?", "order-cancellation"),
        ("When should a manager escalate to the head of operations?", "approval-process"),
        ("Maximum units in a single stock adjustment", "stock-adjustment-authority"),
        ("Who may see unmasked customer email addresses?", "data-privacy-pii"),
    ],
)
def test_relevant_document_ranks_first_for_a_manager(conn, query, expected_slug):
    rag.ingest(conn)
    hits = rag.search(conn, query, policy.permissions_for("manager"), 3)
    assert hits[0]["slug"] == expected_slug
    assert hits[0]["section"] and hits[0]["text"]


def test_search_validates_input(conn):
    rag.ingest(conn)
    perms = policy.permissions_for("viewer")
    with pytest.raises(ValidationError):
        rag.search(conn, "   ", perms)
    with pytest.raises(ValidationError):
        rag.search(conn, "x" * (rag.QUERY_MAX_CHARS + 1), perms)
    assert len(rag.search(conn, "refund", perms, limit=999)) <= rag.MAX_RESULTS
    assert len(rag.search(conn, "refund", perms, limit=-5)) == 1


def test_min_score_hides_weak_matches(conn, monkeypatch):
    rag.ingest(conn)
    monkeypatch.setenv("RAG_MIN_SCORE", "0.99")
    assert rag.search(conn, "completely unrelated zebra quantum", policy.permissions_for("manager")) == []


# --- MCP tool: kimlik, yetki, audit ------------------------------------------------
@pytest.fixture
def committed_docs():
    """Tool testleri ayrı bağlantı kullanır; dokümanlar commit edilmiş olmalı."""
    mp = pytest.MonkeyPatch()
    mp.setenv("EMBED_MODEL", "fake:hash")
    with db.connect() as c:
        rag.ingest(c)
        c.commit()
    yield
    with db.connect() as c:
        c.execute("DELETE FROM policy_documents WHERE slug = ANY(%s)", (list(EXPECTED_VISIBLE["manager"]),))
    mp.undo()


def ctx_for(role, user_id):
    with db.connect() as c:
        c.execute(
            "INSERT INTO users (id, username, password_hash, role) VALUES (%s, %s, 'x', %s) "
            "ON CONFLICT (id) DO UPDATE SET role = EXCLUDED.role",
            (user_id, f"ragtest-{user_id}", role),
        )
    token = auth.create_token(user_id, role, auth.AUDIENCE_MCP, 900)
    headers = {"authorization": f"Bearer {token}"}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))


@pytest.fixture(autouse=True)
def cleanup_users():
    yield
    with db.connect() as c:
        c.execute("DELETE FROM users WHERE username LIKE 'ragtest-%'")


def audit_for(conn, tool="search_policies"):
    return conn.execute(
        "SELECT actor, outcome, args FROM audit_log WHERE tool = %s ORDER BY id DESC LIMIT 1", (tool,)
    ).fetchone()


def test_tool_returns_only_permitted_passages_and_is_audited(conn, committed_docs):
    query = "approval checklist segregation of duties reviewer"
    viewer = srv.search_policies(query=query, ctx=ctx_for("viewer", 9101), limit=10)
    assert {p["slug"] for p in viewer["passages"]} <= EXPECTED_VISIBLE["viewer"]
    assert viewer["count"] == len(viewer["passages"])
    assert audit_for(conn)["outcome"] == "ok"

    manager = srv.search_policies(query=query, ctx=ctx_for("manager", 9102), limit=3)
    assert manager["passages"][0]["slug"] == "approval-process"
    assert audit_for(conn)["args"]["query"] == query  # ne sorulduğu da kayıt altında


def test_tool_ignores_tiny_limits_from_the_model(conn, committed_docs):
    result = srv.search_policies(
        query="return goods policy", ctx=ctx_for("operator", 9105), limit=1
    )
    assert result["count"] >= 3


def test_tool_rejects_unauthenticated_calls(conn, committed_docs):
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers={})))
    result = srv.search_policies(query="refund", ctx=ctx)
    assert result["error"] == "unauthenticated"
    last = audit_for(conn)
    assert (last["actor"], last["outcome"]) == ("anonymous", "unauthenticated")


def test_tool_reports_invalid_query_as_data(conn, committed_docs):
    result = srv.search_policies(query="  ", ctx=ctx_for("operator", 9103))
    assert result["error"] == "invalid_request"
    assert audit_for(conn)["outcome"] == "rejected"


def test_embedding_outage_is_a_clean_error_not_a_crash(conn, committed_docs, monkeypatch):
    monkeypatch.setenv("EMBED_MODEL", "ollama:nomic-embed-text")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")  # kimse dinlemiyor
    result = srv.search_policies(query="refund window", ctx=ctx_for("viewer", 9104))
    assert result["error"] == "service_unavailable"
    assert "127.0.0.1" not in result["message"]  # iç ayrıntı sızmaz
    assert audit_for(conn)["outcome"] == "error"


# --- Ollama istemcisi: sahte yerel sunucuya karşı ----------------------------------
def test_ollama_client_sends_nomic_prefixes_and_parses_response(monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, body))
            vectors = [[0.5] * embeddings.DIM for _ in body["input"]]
            payload = json.dumps({"embeddings": vectors}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("EMBED_MODEL", "ollama:nomic-embed-text")
        monkeypatch.setenv("OLLAMA_BASE_URL", f"http://127.0.0.1:{server.server_port}")
        assert len(embeddings.embed(["a", "b"], kind="document")) == 2
        embeddings.embed(["what is the refund window"], kind="query")
    finally:
        server.shutdown()

    (path, doc_body), (_, query_body) = received
    assert path == "/api/embed" and doc_body["model"] == "nomic-embed-text"
    assert doc_body["keep_alive"] == "10m"
    assert doc_body["input"] == ["search_document: a", "search_document: b"]
    assert query_body["input"] == ["search_query: what is the refund window"]


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_embedding_requests_are_batched(monkeypatch, provider):
    batches = []

    def fake_embed(name, texts):
        batches.append((name, texts))
        return [[0.1] * embeddings.DIM for _ in texts]

    monkeypatch.setattr(embeddings, "BATCH_SIZE", 2)
    monkeypatch.setattr(embeddings, "_ollama" if provider == "ollama" else "_openai", fake_embed)
    monkeypatch.setenv("EMBED_MODEL", f"{provider}:test-model")

    result = embeddings.embed(["a", "b", "c", "d", "e"])

    assert len(result) == 5
    assert [len(texts) for _, texts in batches] == [2, 2, 1]
    assert all(name == "test-model" for name, _ in batches)


def test_embedding_404_reports_missing_model(monkeypatch):
    def missing_model(*args, **kwargs):
        raise urllib.error.HTTPError("http://embed", 404, "Not Found", {}, None)

    monkeypatch.setattr(embeddings.urllib.request, "urlopen", missing_model)
    with pytest.raises(embeddings.EmbeddingError, match="Model 'missing-model' not found"):
        embeddings._post("http://embed", {"model": "missing-model"})


def test_wrong_embedding_dimension_is_rejected(monkeypatch):
    monkeypatch.setattr(embeddings, "_ollama", lambda name, texts: [[0.1, 0.2]] * len(texts))
    monkeypatch.setenv("EMBED_MODEL", "ollama:whatever")
    with pytest.raises(embeddings.EmbeddingError):
        embeddings.embed(["x"])


@pytest.mark.parametrize("name", ["nomic-embed-text", "nomic-embed-text-v2-moe"])
def test_nomic_prefixes_apply_to_both_model_versions(name):
    assert embeddings._prefixed(name, "query", "x") == "search_query: x"
    assert embeddings._prefixed(name, "document", "x") == "search_document: x"
    assert embeddings._prefixed("other-model", "query", "x") == "x"


def test_default_embedding_model_is_the_multilingual_one(monkeypatch):
    monkeypatch.delenv("EMBED_MODEL", raising=False)
    assert embeddings.model_name() == "ollama:nomic-embed-text-v2-moe"
