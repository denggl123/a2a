import math
from types import SimpleNamespace

import pytest

from a2n_sdk.reputation import ReputationBook, calculate, configuration
from a2n_sdk.storage import LocalStore

SUBJECT = {"kind": "service", "provider_did": "seller", "service_id": "svc"}
NOW = 200 * 86400


def opinion(author="buyer", uid="one", score=5, at=NOW, version="1", fid=None):
    return {"record": {"author_did": author, "trade_uid": uid, "feedback_id": fid or uid,
        "provider_did": "seller", "service_id": "svc", "direction": "buyer_to_seller",
        "dimensions": {"quality": score}, "trade_at": at, "service_version": version,
        "published_at": NOW, "publication_revision": 1},
        "eligible": True, "fresh": True, "chain_complete": True, "conflict": False}


def quality(views, **kwargs):
    return calculate(SUBJECT, views, now=NOW, **kwargs)["dimensions"]["quality"]


def test_empty_is_neutral_with_zero_support():
    row = quality([])
    assert row["theta"] == .5 and row["support"] == "UNKNOWN"
    assert row["n_eff"] == row["confidence"] == row["effective_mass"] == 0


def test_hundred_repeated_trades_have_one_counterparty_not_hundred():
    row = quality([opinion(uid=str(i)) for i in range(100)])
    assert row["effective_mass"] == 1 and row["n_eff"] == row["counterparty_groups"] == 1
    assert row["theta"] == pytest.approx(2 / 3)
    assert math.fsum(r["weight"] for r in row["contributions"][0]["records"]) == pytest.approx(1)


def test_self_testing_has_no_independent_contribution():
    result = calculate(SUBJECT, [opinion(author="seller")], now=NOW)
    assert result["dimensions"]["quality"]["effective_mass"] == 0
    assert result["excluded"][0]["reason"] == "SELF_SOURCE"


def test_group_support_and_decay_are_distinct_and_version_weight_is_explained():
    row = quality([opinion(author=str(i), uid=str(i), at=NOW - 900 * 86400) for i in range(100)])
    assert row["counterparty_groups"] == 100 and row["n_eff"] == pytest.approx(100)
    assert row["effective_mass"] == pytest.approx(100 / 1024)
    assert row["support"] == "LIMITED"
    current = quality([opinion()], current_version="2")
    assert current["effective_mass"] == .5
    assert current["contributions"][0]["records"][0]["version_weight"] == .5


def test_duplicate_trade_opinions_and_ineligible_versions_are_not_double_weighted():
    old = opinion(score=1)
    newest = opinion(score=5, fid="new")
    newest["record"]["published_at"] += 1
    expired = opinion(author="other", uid="expired")
    expired.update(eligible=False, fresh=False)
    result = calculate(SUBJECT, [old, newest, expired], now=NOW)
    assert result["included_count"] == 1
    assert {r["reason"] for r in result["excluded"]} == {"DUPLICATE_TRADE_OPINION", "EXPIRED"}
    assert result["dimensions"]["quality"]["theta"] == pytest.approx(2 / 3)


def test_underflow_zero_weights_and_bad_parameters_are_safe():
    assert quality([opinion(at=-1e100)])["n_eff"] == 0
    for overrides in ({"neutral_mass": 0}, {"half_life_days": float("nan")},
                      {"other_version_weight": 2}, {"counterparty_cap": True}):
        with pytest.raises(ValueError):
            configuration(overrides)


def test_fixed_clock_replay_is_identical_and_not_sensitive_to_order():
    rows = [opinion(author="b", uid="b", score=2), opinion(author="a", uid="a")]
    assert calculate(SUBJECT, rows, now=NOW) == calculate(SUBJECT, list(reversed(rows)), now=NOW)


def test_background_refresh_tracks_changes_decay_and_manual_replays():
    store = LocalStore()
    clock = [NOW]
    views = [opinion()]
    book = ReputationBook(store, SimpleNamespace(latest=lambda subject: views), now=lambda: clock[0])
    try:
        original = book.refresh(SUBJECT)
        for offset in range(1, 200):
            clock[0] = NOW + offset
            assert book.refresh(SUBJECT) == original
        assert store.count("reputation_runs") == 1
        clock[0] += 3600
        decayed = book.refresh(SUBJECT)
        assert decayed["dimensions"]["quality"]["theta"] < original["dimensions"]["quality"]["theta"]
        assert decayed["previous_run_id"] == original["run_id"]
        assert not decayed["new_qualified_fact_hashes"]
        store.put("experience_queries", "q", {"subject": SUBJECT, "created_at": clock[0],
            "query_id": "q", "known_sources_complete": True, "global_completeness": "UNKNOWN",
            "completed_sources": ["one"], "missing_sources": []})
        assert book.refresh(SUBJECT)["coverage"]["known_sources_complete"]
        views[0] = opinion(score=1)
        assert book.refresh(SUBJECT)["dimensions"]["quality"]["theta"] < .5
        explicit = book.rebuild(SUBJECT, current_version="2", command_id="manual")
        views[0]["eligible"] = False
        withdrawn = book.refresh(SUBJECT)
        assert withdrawn["included_count"] == 0
        assert withdrawn["excluded"][0]["reason"] == "WITHDRAWN"
        assert book.rebuild(SUBJECT, current_version="2", command_id="manual") == explicit
        assert book.get(SUBJECT) == withdrawn
        with pytest.raises(ValueError, match="IDEMPOTENCY_CONFLICT"):
            book.rebuild(SUBJECT, current_version="3", command_id="manual")
        assert store.count("reputation_commands") == 1
    finally:
        store.close()


def test_time_can_qualify_a_future_trade_even_with_identical_input():
    store = LocalStore()
    clock = [NOW]
    views = [opinion(at=NOW + 90)]
    book = ReputationBook(store, SimpleNamespace(latest=lambda subject: views), now=lambda: clock[0])
    try:
        rejected = book.refresh(SUBJECT)
        assert rejected["excluded"][0]["reason"] == "FUTURE_TRADE"
        clock[0] += 90
        accepted = book.refresh(SUBJECT)
        assert accepted["input_digest"] == rejected["input_digest"]
        assert accepted["included_count"] == 1
    finally:
        store.close()
