"""Queue semantics under a tight operation limit. No timing assumptions."""
import time

from a2n_sdk.coordination import Budget, SearchSpec
from a2n_sdk.coordination_service import CoordinationService
from a2n_sdk.storage import LocalStore

KEY = {"provider_did": "provider", "service_id": "paper"}
DIRECT = {"endpoint": "direct"}
MAILBOX = {"endpoint": "old-mailbox", "node_did": "neighbour"}
PROVIDER = {"endpoint": "provider", "node_did": "provider"}


class Referrals:
    def __init__(self):
        self.events = []
        self.offline = False
        self.spare = False
        self.no_card = False

    def roots(self, skill):
        return [DIRECT, MAILBOX] if not self.spare else [DIRECT]

    def cost(self, action):
        return 1

    def perform(self, action, skill, byte_cap, timeout):
        endpoint = action["source"]["endpoint"]
        cursor = action.get("cursor", "")
        self.events.append((endpoint, action["kind"], cursor))
        if action["kind"] == "card":
            return {"bytes": 20, "cards": [{"name": "paper"}]}
        if endpoint == "direct" and self.offline:
            raise TimeoutError("offline")
        if endpoint in {"direct", "old-mailbox"}:
            return {"bytes": 20, "source": {"endpoint": endpoint, "node_did": "neighbour"},
                    "referrals": [PROVIDER]}
        if not cursor:
            return {"bytes": 20, "referrals": [MAILBOX], "next_cursor": "next"}
        return {"bytes": 20, "offers": [] if self.no_card else [{}]}

    def describe_card(self, card, **kw):
        return {"key": KEY, "card_hash": "one", "verification": "CARD_VERIFIED",
                "route": {"route_id": "one", "expires_at": int(time.time()) + 120,
                          "channel_type": "direct_a2a", "card": card, "route_card_hash": "one"}}


def finish(service, sid):
    with service._changed:
        assert service._changed.wait_for(lambda: service.get(sid).state != "RUNNING", timeout=5)
        return service.get(sid)


def test_answered_root_is_not_expanded_through_mailbox_or_referral_again():
    graph = Referrals()
    service = CoordinationService(LocalStore(), graph)
    try:
        # Exactly enough for direct, provider, page two and card.
        budget = Budget(**{**Budget.defaults().to_dict(), "remote_operations": 4})
        sid = service.start(SearchSpec("paper", preferences={"min_candidates": 1}, round_budget=budget), "a").search_id
        snap = finish(service, sid)
        assert graph.events == [("direct", "find", ""), ("provider", "find", ""),
                                ("provider", "find", "next"), ("provider", "card", "")]
        assert snap.state == "SATISFIED" and snap.budget_used["remote_operations"] == 4
        assert service.selected_routes(sid, KEY)
        first = list(graph.events)
        graph.events.clear()
        second = service.resume(sid, "again", snap.revision, budget)
        assert finish(service, sid).state == "SATISFIED"
        assert second.round == 2 and graph.events == first
    finally:
        service.close()


def test_failed_root_keeps_alternate_authenticated_route():
    graph = Referrals()
    graph.offline = True
    service = CoordinationService(LocalStore(), graph)
    try:
        sid = service.start(SearchSpec("paper", preferences={"min_candidates": 1}), "b").search_id
        assert finish(service, sid).state == "SATISFIED"
        assert graph.events[:2] == [("direct", "find", ""), ("old-mailbox", "find", "")]
        assert graph.events.count(("old-mailbox", "find", "")) == 1
        assert service.selected_routes(sid, KEY)
    finally:
        service.close()


def test_referral_falls_back_to_second_endpoint_and_deduplicates_failed_path():
    class Alternatives(Referrals):
        def roots(self, skill):
            return [DIRECT]

        def perform(self, action, skill, byte_cap, timeout):
            endpoint = action["source"]["endpoint"]
            failed = {**PROVIDER, "endpoint": "closed"}
            if endpoint == "closed":
                self.events.append((endpoint, "find", ""))
                raise TimeoutError("offline")
            result = super().perform(action, skill, byte_cap, timeout)
            if endpoint == "direct":
                result["referrals"] = [failed, failed, PROVIDER, PROVIDER]
            return result

    graph = Alternatives()
    service = CoordinationService(LocalStore(), graph)
    try:
        sid = service.start(SearchSpec("paper", preferences={"min_candidates": 1}), "alternative").search_id
        assert finish(service, sid).state == "SATISFIED"
        assert graph.events.count(("closed", "find", "")) == 1
        assert graph.events.count(("provider", "find", "")) == 1
        assert service.selected_routes(sid, KEY)
    finally:
        service.close()


def test_stale_route_can_be_renewed_through_same_referral_with_other_work_pending():
    graph = Referrals()
    graph.spare = True
    store = LocalStore()
    service = CoordinationService(store, graph)
    try:
        sid = service.start(SearchSpec("paper", preferences={"min_candidates": 1}), "c").search_id
        snap = finish(service, sid)
        assert snap.state == "SATISFIED"
        row = store.get(service.NS, sid)
        for candidate in row["candidates"].values():
            candidate["routes"][0]["expires_at"] = 0
        row["frontier"] = [{"kind": "find", "source": {"endpoint": "other", "node_did": "other"},
                            "depth": 0, "cursor": "other-page"}]
        store.put(service.NS, sid, row)
        graph.events.clear()
        reevaluated = service.evaluate(sid, "refresh-policy", snap.revision)
        assert reevaluated["state"] == "PAUSED" and not graph.events
        graph.no_card = True
        service.resume(sid, "retry", reevaluated["revision"])
        none = finish(service, sid)
        assert ("other", "find", "other-page") in graph.events
        assert ("provider", "find", "next") in graph.events
        assert none.state == "FRONTIER_EXHAUSTED"
        assert not service.selected_routes(sid, KEY)
        assert len(service.candidates(sid)["items"]) == 1
        graph.no_card = False
        service.resume(sid, "retry-again", none.revision)
        assert finish(service, sid).state == "SATISFIED"
        assert service.selected_routes(sid, KEY)
    finally:
        service.close()
