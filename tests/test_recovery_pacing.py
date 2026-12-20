"""Control the background clock. Never delay manual queries or normal payment progress."""
from contextlib import closing
from types import SimpleNamespace
import threading

import pytest

from a2n_node.automatic_trade import AutomaticTrade
from a2n_sdk.selection_adapter import SelectionFactAdapter
from a2n_sdk.storage import LocalStore
from a2n_sdk.trade_facts import digest


def test_query_backoff_survives_worker_restart_manual_recovery_can_finish():
    with closing(LocalStore()) as store:
        delivery = {"state": "DELIVERY_UNKNOWN", "ok": False,
                    "metadata": {"rpc_method": "tasks/get", "remote_terminal": False}}
        body = {"offer_id": "original", "command_id": "same"}
        checked = []
        store.put("payment_buyer_quotes", "original", {"offer": {"payment_state": "NOT_REQUIRED"}})
        store.put("automatic_trades", "same", {"fingerprint": digest(body), "free": True, "body": body})
        payments = SimpleNamespace(_lock=threading.RLock())
        trades = SimpleNamespace(store=store, daemon=SimpleNamespace(payment_coordination=payments),
                                 free_execute=lambda offer: checked.append(offer) or delivery.copy())
        for count, wait in enumerate([5, 10, 20, 40, 80, 160, 300, 300], 1):
            service = AutomaticTrade(trades)
            assert service.recover() == ["same"]
            job = store.get("automatic_trades", "same")
            assert not job["finished"] and job["unresolved_queries"] == count
            assert job["next_attempt_at"] - job["updated_at"] == wait
            assert service.recover() == []
            if count < 8:
                store.put("automatic_trades", "same", {**job, "next_attempt_at": 0})
        delivery.update(state="COMPLETED", ok=True, result={"answer": 42}, metadata={"technical_delivery": True})
        assert service.execute(body)["delivery"]["result"]["answer"] == 42
        assert service.execute(body)["delivery"]["ok"]
        final = store.get("automatic_trades", "same")
        assert final["finished"] and final["unresolved_queries"] == 0
        assert checked == ["original"] * 9


def test_paid_unknown_query_waits_without_another_payment_or_plan():
    body = {"offer_id": "frozen", "command_id": "order"}
    with closing(LocalStore()) as store:
        store.put("payment_buyer_quotes", "frozen", {"offer": {"payment_state": "REQUIRED"}})
        store.put("automatic_trades", "order", {"fingerprint": digest(body), "plan_id": "original",
                  "option_index": 0, "policy_revision": 1, "body": body})
        attempted = []
        delivery = {"state": "DELIVERY_UNKNOWN", "ok": False,
                    "metadata": {"rpc_method": "tasks/get", "remote_terminal": False}}
        plan = {"intent_id": "paid", "record": {"terms": {"flow": "upfront"}}}
        payments = SimpleNamespace(_lock=threading.RLock(), _row=lambda pid: plan,
                                   payments=SimpleNamespace(get=lambda access: {"state": "CONFIRMED"}))
        trades = SimpleNamespace(store=store, daemon=SimpleNamespace(payment_coordination=payments),
                                 execute=lambda pid: attempted.append(pid) or delivery.copy())
        auto = AutomaticTrade(trades)
        for wait in (5, 10, 20):
            assert auto.execute(body)["state"] == "CONFIRMED"
            assert auto.recover() == []
            job = store.get("automatic_trades", "order")
            assert not job["finished"] and job["plan_id"] == "original"
            assert job["next_attempt_at"] - job["updated_at"] == wait
        # A response describing work in progress is a successful observation.
        delivery.update(state="WORKING", ok=True, metadata={"rpc_method": "tasks/get"})
        auto.execute(body)
        job = store.get("automatic_trades", "order")
        assert job["unresolved_queries"] == 0 and not job["finished"]
        assert job["next_attempt_at"] - job["updated_at"] == 5
        assert attempted == ["original"] * 4


def test_late_worker_cannot_reopen_manual_success(monkeypatch):
    with closing(LocalStore()) as store:
        delivered = {"finished": True, "result": {"delivery": {"ok": True, "state": "COMPLETED"}}}
        store.put("automatic_trades", "key", delivered)
        old = {"finished": True, "body": {"command_id": "key", "offer_id": "offer"},
               "result": {"delivery": {"state": "FAILED", "metadata": {"rpc_method": "tasks/get"}}}}
        monkeypatch.setattr(store, "items", lambda ns: {"key": old})
        payments = SimpleNamespace(_lock=threading.RLock())
        worker = AutomaticTrade(SimpleNamespace(store=store, daemon=SimpleNamespace(payment_coordination=payments)))
        assert worker.recover() == []
        assert store.get("automatic_trades", "key") == delivered


def test_conflicting_manual_retry_never_replaces_frozen_recovery_body():
    body = {"offer_id": "original", "command_id": "order"}
    original = {"fingerprint": digest(body), "body": body, "plan_id": "plan",
                "state": "CONFIRMED", "finished": False, "next_attempt_at": 123.0}
    with closing(LocalStore()) as store:
        store.put("automatic_trades", "order", original)
        payments = SimpleNamespace(_lock=threading.RLock())
        worker = AutomaticTrade(SimpleNamespace(store=store, daemon=SimpleNamespace(payment_coordination=payments)))
        with pytest.raises(ValueError, match="IDEMPOTENCY_CONFLICT"):
            worker.execute({**body, "offer_id": "different"})
        assert store.get("automatic_trades", "order") == original


def test_legacy_unresolved_order_without_offer_is_visible_but_never_executed():
    with closing(LocalStore()) as store:
        delivery = {"state": "DELIVERY_UNKNOWN", "ok": False, "metadata": {"rpc_method": "tasks/get"}}
        store.put("automatic_trades", "original", {"finished": True, "result": {"delivery": delivery}})
        payments = SimpleNamespace(_lock=threading.RLock())
        worker = AutomaticTrade(SimpleNamespace(store=store, daemon=SimpleNamespace(payment_coordination=payments)))
        assert worker.recover() == []
        assert store.get("automatic_trades", "original")["finished"] is False
        writes = store._db.total_changes
        assert worker.recover() == []
        assert store._db.total_changes == writes


def test_idle_projection_does_not_replace_cursor_or_skip_unfinished_jobs():
    with closing(LocalStore()) as store:
        source = SelectionFactAdapter(store, node_did="owner", coordination=None, feedback=None,
            experience=SimpleNamespace(latest=lambda subject: []),
            reputation=SimpleNamespace(refresh=lambda subject: None), policies=None, now=lambda: 100)
        fact = {"trade_uid": "one", "provider_did": "seller", "buyer_did": "buyer",
                "service_id": "inspect", "execution": "DELIVERED", "admitted_at": 90,
                "relation_verified": True, "scope": "use", "task_id": "test"}
        store.put("trade_facts", "one", fact)
        assert source.drain(limit=1)["pending"] == 2
        assert source.drain(limit=2)["processed"] == 2
        assert not store.changes()
        writes = store._db.total_changes
        for _ in range(5):
            assert source.drain()["processed"] == 0
        assert store._db.total_changes == writes
        store.put("trade_facts", "one", {**fact, "execution": "REJECTED"})
        assert source.drain()["processed"] == 3
