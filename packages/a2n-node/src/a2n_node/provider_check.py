"""An explicitly requested local supply check. No live node or wallet is accessed."""
from __future__ import annotations

import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from a2n_sdk.a2a_v1 import select_interface
from a2n_sdk.version import __version__
from .first_trade import isolated_trade


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("DUPLICATE_FIELD")
        result[key] = value
    return result


def _check_case(path, endpoint):
    case_path = Path(path)
    if not case_path.is_file() or case_path.stat().st_size > 65536:
        raise ValueError("CASE_SIZE")
    case = json.loads(case_path.read_text(encoding="utf-8-sig"), object_pairs_hook=_pairs)
    json.dumps(case, allow_nan=False, ensure_ascii=False).encode("utf-8")
    fields = {"protocol", "skill", "payload", "expected"}
    if not isinstance(case, dict) or not fields <= case.keys() <= fields | {"card"}:
        raise ValueError("CASE_FIELDS")
    if case["protocol"] not in ("json", "a2a", "mcp") or not isinstance(case["skill"], str):
        raise ValueError("CASE_PROTOCOL")
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", case["skill"]):
        raise ValueError("CASE_SKILL")
    if case["expected"] in (None, {}, [], ""):
        raise ValueError("CASE_EXPECTED")
    if case["protocol"] == "mcp" and not isinstance(case["payload"], dict):
        raise ValueError("CASE_TOOL_INPUT")
    if (not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}(?:/[a-zA-Z0-9._~%/-]*)?", endpoint)
            or not urlsplit(endpoint).port):
        raise ValueError("CASE_LOOPBACK_REQUIRED")
    if case["protocol"] == "a2a":
        card = case.get("card")
        if not isinstance(card, dict) or not isinstance(card.get("skills"), list):
            raise ValueError("CASE_CARD")
        if not any(isinstance(s, dict) and s.get("id") == case["skill"] for s in card["skills"]):
            raise ValueError("CASE_CARD_SKILL")
        case["wire"] = select_interface(card, endpoint).version
    elif "card" in case:
        raise ValueError("CASE_UNEXPECTED_CARD")
    return case


def _matches(result, expected):
    """Match specified object fields, preserving array order and JSON types."""
    if type(result) is not type(expected):
        return False
    if isinstance(expected, dict):
        return all(k in result and _matches(result[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(result) == len(expected) and all(_matches(a, b) for a, b in zip(result, expected))
    return result == expected


def _trial_card(case):
    # Keep only routing fields and the selected skill. A third-party card
    # cannot opt the check into publishing user descriptions or extensions.
    skill = case["skill"]
    card = {"name": "Provider check", "version": "1", "skills": [{"id": skill, "name": skill}]}
    if case["protocol"] == "a2a":
        for key in ("supportedInterfaces", "protocolVersion", "preferredTransport"):
            if key in case["card"]:
                card[key] = case["card"][key]
    return card


def check(path, endpoint, *, execute=False):
    """Emit only a fixed set of anonymous counts and statuses, including on failure."""
    report = {"ok": False, "version": __version__, "check": "provider",
              "stage": "validate", "execution_attempts": 0, "executions": 0, "network": "offline"}
    try:
        case = _check_case(path, endpoint)
    except (ValueError, TypeError, OSError, RecursionError):
        return report
    protocol, skill = case["protocol"], case["skill"]
    report["protocol"] = protocol
    if protocol == "a2a":
        report["protocol_version"] = case["wire"]
    if not execute:
        return {**report, "ok": True, "stage": "configuration_only"}

    service = "provider-check"

    def mount(seller):
        report["stage"] = "mount"
        card = _trial_card(case)
        if protocol == "mcp":
            preview = seller.runtime.preview_mcp(endpoint)
            card = next(t["card"] for t in preview["tools"] if t["name"] == skill)
        binding = seller.runtime.mount_http(card, endpoint, protocol=protocol,
                                            service_id=service, timeout=10)
        report["stage"] = "discovery"
        return binding

    report.update(network="temporary_loopback", stage="startup")
    try:
        trade = isolated_trade(mount, skill, service, case["payload"], progress=report)
        for key in ("nodes", "introduction_depth", "card_verified", "executions", "verified_delivery",
                    "replay_reused", "public_samples", "sample_cap", "settlement", "commission_minor"):
            report[key] = trade[key]
        match = _matches(trade["result"], case["expected"])
        return {**report, "ok": match, "stage": "complete" if match else "output_mismatch",
                "expected_matched": match}
    except Exception:
        # Node/adapter exceptions may contain a private address or the response body.
        return report
