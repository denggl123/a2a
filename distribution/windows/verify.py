"""Offline distribution checks. Use the existing signed artifacts for full QA."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from build import ROOT, assemble, check_digest, make_archive, render, sha, verify_archive


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def test_build():
    inputs = {"A.txt": b"a", "B.txt": b"b"}
    encoded = make_archive(inputs)
    require(encoded == make_archive(dict(reversed(list(inputs.items())))), "Unstable kit")
    verify_archive(io.BytesIO(encoded), inputs)
    for wrong in ({"A.txt": b"X", "B.txt": b"b"}, {"A.txt": b"a"}, {**inputs, "unexpected": b""}):
        try:
            verify_archive(io.BytesIO(make_archive(wrong)), inputs)
        except ValueError:
            continue
        raise AssertionError("Mismatched kit was accepted")
    try:
        check_digest("not-the-release.zip", encoded)
    except ValueError:
        pass
    else:
        raise AssertionError("Wrong published ZIP digest accepted")
    for args in (("bad", "0"*64, "0"*40), ("1.0.0", "evil", "0"*40), ("1.0.0", "0"*64, "a"*41)):
        try:
            render("TRY-A2N.cmd", *args)
        except ValueError:
            continue
        raise AssertionError("Invalid metadata accepted")


def test_windows():
    if os.name != "nt":
        raise RuntimeError("Run desktop QA on Windows")
    name, body = assemble()
    output = ROOT / "artifacts" / name
    verify_archive(output, body)
    check_digest(name, output.read_bytes())
    with tempfile.TemporaryDirectory(prefix="A2N 试用 & check ") as tmp:
        folder = Path(tmp).resolve()
        # Extract only files whose bytes and names were verified against the allowlist.
        with zipfile.ZipFile(io.BytesIO(output.read_bytes())) as archive:
            for fn, expected in body.items():
                dest = folder / fn
                require(folder in dest.resolve().parents and archive.read(fn) == expected, "Unexpected file")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(expected)

        def trial(value, success, message):
            result = subprocess.run([os.environ["COMSPEC"], "/d", "/v:off", "/c", "TRY-A2N.cmd"],
                input=(value + "\r\n \r\n").encode(), cwd=folder, capture_output=True, timeout=120)
            require((result.returncode == 0) == success and message in result.stdout + result.stderr,
                    "Unexpected offline trial result")

        for qty, who, cents in (("", "A", 5700), ("100", "B", 8800), ("201", "A", 18450)):
            message = f"{qty or '51'} units    {who}    CNY {cents/100:.2f}"
            trial(qty, True, message.encode())
        for wrong in ("0", "10001", "1.5", "2 & echo invalid"):
            trial(wrong, False, b"Enter a whole number")

        # Use the extracted executable and example, on an unused loopback port.
        import importlib.util
        from http.server import ThreadingHTTPServer
        import threading
        for name in ("text_inspector", "table_markdown"):
            example = folder / "examples" / name
            module = importlib.util.spec_from_file_location(name, example / "agent.py")
            agent = importlib.util.module_from_spec(module)
            module.loader.exec_module(agent)

            class Observed(agent.Handler):
                requests_seen = 0

                def do_POST(self):
                    type(self).requests_seen += 1
                    super().do_POST()

            with ThreadingHTTPServer(("127.0.0.1", 0), Observed) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    for execute in (False, True):
                        report = folder / f"{name}-{int(execute)}.json"
                        subprocess.run([str(folder / "A2N.exe"), "check-provider",
                            "--case", str(example / "check.json"),
                            "--endpoint", f"http://127.0.0.1:{server.server_port}/invoke",
                            "--report", str(report), *(["--execute"] if execute else [])],
                            cwd=folder, check=True, timeout=120)
                        result = json.loads(report.read_bytes())
                        require(result["ok"] and result["executions"] == int(execute)
                                and Observed.requests_seen == int(execute), "Unexpected upstream executions")
                    require(result["expected_matched"] and result["verified_delivery"]
                            and result["replay_reused"] and result["public_samples"] == 1
                            and result["settlement"] == "NOT_REQUIRED" and result["commission_minor"] == 0,
                            "Invalid provider check")
                finally:
                    server.shutdown()
                    thread.join(10)
        (folder / "A2N.exe").write_bytes(b"fixture")
        trial("51", False, b"A2N.exe has changed")
        print(json.dumps({"ok": True, "file_count": len(body), "sha256": sha(output.read_bytes()),
                          "quantities": [51, 100, 201], "provider_executions": {"text_inspector": 1, "table_markdown": 1},
                          "tampered_executable_blocked": True}))


if __name__ == "__main__":
    test_build()
    if sys.argv[1:] != ["--unit"]:
        test_windows()
