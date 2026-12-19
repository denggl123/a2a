"""A short, reproducible trade between three independent, temporary loopback nodes.

The buyer starts with just one neighbour. Only the provider has the callable.
Use the normal discovery, business, signed delivery and public sample paths.
No live node, persistent identity, wallet, review or external service is needed.
"""
from __future__ import annotations

import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from threading import Lock
import time
import uuid

from a2n_sdk.client import NodeClient
from a2n_sdk.version import __version__
from .daemon import Daemon
from .protection import EnvironmentProtector


SERVICE = "pack-quotes"
SKILL = "compare-packs"
# Fictional offers for the same item. All amounts are integer cents.
# An unknown shipping fee must not silently become zero.
OFFERS = (
    {"supplier": "A", "pack_size": 10, "pack_cents": 850, "shipping_cents": 600},
    {"supplier": "B", "pack_size": 25, "pack_cents": 2200, "shipping_cents": 0},
    {"supplier": "C", "pack_size": 20, "pack_cents": 1500, "shipping_cents": None},
)


def validate_quantity(quantity):
    if type(quantity) is not int or not 1 <= quantity <= 10000:
        raise ValueError("FIRST_TRADE_QUANTITY_INVALID")


def compare_packs(payload):
    """Return landed costs for whole packs, flagging incomplete offers separately."""
    quantity = payload.get("quantity") if isinstance(payload, dict) else None
    validate_quantity(quantity)
    priced, incomplete = [], []
    for row in OFFERS:
        if row["shipping_cents"] is None:
            incomplete.append({"supplier": row["supplier"], "missing": "shipping_cents"})
            continue
        packs = (quantity + row["pack_size"] - 1) // row["pack_size"]
        priced.append({"supplier": row["supplier"], "packs": packs,
                       "units": packs * row["pack_size"],
                       "total_cents": packs * row["pack_cents"] + row["shipping_cents"]})
    best = min(r["total_cents"] for r in priced)
    return {"quantity": quantity, "currency": "CNY", "priced": priced, "incomplete": incomplete,
            "lowest_complete": [r["supplier"] for r in priced if r["total_cents"] == best],
            "total_cents": best}


def _require(condition, code):
    if not condition:
        raise RuntimeError("FIRST_TRADE_" + code)


def _node(stack, path, neighbour=None):
    protector = EnvironmentProtector(base64.b64encode(os.urandom(32)).decode())
    roots = [neighbour.runtime.local_base_url] if neighbour else []
    node = Daemon(path, port=0, protector=protector, beacon=False, public_nodes=roots,
                  coord_allow_networks=["127.0.0.1/32"], load_payment_environment=False).start()
    stack.callback(node.stop)
    node.management.discovery_public_base = node.runtime.local_base_url
    return node


def _until(check, code):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.04)
    raise RuntimeError("FIRST_TRADE_" + code)


def _discover(buyer, seller, skill=SKILL, service=SERVICE):
    started = buyer.search({"skill": skill, "preferences": {"min_candidates": 1}})
    path = "/v1/coord/searches/" + started["search_id"]

    def finished():
        state = buyer.request("GET", path)
        return state if state["state"] != "RUNNING" else None

    state = _until(finished, "DISCOVERY_TIMEOUT")
    _require(state["state"] == "SATISFIED" and state["budget_used"]["introduction_depth"] >= 1,
             "NO_REFERRAL")
    items = buyer.request("GET", path + "/candidates")["items"]
    key = {"provider_did": seller.identity.did, "service_id": service}
    _require(len(items) == 1 and items[0]["key"] == key and items[0]["verification"] == "CARD_VERIFIED",
             "UNVERIFIED_CARD")
    projection = buyer.request("POST", "/v1/projections", {"search_id": started["search_id"], "key": key})
    return projection["projection_id"], state["budget_used"]["introduction_depth"]


def run(quantity=100):
    """Use a fixed catalogue and only a bounded integer, never private user text."""
    validate_quantity(quantity)
    card = {"name": "Pack quote comparison", "version": "1.0",
            "description": "Compare whole-pack totals for three fictional suppliers.",
            "skills": [{"id": SKILL, "name": "Compare delivered costs"}]}

    def mount(seller):
        return seller.runtime.mount_callable(card, compare_packs, service_id=SERVICE)

    return isolated_trade(mount, SKILL, SERVICE, {"quantity": quantity})


class _CountOnce:
    """Refuse a second upstream invocation even if the replay check regresses."""
    def __init__(self, original, progress):
        self.original = original
        self.progress = progress
        self.attempts = 0
        self.lock = Lock()

    def invoke(self, request):
        with self.lock:
            self.attempts += 1
            _require(self.attempts == 1, "DUPLICATE_INVOCATION")
            self.progress.update(execution_attempts=1, executions=None)
        return self.original.invoke(request)


def isolated_trade(mount, skill, service, payload, *, progress=None):
    """Run one offer on disposable nodes, using the normal discovery and trade APIs."""
    if progress is None:
        progress = {}
    with tempfile.TemporaryDirectory(prefix="a2n-first-trade-") as root, ExitStack() as stack:
        home = Path(root)
        seller = _node(stack, home / "provider")
        neighbour = _node(stack, home / "neighbour", seller)
        owner = _node(stack, home / "buyer", neighbour)
        nodes = (seller, neighbour, owner)
        _require(len({node.identity.did for node in nodes}) == 3, "IDENTITY_COLLISION")
        binding = mount(seller)
        counted = _CountOnce(binding.upstream, progress)
        binding.upstream = counted
        _until(lambda: any(r["node_did"] == seller.identity.did
                           for r in neighbour.public_coordination.known_records()), "NEIGHBOUR_TIMEOUT")
        buyer = NodeClient(owner.runtime.local_base_url, token=owner.runtime.management_token, timeout=15)
        scope, depth = _discover(buyer, seller, skill, service)
        progress["stage"] = "quote"
        task = uuid.uuid4().hex
        offer = buyer.request("POST", "/v1/trades/quote", {"projection_id": scope,
            "request": {"task_id": task, "skill": skill, "payload": payload}})
        _require(offer["free_reason"] == "FREE_INITIAL" and offer["payment_state"] == "NOT_REQUIRED"
                 and not offer["options"] and offer["platform_commission_minor"] == 0, "UNEXPECTED_TERMS")
        _require(counted.attempts == 0 and not seller.trials.samples(service), "EARLY_EXECUTION")
        order = {"offer_id": offer["offer_id"]}
        progress["stage"] = "delivery"
        outcome = buyer.request("POST", "/v1/trades/free-execute", order)
        _require(outcome["ok"] and outcome["metadata"].get("verified_delivery")
                 and outcome["metadata"].get("transport_route") == "signed-a2a"
                 and outcome["settlement"]["state"] == "NOT_REQUIRED", "DELIVERY_FAILED")
        progress["stage"] = "replay"
        replay = buyer.request("POST", "/v1/trades/free-execute", order)
        _require(replay["ok"] and replay["result"] == outcome["result"] and counted.attempts == 1, "REPLAY_FAILED")

        # A visitor reads the public projection without a management credential.
        progress["stage"] = "samples"
        public = NodeClient(seller.runtime.local_base_url, timeout=10)
        samples = public.request("GET", "/public/v1/samples?service_id=" + service)
        _require(samples["completed"] == samples["count"] == samples["samples_total"] == 1
                 and samples["cap"] == 10 and samples["samples"][0]["slot"] == 1
                 and samples["samples"][0]["free_reason"] == "FREE_INITIAL"
                 and task not in json.dumps(samples), "SAMPLE_FAILED")
        ledgers = ("points_transactions", "points_journal", "payment_orders", "payment_plans", "payment_offers")
        _require(not any(n.store.count(k) for n in nodes for k in ledgers), "UNEXPECTED_SETTLEMENT")
        return {"ok": True, "version": __version__, "network": "temporary_loopback", "nodes": len(nodes),
                "introduction_depth": depth, "card_verified": True, "executions": counted.attempts,
                "verified_delivery": True, "replay_reused": True, "public_samples": samples["samples_total"],
                "sample_cap": samples["cap"], "settlement": outcome["settlement"]["state"],
                "commission_minor": offer["platform_commission_minor"], "result": outcome["result"]}
