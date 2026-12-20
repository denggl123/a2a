"""Exercise the unpacked Linux source distribution outside the checkout."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile
import tempfile

from build_sdk_bundle import ROOT, check, release_files, source_hashes


def main():
    if not sys.platform.startswith("linux") or not __debug__:
        raise SystemExit("Run this installation check on Linux with assertions enabled")
    archive = ROOT / "artifacts/a2n-sdk-server.tar.gz"
    report = check(archive, source_hashes(release_files()))
    with tempfile.TemporaryDirectory(prefix="a2n-install-") as directory:
        root = Path(directory)
        node = root / "node"
        source = root / "source"
        with tarfile.open(archive, "r:gz") as package:
            package.extractall(source, filter="data")
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("A2N_", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"))}
        env.update(HOME=str(root), A2N_HOME=str(node), PYTHONNOUSERSITE="1",
                   PIP_DISABLE_PIP_VERSION_CHECK="1")

        def run(*cmd, expect_missing_key=False):
            result = subprocess.run(cmd, env=env, cwd=source, text=True, encoding="utf-8",
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=360)
            if expect_missing_key:
                assert result.returncode and "STORAGE_KEY_MUST_BE_INJECTED" in result.stderr, cmd
            elif result.returncode:
                raise RuntimeError(f"{cmd[0]} failed ({result.returncode}): {result.stderr[-500:]}")
            return result.stdout

        bootstrap = (sys.executable, "scripts/bootstrap.py")
        run(*bootstrap, "--launch", expect_missing_key=True)
        assert not (source / ".venv").exists()
        assert "Trial ready" in run(*bootstrap)
        run(*bootstrap, "--check", expect_missing_key=True)
        python = source / ".venv/bin/python"
        run(python, "-m", "pip", "check")
        trade = json.loads(run(source / ".venv/bin/a2n-sdk", "first-trade", "--quantity", "51"))
        table = json.loads(run(python, "examples/table_markdown/trial.py"))
        assert trade["version"] == report["version"] and trade["result"]["total_cents"] == 5700
        assert table["expected_matched"]
        for result in (trade, table):
            assert result["verified_delivery"] and result["replay_reused"]
            assert result["public_samples"] == result["executions"] == 1
            assert result["settlement"] == "NOT_REQUIRED"
        assert not node.exists(), "A trial must not create a persistent home"
        env["A2N_STORAGE_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
        run(*bootstrap, "--check")
        assert not node.exists(), "Doctor must run in a disposable home"
    print("Clean Linux source install, two free trades and persistent storage preflight passed")


if __name__ == "__main__":
    main()
