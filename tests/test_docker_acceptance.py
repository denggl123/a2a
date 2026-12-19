"""Guards around the disposable three-peer check and the public sample contract."""
from pathlib import Path
import importlib.util
import json
import subprocess

import pytest


@pytest.fixture
def check():
    path = Path(__file__).resolve().parents[1] / "scripts" / "docker_acceptance.py"
    spec = importlib.util.spec_from_file_location("docker_acceptance", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_temporary_peers_have_no_host_ports_or_storage_mounts(check):
    spec, keys = check.temporary_config("local", "172.31.0.0/24")
    assert spec["networks"]["default"]["internal"] is True
    services = spec["services"]
    assert set(services) == {"node-a", "node-b", "node-c", "agents"}
    assert len(set(keys.values())) == 3
    assert all(value not in json.dumps(spec) for value in keys.values())
    for name, service in services.items():
        assert not service.get("ports") and not service.get("restart")
        if name == "agents":
            assert service["volumes"][0]["read_only"]
        else:
            assert not service.get("volumes") and service["pull_policy"] == "never"
            assert "A2N_TEST_KEY_" + name[-1].upper() in service["environment"]["A2N_STORAGE_KEY"]
    assert services["node-a"]["environment"]["A2N_PUBLIC_NODES"] == "http://node-b:8788"
    assert services["node-b"]["environment"]["A2N_PUBLIC_NODES"] == "http://node-c:8788"
    assert "A2N_PUBLIC_NODES" not in services["node-c"]["environment"]


@pytest.mark.parametrize("interrupt", [False, True])
def test_failure_tears_down_only_this_project(check, monkeypatch, interrupt):
    calls = []

    def compose(*args):
        assert check.COMPOSE[3] == "a2n-check-" + check.RUN
        assert "-f" in check.COMPOSE and len(check.ENV) == 3
        assert "a2n-acceptance" not in check.COMPOSE
        calls.append(args[0])
        if interrupt and args[0] == "up":
            raise KeyboardInterrupt
        return ""

    monkeypatch.setattr(check, "checked", compose)
    monkeypatch.setattr(check, "run", lambda: pytest.fail("fixture failure"))
    with pytest.raises(KeyboardInterrupt if interrupt else pytest.fail.Exception):
        check.isolated("local")
    assert calls == ["ps", "up", "down", "ps"]
    assert not check.COMPOSE and not check.ENV


def test_existing_project_is_left_untouched(check, monkeypatch):
    calls = []

    def occupied(*args):
        calls.append(args[0])
        return "existing-container"

    monkeypatch.setattr(check, "checked", occupied)
    with pytest.raises(RuntimeError, match="already exists"):
        check.isolated("local")
    assert calls == ["ps"]
    assert not check.COMPOSE and not check.ENV


def test_existing_volume_prevents_initialization_before_build(check, monkeypatch, tmp_path):
    commands = []
    def existing(args, **_kwargs):
        commands.append(args[:2])
        return subprocess.CompletedProcess(args, 0, stdout="kept" if args[1] == "volume" else "")

    monkeypatch.setattr(subprocess, "run", existing)
    monkeypatch.setattr(check, "ENV_FILE", tmp_path / "test.env")
    monkeypatch.setattr(check.sys, "argv", ["check", "--init-network"])
    assert check.main() == 1
    assert commands == [["docker", "container"], ["docker", "volume"]]
    assert not check.ENV_FILE.exists()


def test_free_contract_requires_zero_charge_and_no_settlement(check):
    contract = {"free_reason": "FREE_INITIAL", "amount_minor": 0, "payment_mode": "FREE"}
    settlement = {"state": "NOT_REQUIRED", "platform_commission_minor": 0}
    result = {"metadata": {"a2nAdmissionContract": contract, "settlement": settlement}}
    assert check.free_initial(result)
    for entry, key, wrong in ((contract, "amount_minor", 1), (contract, "payment_mode", "POINTS"),
                              (contract, "free_reason", "FREE_RECONNECT"),
                              (settlement, "state", "NOT_CONFIGURED"),
                              (settlement, "platform_commission_minor", 1)):
        original = entry[key]
        entry[key] = wrong
        assert not check.free_initial(result)
        entry[key] = original
