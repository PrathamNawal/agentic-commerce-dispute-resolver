"""Policy search: hashed TF-IDF vectors in pgvector, plus Postgres full-text rank. No model downloads."""

from functools import lru_cache

from psycopg.rows import dict_row

from src.tools.policy_search import PLATFORM_POLICY_HANDBOOK

DIMENSIONS = 1024  # must match migrations/012_policies.sql

_HANDBOOK = "platform handbook"
_MERCHANT = "made-up merchant policy"
# Everything below the handbook is invented for this project. No real merchant says any of it.
_MADE_UP = {
    "Summit Cycle Supply: broken or unsafe parts":
        "If a bike part cracks, snaps or fails a weld, stop using it. We send a replacement when stock "
        "allows, otherwise we refund. Safety faults are reviewed by a person.",
    "Everline Electronics: returns and colour mix-ups":
        "Electronics may be returned within 30 days of delivery. A different colour or model than listed "
        "is exchanged free, with a prepaid shipping label.",
    "Northwind Grocers (made up): perishable food":
        "Fresh food cannot be sent back. Spoiled, melted or expired groceries are refunded if reported "
        "within 48 hours with a photo.",
    "Lumen Digital (made up): software and subscriptions":
        "Downloaded software and used licence keys are non-refundable. A subscription renewal charged "
        "after cancellation is refunded in full.",
    "Harbor Home (made up): late or missing delivery":
        "If a parcel has not arrived ten days after the promised date, we reship or refund. Items marked "
        "delivered but not received are investigated with the carrier first.",
    "Alder Apparel (made up): final sale clothing":
        "Clearance and final-sale clothing cannot be returned or exchanged for size or fit. This must be "
        "shown on the listing before checkout.",
    "Cobalt Travel (made up): bookings and cancellations":
        "Flexible fares can be cancelled free up to 24 hours before departure. Non-refundable rates give "
        "no money back unless the booking was made twice by mistake.",
    "Fern and Field (made up): custom and personalised orders":
        "Engraved, printed or made-to-order goods are not refundable unless they arrive damaged or the "
        "engraving differs from the order.",
}


def corpus() -> list[dict]:
    handbook = [{"title": f"Platform policy: {name.replace('_', ' ')}", "text": text, "source": _HANDBOOK}
                for name, text in PLATFORM_POLICY_HANDBOOK.items()]
    return handbook + [{"title": t, "text": x, "source": _MERCHANT} for t, x in _MADE_UP.items()]


# Word stems are not available without extra downloads, so character n-grams cover word endings.
@lru_cache(maxsize=1)
def _models():
    # Imported here because it is slow to load and the API never embeds anything.
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, HashingVectorizer, TfidfTransformer

    vectorizers = [
        HashingVectorizer(n_features=DIMENSIONS, alternate_sign=False, norm=None,
                          stop_words=sorted(ENGLISH_STOP_WORDS)),
        HashingVectorizer(n_features=DIMENSIONS, alternate_sign=False, norm=None,
                          analyzer="char_wb", ngram_range=(4, 5)),
    ]
    texts = [f"{p['title']} {p['text']}" for p in corpus()]
    return [(v, TfidfTransformer(sublinear_tf=True).fit(v.transform(texts))) for v in vectorizers]


def _embed(text: str) -> str:
    parts = [idf.transform(v.transform([text])) for v, idf in _models()]
    vector = (parts[0] + parts[1]).toarray()[0]
    norm = float((vector ** 2).sum()) ** 0.5
    return "[" + ",".join(f"{x / norm if norm else 0:.6f}" for x in vector) + "]"


def seed(conn) -> None:
    """Load or refresh the clauses. Safe to run more than once."""
    with conn.transaction():
        for p in corpus():
            conn.execute(
                "INSERT INTO policies (title, text, source, embedding) VALUES (%s, %s, %s, %s::vector) "
                "ON CONFLICT (title) DO UPDATE SET text = excluded.text, source = excluded.source, "
                "embedding = excluded.embedding",
                (p["title"], p["text"], p["source"], _embed(f"{p['title']} {p['text']}")),
            )


def search(conn, query: str, k: int = 3) -> list[dict]:
    """Best `k` clauses, highest score first.

    A result is not proof of relevance: hash collisions give unrelated text small scores (under about 0.05),
    as low as some correct matches, so no cut-off separates them.
    """
    if not query.strip() or k < 1:
        return []
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            WITH q AS (SELECT %s::vector AS v,
                              replace(plainto_tsquery('english', %s)::text, '&', '|')::tsquery AS t),
            scored AS (
                SELECT title, text, source,
                       -- a zero query vector gives NaN
                       0.6 * coalesce(nullif(1 - (embedding <=> q.v), 'NaN'), 0)
                       + 0.4 * ts_rank(tsv, q.t, 32) AS score
                FROM policies, q)
            SELECT * FROM scored WHERE score > 0 ORDER BY score DESC, title LIMIT %s
            """,
            (_embed(query), query, k),
        )
        return cur.fetchall()
