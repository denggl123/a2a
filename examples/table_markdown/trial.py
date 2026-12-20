"""Run one table conversion on three disposable loopback peers.

The built-in table is public. --stdin accepts one JSON payload with format
and text. No installation, saved node, external provider or wallet is used.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from http.server import HTTPServer
import json
from pathlib import Path
import sys
import threading

from a2n_node.first_trade import isolated_trade
if __package__:
    from .agent import Handler, MAX_REQUEST, SKILL, convert
else:
    from agent import Handler, MAX_REQUEST, SKILL, convert


@contextmanager
def serve_table():
    class Counting(Handler):
        calls = 0

        def do_POST(self):
            type(self).calls += 1
            super().do_POST()

    with HTTPServer(("127.0.0.1", 0), Counting) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/invoke", Counting
        finally:
            server.shutdown()
            thread.join(10)


def run(payload, *, expected=None):
    """Use the same JSON adapter and discovery as a listing on a real node."""
    card = json.loads(Path(__file__).with_name("card.json").read_bytes())
    with serve_table() as (endpoint, handler):
        def mount(seller):
            return seller.runtime.mount_http(card, endpoint, protocol="json", service_id=SKILL, timeout=10)

        result = isolated_trade(mount, SKILL, SKILL, payload)
        if handler.calls != 1 or result["executions"] != 1:
            raise RuntimeError("EXPECTED_ONE_UPSTREAM_CALL")
        if expected is not None and result["result"] != expected:
            raise RuntimeError("TABLE_MISMATCH")
        return {**result, "expected_matched": True if expected is not None else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--stdin", action="store_true", help="Read a public JSON payload from standard input")
    args = parser.parse_args()
    if args.stdin:
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            parser.error("REQUEST_SIZE")
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            parser.error("INVALID_JSON")
        try:
            # Give a useful line number before starting peers on invalid input.
            convert(payload)
        except ValueError as exc:
            parser.error(str(exc))
        result = run(payload)
    else:
        case = json.loads(Path(__file__).with_name("check.json").read_bytes())
        result = run(case["payload"], expected=case["expected"])
    print(json.dumps(result))


if __name__ == "__main__":
    main()
