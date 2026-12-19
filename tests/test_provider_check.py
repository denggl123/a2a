"""Real loopback provider, one upstream invocation and anonymous outcomes."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from a2n_node import provider_check
from a2n_node.first_trade import _CountOnce

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "examples/text_inspector/check.json"
LOCAL = "http://127.0.0.1:9000/invoke"


@pytest.fixture
def service():
    calls = []

    class Service(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            calls.append("redirect")
            self.send_error(404)

        def do_POST(self):
            calls.append(self.path)
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()
                return
            assert data["skill"] == "inspect" and data["payload"]["text"] == "private-original-text"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"public":7,"private":"private-response"}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Service) as server:
        listener = threading.Thread(target=server.serve_forever, daemon=True)
        listener.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls
        finally:
            server.shutdown()
            listener.join(5)


def case_file(tmp_path, expected):
    path = tmp_path / "input.json"
    path.write_text(json.dumps({"protocol": "json", "skill": "inspect",
        "payload": {"text": "private-original-text"}, "expected": expected}), encoding="utf-8")
    return path


def test_preview_is_offline_and_accepts_only_an_explicit_loopback_address(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A preview or rejected request must never start nodes")
    monkeypatch.setattr(provider_check, "isolated_trade", forbidden)
    summary = provider_check.check(CASE, LOCAL)
    assert summary["stage"] == "configuration_only" and summary["executions"] == 0
    assert summary["network"] == "offline" and summary["ok"] and "settlement" not in summary
    for url in ["https://service.invalid", "http://127.0.0.1.evil.invalid:80",
                "http://127.0.0.1@service.invalid:70", "http://127.0.0.1:99999/",
                LOCAL + "?token=private", LOCAL + "#secret", LOCAL + "\n", "file:///input"]:
        assert not provider_check.check(CASE, url, execute=True)["ok"]


def test_unknown_or_ambiguous_case_is_rejected_before_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(provider_check, "isolated_trade", lambda *_: pytest.fail("unexpected execution"))
    path = tmp_path / "bad.json"
    for content in ['{"protocol":"json","protocol":"mcp"}', '[]', 'a' * 65537,
                    '{"protocol":"json","skill":"x","payload":{},"expected":{}}',
                    '{"protocol":"json","skill":"x","payload":{},"expected":1,"endpoint":"other"}',
                    '{"protocol":"json","skill":"x","payload":NaN,"expected":1}',
                    '{"protocol":"a2a","skill":"x","payload":"hi","expected":"ok","card":{"skills":[]}}']:
        path.write_text(content, encoding="utf-8")
        result = provider_check.check(path, LOCAL, execute=True)
        assert not result["ok"] and result["stage"] == "validate" and result["executions"] == 0
    assert not provider_check._matches(1, True)
    assert not provider_check._matches([1, 2], [2, 1])
    assert provider_check._matches({"words": [{"count": 2, "token": "hi"}]}, {"words": [{"count": 2}]})


def test_one_tool_invocation_across_replay_and_anonymous_cli_report(service, tmp_path):
    url, calls = service
    path = case_file(tmp_path, {"public": 7})
    report = tmp_path / "report.json"
    cmd = [sys.executable, "-m", "a2n_node.product_cli", "check-provider",
           "--case", str(path), "--endpoint", url + "/invoke", "--report", str(report), "--execute"]
    env = {**os.environ, "A2N_HOME": str(tmp_path / "untouched"), "A2N_PORT": "invalid",
           "A2N_PUBLIC_NODES": "invalid", "A2N_STORAGE_KEY": "invalid"}
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=60, env=env)
    assert result.returncode == 0, (result.stdout, result.stderr)
    data = json.loads(result.stdout)
    assert data == json.loads(report.read_text(encoding="utf-8"))
    assert data["ok"] and data["expected_matched"] and data["verified_delivery"] and data["card_verified"]
    assert data["executions"] == data["public_samples"] == 1 and data["replay_reused"]
    assert data["nodes"] == 3 and data["introduction_depth"] >= 1
    assert data["commission_minor"] == 0 and data["settlement"] == "NOT_REQUIRED"
    assert not (tmp_path / "untouched").exists()
    assert not any(token in result.stdout + result.stderr for token in ("private-", "did:a2n:", url, "task_id"))
    again = subprocess.run(cmd, capture_output=True, timeout=30, env=env)
    assert again.returncode != 0 and calls == ["/invoke"]


def test_mismatched_expectation_does_not_invent_success(service, tmp_path):
    url, calls = service
    result = provider_check.check(case_file(tmp_path, {"public": 8}), url + "/invoke", execute=True)
    assert not result["ok"] and not result["expected_matched"] and result["stage"] == "output_mismatch"
    assert result["verified_delivery"] and calls == ["/invoke"]
    assert "private" not in json.dumps(result)


def test_no_redirect_or_retry_even_if_result_is_unknown(service, tmp_path):
    url, calls = service
    result = provider_check.check(case_file(tmp_path, {"public": 7}), url + "/redirect", execute=True)
    assert not result["ok"] and result["stage"] == "delivery" and calls == ["/redirect"]
    assert result["execution_attempts"] == 1 and result["executions"] is None
    assert url not in json.dumps(result)


def test_trial_guard_blocks_second_invocation_even_if_business_replay_check_regresses():
    class Tool:
        calls = 0

        def invoke(self, _):
            self.calls += 1
    tool = Tool()
    guard = _CountOnce(tool, {})
    guard.invoke(None)
    with pytest.raises(RuntimeError, match="DUPLICATE_INVOCATION"):
        guard.invoke(None)
    assert tool.calls == 1
