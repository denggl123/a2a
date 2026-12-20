"""Local application service: configuration, lifecycle and monitoring.

The HTTP adapter dispatches commands here; persistence, pairing and runtime each
retain their own interfaces. Upstream credentials never become Agent Card fields.
"""
from __future__ import annotations

import json
import threading
from urllib.parse import urlsplit

from .a2a_v1 import UnsupportedInterface, select_interface
from .disputes import DisputeBook
from .feedback import FeedbackBook
from .network import NetworkMonitor
from .projection import card_identity
from .trials import TrialBook

MAX_SAVED_SEEDS = 16
# 公开样品面（买方入口）一页上限：公开面是"看履历"，不是发现源，不能被拉爆。
PUBLIC_SAMPLES_MAX = 20


def parse_seed(address: str) -> tuple[str, int]:
    """把 `host:port` 解析成 (host, port)。IPv6 写成 `[::1]:9701`。

    控制台的「连接节点」要一次性接受两种输入（host:port 与 URL），所以这里
    只负责最严格的那一半：只认带端口的地址，绝不猜默认端口 —— 猜错端口会
    变成一个"连不上的种子"，而人只会看到"连了没反应"。
    """
    text = str(address or "").strip()
    if not text:
        raise ValueError("NODE_ADDRESS_REQUIRED: 节点地址不能为空")
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            raise ValueError(f"NODE_ADDRESS_IPV6_BRACKET: IPv6 地址缺少右方括号：{text}")
        host, rest = text[1:end].strip(), text[end + 1:]
        if not rest.startswith(":"):
            raise ValueError("NODE_ADDRESS_PORT_REQUIRED: 地址必须带端口：host:port")
        port_text = rest[1:]
    else:
        if ":" not in text:
            raise ValueError("P2P_SEED_FORMAT_INVALID: P2P 种子必须写成 host:port（例如 127.0.0.1:9701）")
        host, _, port_text = text.rpartition(":")
        host = host.strip()
    if not host:
        raise ValueError("NODE_ADDRESS_HOST_REQUIRED: 节点地址缺少主机名")
    try:
        port = int(port_text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"NODE_PORT_NOT_NUMERIC: 端口不是数字：{port_text!r}") from exc
    if not 0 < port <= 65_535:
        raise ValueError("NODE_PORT_OUT_OF_RANGE: 端口必须在 1–65535 之间")
    return host, port


class RuntimeManagement:
    def __init__(self, runtime, store, *, calls=None,
                 discovery=None, discovery_public_base: str | None = None,
                 receipt_auditor=None, witness_service=None,
                 public_directories=None, relay_service=None,
                 relay_provider=None, trials=None, feedback=None, feedback_deliver=None,
                 coordination=None, public_coordination=None, shutdown=None, selection=None,
                 task_quality=None, calibration=None):
        self.runtime, self.store = runtime, store
        self.calls = calls
        self.shutdown = shutdown
        self.discovery = discovery
        self.receipt_auditor = receipt_auditor
        self.witness_service = witness_service
        self.public_directories = public_directories
        self.relay_service = relay_service
        self.relay_provider = relay_provider
        self.coordination = coordination
        self.public_coordination = public_coordination
        self.selection = selection
        self.task_quality = task_quality
        self.calibration = calibration
        # 「这单我不认」的本机账本：只留痕与撤回，不做仲裁、不自动退钱。
        self.disputes = DisputeBook(store)
        # 试用期 + 样品账本（`docs/VISION.md` §1.2 #12）：前 N 次完成调用免费，
        # 并默认沉淀为公开履历。由 Daemon 传入同一个实例（与交付完成钩子共享）。
        self.trials = trials or TrialBook(store)
        # 双方反馈账本（R2）：一式两份、各存自己的那份；R2 不算分、不改排序。
        # 签名/验签由节点装配注入（Daemon 持有 ed25519 身份），SDK 不依赖密码学库。
        self.feedback = feedback or FeedbackBook(store)
        # 反馈补交（R2）：把本机买方反馈随收据回执再捎一次给供给方。需要网络栈
        # （a2n_node），所以由节点装配注入；SDK 自己不做 I/O 到对端。
        self.feedback_deliver = feedback_deliver
        self.discovery_public_base = (discovery_public_base or "").rstrip("/")
        if self.discovery_public_base:
            parsed = urlsplit(self.discovery_public_base)
            try:
                parsed.port
            except ValueError as exc:
                raise ValueError("P2P_ENTRY_PORT_INVALID: P2P 对外 HTTP 入口端口不合法") from exc
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or parsed.query or parsed.fragment):
                raise ValueError("P2P_ENTRY_URL_INVALID: P2P 对外 HTTP 入口必须是无账号、查询参数和片段的 http(s) URL")
        self._discovery_error = ""
        self.network = NetworkMonitor()
        self._lock = threading.RLock()
        self._maintenance_lock = threading.Lock()
        self._maintenance_closed = False
        legacy = self.store.get("node_settings", "public_service_enabled", None)
        self.public_services = {
            "discovery": True, "samples": True,
            "witness": legacy is True, "task_relay": legacy is True, "blob_cache": False}
        self.public_services.update(self.store.get("node_settings", "public_services", None) or {})
        self.public_services.update(discovery=True, samples=True)
        self.store.put("node_settings", "public_services", self.public_services)

    def restore(self) -> None:
        with self._lock:
            # Translate previous publication intent once; retain its provenance.
            with self.store.tx():
                for sid, publication in self.store.items("publications").items():
                    config = self.store.get("bindings", sid)
                    if config:
                        meta = dict(config.get("metadata") or {})
                        meta["listed"] = publication.get("state") not in {"unpublishing", "unpublished"}
                        self.store.put("bindings", sid, {**config, "metadata": meta})
                    self.store.put("migration_archive", "publication:" + sid, publication)
                    self.store.delete("publications", sid)
            pending_binding_removals = self.store.items("binding_removals")
            for sid in list(pending_binding_removals):
                if not self.store.get("bindings", sid):
                    self.store.delete("binding_removals", sid)
            for value in self.store.items("accounts").values():
                self.runtime.add_account(**value)
            for value in self.store.items("bindings").values():
                config = dict(value)
                enabled = config.pop("enabled", True)
                config.setdefault("metadata", {}).setdefault("listed", True)
                if not isinstance(config["metadata"]["listed"], bool):
                    raise ValueError("LISTED_NOT_BOOLEAN: listed 必须是布尔值")
                try:
                    item = self.runtime.mount_http(**config)
                except UnsupportedInterface as exc:
                    self.runtime.retain_unsupported_mount(config, exc)
                else:
                    item.enabled = enabled
            for value in self.store.items("projections").values():
                item = self.runtime.import_agent(**value)
                if item.target.route:
                    self.network.watch(item.projection_id, item.target.route)
            self._sync_discovery()

    @staticmethod
    def is_listed(binding):
        return bool(binding.enabled and binding.metadata.get("listed", True))

    def _sync_discovery(self) -> None:
        """Publish a fresh P2P index only when a reachable base was declared."""
        if self.relay_provider:
            self.relay_provider.request_refresh()
        if not self.discovery:
            return
        try:
            cards = []
            if self.discovery_public_base:
                cards = [self.runtime.project_binding(
                    item.service_id, public_base=self.discovery_public_base)
                    for item in self.runtime.bindings.list() if self.is_listed(item)]
            self.discovery.advertise(cards)
            self._discovery_error = ""
        except Exception as exc:
            # Local configuration remains authoritative and usable even when a
            # UDP socket/network adapter is temporarily unavailable.
            self._discovery_error = f"{type(exc).__name__}: {exc}"

    def snapshot(self) -> dict:
        discovery = self.discovery.snapshot() if self.discovery else None
        if discovery is not None:
            discovery = {**discovery, "advertise_enabled": bool(self.discovery_public_base),
                         "last_error": self._discovery_error or None}
        live = [{"service_id": b.service_id, "provider_did": self.runtime.node_did,
                 "state": "published" if b.enabled else "paused",
                 "card": self.runtime.project_binding(b.service_id,
                     public_base=self.discovery_public_base or self.runtime.local_base_url)}
                for b in self.runtime.bindings.list() if b.metadata.get("listed", True)]
        settlements = self.store.recent_settlements()
        if self.receipt_auditor:
            for row in settlements:
                if row["has_receipt"]:
                    try:
                        row["evidence_type"] = self.receipt_auditor(
                            row["scope"], row["task_id"])
                    except Exception:
                        row["evidence_type"] = "receipt_unverified"
        return {**self.runtime.snapshot(), "persistent": True,
                "product_runtime": getattr(self, "product_runtime", {"mode": "SDK_LIBRARY"}),
                "recent_calls": self.store.recent(), "network": self.network.snapshot(),
                "published": live,
                "settlements": settlements,
                "disputes": self.disputes.list(limit=50),
                "dispute_counts": self.disputes.counts(),
                "resolution_outbox": list(self.store.items("resolution_outbox").values()),
                "resolution_agreements": [{**a,"amount_minor_decimal":str(a["proposal"]["body"]["amount_minor"])}
                    for a in self.store.items("resolution_agreements").values()],
                # 双方反馈（R2）：本机写的 + 收到的，界面一个列表看全。
                "feedback": self.feedback.board(limit=50),
                "feedback_counts": self.feedback.counts(),
                "payments": getattr(self, "payments", None).capabilities() if getattr(self, "payments", None) else {"available": False},
                "risk": getattr(self, "risk", None).policy() if getattr(self, "risk", None) else None,
                "reconnect_policy": getattr(self, "reconnect", None).policy() if getattr(self, "reconnect", None) else None,
                "agent_packages": getattr(self, "packages", None).book.list() if getattr(self, "packages", None) else [],
                "workflows":list(self.store.items("workflows").values()),
                "workflow_installs":[{k:v for k,v in row.items() if k!='request'} for row in self.store.items('workflow_installs').values()],
                "maintenance":self.maintenance.status() if getattr(self,"maintenance",None) else None,
                "reviewers":self.reviewers.status() if getattr(self,"reviewers",None) else None,
                "assets": getattr(self, "assets", None).book.list() if getattr(self, "assets", None) else [],
                "upgrades": {"publishers": list(self.store.items("release_publishers").values()),
                    "pending": list(self.store.items("release_pending").values())},
                "selection": {"enabled": self.selection is not None,
                              "algorithm": self.selection.algorithm if self.selection is not None else None,
                              "projection_pending": self.store.count("projection_jobs")},
                "task_quality": {"enabled": self.task_quality is not None,
                                 "pending": sum(r["state"] == "WAITING" for r in self.store.items("task_review_plans").values())},
                "calibration": {"enabled": self.calibration is not None,
                                "models": self.store.count("calibration_models")},
                "experience": {"publications": list(self.store.items("experience_publications").values()),
                    "reputations": getattr(self, "reputation", None).list() if getattr(self, "reputation", None) else [],
                    "policy": getattr(self, "policies", None).get() if getattr(self, "policies", None) else None,
                    "metadata_mailbox": {"protocol": "a2n-metadata-mailbox/2",
                        "lease": getattr(getattr(self, "metadata_mailbox", None), "lease", None),
                        "last_error": getattr(getattr(self, "metadata_mailbox", None), "last_error", "")},
                    "asset_mailbox": {"protocol": "a2n-asset-mailbox/1",
                        "lease": getattr(getattr(self, "asset_mailbox", None), "lease", None),
                        "last_error": getattr(getattr(self, "asset_mailbox", None), "last_error", "")}},
                # 试用进度 + 样品：每个供给前 N 次完成调用免费、默认成样品（§1.2 #12）。
                "trials": self.trials.all_for(
                    [b.service_id for b in self.runtime.bindings.list()]),
                "trial_counts": self.trials.counts(),
                "public_service": {
                    "enabled": self.public_service_enabled,
                    "services": dict(self.public_services),
                    "coordination": self.public_coordination.capabilities() if self.public_coordination else None,
                    "directory_available": bool(self.discovery_public_base),
                    "directory_url": (self.discovery_public_base + "/public/v1/agents"
                                      if self.discovery_public_base else None),
                    "route_hints_available": bool(self.discovery and self.discovery_public_base),
                    "witness_available": bool(self.public_services.get("witness") and self.witness_service and self.discovery_public_base),
                    "witness_count": (self.store.count("public_witnesses")
                                      if self.witness_service else 0),
                    "relay_available": bool(self.public_services.get("task_relay") and self.relay_service and self.discovery_public_base),
                    "relay_provider": ({"node": self.relay_provider.relay_node,
                                        "registered": self.relay_provider.registered,
                                        "last_error": self.relay_provider.last_error}
                                       if self.relay_provider else None),
                },
                "discovery": discovery,
                "connections": {
                    # 种子是 host:port（我主动去连）；目录源是 URL（搜索时去问）。
                    # 两种输入的语义不同，前端不许把它们合成一个"已连接"。
                    "seeds": ([f"{h}:{p}" for h, p in self.discovery.seeds()]
                              if self.discovery
                              else [f"{h}:{p}" for h, p in self._saved_seeds()]),
                    "seeds_live": self.discovery is not None,
                    "public_nodes": (list(self.public_directories.bases)
                                     if self.public_directories else []),
                    "save_limit": MAX_SAVED_SEEDS,
                    "public_node_limit": getattr(self.public_directories, "limit", None),
                },
                "channels": {
                    "p2p": {"configured": self.discovery is not None,
                            "advertise": bool(self.discovery_public_base)},
                    "public_nodes": {"configured": bool(self.public_directories
                                                       and self.public_directories.bases),
                                     "count": len(self.public_directories.bases)
                                     if self.public_directories else 0},
                }}

    def public_directory(self, skill: str, *, limit: int = 30) -> dict:
        """Serve only signed public supply facts; never accounts or imported cards."""
        with self._lock:
            if not self.discovery_public_base:
                raise ValueError("PUBLIC_ENTRYPOINT_MISSING: 本节点尚未配置可回连的公共 HTTP 入口")
            if self.discovery:
                cards = self.discovery.directory_cards(skill, limit=limit)
            else:
                wanted = str(skill or "").strip()
                if not wanted or len(wanted) > 96:
                    raise ValueError("SKILL_ID_INVALID: 能力标识必须为 1–96 个字符")
                count = max(1, min(int(limit), 50))
                cards = [self.runtime.project_binding(
                    item.service_id, public_base=self.discovery_public_base)
                    for item in self.runtime.bindings.list()
                    if self.is_listed(item) and wanted in {
                        str(entry.get("id") or entry.get("name") or "")
                        for entry in item.source_card.get("skills") or []
                        if isinstance(entry, dict)}][:count]
            bounded, used_bytes = [], 0
            if self.relay_service and self.public_services.get("task_relay"):
                cards.extend(self.relay_service.directory_cards(
                    str(skill or "").strip(), limit=max(1, min(int(limit), 50))))
            seen = set()
            for card in cards:
                key = str(card.get("url") or "")
                if key in seen or len(bounded) >= max(1, min(int(limit), 50)):
                    continue
                size = len(json.dumps(card, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8"))
                if used_bytes + size > 2_000_000:
                    continue
                bounded.append(card)
                seen.add(key)
                used_bytes += size
            return {"skill": skill, "cards": bounded, "count": len(bounded),
                    "node_did": self.runtime.node_did}

    def public_samples(self, service_id: str, *, limit: int = 10,
                       cursor: str = "", brief: bool = False) -> dict:
        """公开只读样品面（**买方入口**）：调用前就能读到某供给真实交付过的公开样品。

        边界（与 `docs/VISION.md` §6.4 一致）：
        * **在线节点始终提供样品**，新开关与旧总开关均不能关闭；
        * **只对本节点真实供给或已有履历**发样品；下架与卸载不能隐藏已有样品；
        * **强制分页 + 条数上限 + 摘要优先**：公开面是"看履历"，不是发现源，不能被拉爆；
        * 样品本就是**已脱敏的可公开投影**（`TrialBook` 隐去了密钥/隐私并留 `redactions`）。
        """
        with self._lock:
            self._require_public_service("samples")
            sid = str(service_id or "").strip()
            if not sid:
                raise ValueError("SERVICE_ID_REQUIRED: 必须给出 service_id")
            binding = self.runtime.bindings.get(sid)
            rows = self.trials.samples(sid, limit=100)  # TrialBook 自带 100 条上限
            if not rows and (binding is None or not self.is_listed(binding)):
                raise ValueError("PUBLIC_SUPPLY_NOT_FOUND: 本节点没有这份公开供给或历史样品")
            status = self.trials.status(sid)
            start = 0
            if cursor:
                # 游标用样品的 `id`（十六进制，URL 安全）—— 别用 ISO 时间：`+00:00`
                # 里的 `+` 经 URL 解码会变空格，定位必失败。
                idx = next((i for i, r in enumerate(rows)
                            if self.trials.public_identifier(r) == str(cursor)), None)
                if idx is not None:
                    start = idx + 1
            size = max(1, min(int(limit), PUBLIC_SAMPLES_MAX))
            page = rows[start:start + size]
            has_more = bool(page) and (start + len(page)) < len(rows)

            def view(s: dict) -> dict:
                from .privacy import sample_projection, scrub_text, public_sample_media,public_sample_documents
                from .trials import summarize, _clip, _PREVIEW_MAX
                removed = list(s.get("redactions") or [])
                recovered_preview=None
                if set(removed)&{"token","tokens","token_rule"}:
                    from .trade_facts import digest as fact_digest
                    task=self.store.task(s.get("service_id",""),s.get("task_id",""))
                    original=(task or {}).get("outcome",{}).get("result")
                    uid=self.store.get("trade_fact_index",fact_digest([s.get("service_id"),s.get("task_id")]))
                    fact=self.store.get("trade_facts",uid) if uid else None
                    if original is not None and fact and fact["execution"]=="DELIVERED" and fact.get("delivery_digest")==fact_digest(original):
                        removed=[r for r in removed if r not in {"token","tokens","token_rule"}]
                        recovered_preview=original
                # 样品一律公开（用户裁决 2026-10-06）：没有"缺声明就藏起来"这一档。
                # 所有年代的样品都重新做公共投影，原记录与指纹不改写。
                # 旧版脱敏规则不覆盖新的身份和媒体字段，不能照原文本直接发出。
                out = {"id": self.trials.public_identifier(s),
                       "version": s.get("version"), "at": s.get("at"),
                       "summary": summarize(s.get("summary"), removed), "redactions": removed,
                       "source_kind": s.get("source_kind", "LEGACY_UNKNOWN"),
                       "sample_group": s.get("sample_group", "INITIAL"),
                       "slot": s.get("slot"), "quality": s.get("quality", "UNMEASURED"),
                       "free_reason": s.get("free_reason", "LEGACY_UNKNOWN")}
                if not brief:
                    preview, media = sample_projection(s.get("preview"), removed)
                    out["preview"] = _clip(preview, _PREVIEW_MAX) if preview is not None else ""
                    out["hidden_reason"] = ("媒体占位：原始文件保留在私有交付中" if media
                        else scrub_text(s.get("hidden_reason") or "", removed))
                    out["media_preview"] = public_sample_media(s.get("media_preview"))
                    out['document_previews']=public_sample_documents(s.get('document_previews'),removed)
                    if getattr(self,'assets',None):
                        additional=self.assets.public_preview(s.get('service_id'),s.get('task_id'))
                        out['media_preview']=public_sample_media([*out['media_preview'],*additional.get('media_preview',[])][:2])
                        out['document_previews']=public_sample_documents([*out['document_previews'],*additional.get('document_previews',[])][:2],removed)
                    if recovered_preview is not None:
                        value,recovered_media=sample_projection(recovered_preview,removed)
                        out["preview"]=_clip(value,_PREVIEW_MAX)
                        if recovered_media:out["hidden_reason"]="媒体占位：原始文件保留在私有交付中"
                out["redactions"] = sorted(set(removed))
                from .trade_facts import digest
                out["digest"] = digest(out)
                return out

            return {"service_id": sid, "kind": "real_delivery_samples_not_promotion",
                    "cap": status["cap"], "completed": status["completed"],
                    "historical_gap_count": status.get("historical_gap_count", 0),
                    "ended": status["ended"], "samples_total": len(rows),
                    "count": len(page), "limit": size,
                    "next_cursor": self.trials.public_identifier(page[-1]) if has_more else "",
                    "notice": status["notice"],
                    "samples": [view(s) for s in page]}

    def _search_all(self, skill: str, *, timeout: float = 2.0,
                    limit: int = 30) -> tuple[list, list, bool]:
        """把"各发现通道各查一遍再按身份去重"收成一处（`/v1/discovery/search` 与
        投影刷新共用同一套口径，不各写一份）。返回 `(results, errors, configured)`。"""
        if self.coordination:
            results, errors, snapshot = self.coordination.search(skill, timeout=timeout, limit=limit)
            self._last_search = snapshot
            return results, errors, snapshot["state"] != "ISOLATED"
        configured = False
        results: list = []
        errors: list = []
        if self.discovery:
            configured = True
            try:
                results.extend({"card": card, "source": "p2p", "headers": {}}
                               for card in self.discovery.discover(skill, timeout=timeout))
            except Exception as exc:  # noqa: BLE001 - 一个通道坏不该拖垮整次搜索
                errors.append({"source": "p2p", "error": f"{type(exc).__name__}: {exc}"})
        if self.public_directories and self.public_directories.bases:
            configured = True
            found, failures = self.public_directories.search(skill, limit=limit)
            results.extend(found)
            errors.extend(failures)
        unique = []
        seen = set()
        for item in results:
            card = item.get("card") or {}
            ext = card.get("x-a2n") or {}
            projection = ext.get("projection") or {}
            key = (str(projection.get("node_did") or ""),
                   str(projection.get("service_id") or ""))
            if not any(key):
                # Plain third-party Cards may not carry A2N projection metadata or
                # even a URL.  Do not collapse every such candidate into one identity.
                key = ("card",
                       json.dumps(card, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":")))
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
            if len(unique) >= limit:
                break
        return unique, errors, configured

    def refresh_projection(self, projection_id: str) -> dict:
        """刷新一个买方收藏：按**逻辑商品身份**找回最新卡，原地更新地址。

        旧收藏 404 的根因是卖方 service_id 曾随描述/端口漂移（已修）。这里给买方一条
        明路：拿该商品的稳定身份去各发现通道重找同一商品的**当前**卡，找到就原地更新
        本机投影（投影 id 不变，工作台 Card URL 因此不变）；找不到就**如实说找不到**，
        不假装刷新成功、也不悄悄删掉用户的收藏。
        """
        with self._lock:
            config = self.store.get("projections", projection_id)
            if not config:
                raise ValueError("PROJECTION_NOT_FOUND: 本机没有这个投影")
            stored = config.get("network_card") or {}
            wanted = card_identity(stored)
            def owner(card):
                ext = card.get("x-a2n") or {}
                return (ext.get("projection") or {}).get("node_did") or (ext.get("sovereign") or {}).get("did")
            wanted_owner = owner(stored)
            skills = [str(s.get("id")) for s in stored.get("skills") or []
                      if isinstance(s, dict) and s.get("id")]
            if not skills:
                skills = [""]
            fresh = None
            errors: list = []
            configured = False
            for skill in skills[:2]:
                results, errs, configured = self._search_all(skill, timeout=2.0, limit=40)
                errors.extend(errs)
                for item in results:
                    card = item.get("card") or {}
                    if str(card.get("url") or "") and card_identity(card) == wanted and owner(card) == wanted_owner:
                        fresh = (card, item.get("headers") or {}, item.get("routes") or [])
                        break
                if fresh:
                    break
            if fresh is None:
                reason = ("发现通道没有返回同一商品的当前卡片"
                          if configured else "本节点尚未配置任何发现通道")
                return {"projection_id": projection_id, "refreshed": False,
                        "reason": reason, "errors": errors}
            card, headers, choices = fresh
            item = self.runtime.import_agent(
                card, projection_id=projection_id, headers=headers or None,
                account_ref=config.get("account_ref"), route_choices=choices)
            self.network.watch(item.projection_id, item.target.route)
            self.store.put("projections", item.projection_id, {
                **config, "network_card": card, "target_ref": item.target.ref,
                "projection_id": item.projection_id, "headers": headers, "route_choices": choices})
            return {"projection_id": item.projection_id, "refreshed": True,
                    "unchanged": item.target.ref == config.get("target_ref"),
                    "target_ref": item.target.ref, "card": item.local_card}

    @property
    def public_service_enabled(self):
        """旧总开关只表示见证和任务中继；基础发现与样品始终开启。"""
        return any(self.public_services.get(service)
                   for service in ("witness", "task_relay"))

    @public_service_enabled.setter
    def public_service_enabled(self, enabled):
        for service in ("witness", "task_relay"):
            self.public_services[service] = bool(enabled)
        self.public_services.update(discovery=True, samples=True)

    def _require_public_service(self, service="discovery") -> None:
        if not self.public_services.get(service):
            raise PermissionError("PUBLIC_SERVICES_DISABLED: 本节点没有开放公共服务")
        # 样品请求也会经出站元数据邮箱到达；无需额外声明可回连地址。
        if service != "samples" and not self.discovery_public_base:
            raise ValueError("PUBLIC_ENTRYPOINT_MISSING: 本节点尚未配置可回连的公共 HTTP 入口")

    def public_routes(self, did: str) -> dict:
        with self._lock:
            self._require_public_service()
            if not self.discovery:
                raise ValueError("P2P_ROUTE_OBSERVE_DISABLED: 本节点未启用 P2P 路由观察")
            hints = self.discovery.route_hints(did)
            return {"did": did, "routes": hints, "count": len(hints),
                    "observer_did": self.runtime.node_did,
                    "kind": "observed-hints-not-relay"}

    def public_witness(self, claim: dict) -> dict:
        with self._lock:
            self._require_public_service("witness")
            if not self.witness_service:
                raise ValueError("PUBLIC_WITNESS_DISABLED: 本节点未启用公共见证")
            return self.witness_service.witness(claim)

    def public_witness_get(self, receipt_hash: str) -> dict | None:
        with self._lock:
            self._require_public_service("witness")
            return (self.witness_service.get(receipt_hash)
                    if self.witness_service else None)

    # ---------------- 连接节点（种子 / 目录源，落设置且可热改） ----------------

    def _saved_seeds(self) -> list[list]:
        raw = self.store.get("node_settings", "bootstrap_peers", []) or []
        out: list[list] = []
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                try:
                    out.append([str(item[0]), int(item[1])])
                except (TypeError, ValueError):
                    continue          # 坏值不放大：读不动就跳过，不让整个节点起不来
        return out

    def _saved_public_nodes(self) -> list[str]:
        raw = self.store.get("node_settings", "public_nodes", []) or []
        return [str(x) for x in raw if str(x or "").strip()]

    def saved_seeds(self) -> list[list]:
        return self._saved_seeds()

    def saved_public_nodes(self) -> list[str]:
        return self._saved_public_nodes()

    def connect_node(self, address: str) -> dict:
        """控制台「连接节点」：一次接受两种输入，各走各的语义。

        · `host:port`  → **P2P 种子**：本节点主动去认识它，连上后按直邻交换供给；
        · `http(s)://…` → **目录源**（自愿公共节点）：搜索时向它查目录。

        两条路都会落 `node_settings`，重启后照旧生效。返回值写明走的是哪一条，
        以及"是否新加 / 是否当场生效"——前端不许把"已保存"画成"已连上"。
        """
        text = str(address or "").strip()
        if not text:
            raise ValueError("NODE_ADDRESS_REQUIRED: 节点地址不能为空")
        if "://" in text:
            if self.public_directories is None:
                raise ValueError("PUBLIC_DIRECTORY_NOT_CONFIGURED: 本节点没有配置公共目录客户端")
            normalized, added = self.public_directories.add(text)
            saved = self._saved_public_nodes()
            if normalized not in saved:
                saved.append(normalized)
                self.store.put("node_settings", "public_nodes", saved)
            return {"kind": "public-node", "address": normalized, "added": added,
                    "applied": True, "persisted": True,
                    "bases": list(self.public_directories.bases),
                    "limit": getattr(self.public_directories, "limit", None),
                    "note": "已作为目录源；搜索时会向它查目录，返回的卡片仍逐张本地验签"}
        host, port = parse_seed(text)
        entry = [host, port]
        saved = self._saved_seeds()
        already_saved = entry in saved
        if not already_saved:
            if len(saved) >= MAX_SAVED_SEEDS:
                raise ValueError(f"SEED_LIMIT_EXCEEDED: 最多保存 {MAX_SAVED_SEEDS} 条种子")
            saved.append(entry)
            self.store.put("node_settings", "bootstrap_peers", saved)
        if self.discovery is None:
            return {"kind": "seed", "address": f"{host}:{port}",
                    "added": not already_saved, "applied": False, "persisted": True,
                    "seeds": [f"{h}:{p}" for h, p in self._saved_seeds()],
                    "note": "本节点未启用 P2P 发现；种子已保存，下次以 --p2p-port 启动时生效"}
        added = self.discovery.add_seed(host, port)
        return {"kind": "seed", "address": f"{host}:{port}", "added": added,
                "applied": True, "persisted": True,
                "seeds": [f"{h}:{p}" for h, p in self.discovery.seeds()],
                "note": "已加入冷启动种子并立刻握手；对方此刻不在线也会持续重试"}

    def disconnect_node(self, address: str) -> dict:
        """撤销一条连接。种子只停止重试（已建立的邻居不会被单方面踢下线）；
        目录源则从列表移除，之后不再向它查目录。"""
        text = str(address or "").strip()
        if not text:
            raise ValueError("NODE_ADDRESS_REQUIRED: 节点地址不能为空")
        if "://" in text:
            if self.public_directories is None:
                raise ValueError("PUBLIC_DIRECTORY_NOT_CONFIGURED: 本节点没有配置公共目录客户端")
            removed = self.public_directories.remove(text)
            normalized = text.rstrip("/")
            saved = [x for x in self._saved_public_nodes() if x.rstrip("/") != normalized]
            self.store.put("node_settings", "public_nodes", saved)
            return {"kind": "public-node", "address": normalized, "removed": removed,
                    "bases": list(self.public_directories.bases)}
        host, port = parse_seed(text)
        removed = (self.discovery.remove_seed(host, port)
                   if self.discovery else False)
        saved = [x for x in self._saved_seeds() if x != [host, port]]
        self.store.put("node_settings", "bootstrap_peers", saved)
        return {"kind": "seed", "address": f"{host}:{port}", "removed": removed,
                "seeds": [f"{h}:{p}" for h, p in (self.discovery.seeds()
                                                  if self.discovery else self._saved_seeds())],
                "note": "已删除种子；已经建立的邻居关系不受影响"}

    def _feedback_open(self, body: dict) -> dict:
        """开一份本方反馈。方向与对手方身份**由本机事实决定，不信客户端自报** ——
        否则等于让评价自己说"评的是谁"，伪造反馈的门就开了。"""
        scope = str(body.get("scope") or "").strip()
        task_id = str(body.get("task_id") or "").strip()
        if not scope or not task_id:
            raise ValueError("CALL_TARGET_REQUIRED: 必须指明是哪一笔（scope + task_id）")
        target = self._feedback_targets(scope, task_id)
        return self.feedback.open(
            scope=scope, task_id=task_id, direction=target["direction"],
            dimensions=body.get("dimensions"), note=body.get("note"),
            author_did=self.runtime.node_did,
            counterparty_did=target["counterparty_did"],
            provider_did=target["provider_did"],
            service_id=target["service_id"], task_state=target["task_state"])

    def _feedback_targets(self, scope: str, task_id: str) -> dict:
        """按 scope 判方向 + 解析对手方身份与任务状态。

        * scope 是本机**投影 id**（待使用）→ 买方评供给：对手方 = 投影卡上的 node_did；
        * scope 是本机**供给 service_id** → 卖方评买方：对手方 = 该笔**签名调用**里的
          caller_did；普通 A2A（无签名）拿不到对方 did 就如实留空，不猜。
        """
        row = self.store.task(scope, task_id)
        if not row:
            raise ValueError("FEEDBACK_CALL_NOT_FOUND: 本机没有这条调用记录，无法对它写反馈")
        state = str(row.get("state") or "").upper()
        projection = self.store.get("projections", scope)
        if not projection and self.runtime is not None:
            # 控制台路径会把投影落库（/v1/projections）；SDK 级 import_agent 只挂内存。
            # 两种都是本机实实在在的一个投影，都应可评 —— 只认落库那份会漏掉后者。
            item = getattr(self.runtime, "imported", {}).get(scope)
            if item is not None:
                projection = {"network_card": getattr(item, "network_card", {})}
        if projection:
            card = projection.get("network_card") or {}
            meta = ((card.get("x-a2n") or {}).get("projection") or {})
            did = str(meta.get("node_did") or "")
            return {"direction": "buyer_to_seller", "counterparty_did": did,
                    "provider_did": did,
                    "service_id": str(meta.get("service_id") or ""),
                    "task_state": state}
        binding = self.runtime.bindings.get(scope) if self.runtime else None
        if binding:
            meta = ((row.get("request") or {}).get("metadata") or {})
            peer = meta.get("_a2n_verified_peer") or {}
            return {"direction": "seller_to_buyer",
                    "counterparty_did": str(peer.get("caller_did") or ""),
                    "provider_did": str(self.runtime.node_did or ""),
                    "service_id": str(getattr(binding, "service_id", scope) or scope),
                    "task_state": state}
        raise ValueError("CALL_NOT_LOCAL: 这条记录既不是本机待使用（买方），也不是本机供给（卖方）")

    def stop_maintenance(self):
        """Close admission and wait for an in-flight local disk command."""
        self._maintenance_closed = True
        with self._maintenance_lock:
            pass

    def command(self, path: str, body: dict) -> tuple[int, dict]:
        # Slow local disk work must not hold the public directory, samples,
        # quotes or trade lock. Keep upgrade trust, prepare and launch serialized.
        if path in {"/v1/backups", "/v1/restores/validate", "/v1/upgrades/trust",
                    "/v1/maintenance/configure", "/v1/maintenance/archive", "/v1/maintenance/backup-now",
                    "/v1/upgrades/preview", "/v1/upgrades/prepare", "/v1/upgrades/apply"}:
            if not self._maintenance_lock.acquire(blocking=False):
                raise ValueError("LOCAL_MAINTENANCE_BUSY: 节点维护中，请稍后重试")
            try:
                if self._maintenance_closed:
                    raise ValueError("LOCAL_MAINTENANCE_STOPPED: 节点正在停止，无法接受新的维护任务")
                if path == "/v1/maintenance/configure":
                    return 200, self.maintenance.configure(body)
                if path == "/v1/maintenance/archive":
                    return 200, self.maintenance.archive()
                if path == "/v1/maintenance/backup-now":
                    return 200, self.maintenance.tick(force=True)
                if path == "/v1/backups":
                    return 201, self.backups.create(body.get("password"))
                if path == "/v1/upgrades/trust":
                    return 200, self.upgrades.trust(body.get("author_did"), body.get("trusted"))
                if path == "/v1/upgrades/preview":
                    return 200, self.upgrades.preview(body.get("manifest"), body.get("path"))
                if path == "/v1/upgrades/prepare":
                    return 201, self.upgrades.prepare(body.get("manifest"), body.get("path"), body.get("password"))
                if path == "/v1/upgrades/apply":
                    return 202, self.upgrades.launch(body.get("pending_id"))
                if path == "/v1/restores/validate":
                    return 200, self.backups.validate(str(body.get("path") or ""), body.get("password"))
            finally:
                self._maintenance_lock.release()
        if path == "/v1/onboarding/first-trade":
            return self.onboarding.first_trade(body)
        if path == "/v1/integrations/a2a/preview":
            return 200, select_interface(body.get("card"), body.get("endpoint", "")).preview()
        if path == "/v1/integrations/mcp/preview":
            return 200, self.runtime.preview_mcp(body.get('endpoint', ''), account_ref=body.get('account_ref'))
        if path=="/v1/workflows/sign":return 200,self.workflows.sign(body)
        if path=="/v1/assets/media/configure":return 200,self.assets.media.configure(body)
        if path=="/v1/workflows/preview":return 200,self.workflows.preview(body.get("manifest"))
        if path=="/v1/workflows/retry":return 202,self.workflows.retry(body)
        if path=="/v1/workflows/install":
            if body.get('download_dependencies') is True:return 202,self.workflows.submit(body)
            row=self.workflows.install(body);self._sync_discovery();return 201,row
        if path=="/v1/workflows/rollback":
            row=self.workflows.rollback(body);self._sync_discovery();return 200,row
        if path=="/v1/reviewers/configure":return 200,self.reviewers.configure(body)
        if path=="/v1/assets/limits": return 200,self.assets.book.configure(body)
        for prefix, service in (("/v1/task-quality/", self.task_quality), ("/v1/calibration/", self.calibration)):
            if path.startswith(prefix):
                if service is None:
                    raise ValueError("TASK_ASSESSMENT_NOT_CONFIGURED")
                return service.command(path, body)
        if path.startswith("/v1/selection/"):
            if self.selection is None:
                raise ValueError("SELECTION_NOT_CONFIGURED")
            return self.selection.command(path, body)
        with self._lock:
            if path == "/v1/onboarding/connect":
                return 200, self.onboarding.connect(body)
            if path in {"/v1/trades/quote", "/v1/trades/free-execute", "/v1/trades/prepare",
                        "/v1/trades/match", "/v1/trades/auto-execute", "/v1/trades/call"} or path.startswith("/v1/trades/plans/"):
                return self.trade_service.command(path, body)
            if path == "/v1/points/services":
                if not self.runtime.bindings.get(body["service_id"]):
                    raise ValueError("AGENT_NOT_FOUND")
                row = self.points.node.book.set_service(body["service_id"], body["policy"], expected_revision=body["expected_revision"])
                self._sync_discovery()
                return 200, row
            if path.startswith("/v1/points/"):
                if path in {"/v1/points/refund", "/v1/points/refund-reconcile"}:
                    return 200, self.trade_service.refund_points(body, reconcile=path.endswith("refund-reconcile"))
                return self.points.command(path, body)
            if path.startswith("/v1/payment-coordination/"):
                service = getattr(self, "payment_coordination", None)
                if not service:
                    raise ValueError("PAYMENT_COORDINATION_NOT_CONFIGURED")
                return service.command(path, body)
            if path.startswith("/v1/x402/"):
                service = getattr(self, "x402", None)
                if not service:
                    raise ValueError("X402_NOT_CONFIGURED")
                return service.command(path, body)
            if path in {"/v1/packages/preview", "/v1/packages/install"}:
                if path.endswith("/preview"):
                    row = self.packages.preview(body.get("manifest"), body.get("module_base64"))
                    return 200, {k: v for k, v in row.items() if k != "module_base64"}
                row = self.packages.install(body.get("manifest"), body.get("module_base64"),
                    granted_permissions=body.get("granted_permissions"), accepted_digest=body.get("accepted_digest"),
                    command_id=body.get("command_id", ""))
                self._sync_discovery()
                return 201, row
            if path == "/v1/packages/rollback":
                row = self.packages.rollback(body.get("service_id"), body.get("version_digest"))
                self._sync_discovery()
                return 200, row
            if path == "/v1/reconnect/policy":
                return 200, self.reconnect.configure(enabled=body.get("enabled"), expected_revision=body.get("expected_revision"))
            if path == "/v1/assets/fetch":
                return 201, self.assets.fetch(body.get("trade_uid"), body.get("asset_id"))
            if path.startswith("/v1/disputes/") and path.endswith("/messages"):
                dispute_id = path.removeprefix("/v1/disputes/").removesuffix("/messages")
                return 201, self.resolutions.post(dispute_id, kind=body.get("kind", "REPLY"),
                    body=body.get("body"), parent_id=body.get("parent_id", ""), command_id=body.get("command_id", ""))
            if path.startswith("/v1/disputes/") and path.endswith("/agreements"):
                dispute_id = path.removeprefix("/v1/disputes/").removesuffix("/agreements")
                return 201, self.resolutions.accept(dispute_id, body.get("proposal_id"), command_id=body.get("command_id", ""))
            if path.startswith("/v1/disputes/") and path.endswith("/decisions"):
                dispute_id = path.removeprefix("/v1/disputes/").removesuffix("/decisions")
                return 201, self.resolutions.decide(dispute_id, body.get("proposal_id"), accepted=body.get("accepted"), command_id=body.get("command_id", ""))
            if path == "/v1/resolutions/retry":
                return 200, self.resolutions.retry(body.get("message_id"))
            if path == "/v1/resolutions/rework":
                return 200, self.rework.execute(body.get("proposal_id"))
            if path.startswith("/v1/payments/") and path.endswith("/reconcile"):
                book = getattr(self, "payments", None)
                if book is None:
                    raise ValueError("SERVICE_UNAVAILABLE_PAYMENT: 没有支付意图服务")
                return 200, book.reconcile(path.removeprefix("/v1/payments/").removesuffix("/reconcile"))
            if path == "/v1/reputation/rebuild":
                book = getattr(self, "reputation", None)
                if book is None:
                    raise ValueError("SERVICE_UNAVAILABLE_REPUTATION: 没有本地信誉服务")
                row = book.rebuild(body.get("subject"), current_version=body.get("current_version", ""),
                                   config=body.get("config"), command_id=body.get("command_id", ""))
                if getattr(self, "policies", None):
                    row = {**row, "opportunity": self.policies.assess(row)}
                return 200, row
            if path == "/v1/policies/block":
                return 200, self.policies.block(body.get("subject"), blocked=body.get("blocked"))
            if path == "/v1/feedback/publications":
                if not getattr(self, "experience", None):
                    raise ValueError("SERVICE_UNAVAILABLE_PUBLIC_EXPERIENCE: 没有公开体验服务")
                return 200, self.experience.publish(str(body.get("feedback_id") or ""),
                    visibility=body.get("visibility", "PUBLIC"), public_note=body.get("public_note", ""))
            if path == "/v1/experience/queries":
                if not getattr(self, "experience_service", None):
                    raise ValueError("SERVICE_UNAVAILABLE_CROSS_EXPERIENCE: 没有跨节点体验服务")
                return 201, self.experience_service.start(body, body.get("command_id", ""))
            if path == "/v1/node/stop":
                if not self.shutdown:
                    raise ValueError("SERVICE_UNAVAILABLE_STOP: 节点未提供停止入口")
                self.shutdown()
                return 200, {"stopping": True}
            if path == "/v1/quotes":
                from .pricing import quote_card, supported_currencies
                sid, skill = str(body.get("service_id") or ""), str(body.get("skill") or "")
                binding = self.runtime.bindings.get(sid)
                if not binding:
                    raise ValueError("SUPPLY_NOT_FOUND: 供给不存在")
                card = self.runtime.project_binding(sid)
                currency = str(body.get("currency") or "").upper()
                currencies = supported_currencies(card, skill)
                if not currency or currency not in currencies:
                    raise ValueError("PRICE_CURRENCY_REQUIRED: 必须明确选择价目表支持的币种；未标价不能推断免费")
                return 200, {**quote_card(card, skill, currency, body.get("dimensions") or {}, body.get("budget_minor")),
                             "service_id": sid, "settlement_state": "NOT_CONFIGURED"}
            if path == "/v1/feedback/open":
                return 201, self._feedback_open(body)
            if path == "/v1/feedback/revise":
                return 200, self.feedback.revise(
                    feedback_id=str(body.get("feedback_id") or ""),
                    dimensions=body.get("dimensions"), note=body.get("note"))
            if path == "/v1/feedback/deliver":
                if not self.feedback_deliver:
                    raise ValueError("FEEDBACK_RECARRY_DISABLED: 本节点未启用反馈补交")
                scope = str(body.get("scope") or "").strip()
                task_id = str(body.get("task_id") or "").strip()
                if not scope or not task_id:
                    raise ValueError("CALL_TARGET_REQUIRED: 必须指明是哪一笔（scope + task_id）")
                return 200, self.feedback_deliver(scope, task_id)
            if path == "/v1/disputes/open":
                service = getattr(self, "resolutions", None) or self.disputes
                record = service.open(
                    str(body.get("scope") or ""), str(body.get("task_id") or ""),
                    str(body.get("side") or "requester"), str(body.get("reason") or ""),
                    details=body.get("details") if isinstance(body.get("details"), dict) else None)
                return 201, record
            if path == "/v1/disputes/withdraw":
                record = self.disputes.withdraw(str(body.get("dispute_id") or ""),
                                                str(body.get("note") or ""))
                return 200, record
            if path == "/v1/public-service":
                enabled = body.get("enabled")
                if not isinstance(enabled, bool):
                    raise ValueError("ENABLED_NOT_BOOLEAN: enabled 必须是布尔值")
                self.store.put("node_settings", "public_service_enabled", enabled)
                self.public_service_enabled = enabled
                self.store.put("node_settings", "public_services", self.public_services)
                return 200, {"enabled": enabled,
                             "directory_available": bool(self.discovery_public_base)}
            if path == "/v1/public-services":
                changes = dict(body.get("services") or {})
                if any(changes.get(service) is False for service in ("discovery", "samples")):
                    raise ValueError("PUBLIC_SERVICE_MANDATORY: 在线节点的基础发现和免费交付样品不能关闭")
                if set(changes) - set(self.public_services):
                    raise ValueError("PUBLIC_SERVICE_UNKNOWN: 未知公共服务")
                if any(not isinstance(v, bool) for v in changes.values()):
                    raise ValueError("SERVICE_FLAG_NOT_BOOLEAN: 服务开关必须为布尔值")
                if changes.get("blob_cache") and not getattr(self, "public_asset_mailbox", None):
                    raise ValueError("FILE_TRANSFER_DRIVER_MISSING: 当前没有文件转送驱动")
                self.public_services.update(changes)
                self.public_services.update(discovery=True, samples=True)
                self.store.put("node_settings", "public_services", self.public_services)
                return 200, {"services": dict(self.public_services)}
            if path == "/v1/accounts":
                config = {"account_id": str(body.get("account_id") or ""),
                          "label": str(body.get("label") or ""), "kind": str(body.get("kind") or "agent"),
                          "headers": dict(body.get("headers") or {}),
                          "metadata": dict(body.get("metadata") or {})}
                item = self.runtime.add_account(**config)
                self.store.put("accounts", config["account_id"], config)
                return 201, item
            if path == "/v1/accounts/remove":
                account_id = str(body.get("account_id") or "")
                if not account_id:
                    raise ValueError("ACCOUNT_ID_REQUIRED: account_id 不能为空")
                # Validate existence and references before making persistence
                # authoritative.  The runtime performs the same reference
                # check, keeping non-HTTP callers safe as well.
                self.runtime.accounts.public(account_id)
                references = self.runtime.account_references(account_id)
                if references:
                    names = "、".join(ref["id"] for ref in references)
                    raise ValueError(f"ACCOUNT_STILL_IN_USE: 账户仍被 Agent 使用：{names}；请先移除这些资源")
                self.store.delete("accounts", account_id)
                removed = self.runtime.remove_account(account_id)
                return 200, {"removed": True, "account": removed}
            if path == "/v1/bindings/http":
                config = {"source_card": body.get("card") or {}, "endpoint": body.get("endpoint") or "",
                          "protocol": body.get("protocol") or "a2a", "service_id": body.get("service_id"),
                          "account_ref": body.get("account_ref"), "headers": body.get("headers") or {},
                          "source_kind": body.get("source_kind") or "auto",
                          "metadata": {"listed": body.get("listed", True)}}
                if config["account_ref"]:
                    self.runtime.accounts.headers(config["account_ref"])
                if not isinstance(config["metadata"]["listed"], bool):
                    raise ValueError("LISTED_NOT_BOOLEAN: listed 必须是布尔值")
                item = self.runtime.mount_http(**config)
                try:
                    card = self.runtime.project_binding(item.service_id)
                    config["service_id"] = item.service_id
                    self.store.put("bindings", item.service_id, config)
                except Exception:
                    self.runtime.bindings.remove(item.service_id)
                    raise
                self._sync_discovery()
                return 201, {"service_id": item.service_id, "card": card}
            if path == "/v1/bindings/rebind":
                # 同一逻辑商品**换上游地址/协议**：原地换 transport，service_id 不变。
                # 与 `/v1/bindings/http` 的区别是"这份供给已经存在"，不是新建；因此
                # 不动 publications、不重置 enabled，也不打断按 service_id 累积的
                # 试用/样品/信誉。管理面负责把这次变更说出来（调用方在启动日志里）。
                sid = str(body.get("service_id") or "")
                item = self.runtime.bindings.get(sid)
                config = dict(self.store.get("bindings", sid) or {})
                if not item or not config:
                    raise ValueError("MOUNT_NOT_FOUND: 挂载不存在")
                protocol = body.get("protocol") or "a2a"
                endpoint = str(body.get("endpoint") or "")
                headers = body.get("headers") or {}
                if body.get("account_ref"):
                    self.runtime.accounts.headers(body["account_ref"])
                previous = item.upstream, item.account_ref, item.metadata
                item = self.runtime.rebind_http(sid, endpoint, protocol=protocol,
                                                account_ref=body.get("account_ref"), headers=headers)
                try:
                    config.update({"service_id": sid, "endpoint": endpoint, "protocol": protocol,
                                   "account_ref": item.account_ref, "headers": headers,
                                   "enabled": item.enabled})
                    self.store.put("bindings", sid, config)
                except Exception:
                    item.upstream, item.account_ref, item.metadata = previous
                    raise
                self._sync_discovery()
                return 200, {"service_id": sid, "rebound": True,
                             "card": self.runtime.project_binding(sid)}
            if path == "/v1/trials":
                # 只读：某个供给的试用进度 + 样品。不给"删样品"，样品删不掉（§6.4）。
                sid = body.get("service_id")
                if sid:
                    sid = str(sid)
                    return 200, {"service_id": sid,
                                 "status": self.trials.status(sid),
                                 "samples": self.trials.samples(sid)}
                return 200, {
                    "counts": self.trials.counts(),
                    "trials": self.trials.all_for(
                        [b.service_id for b in self.runtime.bindings.list()]),
                }
            if path == "/v1/projections":
                choices = []
                if body.get("search_id"):
                    if not self.coordination:
                        raise ValueError("COORD_SERVICE_UNAVAILABLE: 协调服务不可用")
                    choices = self.coordination.selected_routes(str(body["search_id"]), body.get("key") or {})
                    if not choices:
                        raise ValueError("COORD_CHANNEL_EXPIRED: 候选的通道声明已过期，请续查")
                    selected = body.get("route_id")
                    if selected:
                        if not any(c["route_id"] == selected for c in choices):
                            raise ValueError("COORD_CHANNEL_FOREIGN: 所选通道不属于该候选")
                        choices.sort(key=lambda c: c["route_id"] != selected)
                config = {"network_card": body.get("card") or {}, "target_ref": body.get("target_ref"),
                          "projection_id": body.get("projection_id"), "headers": body.get("headers") or {},
                          "account_ref": body.get("account_ref")}
                if choices:
                    config.update(network_card=choices[0]["card"], route_choices=choices)
                item = self.runtime.import_agent(**config)
                try:
                    if item.target.route:
                        self.network.watch(item.projection_id, item.target.route)
                    config["projection_id"] = item.projection_id
                    self.store.put("projections", item.projection_id, config)
                except Exception:
                    self.network.unwatch(item.projection_id)
                    self.runtime.remove_projection(item.projection_id)
                    raise
                return 201, {"projection_id": item.projection_id, "card": item.local_card,
                              "card_url": item.local_card["url"] + "/.well-known/agent.json"}
            if path == "/v1/projections/refresh":
                # 买方刷新收藏：按逻辑商品身份找回最新卡，原地更新地址（R0-4）。
                return 200, self.refresh_projection(str(body.get("projection_id") or ""))
            if path == "/v1/projections/remove":
                pid = str(body.get("projection_id") or "")
                if not self.runtime.imported.get(pid):
                    raise ValueError("PROJECTION_NOT_FOUND: 投影不存在")
                self.store.delete("projections", pid)
                item = self.runtime.remove_projection(pid)
                self.network.unwatch(pid)
                return 200, {"removed": True, "projection_id": item.projection_id}
            if path == "/v1/bindings/state":
                sid = str(body.get("service_id") or "")
                item = self.runtime.bindings.get(sid)
                if not item:
                    raise ValueError("MOUNT_NOT_FOUND: 挂载不存在")
                if not isinstance(body.get("enabled"), bool):
                    raise ValueError("ENABLED_NOT_BOOLEAN: enabled 必须是布尔值")
                if body["enabled"] and item.metadata.get("mount_error"):
                    raise UnsupportedInterface(item.metadata["mount_error"])
                config = dict(self.store.get("bindings", sid) or {})
                if config:
                    self.store.put("bindings", sid, {**config, "enabled": body["enabled"]})
                item.enabled = body["enabled"]
                if item.metadata.get("package_managed"):
                    self.store.put("agent_package_state", sid, {"enabled": item.enabled, "listed": self.is_listed(item)})
                if item.metadata.get("workflow_managed"):
                    self.store.put("workflow_state",sid,{"enabled":item.enabled,"listed":self.is_listed(item)})
                self._sync_discovery()
                return 200, {"service_id": sid, "enabled": item.enabled, "listed": self.is_listed(item)}
            if path == "/v1/bindings/remove":
                sid = str(body.get("service_id") or "")
                binding = self.runtime.bindings.get(sid)
                if not binding:
                    raise ValueError("MOUNT_NOT_FOUND: 挂载不存在")
                self.store.delete("bindings", sid)
                package = self.store.get("agent_packages", sid)
                workflow=self.store.get("workflows",sid)
                if workflow:self.store.put("workflows",sid,{**workflow,"active":False})
                if package:
                    self.store.put("agent_packages", sid, {**package, "active": False})
                self.runtime.unmount_binding(sid)
                self._sync_discovery()
                return 200, {"removed": True, "service_id": sid, "unpublished": True}
            if path in {"/v1/publish", "/v1/unpublish"}:
                sid = str(body.get("service_id") or "")
                binding = self.runtime.bindings.get(sid)
                if not binding:
                    raise ValueError("MOUNT_NOT_FOUND: 挂载不存在")
                listed = path == "/v1/publish"
                if listed and not binding.enabled:
                    raise ValueError("SUPPLY_PAUSED: 这份供给已暂停；请先恢复接单再上架")
                metadata = {**binding.metadata, "listed": listed}
                config = self.store.get("bindings", sid)
                if config:
                    self.store.put("bindings", sid, {**config, "metadata": metadata})
                binding.metadata = metadata
                if binding.metadata.get("package_managed"):
                    self.store.put("agent_package_state", sid, {"enabled": binding.enabled, "listed": listed})
                if binding.metadata.get("workflow_managed"):
                    self.store.put("workflow_state",sid,{"enabled":binding.enabled,"listed":listed})
                self._sync_discovery()
                return 200, {"service_id": sid, "provider_did": self.runtime.node_did,
                             "listed": listed, "state": "published" if listed else "unpublished",
                             "card": self.runtime.project_binding(sid,
                                 public_base=self.discovery_public_base or self.runtime.local_base_url)}
        # Network operations must not hold the configuration lock.
        if path == "/v1/peers/connect":
            return 200, self.connect_node(str(body.get("address") or ""))
        if path == "/v1/peers/disconnect":
            return 200, self.disconnect_node(str(body.get("address") or ""))
        if path == "/v1/discovery/search":
            skill = str(body.get("skill") or "").strip()
            if not skill:
                raise ValueError("DISCOVERY_SKILL_REQUIRED: 发现技能不能为空")
            timeout = min(max(float(body.get("timeout") or 2.0), 0.1), 10.0)
            limit = min(max(int(body.get("limit") or 30), 1), 100)
            results, errors, configured = self._search_all(skill, timeout=timeout, limit=limit)
            if not configured:
                raise ValueError("DISCOVERY_CHANNELS_MISSING: 节点尚未配置任何发现通道；仍可直接粘贴 Agent Card")
            return 200, {"skill": skill,
                         # ``cards`` keeps the original local API compatible.
                         "cards": [item["card"] for item in results],
                         "results": results, "count": len(results),
                         "search": getattr(self, "_last_search", None),
                         "errors": errors}
        if path == "/v1/discovery/probe":
            if not self.discovery:
                raise ValueError("P2P_DISCOVERY_DISABLED: 节点未启用 P2P 发现")
            return 200, self.discovery.probe(str(body.get("did") or ""))
        if path == "/v1/network/probe":
            pid = str(body.get("projection_id") or "")
            imported = self.runtime.imported.get(pid)
            if not imported:
                raise ValueError("PROJECTION_NOT_IMPORTED: 请先导入这位 Agent")
            return 200, self.network.probe(pid, imported.target.route or "")
        raise ValueError("MANAGEMENT_OPERATION_UNSUPPORTED: 不支持的本机管理操作")
