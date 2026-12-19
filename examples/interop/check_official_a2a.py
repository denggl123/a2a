"""Check the upstream A2A Hello World sample without editing its code.

No A2N account, wallet, API key or public listener is required. Review the
pinned sources first. Download and execution are separate, explicit options.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from a2n_node.provider_check import check

REVISION = "81e5f1bec7f6e47ff3e48ad4c3d405479337e002"
SAMPLE = "samples/python/agents/helloworld"
FILES = {"__main__.py": "d32cadcdd9ee146258902534e70a283795051d46c89c0ca7af50bf39aee4de71",
         "agent_executor.py": "4ca9015d8a626fb141c619e6dd81027550b2d154eeeb993106c972d627e71ae6"}
ENDPOINT = "http://127.0.0.1:9999"


def download(name):
    urls = (f"https://raw.githubusercontent.com/a2aproject/a2a-samples/{REVISION}/{SAMPLE}/{name}",
            f"https://api.github.com/repos/a2aproject/a2a-samples/contents/{SAMPLE}/{name}?ref={REVISION}")
    for url in urls:
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw+json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.read(65537)
        except OSError:
            continue
    raise RuntimeError(f"Unable to download {name}. Try --source-dir with the pinned LF files.")


def load_source(destination, source_dir):
    for name, digest in FILES.items():
        if source_dir is None:
            data = download(name)
        else:
            with (source_dir / name).open("rb") as stream:
                data = stream.read(65537)
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f"Unexpected source for {name}. Expected the pinned revision with LF endings.")
        (destination / name).write_bytes(data)


def read_card(process):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with opener.open(ENDPOINT + "/.well-known/agent-card.json", timeout=1) as response:
                card = json.loads(response.read(65536))
            if card["name"] != "Hello World Agent" or card["supportedInterfaces"][0]["url"] != ENDPOINT:
                raise RuntimeError("Unexpected server on port 9999")
            return card
        except OSError:
            time.sleep(.1)
    raise RuntimeError("Sample startup failed. Install the optional reference dependencies and free port 9999.")


def run(directory):
    with socket.socket() as test:
        test.bind(("127.0.0.1", 9999))
    output = directory / "reference.log"
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR"}}
    with output.open("wb") as stream:
        process = subprocess.Popen([sys.executable, "-E", "-s", "-u", "__main__.py"], cwd=directory,
                                   env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            card = read_card(process)
            case = {"protocol": "a2a", "skill": "echo_bot", "card": card, "payload": "A2N sample",
                    "expected": "Hello, World! I have received your request (A2N sample)"}
            path = directory / "case.json"
            path.write_text(json.dumps(case), encoding="utf-8")
            preview = check(path, ENDPOINT)
            if preview["stage"] != "configuration_only" or preview["executions"] != 0:
                raise RuntimeError("Provider preview did not pass")
            report = check(path, ENDPOINT, execute=True)
            if not report["ok"] or not report["expected_matched"] or not report["verified_delivery"]:
                raise RuntimeError("A2A sample failed during " + report["stage"])
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
    calls = output.read_bytes().count(b"Result: ")
    if calls != 1 or report["public_samples"] != 1 or report["settlement"] != "NOT_REQUIRED":
        raise RuntimeError("Expected one real execution, one temporary sample and no payment")
    return {**report, "upstream_executions": calls, "sample_revision": REVISION}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-dir", type=Path, help="Local copy of the exact two upstream Python files")
    source.add_argument("--download", action="store_true", help="Download and check the pinned upstream files")
    parser.add_argument("--execute", action="store_true", help="Start the verified sample and test it once")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="a2n-official-a2a-") as tmp:
        directory = Path(tmp)
        load_source(directory, args.source_dir)
        result = run(directory) if args.execute else {"source_verified": True, "executions": 0}
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
