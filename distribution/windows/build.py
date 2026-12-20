"""Assemble the offline Windows trial from one verified, signed source release."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_sdk_bundle import check, release_files, source_digest, source_hashes
from release_check import check_desktop, check_metadata

FILES = ("A2N.exe", "A2N.exe.release.json", "A2N-desktop.manifest.json",
         "a2n-sdk-server.tar.gz", "a2n-sdk-server.tar.manifest.json", "THIRD-PARTY-LICENSES.zip")
EXTRAS = ("VERSION", "LICENSE", "NOTICE", "CHANGELOG.md", "CHANGELOG.en.md",
          "SECURITY.md", "SECURITY.en.md", "examples/text_inspector/agent.py",
          "examples/text_inspector/check.json", "examples/table_markdown/agent.py",
          "examples/table_markdown/card.json", "examples/table_markdown/check.json")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def render(name, version, digest, commit):
    raw = (HERE / (name + ".in")).read_text(encoding="utf-8")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[ab]\d+)?", version):
        raise ValueError("Invalid version")
    if not re.fullmatch("[0-9a-f]{64}", digest) or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Invalid release fingerprint")
    raw = raw.replace("{{VERSION}}", version).replace("{{SHA256}}", digest).replace("{{RELEASE}}", commit)
    if "{{" in raw or digest not in raw or version not in raw:
        raise ValueError("Invalid trial template")
    return (raw.replace("\n", "\r\n") if name.endswith(".cmd") else raw).encode("utf-8")


def assemble():
    version = check_metadata()
    hashes = source_hashes(release_files())
    directory = ROOT / "artifacts"
    source = check(directory / "a2n-sdk-server.tar.gz", hashes)
    if source["source_modified"] or source["source_sha256"] != source_digest(hashes):
        raise ValueError("Rebuild the source release from a clean tree")
    desktop = check_desktop(version, hashes, require_signed=True)
    doctor = json.loads((directory / "release-doctor.json").read_bytes())
    runtime = doctor["runtime"]
    if (not doctor["ok"] or runtime["mode"] != "BUNDLED" or runtime["version"] != version
            or runtime["source_sha256"] != source["source_sha256"]
            or runtime["executable_sha256"] != desktop["sha256"]):
        raise ValueError("Run the packaged doctor for this release first")
    commit = git("log", "-1", "--format=%H", "--", "artifacts/SHA256SUMS").decode().strip()
    body = {name: (directory / name).read_bytes() for name in FILES}
    checksums = "".join(f"{sha(data)}  {name}\n" for name, data in body.items()).encode()
    if (git("show", commit + ":artifacts/SHA256SUMS") != checksums
            or checksums != (directory / "SHA256SUMS").read_bytes()
            or sha(body["A2N.exe"]) != desktop["sha256"]):
        raise ValueError("All six files must match the committed SHA256SUMS")
    body["SHA256SUMS"] = checksums
    for name in EXTRAS:
        data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        if sha(data) != hashes[name]:
            raise ValueError("Source file changed during assembly")
        body[name] = data
    for name in ("START-HERE.html", "TRY-A2N.cmd"):
        body[name] = render(name, version, desktop["sha256"], commit)
    summary = {"version": version, "source_sha256": source["source_sha256"],
               "release_commit": commit, "source_commit": source["git_commit"],
               "checksums": f"https://github.com/denggl123/a2a/blob/{commit}/artifacts/SHA256SUMS",
               "verified": ["archive_contents", "project_publisher_signature", "packaged_doctor",
                            "source_digest", "six_release_checksums"],
               "file_sha256": {name: sha(data) for name, data in body.items()}}
    body["KIT.json"] = (json.dumps(summary, indent=2, sort_keys=True) + "\n").encode()
    return f"A2N-{version}-Windows.zip", body


def make_archive(body):
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in sorted(body.items()):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_STORED)
    return target.getvalue()


def verify_archive(path, body):
    with zipfile.ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted(body):
            raise ValueError("Unexpected, missing or duplicate files")
        for entry in archive.infolist():
            expected = body[entry.filename]
            if (entry.file_size != len(expected) or entry.compress_type != zipfile.ZIP_STORED
                    or archive.read(entry) != expected):
                raise ValueError("File mismatch inside Windows kit")


def check_digest(name, raw):
    record = (HERE / "SHA256SUMS").read_text(encoding="ascii")
    if record.splitlines() != [f"{sha(raw)}  {name}"]:
        raise ValueError("ZIP digest differs from distribution/windows/SHA256SUMS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check the existing kit without changing files")
    args = parser.parse_args()
    name, body = assemble()
    output = ROOT / "artifacts" / name
    raw = make_archive(body)
    if not args.check and not output.exists():
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            candidate = Path(tmp) / name
            candidate.write_bytes(raw)
            verify_archive(candidate, body)
            # Exclusive create. Never overwrite another distribution of this version.
            with output.open("xb") as target:
                target.write(raw)
    verify_archive(output, body)
    if output.read_bytes() != raw:
        raise ValueError("A different kit exists for this release")
    if args.check:
        check_digest(name, raw)
    print(json.dumps({"artifact": name, "bytes": len(raw), "sha256": sha(raw), "files": len(body)}))


if __name__ == "__main__":
    main()
