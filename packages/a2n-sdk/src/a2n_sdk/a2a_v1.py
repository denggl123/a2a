"""Seller-side A2A interface negotiation and JSON-RPC 1.0 translation.

The local gateway and signed node transport keep their own wire format.  No
network call is made while inspecting a card, and a sent request is never
retried using a different protocol version or a different interface.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any
from urllib.parse import urlsplit

from .ports import CallResponse


@dataclass(frozen=True)
class Interface:
    endpoint: str
    version: str
    tenant: str = ""

    def preview(self) -> dict:
        return {"endpoint": self.endpoint, "protocol": "a2a",
                "protocol_version": self.version, "protocol_binding": "JSONRPC",
                "tenant_configured": bool(self.tenant), "executed_tools": 0}


class UnsupportedInterface(ValueError):
    """An old saved card can be retained as a disabled mount."""


def _version(value: Any) -> str:
    match = re.fullmatch(r"(0\.3|1\.0)(?:\.\d+)?", value) if isinstance(value, str) else None
    return match[1] if match else ""


def _valid_url(url: Any) -> bool:
    if (not isinstance(url, str) or not url.startswith(("https://", "http://"))
            or "\\" in url or "#" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url)):
        return False
    try:
        parts = urlsplit(url)
        return bool(parts.hostname and parts.username is None and parts.port != 0)
    except ValueError:
        return False


def select_interface(card: dict, endpoint: str = "") -> Interface:
    """Choose the first supported interface in card order, optionally pinned by URL."""
    if not isinstance(card, dict) or not isinstance(endpoint, str):
        raise ValueError("A2A_CARD_INVALID: 请提供有效的 A2A 卡片和地址")
    if "supportedInterfaces" not in card:
        # Legacy cards can be behind a user-selected proxy. 'version' is the
        # agent release, not its wire protocol version.
        url = endpoint or card.get("url")
        version = _version(card.get("protocolVersion", "0.3"))
        if _valid_url(url) and version and card.get("preferredTransport", "JSONRPC") == "JSONRPC":
            return Interface(url, version)
    elif isinstance(card["supportedInterfaces"], list):
        for entry in card["supportedInterfaces"]:
            if not isinstance(entry, dict) or entry.get("protocolBinding") != "JSONRPC":
                continue
            url = entry.get("url")
            if not _valid_url(url) or (endpoint and url != endpoint):
                continue
            version = _version(entry.get("protocolVersion"))
            tenant = entry.get("tenant", "")
            if version and isinstance(tenant, str) and (not tenant or version == "1.0"):
                return Interface(url, version, tenant)
    raise UnsupportedInterface("A2A_INTERFACE_UNSUPPORTED: 请选择卡片中支持的 A2A JSON-RPC 地址与版本")


_METHODS = {"message/send": "SendMessage", "tasks/get": "GetTask", "tasks/cancel": "CancelTask"}
_STATES = {"TASK_STATE_" + s.upper().replace("-", "_"): s for s in (
    "submitted", "working", "input-required", "auth-required",
    "completed", "failed", "rejected", "canceled")}


def _parts(items: list) -> list:
    if not isinstance(items, list) or not items:
        raise ValueError
    parts = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError
        kinds = {"text", "data", "file", "raw", "url"} & item.keys()
        if len(kinds) != 1 or not kinds <= {"text", "data"}:
            raise ValueError
        key = kinds.pop()
        if item.get("kind", key) != key or (key == "text" and not isinstance(item[key], str)):
            raise ValueError
        parts.append({key: item[key]})
    return parts


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError
    return value


def _send_params(params: dict) -> dict:
    source = params["message"]
    if not isinstance(source, dict) or source.get("role", "user") not in ("user", "ROLE_USER"):
        raise ValueError
    metadata = params["metadata"]
    message = {"messageId": _identifier(source.get("messageId", "msg_" + metadata["a2nTaskId"])),
               "role": "ROLE_USER", "parts": _parts(source["parts"])}
    context = params.get("contextId") or source.get("contextId")
    if context:
        message["contextId"] = _identifier(context)
    if source.get("taskId"):
        message["taskId"] = _identifier(source["taskId"])
    return {"message": message,
            "metadata": {key: metadata[key] for key in ("skill", "a2nTaskId")}}


def _task(value: dict, requested_id: str | None) -> dict:
    task_id = _identifier(value["id"])
    if requested_id and task_id != requested_id:
        raise ValueError
    state = _STATES[value["status"]["state"]]
    result = {"kind": "task", "id": task_id, "status": {"state": state}}
    if value.get("contextId"):
        result["contextId"] = _identifier(value["contextId"])
    if "artifacts" in value:
        if not isinstance(value["artifacts"], list):
            raise ValueError
        result["artifacts"] = [{"parts": _parts(a["parts"])} for a in value["artifacts"]]
    if "message" in value["status"]:
        result["status"]["message"] = {"parts": _parts(value["status"]["message"]["parts"])}
    return result


def prepare_rpc(rpc: dict, headers: dict, tenant: str) -> tuple[dict, dict]:
    method = _METHODS[rpc["method"]]
    params = (_send_params(rpc["params"]) if method == "SendMessage"
              else {"id": _identifier(rpc["params"]["id"])})
    if tenant:
        params["tenant"] = tenant
    headers = {k: v for k, v in headers.items() if k.lower() not in ("a2a-version", "accept")}
    headers.update({"A2A-Version": "1.0", "Accept": "application/json"})
    return {**rpc, "method": method, "params": params}, headers


def decode_rpc(rpc: dict, out: Any) -> dict | CallResponse:
    try:
        if (not isinstance(out, dict) or out.get("jsonrpc") != "2.0"
                or out.get("id") != rpc["id"] or ("result" in out) == ("error" in out)):
            raise ValueError
        if "error" in out:
            error = out["error"]
            if not isinstance(error["code"], int) or not isinstance(error["message"], str):
                raise ValueError
            return CallResponse.failure({"code": error["code"], "message": error["message"]},
                                        metadata={"stage": "upstream"})
        result = out["result"]
        if rpc["method"] == "SendMessage":
            if not isinstance(result, dict) or ("task" in result) == ("message" in result):
                raise ValueError
            if "message" in result:
                message = result["message"]
                if message["role"] != "ROLE_AGENT":
                    raise ValueError
                return {"kind": "message", "messageId": _identifier(message["messageId"]),
                        "parts": _parts(message["parts"])}
            result = result["task"]
        return _task(result, rpc["params"].get("id"))
    except (KeyError, TypeError, ValueError):
        # A malformed response can still follow a successful remote execution.
        return CallResponse.failure(
            "无法确认 A2A 1.0 返回的消息或任务", state="DELIVERY_UNKNOWN",
            metadata={"stage": "upstream", "rpc_method": rpc["method"],
                      "remote_effect_unknown": True, "remote_terminal": False,
                      "replay_safe": False, "same_task_replay": "returns_recorded_outcome"})
