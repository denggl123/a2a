"""真实 Agent 接入层：本地函数、本地 HTTP 与远程 A2A 统一成一个端口。"""
from __future__ import annotations

import copy
import errno
from dataclasses import dataclass, field
import json
import threading
import socket
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from . import a2a_v1
from .ports import CallRequest, CallResponse, UpstreamPort


def network_failure(exc: Exception) -> CallResponse:
    """Only a proven pre-connect failure is safe to retry on another route."""
    cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(cause, (TimeoutError, socket.timeout)):
        state = "TIMEOUT"
    elif isinstance(cause, socket.gaierror) or (
        isinstance(cause, OSError) and cause.errno in {
            errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH, 10061, 10051, 10065
        }
    ):
        state = "UNREACHABLE"
    else:
        state = "DELIVERY_UNKNOWN"
    metadata = {"stage": "transport"}
    if state in {"TIMEOUT", "DELIVERY_UNKNOWN"}:
        metadata.update({
            "remote_effect_unknown": True,
            "replay_safe": False,
            "same_task_replay": "returns_recorded_outcome",
        })
    return CallResponse.failure(f"{type(exc).__name__}: {exc}", state=state,
                                metadata=metadata)


class _ExplicitEndpoint(urllib.request.HTTPRedirectHandler):
    """Keep request headers and credentials on the chosen endpoint."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(url: str, use_system_proxy: bool):
    if use_system_proxy and not url.startswith(("http://127.0.0.1", "http://localhost")):
        return urllib.request.build_opener(_ExplicitEndpoint())
    return urllib.request.build_opener(_ExplicitEndpoint(), urllib.request.ProxyHandler({}))


def _http_json(url: str, body: dict, headers: dict[str, str], timeout: float,
               use_system_proxy: bool) -> tuple[int, Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=raw, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    req.add_header("Accept", "text/event-stream, application/x-ndjson, application/json")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with _opener(url, use_system_proxy).open(req, timeout=timeout) as resp:
            kind=resp.headers.get("Content-Type","").split(";")[0]
            if kind in {"text/event-stream","application/x-ndjson"}:
                from .progress import emit
                last=None;total=0;started=time.monotonic()
                while True:
                    line=resp.readline(1024**2+1)
                    if not line:break
                    total+=len(line)
                    if total>16*1024**2 or len(line)>1024**2 or time.monotonic()-started>timeout:raise TimeoutError("STREAM_LIMIT_OR_DEADLINE")
                    line=line.decode('utf-8').strip()
                    if kind=="text/event-stream":
                        if not line.startswith('data:'):continue
                        line=line[5:].strip()
                    if not line or line=='[DONE]':continue
                    frame=json.loads(line)
                    if not isinstance(frame,dict):raise ValueError("INVALID_STREAM_FRAME")
                    result=frame.get('result')
                    if frame.get('event')=='progress' or 'delta' in frame:emit(frame.get('delta',''));continue
                    if isinstance(result,dict) and result.get('kind')=='artifact-update':
                        for part in result.get('artifact',{}).get('parts',[]):emit(part.get('text',''))
                        continue
                    if isinstance(result,dict) and result.get('kind')=='status-update':
                        if result.get('final') and result.get('status',{}).get('state') in {'failed','canceled','rejected'}:
                            last={'jsonrpc':'2.0','id':frame.get('id'),'result':{'kind':'task','id':result.get('taskId'),'status':result['status']}}
                        continue
                    last=frame.get('data') if frame.get('event')=='result' else frame
                    if frame.get('event')=='result' and frame.get('status',200)>=400:return frame['status'],last
                if last is None:raise ConnectionError("STREAM_ENDED_WITHOUT_FINAL_RESULT")
                return resp.status,last
            text = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(text or "null")
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            exc.close()
            raise ConnectionError("UPSTREAM_REDIRECT_REQUIRES_EXPLICIT_ENDPOINT") from None
        text = exc.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(text or "null")
        except ValueError:
            detail = text[:500]
        return exc.code, detail


class CallableUpstream:
    """把已有 Python Agent/工作流挂进节点。"""

    def __init__(self, handler: Callable[[Any], Any], *, pass_request: bool = False) -> None:
        self.handler = handler
        self.pass_request = pass_request

    def invoke(self, request: CallRequest) -> CallResponse:
        try:
            result = self.handler(request if self.pass_request else request.payload)
            if isinstance(result, CallResponse):
                return result
            return CallResponse.success(result)
        except Exception as exc:
            return CallResponse.failure(f"{type(exc).__name__}: {exc}",
                                        metadata={"stage": "upstream"})


class HttpJsonUpstream:
    """转发给普通 JSON Agent；可用于本机、局域网或远程服务。"""

    def __init__(self, endpoint: str, *, headers: dict[str, str] | None = None,
                 header_provider: Callable[[], dict[str, str]] | None = None,
                 timeout: float = 60.0, use_system_proxy: bool = True) -> None:
        if not endpoint.startswith(("http://", "https://")):
            raise ValueError("UPSTREAM_URL_INVALID: 上游地址必须是 http:// 或 https://")
        self.endpoint = endpoint
        self._headers = dict(headers or {})
        self._header_provider = header_provider
        self.timeout = timeout
        self.use_system_proxy = use_system_proxy

    def invoke(self, request: CallRequest) -> CallResponse:
        headers = dict(self._headers)
        if self._header_provider:
            headers.update(self._header_provider())
        body = {
            "task_id": request.task_id,
            "skill": request.skill,
            "payload": request.payload,
            "message": request.message,
            "context_id": request.context_id,
            "metadata": request.metadata,
        }
        try:
            status, out = _http_json(self.endpoint, body, headers, self.timeout,
                                     self.use_system_proxy)
        except Exception as exc:
            return network_failure(exc)
        if status >= 400:
            metadata = {"stage": "upstream", "status": status}
            if status == 408 or status >= 500:
                metadata.update({"remote_effect_unknown": True,
                                 "remote_terminal": False,
                                 "replay_safe": False,
                                 "same_task_replay": "returns_recorded_outcome"})
                return CallResponse.failure(out, state="DELIVERY_UNKNOWN",
                                            metadata=metadata)
            return CallResponse.failure(out, metadata=metadata)
        if isinstance(out, dict) and out.get("ok") is False:
            return CallResponse.failure(out.get("error") or out,
                                        state=str(out.get("state") or "FAILED"),
                                        usage=out.get("usage") or {})
        if isinstance(out, dict) and "result" in out:
            return CallResponse.success(out.get("result"),
                                        state=str(out.get("state") or "COMPLETED"),
                                        usage=out.get("usage") or {},
                                        receipt=out.get("receipt"),
                                        metadata={"upstream_status": status})
        return CallResponse.success(out, metadata={"upstream_status": status})


def _artifact_result(task: dict) -> Any:
    artifacts = task.get("artifacts") or []
    if not artifacts:
        return task.get("result")
    values = []
    for artifact in artifacts:
        for part in artifact.get("parts") or []:
            if "data" in part:
                values.append(part["data"])
            elif "text" in part:
                values.append(part["text"])
    if len(values) == 1:
        return values[0]
    return values


def a2a_message(request: CallRequest) -> dict:
    """One canonical construction shared by A2A wire and signed peer input."""
    from .messages import canonical_message
    return canonical_message(request)


class A2AUpstream:
    """调用任意远程 A2A JSON-RPC Agent。"""

    def __init__(self, endpoint: str, *, headers: dict[str, str] | None = None,
                 header_provider: Callable[[], dict[str, str]] | None = None,
                 timeout: float = 60.0, poll_interval: float = 0.5,
                 use_system_proxy: bool = True,
                 control_signer: Callable[[str, str], dict] | None = None) -> None:
        if not endpoint.startswith(("http://", "https://")):
            raise ValueError("A2A_URL_INVALID: A2A 地址必须是 http:// 或 https://")
        if timeout <= 0:
            raise ValueError("A2A_TIMEOUT_INVALID: A2A 超时必须大于 0")
        if poll_interval < 0:
            raise ValueError("A2A_POLL_INTERVAL_INVALID: A2A 轮询间隔不能小于 0")
        self.endpoint = endpoint.rstrip("/")
        self._headers = dict(headers or {})
        self._header_provider = header_provider
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.use_system_proxy = use_system_proxy
        self.control_signer = control_signer

    def _current_headers(self) -> dict[str, str]:
        headers = dict(self._headers)
        if self._header_provider:
            headers.update(self._header_provider())
        return headers

    def invoke(self, request: CallRequest) -> CallResponse:
        deadline = time.monotonic() + self.timeout
        headers = self._current_headers()
        message = a2a_message(request)
        params: dict[str, Any] = {
            "message": message,
            "metadata": {**request.metadata, "skill": request.skill,
                         "a2nTaskId": request.task_id},
        }
        if request.context_id:
            params["contextId"] = request.context_id
        rpc = {"jsonrpc": "2.0", "id": request.task_id,
               "method": "message/send", "params": params}
        response = self._request(rpc, headers, deadline)
        if isinstance(response, CallResponse):
            return response
        task = response
        if task.get("kind") == "message" or ("parts" in task and "status" not in task):
            return CallResponse.success(_artifact_result({"artifacts": [task]}))

        remote_id = str(task.get("id") or "")
        remote_context = str(task.get("contextId") or request.context_id or "")
        state = self._state(task)
        # A peer may have stopped waiting without a delivery verdict. Further
        # reads must be explicit, using the same remote id and no second send.
        stop_polling = {"completed", "failed", "rejected", "canceled", "cancelled",
                        "delivery_unknown"}
        caller_action = {"input-required", "auth-required"}
        if state not in stop_polling | caller_action:
            if not remote_id:
                return CallResponse.failure(
                    "A2A 非终态任务缺少 id，无法继续查询", state="PROTOCOL_ERROR",
                    metadata={"a2a_task": task})
            sequence = 0
            while state not in stop_polling | caller_action:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return self._poll_timeout(task, remote_id, remote_context)
                if self.poll_interval:
                    time.sleep(min(self.poll_interval, remaining))
                if time.monotonic() >= deadline:
                    return self._poll_timeout(task, remote_id, remote_context)
                sequence += 1
                poll = {
                    "jsonrpc": "2.0",
                    "id": f"{request.task_id}:get:{sequence}",
                    "method": "tasks/get",
                    "params": {"id": remote_id},
                }
                if self.control_signer:
                    poll["params"]["a2nPeerControl"] = self.control_signer(
                        "tasks/get", remote_id)
                response = self._request(poll, headers, deadline)
                if isinstance(response, CallResponse):
                    response = self._query_failure(response, "tasks/get")
                    response.metadata = dict(response.metadata)
                    response.metadata.setdefault("a2a_task", task)
                    response.metadata.setdefault("a2a_task_id", remote_id)
                    response.metadata.setdefault("a2a_context_id", remote_context)
                    if response.state in {"TIMEOUT", "DELIVERY_UNKNOWN"}:
                        response.metadata.setdefault("remote_terminal", False)
                        response.metadata.setdefault(
                            "resume_hint",
                            "仅用 a2a_task_id 调用 tasks/get；不要重发 message/send")
                    return response
                if response.get("kind") == "message":
                    return CallResponse.failure(
                        "A2A tasks/get 返回了消息而不是任务", state="PROTOCOL_ERROR")
                new_id = str(response.get("id") or remote_id)
                if new_id != remote_id:
                    return CallResponse.failure(
                        "A2A tasks/get 返回了不同的任务 id", state="PROTOCOL_ERROR",
                        metadata={"expected_task_id": remote_id, "a2a_task": response})
                response.setdefault("id", remote_id)
                if remote_context:
                    response.setdefault("contextId", remote_context)
                elif response.get("contextId"):
                    remote_context = str(response["contextId"])
                task = response
                state = self._state(task)

        return self._task_response(task, remote_id, remote_context)

    def get_task(self, remote_task_id: str, *, context_id: str = "",
                 timeout: float | None = None) -> CallResponse:
        """Read one remote task without resending ``message/send``."""
        return self._control("tasks/get", remote_task_id, context_id=context_id,
                             timeout=timeout)

    def cancel_task(self, remote_task_id: str, *, context_id: str = "",
                    timeout: float | None = None) -> CallResponse:
        """Ask the remote A2A server to cancel its existing task."""
        return self._control("tasks/cancel", remote_task_id, context_id=context_id,
                             timeout=timeout)

    def _control(self, method: str, remote_task_id: str, *, context_id: str,
                 timeout: float | None) -> CallResponse:
        if not remote_task_id:
            return CallResponse.failure("远端任务标识不能为空", state="PROTOCOL_ERROR")
        budget = self.timeout if timeout is None else timeout
        if budget <= 0:
            return CallResponse.failure("A2A 任务控制超时必须大于 0",
                                        state="PROTOCOL_ERROR")
        deadline = time.monotonic() + min(self.timeout, budget)
        rpc = {"jsonrpc": "2.0", "id": f"control:{method}:{remote_task_id}",
               "method": method, "params": {"id": remote_task_id}}
        if self.control_signer:
            rpc["params"]["a2nPeerControl"] = self.control_signer(
                method, remote_task_id)
        response = self._request(rpc, self._current_headers(), deadline)
        if isinstance(response, CallResponse):
            response = self._query_failure(response, method)
            response.metadata = {
                **response.metadata,
                "a2a_task_id": remote_task_id,
                "a2a_context_id": context_id,
                "rpc_method": method,
            }
            return response
        returned_id = str(response.get("id") or remote_task_id)
        if returned_id != remote_task_id:
            return self._query_failure(CallResponse.failure(
                "A2A 任务控制返回了不同的任务 id", state="PROTOCOL_ERROR",
                metadata={"expected_task_id": remote_task_id,
                          "a2a_task": response, "rpc_method": method}), method)
        if self._state(response) not in {"submitted", "working", "input-required", "auth-required", "delivery_unknown",
                                       "completed", "failed", "rejected", "canceled", "cancelled"}:
            return self._query_failure(CallResponse.failure(
                "A2A 任务控制没有返回有效的任务状态", state="PROTOCOL_ERROR",
                metadata={"a2a_task_id": remote_task_id, "rpc_method": method}), method)
        response.setdefault("id", remote_task_id)
        remote_context = str(response.get("contextId") or context_id or "")
        if remote_context:
            response.setdefault("contextId", remote_context)
        result = self._task_response(response, remote_task_id, remote_context)
        result.metadata["rpc_method"] = method
        return result

    @staticmethod
    def _query_failure(response, method):
        if method == "tasks/get" and not response.ok:
            response.state = "DELIVERY_UNKNOWN"
            response.metadata = {**response.metadata, "rpc_method": method,
                "remote_query_failed": True, "remote_effect_unknown": True,
                "remote_terminal": False, "replay_safe": False,
                "same_task_replay": "returns_recorded_outcome"}
        return response

    @classmethod
    def _task_response(cls, task: dict, remote_id: str,
                       remote_context: str) -> CallResponse:
        state = cls._state(task)
        receipt = (task.get("metadata") or {}).get("a2nReceipt")
        witness_offer = (task.get("metadata") or {}).get("a2nWitnessOffer")
        metadata = {"a2a_task": task, "a2a_task_id": remote_id,
                    "a2a_context_id": remote_context,
                    "remote_terminal": state in {
                        "completed", "failed", "rejected", "canceled", "cancelled"}}
        if state == "delivery_unknown":
            metadata.update({"remote_effect_unknown": True, "replay_safe": False,
                             "same_task_replay": "returns_recorded_outcome"})
            return CallResponse.failure(task.get("error") or "DELIVERY_UNKNOWN",
                                        state="DELIVERY_UNKNOWN", metadata=metadata)
        if witness_offer is not None:
            metadata["witness_offer"] = witness_offer
        anchor = (task.get("metadata") or {}).get("a2nPublicTradeAnchor")
        if anchor is not None:
            metadata["public_trade_anchor"] = anchor
        contract = (task.get("metadata") or {}).get("a2nAdmissionContract")
        if contract is not None:
            metadata["admission_contract"] = contract
        points_delivery = (task.get("metadata") or {}).get("a2nPointsDelivery")
        if points_delivery is not None:
            metadata["points_delivery"] = points_delivery
        if state in {"failed", "rejected", "canceled", "cancelled"}:
            normalized = "CANCELED" if state in {"canceled", "cancelled"} else state.upper()
            return CallResponse.failure(task.get("error") or task,
                                        state=normalized, result=_artifact_result(task),
                                        receipt=receipt, metadata=metadata)
        return CallResponse.success(_artifact_result(task), state=state.upper(),
                                    receipt=receipt, metadata=metadata)

    @staticmethod
    def _state(task: dict) -> str:
        state = str(((task.get("status") or {}).get("state") or task.get("state")
                     or "unknown")).lower()
        # Older peers encoded timeouts and interruptions as 'failed'. Allow
        # their explicit uncertainty marker, never a generic failure or an
        # unqualified A2A 'unknown' (which can still progress through polling).
        meta = task.get("metadata")
        if (state in {"unknown", "failed"} and isinstance(meta, dict)
                and meta.get("a2nState") in ("DELIVERY_UNKNOWN", "TIMEOUT", "INTERRUPTED")
                and meta.get("remote_terminal") is not True
                and (state == "unknown" or meta.get("remote_effect_unknown") is True)):
            return "delivery_unknown"
        return state

    @staticmethod
    def _poll_timeout(task: dict, remote_id: str, remote_context: str) -> CallResponse:
        return CallResponse.failure(
            "A2A 远端任务在本次调用期限内没有完成", state="TIMEOUT",
            metadata={"stage": "tasks/get", "a2a_task": task,
                      "a2a_task_id": remote_id, "a2a_context_id": remote_context,
                      "remote_effect_unknown": True, "remote_terminal": False,
                      "replay_safe": False,
                      "same_task_replay": "returns_recorded_outcome",
                      "resume_hint": "仅用 a2a_task_id 调用 tasks/get；不要重发 message/send"})

    def _request(self, rpc: dict, headers: dict[str, str], deadline: float) \
            -> dict | CallResponse:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return CallResponse.failure("A2A 调用超时", state="TIMEOUT",
                                        metadata={
                                            "stage": "transport",
                                            "remote_effect_unknown": True,
                                            "replay_safe": False,
                                            "same_task_replay": "returns_recorded_outcome",
                                        })
        try:
            status, out = _http_json(self.endpoint, rpc, headers, remaining,
                                     self.use_system_proxy)
        except Exception as exc:
            return network_failure(exc)
        if status >= 400:
            metadata = {"stage": "upstream", "status": status,
                        "rpc_method": rpc.get("method")}
            if status == 408 or status >= 500:
                metadata.update({"remote_effect_unknown": True,
                                 "remote_terminal": False,
                                 "replay_safe": False,
                                 "same_task_replay": "returns_recorded_outcome"})
                return CallResponse.failure(out, state="DELIVERY_UNKNOWN",
                                            metadata=metadata)
            return CallResponse.failure(out, metadata=metadata)
        return self._decode_rpc(rpc, out)

    def _decode_rpc(self, rpc: dict, out: Any) -> dict | CallResponse:
        if not isinstance(out, dict):
            return CallResponse.failure("A2A 上游没有返回 JSON 对象")
        if out.get("error"):
            return CallResponse.failure(out["error"], metadata={"stage": "upstream"})
        task = out.get("result") or {}
        if not isinstance(task, dict):
            return CallResponse.failure("A2A 返回了无效的任务", state="PROTOCOL_ERROR")
        return task


class A2AV1Upstream(A2AUpstream):
    """Translate only the wire boundary. Reuse polling, timeout and task controls."""

    def __init__(self, interface: a2a_v1.Interface, **kwargs: Any) -> None:
        super().__init__(interface.endpoint, **kwargs)
        self.endpoint = interface.endpoint
        self.tenant = interface.tenant

    def _request(self, rpc, headers, deadline):
        try:
            wire, headers = a2a_v1.prepare_rpc(rpc, headers, self.tenant)
        except (KeyError, TypeError, ValueError):
            return CallResponse.failure("A2A 1.0 仅支持用户的文本或结构化数据消息",
                                        state="PROTOCOL_ERROR", metadata={"stage": "input"})
        return super()._request(wire, headers, deadline)

    def _decode_rpc(self, rpc, out):
        return a2a_v1.decode_rpc(rpc, out)


@dataclass(slots=True)
class AgentBinding:
    """一个人挂在节点后面的一份供给。"""

    service_id: str
    source_card: dict[str, Any]
    upstream: UpstreamPort
    source_kind: str
    account_ref: str | None = None
    enabled: bool = True
    published_card: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class BindingTable:
    """线程安全的多 Agent 挂载表。"""

    def __init__(self) -> None:
        self._items: dict[str, AgentBinding] = {}
        self._lock = threading.RLock()

    def add(self, binding: AgentBinding) -> AgentBinding:
        if not binding.service_id:
            raise ValueError("SERVICE_ID_REQUIRED: service_id 不能为空")
        with self._lock:
            if binding.service_id in self._items:
                raise ValueError(f"SERVICE_ID_TAKEN: service_id 已存在：{binding.service_id}")
            self._items[binding.service_id] = binding
        return binding

    def get(self, service_id: str) -> AgentBinding | None:
        with self._lock:
            return self._items.get(service_id)

    def remove(self, service_id: str) -> AgentBinding | None:
        with self._lock:
            return self._items.pop(service_id, None)

    def list(self) -> list[AgentBinding]:
        with self._lock:
            return list(self._items.values())
