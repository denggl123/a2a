"""First-use acceptance exercises the actual node over loopback on both sides."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from a2n_node import first_trade
from a2n_node.daemon import Daemon
from a2n_node.protection import EnvironmentProtector
from a2n_sdk.client import NodeClient, NodeRequestError


@pytest.mark.parametrize("quantity, winner, cents", [(1, "A", 1450), (51, "A", 5700), (100, "B", 8800)])
def test_cost_includes_whole_packs_and_shipping(quantity, winner, cents):
    result = first_trade.compare_packs({"quantity": quantity})
    assert result["total_cents"] == cents and result["lowest_complete"] == [winner]
    assert result["incomplete"] == [{"supplier": "C", "missing": "shipping_cents"}]
    assert {row["supplier"] for row in result["priced"]} == {"A", "B"}
    assert all(row["units"] >= quantity for row in result["priced"])


@pytest.mark.parametrize("quantity", [True, -3, 0, 10001, 1.5, None, "20", {}])
def test_invalid_quantity_rejected_before_startup(quantity, monkeypatch):
    monkeypatch.setattr(first_trade, "_node", lambda *_: pytest.fail("unexpected start"))
    with pytest.raises(ValueError, match="QUANTITY_INVALID"):
        first_trade.run(quantity)


def test_cli_is_independent_of_existing_home_wallet_and_connections(tmp_path):
    (tmp_path / ".a2n-local.json").write_text("deliberately invalid")
    report = tmp_path / "report.json"
    env = {**os.environ, "A2N_X402_CONFIG": str(tmp_path / "missing-wallet.json"),
           "A2N_STORAGE_KEY": "invalid", "A2N_PUBLIC_NODES": "invalid", "A2N_PORT": "invalid",
           "A2N_DB": str(tmp_path / "never-created.db")}
    env.pop("A2N_HOME", None)
    run = subprocess.run([sys.executable, "-m", "a2n_node.product_cli", "first-trade",
                          "--quantity", "51", "--report", str(report), "--lang", "en"],
                         capture_output=True, encoding="utf-8", timeout=60, cwd=tmp_path, env=env)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert result == json.loads(report.read_text(encoding="utf-8"))
    assert result["result"]["lowest_complete"] == ["A"] and result["result"]["total_cents"] == 5700
    assert result["introduction_depth"] >= 1 and result["nodes"] == 3 and result["card_verified"]
    assert result["executions"] == result["public_samples"] == 1 and result["sample_cap"] == 10
    assert result["replay_reused"] and result["verified_delivery"]
    assert result["commission_minor"] == 0 and result["settlement"] == "NOT_REQUIRED"
    assert not any(key in run.stdout for key in ("did:a2n:", "task_id", "127.0.0.1", "token", str(tmp_path)))
    assert not (tmp_path / "never-created.db").exists()


def test_console_trial_is_owner_only_non_reentrant_and_cleans_up(tmp_path, monkeypatch):
    protector = EnvironmentProtector(base64.b64encode(os.urandom(32)).decode())
    node = Daemon(tmp_path / "live", port=0, protector=protector, beacon=False,
                  load_payment_environment=False).start()
    try:
        path = "/v1/onboarding/first-trade"
        request = {"quantity": 100}
        with pytest.raises(NodeRequestError) as err:
            NodeClient(node.runtime.local_base_url).request("POST", path, request)
        assert err.value.status == 401
        owner = NodeClient(node.runtime.local_base_url, token=node.runtime.management_token)
        for invalid in ({"quantity": False}, {}, {**request, "address": "invalid"}):
            with pytest.raises(NodeRequestError) as err:
                owner.request("POST", path, invalid)
            assert err.value.status == 400
        with node.onboarding._trial_lock:
            with pytest.raises(NodeRequestError) as err:
                owner.request("POST", path, request)
            assert err.value.status == 409
        before = owner.snapshot()
        homes = []
        real = first_trade._node

        def capture(*args):
            temporary = real(*args)
            homes.append(Path(temporary.home))
            return temporary

        monkeypatch.setattr(first_trade, "_node", capture)
        out = owner.request("POST", path, request)
        assert out["result"]["lowest_complete"] == ["B"] and out["executions"] == 1
        assert len(homes) == 3 and not any(p.exists() for p in homes)
        with monkeypatch.context() as patch:
            def unavailable(*_):
                raise RuntimeError("contact failed at internal endpoint")
            patch.setattr(first_trade, "_discover", unavailable)
            with pytest.raises(NodeRequestError) as err:
                owner.request("POST", path, request)
            assert err.value.status == 503 and err.value.body == {"error": "FIRST_TRADE_UNAVAILABLE"}
        assert len(homes) == 6 and not any(p.exists() for p in homes)
        assert not node.onboarding._trial_lock.locked()
        after = owner.snapshot()
        for name in ("node_did", "trial_counts", "published", "recent_calls", "feedback_counts",
                     "connections", "settlements", "projections", "bindings"):
            assert before[name] == after[name]
    finally:
        node.stop()
