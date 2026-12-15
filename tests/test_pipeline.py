"""Known-answer tests for the deterministic parts of the pipeline."""
from pipeline.build import deterministic_clusters
from pipeline.config import companies_mentioned, normalise_company
from pipeline.passages import select
from pipeline.verify import dollar_amounts, gigawatts, ground_quote, verify

DOC = ("NVIDIA and OpenAI today announced a letter of intent for a landmark strategic partnership to "
       "deploy at least 10 gigawatts of NVIDIA systems. To support this, NVIDIA intends to invest up to "
       "$100 billion in OpenAI progressively as each gigawatt is deployed. Oracle’s remaining performance "
       "obligations were US$455 billion.")

BASE = dict(from_company="nvidia", to_company="openai", type="equity_investment",
            amount_qualifier="up_to", capacity_gw=None, recipient_valuation_usd=None, confidence=0.9)
QUOTE = "NVIDIA intends to invest up to $100 billion in OpenAI progressively as each gigawatt is deployed."


def test_amount_parsing():
    assert dollar_amounts("$100 billion; US$455 billion; $1,500 million; $13.0B; $750M; 2.5 billion dollars") == \
        [100e9, 455e9, 1.5e9, 13e9, 750e6, 2.5e9]
    assert gigawatts("10 gigawatts, 900 MW and 1.2GW") == [10, 0.9, 1.2]


def test_exact_quote_and_grounded_amount():
    r = verify({**BASE, "amount_usd": 100e9, "quote": QUOTE}, DOC)
    assert r["verified"] and r["checks"]["quote"] == "exact" and r["checks"]["amount"] == "grounded"


def test_typographic_apostrophe_matches():
    assert ground_quote("Oracle's remaining performance obligations were US$455 billion.", DOC)[0] == "exact"


def test_ungrounded_amount_is_removed_not_rejected():
    r = verify({**BASE, "amount_usd": 500e9, "quote": QUOTE}, DOC)
    assert r["verified"] and r["amount_usd"] is None and r["checks"]["amount"] == "removed_ungrounded"


def test_paraphrase_rejected():
    r = verify({**BASE, "amount_usd": 100e9, "quote": "Nvidia will put $100 billion into OpenAI."}, DOC)
    assert not r["verified"]


def test_one_character_typo_is_fuzzy_match():
    assert ground_quote(QUOTE.replace("OpenAI", "OpenAl"), DOC)[0] == "fuzzy"


def test_altered_number_is_rejected_even_if_similar():
    assert ground_quote(QUOTE.replace("$100", "$500"), DOC)[0] == "missing"


def test_company_name_matching():
    found = companies_mentioned("Arm Holdings; arm wrestling; AWS and Google Cloud; Lambda raised; a lambda function")
    assert found == {"arm", "amazon", "google", "lambda labs"}
    assert normalise_company("Amazon Web Services") == "amazon"
    assert normalise_company("CoreWeave, Inc.") == "coreweave"
    assert normalise_company("Stargate LLC") is None


def test_passage_requires_counterparty():
    assert select("Nvidia reported record revenue of $57 billion.", owner="nvidia")[0] == ""
    assert select(DOC, owner="nvidia")[0] == DOC


def test_restatements_merge_but_tranches_do_not():
    def row(i, amt, d):
        return {**BASE, "type": "compute_commitment", "from_company": "openai", "to_company": "coreweave",
                "rel_id": str(i), "amount_usd": amt, "announced_date": d, "deal_name": f"tranche {amt}"}
    rows = [row(1, 11.9e9, "2025-03-10"), row(2, 11.9e9, "2025-03-12"), row(3, 4e9, "2025-05-15"),
            row(4, 6.5e9, "2025-09-25")]
    clusters = deterministic_clusters(rows)
    assert sorted(len(c) for c in clusters) == [1, 1, 2]


def test_owner_counts_as_named():
    """A filer refers to itself as 'we'; it must not fail the entity check."""
    from pipeline.verify import verify
    text = "We rely on TSMC to manufacture substantially all of our products."
    rel = {"from_company": "broadcom", "to_company": "tsmc", "type": "customer", "amount_usd": None,
           "amount_qualifier": "not_disclosed", "capacity_gw": None, "recipient_valuation_usd": None,
           "quote": "We rely on TSMC to manufacture substantially all of our products.", "confidence": 0.8}
    assert not verify(dict(rel), text)["verified"]
    assert verify(dict(rel), text, owner="broadcom")["verified"]


def test_circulation_counts_only_money_that_can_come_back():
    from pipeline.analytics import circulation, financing_graph

    def deal(i, a, b, typ, usd):
        return {"deal_id": f"d{i}", "from": a, "to": b, "type": typ, "category": "financing",
                "amount_usd": usd, "amount_qualifier": "exact"}
    deals = [deal(1, "vendor", "lab", "equity_investment", 10e9),    # vendor invests 10
             deal(2, "lab", "vendor", "compute_commitment", 30e9),   # lab commits 30 back
             deal(3, "lab", "other", "compute_commitment", 5e9)]     # one-way: never returns
    c = circulation(financing_graph(deals), {})
    assert c["circulating_usd"] == 10e9          # only the invested 10 can go round
    assert c["circular_hop_usd"] == 20e9         # ...and it is counted at both hops
    v = next(r for r in c["companies"] if r["company"] == "vendor")
    assert v["self_funded_commitments_usd"] == 10e9 and v["self_funded_commitments_share"] == round(10 / 30, 3)
    assert all(r["company"] != "other" for r in c["companies"])


def test_listing_match_is_exact_after_legal_suffixes():
    from pipeline.config import BY_KEY
    from pipeline.listings import match_sec, norm
    assert norm("Anthropic, PBC") == "anthropic" and norm("Nscale plc") == "nscale"
    rows = [{"ticker": "ANT", "title": "Anthropic, PBC", "cik_str": 1},
            {"ticker": "ANTX", "title": "Anthropic Capital Partners Inc", "cik_str": 2},   # different issuer
            {"ticker": "OAI", "title": "OpenAIR Holdings Corp", "cik_str": 3}]
    assert [r["ticker"] for r in match_sec(BY_KEY["anthropic"], rows)] == ["ANT"]
    assert match_sec(BY_KEY["openai"], rows) == []
