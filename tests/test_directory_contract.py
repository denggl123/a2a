"""Pure protocol tests based on independent workshop cases; no remote I/O."""
from datetime import datetime, timezone

import pytest
from a2n_sdk.directory_contract import DirectoryObservation, directory_response, VERSION
from a2n_sdk.management import RuntimeManagement


def observe(returned, catalog, matches):
    return DirectoryObservation([{"url": url} for url in returned], catalog, matches)


def response(*observations, skill="echo", limit=30):
    return directory_response(skill, limit, "did:test:node",
        [(f"source{i}", o) for i,o in enumerate(observations)],
        "2027-01-01T00:00:00+00:00",
        utc_now=lambda: datetime(2027,1,1,0,0,1,tzinfo=timezone.utc))


@pytest.mark.parametrize("returned,catalog,matches,coverage,total,missing", [
    ([], {"a"}, {"a"}, "partial_local_endpoint_view", 1, 1),
    ([], {"a"}, set(), "complete_local_endpoint_view", 0, 0),
    (["a"], {"a","b"}, {"a","b"}, "partial_local_endpoint_view", 2, 1),
    (["a","b"], {"a","b","c"}, {"a","b"}, "complete_local_endpoint_view", 2, 0),
    ([], set(), set(), "complete_local_endpoint_view", 0, 0),
    ([], {"a"}, None, "unknown", None, None),
    ([], None, None, "unknown", None, None),
    (["a"], {"a"}, {"b"}, "unknown", None, None),
    ([], {"a"}, {"b"}, "unknown", None, None),
])
def test_scope(returned,catalog,matches,coverage,total,missing):
    r=response(observe(returned,catalog,matches), skill=" echo ")
    c=r["coverage"]
    assert c["protocol"]==VERSION and c["query"]=={"skill":"echo","limit":30}
    assert c["observed_from"]=="2027-01-01T00:00:00+00:00"
    assert c["observed_until"]=="2027-01-01T00:00:01+00:00"
    assert c["local_endpoint_coverage"]==coverage
    assert c["matching_endpoint_total"]==total and c["unreturned_matching_endpoints"]==missing
    assert c["returned_endpoint_count"]==r["count"]==len(returned)
    assert c["network_complete"] is False and r["network_complete"] is False
    assert c["read_mode"]=="bounded_single_response" and c["pagination_supported"] is False
    assert r["catalog_total"]==(None if catalog is None else len(catalog))


def test_union_dedup_and_clamp_without_disclosing_inventory():
    a=observe(["a"], {"a","private-to-response"}, {"a"})
    b=observe(["a","b"], {"a","b"}, {"a","b"})
    r=response(a,b,limit=1)
    assert r["count"]==1 and r["catalog_total"]==3
    assert r["coverage"]["matching_endpoint_total"]==2
    assert r["coverage"]["unreturned_matching_endpoints"]==1
    assert "private-to-response" not in str(r)
    r=response(a,b,limit=100)
    assert r["coverage"]["query"]["limit"]==50
    assert [card["url"] for card in r["cards"]]==["a","b"]
    assert r["coverage"]["local_endpoint_coverage"]=="complete_local_endpoint_view"


def test_byte_bound_is_not_complete():
    obs=DirectoryObservation([{"url":"a","payload":"x"*2_000_000}], {"a"},{"a"})
    r=response(obs)
    assert r["count"]==0 and r["coverage"]["matching_endpoint_total"]==1
    assert r["coverage"]["local_endpoint_coverage"]=="partial_local_endpoint_view"


def test_legacy_adapter_never_claims_local_completeness():
    class Old:
        def directory_snapshot(self, skill, limit):
            return [], {"a"}
    class Older:
        def directory_cards(self, skill, limit):
            return []
    for cls,total in [(Old,1),(Older,None)]:
        observation=RuntimeManagement._directory_observation(cls(),"echo",30)
        r=response(observation)
        assert r["catalog_total"]==total
        assert r["coverage"]["matching_endpoint_total"] is None
        assert r["coverage"]["local_endpoint_coverage"]=="unknown"


@pytest.mark.parametrize("skill",[""," "*4,"x"*97])
def test_invalid_query(skill):
    with pytest.raises(ValueError):response(observe([],set(),set()),skill=skill)
