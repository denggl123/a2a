"""An installed desktop must be auditable without retired containers or private identifiers."""
import json
from pathlib import Path
from types import SimpleNamespace

from a2n_sdk.version import __version__


def test_desktop_audit_queries_only_local_summary_and_does_not_export_identity(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import project_audit as audit
    import local_business_acceptance

    calls = []

    def read_only(node, path):
        calls.append((node, path))
        if path == "/v1/runtime":
            return {"node_did": "private-identity", "public_service": {"services": {
                "discovery": True, "samples": True}},
                "product_runtime": {"mode": "BUNDLED", "source_sha256": "source",
                                    "executable_sha256": "binary", "version": __version__},
                "selection": True, "task_quality": True, "calibration": True, "maintenance": True,
                "reviewers": {"python_image": "private-image"}}
        return {"summary": {"total_jobs": 102, "unfinished_jobs": 2, "extra": "private-detail"},
                "jobs": [{"finished": True, "command_id": "private-order"}] * 100}

    def run(args, **kwargs):
        assert args[0] == "git"
        return SimpleNamespace(stdout="")

    (tmp_path / "artifacts").mkdir()
    (tmp_path / "VERSION").write_text(__version__)
    (tmp_path / "artifacts/A2N-desktop.manifest.json").write_text('{"sha256":"binary"}')
    monkeypatch.setattr(audit, "ROOT", tmp_path)
    monkeypatch.setattr(audit, "release_files", lambda: [])
    monkeypatch.setattr(audit, "source_digest", lambda _: "source")
    monkeypatch.setattr(audit, "check", lambda *_: {"sha256": "test"})
    monkeypatch.setattr(audit, "check_metadata", lambda: __version__)
    monkeypatch.setattr(audit, "check_desktop", lambda *_, **kw: {"signed": kw["require_signed"]})
    monkeypatch.setattr(audit, "run", run)
    monkeypatch.setattr(local_business_acceptance, "api", read_only)
    report = audit.audit(desktop_only=True)
    assert report["passed"] and report["scope"] == "SOURCE_RELEASE_DESKTOP"
    assert calls == [("desktop", "/v1/runtime"), ("desktop", "/v1/trades/automatic")]
    assert "private-" not in json.dumps(report)
    assert report["nodes"][0]["automatic_unfinished"] == 2
    assert report["attention"] == [{"node": "desktop", "kind": "UNFINISHED_ORIGINAL_TRADES", "count": 2}]
    assert report["checks"][-1]["facts"]["execution_images_checked"] is False
