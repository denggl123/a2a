"""Compare fixed public table conversions. The optional MCP provider runs only in an offline lab."""
import argparse
from contextlib import contextmanager
import base64
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time

from a2n_node.provider_check import check
from a2n_sdk.version import __version__
if __package__:
    from .trial import serve_table
else:
    from trial import serve_table


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class CountCalls:
    """Observe JSON-RPC requests before the unmodified upstream sees them."""
    def __init__(self, app):
        self.app = app
        self.calls = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = bytearray()

        async def watch():
            msg = await receive()
            if msg["type"] == "http.request":
                body.extend(msg.get("body", b""))
                if not msg.get("more_body") and body:
                    if json.loads(body).get("method") == "tools/call":
                        self.calls += 1
            return msg

        await self.app(scope, watch, send)


@contextmanager
def serve_reference():
    import uvicorn
    from markitdown_mcp.__main__ import mcp, create_starlette_app

    app = CountCalls(create_starlette_app(mcp))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 15
            while not server.started and thread.is_alive() and time.monotonic() < until:
                time.sleep(.025)
            require(server.started, "Local MCP server not ready")
            yield url, app
        finally:
            server.should_exit = True
            thread.join(10)
            require(not thread.is_alive(), "Local MCP server failed to stop")


TABLE = "| SKU | Product | Units |\n| --- | --- | --- |\n| 001 | Pen | 10 |\n| 002 | Folder | 25 |"
TSV = "SKU\tProduct\tUnits\n001\tPen\t10\n002\tFolder\t25\n"
FIXTURES = [
    ("zh-prices", "csv", "名称,数量,价格\n文具,10,8.50\n练习本,25,22.00\n",
     "| 名称 | 数量 | 价格 |\n| --- | --- | --- |\n| 文具 | 10 | 8.50 |\n| 练习本 | 25 | 22.00 |"),
    ("literal-pipe", "csv", 'SKU,Product,Units\n001,Pen | Pencil,10\n002,"Paper, A4",25\n',
     "| SKU | Product | Units |\n| --- | --- | --- |\n| 001 | Pen \\| Pencil | 10 |\n| 002 | Paper, A4 | 25 |"),
    ("blank-line", "csv", "\nSKU,Product,Units\n001,Pen,10\n002,Folder,25\n", TABLE),
    ("tsv", "tab-separated-values", TSV, TABLE),
]


def compare(reference=False):
    versions = {"a2n": __version__}
    if reference:
        # The reference tool can read URLs and files. Only use embedded
        # fixtures in a disposable, unprivileged Linux container with no NIC.
        require(sys.platform == "linux" and {n for _, n in socket.if_nameindex()} == {"lo"}
                and not Path("/var/run/docker.sock").exists(), "Use the network-isolated lab")
        from importlib.metadata import version
        import os
        require(os.geteuid() != 0, "Use an unprivileged user")
        versions.update({p: version(p) for p in ("markitdown", "markitdown-mcp", "mcp")})
    report = {"provider": "markitdown-mcp" if reference else "table-markdown",
              "versions": versions, "cases": []}
    with tempfile.TemporaryDirectory() as where, (serve_reference() if reference else serve_table()) as (url, server):
        for name, kind, contents, expected in FIXTURES:
            if reference:
                uri = "data:text/" + kind + ";base64," + base64.b64encode(contents.encode("utf8")).decode()
                spec = {"protocol": "mcp", "skill": "convert_to_markdown",
                        "payload": {"uri": uri}, "expected": {"result": expected}}
            else:
                spec = {"protocol": "json", "skill": "table-markdown",
                        "payload": {"format": "csv" if kind == "csv" else "tsv", "text": contents},
                        "expected": {"markdown": expected}}
            case_path = Path(where) / "case.json"
            case_path.write_text(json.dumps(spec), encoding="utf-8")
            start = server.calls
            preview = check(case_path, url)
            require(preview["ok"] and preview["executions"] == 0 and server.calls == start, name + " preview")
            result = check(case_path, url, execute=True)
            require(result.get("verified_delivery") and result["replay_reused"]
                    and result["executions"] == 1 and server.calls == start + 1
                    and result["nodes"] == 3 and result["introduction_depth"] >= 1
                    and result["public_samples"] == 1 and result["sample_cap"] == 10
                    and result["settlement"] == "NOT_REQUIRED" and result["commission_minor"] == 0,
                    name + " did not complete: " + result["stage"])
            require(result["expected_matched"] == result["ok"]
                    and result["stage"] == ("complete" if result["ok"] else "output_mismatch"), "Verdict")
            require(url not in json.dumps(result) and "payload" not in result, "Report privacy")
            report["cases"].append({"id": name, "actual_tool_calls": server.calls - start, **result})
    report["matched"] = sum(row["expected_matched"] for row in report["cases"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--execute", action="store_true", required=True, help="Run the four fixed public cases")
    parser.add_argument("--reference", action="store_true", help="Also test MarkItDown in the offline lab")
    args = parser.parse_args()
    reports = [compare()]
    if args.reference:
        reports.append(compare(reference=True))
    print(json.dumps(reports, indent=2))
    # Report the independent tool's result as observed. Never require a mismatch.
    require(reports[0]["matched"] == len(FIXTURES), "Table service failed the contract")


if __name__ == "__main__":
    main()
