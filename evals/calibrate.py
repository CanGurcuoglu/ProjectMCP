"""Arama kalitesi ölçümü (LLM gerekmez): embedding modellerini karşılaştırmak ve
RAG_MIN_SCORE eşiğini tahmin yerine ölçümle seçmek için.

İlgili ve ilgisiz sorguların skorlarına bakarak RAG_MIN_SCORE eşiğini tahmin yerine
ölçümle seçmek, ve Türkçe aramanın İngilizceye göre ne kadar zayıf olduğunu görmek için.

    python -m evals.calibrate

EMBED_MODEL değiştirince tekrar çalıştırın: dokümanlar yeni modelle otomatik yeniden
embed edilir. Bu araç '_eval' veritabanında çalışır. Örneklem küçüktür: sonuçlar kesin
bir eşik değil, yön gösterir.
"""
import os
from statistics import mean
from urllib.parse import urlparse

from erp_mcp import db, embeddings, policy, rag

RETURNS = {"returns-and-refunds"}
CANCEL = {"order-cancellation"}
STOCK = {"stock-adjustment-authority"}
PII = {"data-privacy-pii"}

PAIRS = [
    (
        "How many days do customers have to return delivered goods?",
        "Teslim edilen ürünler kaç gün içinde iade edilebilir?",
        RETURNS,
    ),
    (
        "Can a shipped order be cancelled?",
        "Sevk edilmiş bir sipariş iptal edilebilir mi?",
        CANCEL | RETURNS,
    ),
    (
        "What is the maximum stock adjustment I can request in one go?",
        "Tek seferde en fazla kaç birim stok düzeltmesi talep edebilirim?",
        STOCK,
    ),
    (
        "Who is allowed to request an order cancellation?",
        "Sipariş iptali talebini kimler yapabilir?",
        CANCEL,
    ),
    (
        "How long does a refund take to be paid?",
        "İade edilen ürünün parası ne kadar sürede ödenir?",
        RETURNS,
    ),
    (
        "Can I return gaskets that were already installed?",
        "Takılmış contaları iade edebilir miyim?",
        RETURNS,
    ),
    (
        "What happens to stock when an order is cancelled?",
        "Bir sipariş iptal edilince stoğa ne olur?",
        CANCEL,
    ),
    (
        "What are the allowed reasons for adjusting stock?",
        "Stok düzeltmesi için hangi nedenler kabul edilir?",
        STOCK,
    ),
    (
        "Who can see unmasked customer email addresses?",
        "Müşterilerin maskesiz e-posta adreslerini kimler görebilir?",
        PII,
    ),
    (
        "What should I do if a customer asks to delete their data?",
        "Bir müşteri verilerinin silinmesini isterse ne yapmalıyım?",
        PII,
    ),
    (
        "When does a pending approval request expire?",
        "Bekleyen onay talebinin süresi ne zaman dolar?",
        {"approval-process", "order-cancellation"},
    ),
    (
        "Can a manager approve their own request?",
        "Bir yönetici kendi talebini onaylayabilir mi?",
        {"approval-process", "order-cancellation", "stock-adjustment-authority"},
    ),
]
RELEVANT_EN = [(english, slugs) for english, _, slugs in PAIRS]
RELEVANT_TR = [(turkish, slugs) for _, turkish, slugs in PAIRS]

# Genel konu dışı sorgular: kolay negatifler.
GENERIC_EN = [
    "Do you offer gift wrapping for orders?",
    "What is the weather like in Izmir today?",
    "What is the company vacation policy?",
    "What time does the cafeteria open?",
    "Who won the football match yesterday?",
    "What is the price of steel per ton?",
]
GENERIC_TR = [
    "Hediye paketi yapıyor musunuz?",
    "Bugün İzmir'de hava nasıl?",
    "Şirketin yıllık izin politikası nedir?",
    "Yemekhane saat kaçta açılıyor?",
    "Dün akşamki maçı kim kazandı?",
    "Bir ton çeliğin fiyatı nedir?",
]

# Alan içine yakın ama dokümanlarda CEVABI OLMAYAN sorgular: asıl zor negatifler.
# Eşiğin gerçek riski bunlardır; hava durumu sorusu değil. Yeni soru eklerken dokümanlarda
# (docs/policies) gerçekten geçmediğinden emin olun, aksi halde yanlış etiketlenmiş olur.
NEAR_PAIRS = [
    ("How long does delivery take to Izmir?",
     "Teslimat İzmir'e kaç günde ulaşır?"),
    ("How do I issue an invoice for an order?",
     "Bir sipariş için fatura nasıl kesilir?"),
    ("When is the annual stock count carried out?",
     "Yıllık stok sayımı ne zaman yapılır?"),
    ("What discount do we give to large customers?",
     "Büyük müşterilere ne kadar indirim yapıyoruz?"),
    ("How do I add a new supplier?",
     "Yeni tedarikçi nasıl eklenir?"),
    ("What is the warranty period for gaskets?",
     "Contaların garanti süresi nedir?"),
    ("How do I reset my ERP password?",
     "ERP şifremi nasıl sıfırlarım?"),
    ("What payment terms do we offer customers?",
     "Müşterilere hangi ödeme vadelerini sunuyoruz?"),
    ("How do I create a new purchase order?",
     "Yeni satın alma siparişi nasıl oluşturulur?"),
    ("What is the VAT rate on invoices?",
     "Faturalardaki KDV oranı nedir?"),
    ("How do I change a customer's delivery address?",
     "Müşterinin teslimat adresi nasıl değiştirilir?"),
    ("What is the minimum order quantity?",
     "Minimum sipariş miktarı nedir?"),
    ("What is the lead time for restocking an item?",
     "Bir ürünün yeniden stoklanma süresi nedir?"),
    ("How do I export a sales report?",
     "Satış raporu nasıl dışa aktarılır?"),
]
IRRELEVANT_EN = GENERIC_EN + [en for en, _ in NEAR_PAIRS]
IRRELEVANT_TR = GENERIC_TR + [tr for _, tr in NEAR_PAIRS]


def evaluate(conn, queries, permissions):
    rows = []
    for query, expected in queries:
        hits = rag.search(conn, query, permissions, limit=3)
        slugs = [hit["slug"] for hit in hits]
        rows.append(
            {
                "query": query,
                "top_score": hits[0]["score"] if hits else 0.0,
                "hit1": bool(slugs) and slugs[0] in expected,
                "hit3": any(slug in expected for slug in slugs),
            }
        )
    return rows


def summarize(label, relevant, irrelevant) -> dict:
    scores = [row["top_score"] for row in relevant]
    count = len(relevant)
    hit1 = sum(row["hit1"] for row in relevant)
    hit3 = sum(row["hit3"] for row in relevant)
    print(f"\n[{label}] {count} relevant queries")
    print(
        f"  hit@1 {hit1}/{count}   hit@3 {hit3}/{count}"
    )
    print(
        f"  top-1 score: min {min(scores):.3f}  "
        f"mean {mean(scores):.3f}  max {max(scores):.3f}"
    )
    for row in relevant:
        if not row["hit1"]:
            print(f"  miss@1: {row['query']}  (top score {row['top_score']:.3f})")
    noise = [row["top_score"] for row in irrelevant]
    print(
        f"[{label}] {len(irrelevant)} irrelevant queries\n"
        f"  top-1 score: max {max(noise):.3f}  mean {mean(noise):.3f}"
    )
    low, high = min(scores), max(noise)
    if low > high:
        print(
            f"  -> clean gap: lowest relevant {low:.3f} > "
            f"highest irrelevant {high:.3f}; threshold candidate ~ {(low + high) / 2:.2f}"
        )
    else:
        print(
            f"  -> NO clean gap: lowest relevant {low:.3f} "
            f"<= highest irrelevant {high:.3f}"
        )
    return {"n": count, "hit1": hit1, "hit3": hit3, "gap": low - high, "low": low, "high": high}


def main() -> int:
    db_name = urlparse(os.environ.get("DATABASE_URL", "")).path.lstrip("/")
    if not db_name.endswith("_eval"):
        raise SystemExit(
            "Refusing to run: DATABASE_URL must point to a database whose name ends with "
            "'_eval' (this tool re-embeds the policy documents)."
        )
    os.environ["RAG_MIN_SCORE"] = "0"
    permissions = policy.permissions_for("manager")
    model = embeddings.model_name()
    try:
        with db.connect() as conn:
            print(f"Embedding model: {model}")
            print(f"ingest: {rag.ingest(conn)}")
            en = summarize(
                "EN",
                evaluate(conn, RELEVANT_EN, permissions),
                evaluate(conn, [(query, set()) for query in IRRELEVANT_EN], permissions),
            )
            tr = summarize(
                "TR",
                evaluate(conn, RELEVANT_TR, permissions),
                evaluate(conn, [(query, set()) for query in IRRELEVANT_TR], permissions),
            )
    except embeddings.EmbeddingError as exc:
        raise SystemExit(f"Embedding service is not ready: {exc}") from None
    print(
        f"\nSUMMARY | {model} | EN hit@1 {en['hit1']}/{en['n']} | "
        f"TR hit@1 {tr['hit1']}/{tr['n']} hit@3 {tr['hit3']}/{tr['n']} | "
        f"gap EN {en['gap']:+.3f} TR {tr['gap']:+.3f}"
    )
    low = min(en["low"], tr["low"])
    high = max(en["high"], tr["high"])
    if low > high:
        print(f"Shared threshold: lowest relevant {low:.3f} > highest irrelevant {high:.3f}; "
              f"candidate ~ {(low + high) / 2:.2f} (margin {low - high:+.3f})")
    else:
        print(f"No shared threshold: lowest relevant {low:.3f} <= highest irrelevant {high:.3f}")
    print("Small sample: treat any threshold as a direction, not a guarantee.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
