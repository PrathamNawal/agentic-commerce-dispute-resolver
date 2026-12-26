from service import policies
from tests.service.test_audit import conn  # noqa: F401

P = "Platform policy: "
# Hand-written; many are paraphrases that avoid the clause's own words.
QUESTIONS = [
    ("The shopping bot bought the same thing twice", P + "agent error"),
    ("Assistant went over the price ceiling I set", P + "agent error"),
    ("The photo on the listing did not match the item that came", P + "merchant error"),
    ("I was never told the item was final sale before the bot paid", P + "disclosure failure"),
    ("I just changed my mind and want to send it back", P + "buyer remorse"),
    ("My bike rack weld snapped", "Summit Cycle Supply: broken or unsafe parts"),
    ("A part on my bicycle broke and it feels dangerous", "Summit Cycle Supply: broken or unsafe parts"),
    ("Earbuds arrived in black instead of white", "Everline Electronics: returns and colour mix-ups"),
    ("How long do I have to return headphones?", "Everline Electronics: returns and colour mix-ups"),
    ("The milk was sour when it came", "Northwind Grocers (made up): perishable food"),
    ("My ice cream showed up as a puddle", "Northwind Grocers (made up): perishable food"),
    ("Charged again after I cancelled my plan", "Lumen Digital (made up): software and subscriptions"),
    ("Can I get money back for a licence key I already used?", "Lumen Digital (made up): software and subscriptions"),
    ("My package never showed up", "Harbor Home (made up): late or missing delivery"),
    ("Tracking says delivered but there is nothing on my porch", "Harbor Home (made up): late or missing delivery"),
    ("The clearance jacket does not fit", "Alder Apparel (made up): final sale clothing"),
    ("I want to cancel my flight tomorrow", "Cobalt Travel (made up): bookings and cancellations"),
    ("The hotel room got reserved two times", "Cobalt Travel (made up): bookings and cancellations"),
    ("The name engraved on the ring is spelled wrong", "Fern and Field (made up): custom and personalised orders"),
    ("Can a personalised mug be refunded?", "Fern and Field (made up): custom and personalised orders"),
]


def hit_rates(conn):
    ranked = [(want, [r["title"] for r in policies.search(conn, q, k=3)]) for q, want in QUESTIONS]
    return (sum(got[:1] == [want] for want, got in ranked) / len(ranked),
            sum(want in got for want, got in ranked) / len(ranked))


def test_search_quality_and_shape(conn):
    policies.seed(conn)
    policies.seed(conn)
    assert conn.execute("SELECT count(*) FROM policies").fetchone()[0] == len(policies.corpus())
    results = policies.search(conn, "weld snapped on my bike rack")
    assert set(results[0]) == {"title", "text", "source", "score"} and len(results) == 3
    assert results[0]["score"] >= results[1]["score"]
    at1, at3 = hit_rates(conn)
    print(f"\nhit@1={at1:.2f} hit@3={at3:.2f} on {len(QUESTIONS)} questions")
    assert at1 >= 0.5 and at3 >= 0.6  # measured 0.55 and 0.65; floor against regressions, not a quality claim


def test_nothing_to_find(conn):
    policies.seed(conn)
    assert policies.search(conn, "   ") == []
    assert all(r["score"] < 0.1 for r in policies.search(conn, "zzqxv"))
