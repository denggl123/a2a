"""Run a real stdio client against the optional A2N server. Never use a live home."""
import argparse
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

from mcp import Client, StdioServerParameters

from check import mcp_server, require, serve, start, trade


def connect(port=None, *, use_uv=False, script=None):
    entry = script or str(Path(__file__).with_name("a2n_mcp.py").resolve())
    args = ["run", "--script", entry] if use_uv else [entry]
    if port:
        args += ["--public-port", str(port)]
    env = {"PYTHONUTF8": "1"}
    if not use_uv and os.environ.get("PYTHONPATH"):
        env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return Client(StdioServerParameters(command="uv" if use_uv else sys.executable, args=args, env=env),
                  read_timeout_seconds=120)


async def verify(use_uv=False, script=None):
    async with connect(use_uv=use_uv, script=script) as client:
        listing = await client.list_tools()
        require([t.name for t in listing.tools] == ["a2n_first_trade"], "Unexpected default tools")
        require(set(listing.tools[0].input_schema["properties"]) == {"quantity"}, "Unexpected arguments")
        rejected = await client.call_tool("a2n_first_trade", {"quantity": -1})
        require(rejected.is_error, "Invalid quantity accepted")
        reply = await client.call_tool("a2n_first_trade", {"quantity": 51})
        data = reply.structured_content
        require(not reply.is_error and data["verified_delivery"] and data["executions"] == 1
                and data["replay_reused"] and data["result"]["total_cents"] == 5700
                and data["settlement"] == "NOT_REQUIRED" and data["public_samples"] == 1,
                "Unexpected trial result")

    with tempfile.TemporaryDirectory(prefix="a2n-stdio-") as root, ExitStack() as stack:
        seller, buyer = (start(stack, Path(root) / name) for name in ("seller", "buyer"))
        calls = []
        with serve(lambda _: mcp_server(calls, True)) as base:
            endpoint = base + "/mcp"
            preview = seller.request("POST", "/v1/integrations/mcp/preview", {"endpoint": endpoint})
            card = next(t["card"] for t in preview["tools"] if t["name"] == "pack_count")
            trade(seller, buyer, "mcp", "packs", card, endpoint,
                  {"quantity": 51, "pack_size": 10}, {"packs": 6}, lambda: len(calls))
            port = urlsplit(seller.base_url).port
            async with connect(port, use_uv=use_uv, script=script) as client:
                tools = {t.name for t in (await client.list_tools()).tools}
                require(tools == {"a2n_first_trade", "a2n_list_public", "a2n_public_sample_counts"},
                        "Unexpected opt-in tools")
                lookup = await client.call_tool("a2n_list_public", {"skill": "pack_count"})
                require(not lookup.is_error, "Public lookup failed")
                rows = lookup.structured_content["listings"]
                require(len(rows) == 1 and rows[0]["signed"] and rows[0]["local_provider"]
                        and rows[0]["service_id"] == "packs"
                        and set(rows[0]) == {"service_id", "name", "skill", "signed", "local_provider"},
                        "Expected one signed listing")
                query = {"skill": "pack_count", "service_id": "packs"}
                summary = await client.call_tool("a2n_public_sample_counts", query)
                require(not summary.is_error and summary.structured_content == {
                    "service_id": "packs", "completed": 1, "cap": 10, "samples_total": 1,
                    "historical_gap_count": 0}, "Unexpected public sample fields")
                seller.unpublish("packs")
                hidden = await client.call_tool("a2n_public_sample_counts", query)
                require(hidden.is_error, "Stale listing accepted")
                require(len(calls) == 1, "Read tools executed the provider")
    return {"ok": True, "transport": "stdio", "default_tools": 1, "opt_in_read_tools": 2,
            "trial_total_cents": 5700, "sample_count": 1, "additional_executions": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uv", action="store_true", help="Use the isolated script dependencies")
    parser.add_argument("--script", help="Path to a reviewed local copy of the script")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(verify(args.uv, args.script))))
