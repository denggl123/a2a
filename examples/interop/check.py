"""Use the published Python SDKs to serve real A2A and MCP tools over HTTP.

The servers and A2N nodes bind only to ephemeral loopback ports. No external
service is registered, no wallets are loaded and all node data is temporary.
"""
import argparse
import base64
from contextlib import contextmanager, ExitStack
from importlib.metadata import version
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from unittest.mock import patch

from a2a import types
from a2a.server.agent_execution import AgentExecutor
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
import uvicorn

from a2n_node.daemon import Daemon
from a2n_node.protection import EnvironmentProtector
from a2n_node.provider_check import check as check_provider
from a2n_sdk.upstream import A2AV1Upstream
from a2n_sdk.a2a_v1 import select_interface
from a2n_sdk.client import NodeClient
from a2n_sdk.mcp import MCPClient
from a2n_sdk.ports import CallRequest


def require(check, reason):
    if not check:
        raise RuntimeError(reason)


class WordCount(AgentExecutor):
    def __init__(self):
        self.calls = 0

    async def execute(self, context, event_queue):
        self.calls += 1
        words = context.get_user_input().split()
        await event_queue.enqueue_event(types.Message(
            message_id=uuid.uuid4().hex, role=types.Role.ROLE_AGENT,
            parts=[types.Part(text=f"{len(words)} words")]))

    async def cancel(self, context, event_queue):
        raise NotImplementedError("Word counts return a message immediately")


def word_card(base, protocol_version, tenant=""):
    return types.AgentCard(
        name="Word counter", version="1", description="Count whitespace-separated words",
        supported_interfaces=[types.AgentInterface(url=base + "/rpc", protocol_binding="JSONRPC",
                                                   protocol_version=protocol_version, tenant=tenant)],
        capabilities=types.AgentCapabilities(),
        default_input_modes=["text/plain"], default_output_modes=["text/plain"],
        skills=[types.AgentSkill(id="count", name="Count words", description="Count words", tags=["text"])])


def a2a_server(base, executor, protocol_version):
    card = word_card(base, protocol_version)
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    return Starlette(routes=[*create_agent_card_routes(card),
                             *create_jsonrpc_routes(handler, "/rpc", enable_v0_3_compat=protocol_version == "0.3")])


class TaskHandler(DefaultRequestHandler):
    """Use the SDK's real JSON-RPC router to exercise a non-terminal task."""

    def __init__(self, card):
        super().__init__(agent_executor=WordCount(), task_store=InMemoryTaskStore(),
                         agent_card=card)
        self.events = []
        self.task_id = uuid.uuid4().hex
        self.pending = None

    async def on_message_send(self, params, context):
        self.events.append(("send", params.tenant))
        if params.message.parts[0].text == "wait for input":
            self.pending = uuid.uuid4().hex
            return types.Task(id=self.pending, context_id="pending-thread",
                              status=types.TaskStatus(state=types.TaskState.TASK_STATE_INPUT_REQUIRED))
        require(params.message.parts[0].text == "one two three", "Task request mismatch")
        return types.Task(id=self.task_id, context_id="thread",
                          status=types.TaskStatus(state=types.TaskState.TASK_STATE_WORKING))

    async def on_get_task(self, params, context):
        self.events.append(("get", params.tenant))
        require(params.id == self.task_id, "Polled a different task")
        return types.Task(id=params.id, context_id="thread",
                          status=types.TaskStatus(state=types.TaskState.TASK_STATE_COMPLETED),
                          artifacts=[types.Artifact(artifact_id="words", parts=[types.Part(text="3 words")])])

    async def on_cancel_task(self, params, context):
        self.events.append(("cancel", params.tenant))
        require(params.id == self.pending, "Cancelled a different task")
        self.pending = None
        return types.Task(id=params.id, context_id="pending-thread",
                          status=types.TaskStatus(state=types.TaskState.TASK_STATE_CANCELED))


def check_task_controls():
    def make_app(base):
        nonlocal handler
        card = word_card(base, "1.0", tenant="word-count")
        handler = TaskHandler(card)
        return Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, "/rpc")])
    handler = None
    with serve(make_app) as base:
        interface = select_interface(NodeClient(base).request("GET", "/.well-known/agent-card.json"))
        client = A2AV1Upstream(interface, poll_interval=0, timeout=5)
        outcome = client.invoke(CallRequest(payload="one two three"))
        require(outcome.ok and outcome.result == "3 words", f"Task retrieval failed: {outcome.error}")
        pending = client.invoke(CallRequest(payload="wait for input"))
        require(pending.state == "INPUT-REQUIRED", "A request for input must suspend polling")
        require(client.cancel_task(pending.metadata["a2a_task_id"]).state == "CANCELED"
                and handler.pending is None, "Failed to cancel pending task")
        require(handler.events == [(name, "word-count") for name in ("send", "get", "send", "cancel")],
                "Tenant mismatch or repeated request")
        return {"version": "1.0", "methods": ["SendMessage", "GetTask", "CancelTask"], "tenant": True}


def mcp_server(calls, json_response):
    server = MCPServer("Whole packs", log_level="ERROR")

    @server.tool(structured_output=True)
    def pack_count(quantity: int, pack_size: int) -> dict[str, int]:
        """Find the smallest number of whole packs for this order."""
        calls.append(quantity)
        return {"packs": (quantity + pack_size - 1) // pack_size}

    return server.streamable_http_app(json_response=json_response, stateless_http=json_response)


@contextmanager
def serve(make_app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(make_app(base), log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            end = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < end:
                time.sleep(.025)
            require(server.started, "Reference server did not start")
            yield base
        finally:
            server.should_exit = True
            thread.join(10)
            require(not thread.is_alive(), "Reference server did not stop")


def start(stack, path):
    protector = EnvironmentProtector(base64.b64encode(os.urandom(32)).decode())
    node = Daemon(path, port=0, protector=protector, beacon=False, load_payment_environment=False,
                  coord_allow_networks=["127.0.0.1/32"]).start()
    stack.callback(node.stop)
    node.management.discovery_public_base = node.runtime.local_base_url
    return NodeClient(node.runtime.local_base_url, token=node.runtime.management_token, timeout=15)


def trade(seller, buyer, protocol, service, card, endpoint, payload, expected, executions):
    seller.mount(card, endpoint, protocol=protocol, service_id=service, listed=False)
    public = seller.publish(service)["card"]
    require(public["url"].startswith(seller.base_url + "/a2a/") and endpoint not in json.dumps(public),
            "The projected card must advertise only the A2N endpoint")
    imported = buyer.import_agent(public)
    task = uuid.uuid4().hex
    offer = buyer.request("POST", "/v1/trades/quote", {"projection_id": imported["projection_id"],
        "request": {"task_id": task, "skill": card["skills"][0]["id"], "payload": payload}})
    require(executions() == 0, "Mount, preview or quote executed the tool")
    require(offer["free_reason"] == "FREE_INITIAL" and not offer["options"]
            and offer["payment_state"] == "NOT_REQUIRED", "Expected an initial free quote")
    order = {"offer_id": offer["offer_id"]}
    delivery = buyer.request("POST", "/v1/trades/free-execute", order)
    require(delivery["ok"] and delivery["metadata"].get("verified_delivery")
            and delivery["settlement"]["state"] == "NOT_REQUIRED", f"{service} signed delivery failed")
    require(delivery["result"] == expected, f"{service} unexpected output {delivery['result']!r}")
    replay = buyer.request("POST", "/v1/trades/free-execute", order)
    require(replay["result"] == expected and executions() == 1, "Duplicate tool execution")
    samples = NodeClient(seller.base_url).request("GET", "/public/v1/samples?service_id=" + service)
    require(samples["samples_total"] == samples["completed"] == 1 and task not in json.dumps(samples),
            "Public sample mismatch")
    return {"service": service, "executions": executions(), "result": delivery["result"],
            "verified_delivery": True, "public_samples": samples["samples_total"],
            "settlement": delivery["settlement"]["state"]}


@contextmanager
def everything_server(package, root):
    """Run the published, unmodified reference server. Expose only get-sum via A2N."""
    package = package.resolve()
    meta = json.loads((package / "package.json").read_text(encoding="utf-8"))
    require(meta["name"] == "@modelcontextprotocol/server-everything" and meta["version"] == "2.4.1",
            "Expected @modelcontextprotocol/server-everything@2.4.1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = sock.getsockname()
    env = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR"}}
    env.update(HOST=address[0], PORT=str(address[1]))
    child = subprocess.Popen(["node", str(package / "dist/index.js"), "streamableHttp"],
                             env=env, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    try:
        until = time.monotonic() + 15
        while True:
            require(child.poll() is None and time.monotonic() < until, "Everything server startup failed")
            try:
                with socket.create_connection(address, timeout=.5):
                    break
            except OSError:
                time.sleep(.05)
        yield f"http://{address[0]}:{address[1]}/mcp"
    finally:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def check_everything(seller, buyer, package, root):
    # Count outgoing calls without replacing any server, request or response.
    calls = []
    post = MCPClient._post

    def count(client, body):
        if body.get("method") == "tools/call":
            require(body["params"]["name"] == "get-sum", "Unexpected reference tool")
            calls.append("get-sum")
        return post(client, body)

    with everything_server(package, root) as endpoint, patch.object(MCPClient, "_post", count):
        preview = seller.request("POST", "/v1/integrations/mcp/preview", {"endpoint": endpoint})
        require(preview["executed_tools"] == 0 and not calls, "Preview executed the tool")
        card = next(t["card"] for t in preview["tools"] if t["name"] == "get-sum")
        expected = [{"type": "text", "text": "The sum of 17 and 25 is 42."}]
        result = trade(seller, buyer, "mcp", "mcp-everything", card, endpoint,
                       {"a": 17, "b": 25}, expected, lambda: len(calls))
        return {**result, "tool": "get-sum", "protocol_version": preview["protocol_version"],
                "server": "@modelcontextprotocol/server-everything@2.4.1"}


def check_own_tool(root, endpoint, case, executions):
    """Exercise the same local-only provider check shipped with the SDK."""
    path = Path(root) / "provider.json"
    path.write_text(json.dumps(case), encoding="utf-8")
    before = executions()
    require(check_provider(path, endpoint)["stage"] == "configuration_only" and executions() == before,
            "The offline check contacted an upstream")
    checked = check_provider(path, endpoint, execute=True)
    require(checked["ok"] and checked["expected_matched"] and checked["executions"] == 1
            and executions() == before + 1 and endpoint not in json.dumps(checked),
            "Provider self-check failed at " + checked["stage"])
    return checked["protocol"] + " " + checked.get("protocol_version", "HTTP")


def run(everything=None):
    results = []
    checked = []
    with tempfile.TemporaryDirectory(prefix="a2n-interop-") as root, ExitStack() as stack:
        seller, buyer = (start(stack, Path(root) / name) for name in ("seller", "buyer"))
        for protocol_version, service in (("0.3", "a2a-words"), ("1.0", "a2a-v1-words")):
            executor = WordCount()
            with serve(lambda base: a2a_server(base, executor, protocol_version)) as base:
                card = NodeClient(base).request("GET", "/.well-known/agent-card.json")
                preview = seller.request("POST", "/v1/integrations/a2a/preview", {"card": card})
                require(preview["protocol_version"] == protocol_version and preview["endpoint"] == base + "/rpc",
                        "Unexpected A2A interface")
                require(preview["executed_tools"] == 0 and not executor.calls, "Preview executed the Agent")
                result = trade(seller, buyer, "a2a", service, card, preview["endpoint"],
                               "one two three", "3 words", lambda: executor.calls)
                results.append({**result, "protocol_version": preview["protocol_version"]})
                checked.append(check_own_tool(root, preview["endpoint"], {"card": card, "protocol": "a2a",
                    "skill": "count", "payload": "one two three", "expected": "3 words"}, lambda: executor.calls))
        for use_json in (True, False):
            calls = []
            with serve(lambda _: mcp_server(calls, use_json)) as base:
                endpoint = base + "/mcp"
                preview = seller.request("POST", "/v1/integrations/mcp/preview", {"endpoint": endpoint})
                require(preview["executed_tools"] == 0 and not calls, "Preview executed the tool")
                card = next(t["card"] for t in preview["tools"] if t["name"] == "pack_count")
                service = "mcp-json" if use_json else "mcp-sse"
                result = trade(seller, buyer, "mcp", service, card, endpoint,
                               {"quantity": 51, "pack_size": 10}, {"packs": 6}, lambda: len(calls))
                results.append({**result, "protocol_version": preview["protocol_version"]})
                if use_json:
                    checked.append(check_own_tool(root, endpoint, {"protocol": "mcp", "skill": "pack_count",
                        "payload": {"quantity": 51, "pack_size": 10}, "expected": {"packs": 6}}, lambda: len(calls)))
        if everything:
            results.append(check_everything(seller, buyer, everything, root))
    return {"ok": True, "sdks": {k: version(k) for k in ("a2a-sdk", "mcp")},
            "a2a_task_controls": check_task_controls(), "checked_providers": checked, "trades": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--everything", type=Path, help="Local path to the optional npm reference server")
    print(json.dumps(run(parser.parse_args().everything), indent=2))
