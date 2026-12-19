"""Only the explicit supply adapter speaks A2A 1.0, including task controls."""
import copy
import json

import pytest

from a2n_sdk.upstream import A2AV1Upstream
from a2n_sdk.a2a_v1 import UnsupportedInterface, select_interface
from a2n_sdk.management import RuntimeManagement
from a2n_sdk.ports import CallRequest
from a2n_sdk.runtime import NodeRuntime
from a2n_sdk.storage import LocalStore

URL = "https://seller.example/rpc/"
OTHER = "https://other.example/rpc"
INTERFACE = {"protocolBinding": "JSONRPC", "url": URL, "protocolVersion": "1.0",
             "tenant": "opaque-local-tenant"}
CARD = {"name": "Word count", "version": "2026", "skills": [{"id": "count", "name": "Words"}],
        "supportedInterfaces": [{**INTERFACE, "protocolBinding": "GRPC"},
                                {**INTERFACE, "protocolVersion": "1.1"},
                                INTERFACE, {"protocolBinding": "JSONRPC", "url": OTHER,
                                            "protocolVersion": "0.3.0"}]}


def test_ordered_card_resolution_preserves_legacy_overrides_and_never_uses_agent_version():
    assert select_interface(CARD).endpoint == URL
    assert select_interface(CARD, OTHER).version == "0.3"
    assert select_interface(CARD, OTHER).tenant == ""
    compat = {"version": "1.0", "url": URL}
    assert select_interface(compat, OTHER).endpoint == OTHER
    assert select_interface(compat).version == "0.3"
    assert select_interface({**compat, "protocolVersion": "1.0.0"}).version == "1.0"
    with pytest.raises(UnsupportedInterface):
        select_interface(CARD, URL.rstrip("/"))


@pytest.mark.parametrize("bad", [{"protocolBinding": "HTTP+JSON"}, {"tenant": 3},
                                 {"protocolVersion": "0.3"}, {"protocolVersion": "1.1"},
                                 {"url": "http://user:pass@host/"}, {"url": "http://a#b"},
                                 {"url": "https://foo:abc/"}, {"url": "file://secret"},
                                 {"url": "https://example.org/\n"}])
def test_bad_interface_cannot_fall_back_to_top_level_url(bad):
    with pytest.raises(UnsupportedInterface):
        select_interface({"url": URL, "supportedInterfaces": [{**INTERFACE, **bad}]})


def test_tenant_task_poll_and_cancel_have_one_version_and_no_private_trade_data(monkeypatch):
    calls = []

    def respond(url, rpc, headers, timeout, proxy):
        assert url == URL and timeout > 0
        assert headers == {"Authorization": "Bearer local", "A2A-Version": "1.0", "Accept": "application/json"}
        assert rpc["params"]["tenant"] == INTERFACE["tenant"]
        calls.append(rpc["method"])
        task = {"id": "remote", "contextId": "ctx", "status": {"state": "TASK_STATE_WORKING"},
                "metadata": {"a2nReceipt": "untrusted", "a2nAdmissionContract": "untrusted"}}
        if rpc["method"] == "SendMessage":
            assert rpc["params"]["message"] == {"role": "ROLE_USER", "messageId": "msg_local",
                                                "contextId": "ctx", "parts": [{"data": {"x": 1}}]}
            assert rpc["params"]["metadata"] == {"skill": "count", "a2nTaskId": "local"}
            result = {"task": task}
        else:
            assert rpc["params"] == {"id": "remote", "tenant": INTERFACE["tenant"]}
            state = "CANCELED" if rpc["method"] == "CancelTask" else "COMPLETED"
            result = {**task, "status": {"state": "TASK_STATE_" + state},
                      "artifacts": [{"parts": [{"text": "count"}, {"data": {"words": 1}}]}]}
        return 200, {"jsonrpc": "2.0", "id": rpc["id"], "result": result}

    monkeypatch.setattr("a2n_sdk.upstream._http_json", respond)
    agent = A2AV1Upstream(select_interface(CARD), poll_interval=0,
                          headers={"Authorization": "Bearer local", "a2a-version": "0.3", "ACCEPT": "*"})
    req = CallRequest(skill="count", context_id="ctx", task_id="local", payload={"x": 1},
                      metadata={"private": "do not forward"})
    result = agent.invoke(req)
    assert result.ok and result.result == ["count", {"words": 1}]
    assert not result.receipt and "untrusted" not in json.dumps(result.metadata)
    assert agent.get_task("remote").state == "COMPLETED"
    assert agent.cancel_task("remote").state == "CANCELED"
    assert calls == ["SendMessage", "GetTask", "GetTask", "CancelTask"]


@pytest.mark.parametrize("invalid", [
    {}, {"id": "unrelated", "result": {}}, {"result": {"message": {}, "task": {}}},
    {"result": {"task": {"id": "r", "status": {"state": "unknown"}}}},
    {"result": {"message": {"role": "ROLE_USER", "messageId": "m", "parts": [{"text": "no"}]}}},
    {"result": {"message": {"role": "ROLE_AGENT", "messageId": "m", "parts": [{"url": URL}]}}},
    {"result": {"message": {"role": "ROLE_AGENT", "messageId": "m", "parts": [{"text": "x", "data": 1}]}}},
    {"result": None}, {"result": {}, "error": {}}, {"error": {}},
])
def test_unconfirmed_result_never_cascades_into_another_delivery(monkeypatch, invalid):
    calls = []
    def reply(url, rpc, *args):
        calls.append(rpc["method"])
        return 200, {"jsonrpc": "2.0", "id": rpc["id"], **invalid}
    monkeypatch.setattr("a2n_sdk.upstream._http_json", reply)
    agent = A2AV1Upstream(select_interface(CARD))
    result = agent.invoke(CallRequest(payload="Count me"))
    assert not result.ok and result.state == "DELIVERY_UNKNOWN"
    assert result.metadata["replay_safe"] is False
    assert calls == ["SendMessage"]


def test_preview_is_offline_and_rebind_restores_only_selected_credentials(monkeypatch):
    def offline(*args):
        pytest.fail("No network calls for preview, invalid input, bind or restore")
    monkeypatch.setattr("a2n_sdk.upstream._http_json", offline)
    store = LocalStore()
    runtime = NodeRuntime("did:a2n:cards")
    runtime.start_gateway()
    management = RuntimeManagement(runtime, store)
    card = copy.deepcopy(CARD)
    try:
        _, preview = management.command("/v1/integrations/a2a/preview", {"card": card})
        assert preview["protocol_version"] == "1.0" and preview["tenant_configured"]
        assert preview["executed_tools"] == 0 and not runtime.bindings.list()
        assert INTERFACE["tenant"] not in json.dumps(preview) and card == CARD
        for ref in ("first", "second"):
            management.command("/v1/accounts", {"account_id": ref, "label": ref,
                                                "headers": {"Authorization": "Bearer " + ref}})
        _, mounted = management.command("/v1/bindings/http", {"card": card, "endpoint": OTHER,
            "account_ref": "first", "headers": {"X-First": "old"}})
        sid = mounted["service_id"]
        with pytest.raises(UnsupportedInterface):
            management.command("/v1/bindings/rebind", {"service_id": sid, "endpoint": URL + "wrong"})
        assert runtime.bindings.get(sid).upstream.endpoint == OTHER
        _, rebound = management.command("/v1/bindings/rebind", {"service_id": sid, "endpoint": URL,
            "account_ref": "second", "headers": {"X-Second": "new"}})
        assert not any(v in json.dumps(rebound) for v in (URL, OTHER, INTERFACE["tenant"], "Bearer "))
        item = runtime.bindings.get(sid)
        assert isinstance(item.upstream, A2AV1Upstream)
        assert item.upstream.invoke(CallRequest(message={"parts": [{"file": {}}]})).state == "PROTOCOL_ERROR"
        store.put("bindings", "old", {**store.get("bindings", sid), "endpoint": URL + "old",
                                       "service_id": "old"})
    finally:
        runtime.stop()
    restarted = NodeRuntime("did:a2n:cards")
    restarted.start_gateway()
    try:
        management = RuntimeManagement(restarted, store)
        management.restore()
        restored = restarted.bindings.get(sid)
        assert restored.enabled and restored.account_ref == "second" and restored.upstream.endpoint == URL
        assert restored.upstream._current_headers() == {"Authorization": "Bearer second", "X-Second": "new"}
        assert not restarted.bindings.get("old").enabled
        with pytest.raises(UnsupportedInterface):
            management.command("/v1/bindings/state", {"service_id": "old", "enabled": True})
        management.command("/v1/bindings/rebind", {"service_id": "old", "endpoint": URL})
        management.command("/v1/bindings/state", {"service_id": "old", "enabled": True})
        assert restarted.bindings.get("old").enabled
    finally:
        restarted.stop()
        store.close()
