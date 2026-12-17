import copy

from a2n_sdk.projection import card_hash, local_projection, supply_projection


def test_republished_card_does_not_inherit_upstream_routes_signatures_or_authentication():
    source = {"name": "Word counter", "version": "2026", "protocolVersion": "1.0",
              "url": "https://upstream.invalid/",
              "additionalInterfaces": [{"transport": "JSONRPC", "url": "https://upstream.invalid/rpc"}],
              "supportedInterfaces": [{"protocolBinding": "JSONRPC", "url": "https://upstream.invalid/v1"}],
              "security": [{"before": []}], "securityRequirements": [{"before": []}],
              "securitySchemes": {"before": {"type": "http"}}, "signatures": [{"signature": "old"}],
              "skills": [{"id": "count", "name": "Word count", "securityRequirements": [{"before": []}],
                          "security": [{"before": []}]}]}
    original = copy.deepcopy(source)
    public = supply_projection(source, node_did="provider", public_url="https://provider.invalid/a2a/count")
    _, local = local_projection(source, node_did="buyer", local_url="http://127.0.0.1:8080/a2a/count",
                                target_ref="upstream")
    assert source == original
    for card in (public, local):
        assert card["version"] == "2026" and card["preferredTransport"] == "JSONRPC"
        assert card["x-a2n"]["origin"]["card_hash"] == card_hash(original)
        assert card["skills"] == [{"id": "count", "name": "Word count"}]
        assert not {"security", "securitySchemes", "securityRequirements", "signatures", "protocolVersion",
                    "supportedInterfaces", "additionalInterfaces"}.intersection(card)
