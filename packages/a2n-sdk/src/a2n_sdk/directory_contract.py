"""Read-only discovery observation contract; independent of transport and storage.

An endpoint count is not a provider-availability or network-completeness proof.
Adapters supply only public, locally observed endpoints; metadata is unsigned.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json


VERSION = "a2n-directory-coverage/1"
SCOPE = "node_known_public_endpoints"
MAX_DIRECTORY_BYTES = 2_000_000


def query(skill: str, limit: int) -> tuple[str, int]:
    wanted = str(skill or "").strip()
    if not wanted or len(wanted) > 96:
        raise ValueError("SKILL_ID_INVALID: 能力标识必须为 1–96 个字符")
    return wanted, max(1, min(int(limit), 50))


@dataclass(frozen=True)
class DirectoryObservation:
    """Internal adapter result: returned cards and pre-bound endpoint sets.

    None means not measured; an empty set means an actual observed zero.
    An adapter must derive both sets from the same source-local observation.
    """
    cards: list[dict]
    catalog_urls: set[str] | None
    matching_urls: set[str] | None


def _union(observations, attr):
    sets = [getattr(observation, attr) for _, observation in observations]
    if any(value is None for value in sets):
        return None
    return set().union(*sets)


def directory_response(skill, limit, node_did, observations, started_at, *, utc_now=None):
    """Combine observations without returning raw inventory or claiming pagination.

    Completeness refers only to distinct matching URL endpoints in the observed
    enabled sources, not card versions, a synchronized snapshot, or the network.
    """
    wanted, limit = query(skill, limit)
    catalog = _union(observations, "catalog_urls")
    matching = _union(observations, "matching_urls")
    bounded, seen, used_bytes = [], set(), 0
    for _, observation in observations:
        for card in observation.cards:
            url = str(card.get("url") or "")
            if not url or url in seen or len(bounded) >= limit:
                continue
            size = len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if used_bytes + size > MAX_DIRECTORY_BYTES:
                continue
            bounded.append(card)
            seen.add(url)
            used_bytes += size
    # If observations are inconsistent, abstain rather than report completeness
    # or fabricate a total. No payload/card modifications take place here.
    consistent = matching is not None and seen <= matching and (
        catalog is None or matching <= catalog)
    matched_total = len(matching) if consistent else None
    coverage = "unknown" if not consistent else (
        "complete_local_endpoint_view" if seen == matching else "partial_local_endpoint_view"
    )
    finish = (utc_now or (lambda: datetime.now(timezone.utc)))().isoformat()
    return {
        "skill": skill, "cards": bounded, "count": len(bounded),
        "node_did": node_did,
        "catalog_total": None if catalog is None else len(catalog),
        "catalog_scope": SCOPE, "network_complete": False,
        "coverage": {
            "protocol": VERSION,
            "scope": SCOPE, "network_complete": False,
            "query": {"skill": wanted, "limit": limit},
            "observed_from": started_at, "observed_until": finish,
            "sources": [name for name, _ in observations],
            "read_mode": "bounded_single_response", "pagination_supported": False,
            "matching_endpoint_total": matched_total,
            "returned_endpoint_count": len(bounded),
            "unreturned_matching_endpoints": None if matched_total is None else matched_total - len(bounded),
            "local_endpoint_coverage": coverage,
        },
    }
