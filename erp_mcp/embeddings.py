"""Embedding sağlayıcıları. Ek bağımlılık yok: yalnızca standart kütüphane.

EMBED_MODEL değeri:
  ollama:nomic-embed-text-v2-moe  (varsayılan) çok dilli, yerel Ollama, API anahtarı gerekmez
  ollama:nomic-embed-text         yalnızca İngilizce iyi; Türkçede zayıf (evals.calibrate ile ölçüldü)
  openai:<model>            OpenAI uyumlu uç nokta (OPENAI_API_KEY, OPENAI_API_BASE)
  fake:hash                 deterministik sahte embedding; yalnızca testler ve CI için

Vektör boyutu veritabanı şemasında sabittir (DIM). Farklı boyutlu bir model için
şemayı (vector(768)) ve DIM'i birlikte değiştirin.
"""
import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request

from .services import Unavailable

DIM = 768
TIMEOUT_SECONDS = float(os.environ.get("EMBED_TIMEOUT", "120"))  # ilk istekte model yüklenir
BATCH_SIZE = int(os.environ.get("EMBED_BATCH", "16"))
DEFAULT_MODEL = "ollama:nomic-embed-text-v2-moe"


class EmbeddingError(Unavailable):
    """Embedding servisi ulaşılamaz ya da beklenmeyen bir cevap verdi."""


def model_name() -> str:
    return os.environ.get("EMBED_MODEL", DEFAULT_MODEL)


def embed(texts: list[str], kind: str = "document") -> list[list[float]]:
    """Her metin için DIM boyutlu bir vektör döner. kind: 'document' ya da 'query'."""
    if not texts:
        return []
    provider, _, name = model_name().partition(":")
    if provider == "fake":
        vectors = [_fake_vector(text) for text in texts]
    elif provider in ("ollama", "openai"):
        vectors = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            if provider == "ollama":
                vectors += _ollama(name, [_prefixed(name, kind, text) for text in batch])
            else:
                vectors += _openai(name, batch)
    else:
        raise EmbeddingError(f"Unknown EMBED_MODEL provider '{provider}'.")
    if len(vectors) != len(texts) or any(len(v) != DIM for v in vectors):
        raise EmbeddingError(f"Embedding model must return {DIM}-dimensional vectors.")
    return vectors


def to_pgvector(vector: list[float]) -> str:
    """pgvector'un metin biçimi; psycopg'a ek tip kaydı gerektirmez ('%s::vector')."""
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


def _prefixed(name: str, kind: str, text: str) -> str:
    # nomic-embed-text ve v2-moe, sorgu ve doküman için farklı önek bekler (modelin belgelerindeki
    # kural); startswith her iki sürümü de kapsar.
    if name.startswith("nomic-embed-text"):
        return f"search_{kind}: {text}"
    return text


def _post(url: str, body: dict, headers: dict | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        model = body.get("model")
        if exc.code == 404:
            raise EmbeddingError(
                f"Model '{model}' not found on the embedding server (HTTP 404). "
                f"For Ollama run: ollama pull {model}"
            ) from exc
        raise EmbeddingError(f"Embedding server returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
            raise EmbeddingError(
                f"No answer from {url} within {TIMEOUT_SECONDS:.0f}s (the model may still be "
                "loading). Retry, or raise EMBED_TIMEOUT."
            ) from exc
        raise EmbeddingError(f"Cannot reach {url}: {reason}") from exc
    except json.JSONDecodeError as exc:
        raise EmbeddingError("Embedding server returned invalid JSON.") from exc


def _ollama(name: str, texts: list[str]) -> list[list[float]]:
    base = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    body = {
        "model": name,
        "input": texts,
        "keep_alive": os.environ.get("OLLAMA_KEEP_ALIVE", "10m"),
    }
    data = _post(f"{base}/api/embed", body)
    return data.get("embeddings") or []


def _openai(name: str, texts: list[str]) -> list[list[float]]:
    base = os.environ.get("OPENAI_API_BASE", "https://api.openai.com/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ.get('OPENAI_API_KEY', '')}"}
    data = _post(f"{base}/embeddings", {"model": name, "input": texts}, headers)
    return [item["embedding"] for item in data.get("data", [])]


_WORD = re.compile(r"[a-z0-9]+")


def _fake_vector(text: str) -> list[float]:
    """Kelime-torbası vektörü: aynı kelimeleri paylaşan metinler benzer çıkar.

    Gerçek bir model değildir; testlerin ağsız ve deterministik çalışması içindir.
    """
    vector = [0.0] * DIM
    for word in _WORD.findall(text.lower()):
        if len(word) < 3:
            continue
        word = word.removesuffix("s")
        index = int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM
        vector[index] += 1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]
