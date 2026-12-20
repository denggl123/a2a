"""Verify release metadata, docs and optionally the exact source/desktop artifacts."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
from build_sdk_bundle import PACKAGES, source_hashes, release_files, source_digest, check


def check_metadata():
    version = (ROOT / 'VERSION').read_text().strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:[ab]\d+)?', version):
        raise ValueError('Invalid canonical VERSION')
    for name in PACKAGES:
        project = tomllib.loads((ROOT / 'packages' / name / 'pyproject.toml').read_text(encoding='utf-8'))['project']
        if project['version'] != version or project.get('license') != 'Apache-2.0':
            raise ValueError('Package version/license mismatch: ' + name)
        if (ROOT / 'packages' / name / 'LICENSE').read_bytes() != (ROOT / 'LICENSE').read_bytes():
            raise ValueError('Distribution license mismatch: ' + name)
    from a2n_sdk.version import __version__
    if __version__ != version:
        raise ValueError('Runtime product version mismatch')
    included = {p.resolve() for p in release_files()}
    for filename in ('README.md', 'docs/README.md', 'docs/RELEASING.md', 'docs/INTEGRATIONS.md',
                     'docs/PILOT.md', 'docs/PILOT.en.md', 'examples/first_trade.ipynb',
                     'examples/interop/a2n_mcp.py', 'examples/interop/check_stdio.py',
                     'examples/text_inspector/check.json', 'examples/text_inspector/agent.py',
                     'examples/table_markdown/agent.py', 'examples/table_markdown/check.json',
                     'examples/table_markdown/card.json', 'examples/table_markdown/trial.py',
                     'examples/table_markdown/compare.py', 'examples/table_markdown/Dockerfile',
                     'examples/table_markdown/README.md', 'examples/table_markdown/README.en.md',
                     'docs/AUTOMATIC-SETTLEMENT.md', 'docs/PROJECT-STATUS.md', 'scripts/README.md',
                     'LICENSE', 'NOTICE', 'CONTRIBUTING.md', 'SECURITY.md', 'CHANGELOG.md'):
        if not (ROOT / filename).is_file() or (ROOT / filename).resolve() not in included:
            raise ValueError('Missing publication document: ' + filename)
    # Enforce live documentation entry points; historical records have their own archive index.
    # English counterparts are checked the same way: a dead link there is invisible to
    # Chinese readers, so nothing else would ever catch it.
    for filename in ('README.md', 'README.en.md', 'packages/a2n-sdk/README.md', 'docs/README.md',
                     'docs/README.en.md', 'docs/RELEASING.md', 'docs/RELEASING.en.md',
                     'docs/INTEGRATIONS.md', 'docs/INTEGRATIONS.en.md', 'docs/PILOT.md', 'docs/PILOT.en.md',
                     'docs/AUTOMATIC-SETTLEMENT.md', 'docs/AUTOMATIC-SETTLEMENT.en.md',
                     'docs/PROJECT-STATUS.md', 'docs/PROJECT-STATUS.en.md',
                     'examples/table_markdown/README.md', 'examples/table_markdown/README.en.md',
                     'scripts/README.md', 'docker/README.md'):
        path = ROOT / filename
        for target in re.findall(r'\]\(([^)]+)\)', path.read_text(encoding='utf-8')):
            if '://' in target or target.startswith('#'):
                continue
            target = target.split('#', 1)[0].strip('<>')
            resolved = (path.parent / target).resolve()
            if not resolved.exists() or not (resolved in included or
                    (resolved.is_dir() and any(p.is_relative_to(resolved) for p in included))):
                raise ValueError(f'Broken documentation link: {filename}: {target}')
    return version


def check_desktop(version, hashes, *, doctor=False, require_signed=False):
    path = ROOT / 'artifacts/A2N.exe'
    report = json.loads((ROOT / 'artifacts/A2N-desktop.manifest.json').read_text(encoding='utf-8'))
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    if (report.get('version') != version or report.get('source_sha256') != source_digest(hashes)
            or report.get('file_sha256') != hashes or report.get('sha256') != checksum
            or report.get('bytes') != path.stat().st_size):
        raise ValueError('Desktop artifact is outdated or its metadata differs from the sources')
    signature = report.get('publisher_signature')
    if require_signed and not signature:
        raise ValueError('Trusted publication requires a persistent publisher signature')
    if signature:
        from a2n_sdk.experience import unsigned
        from a2n_node.feedback_identity import verifier_for
        manifest = json.loads(path.with_name(path.name + '.release.json').read_text(encoding='utf-8'))
        if (manifest['sha256'] != checksum or manifest['size'] != path.stat().st_size
                or manifest['author_did'] != signature['author_did']
                or not verifier_for()(manifest['proof'], unsigned(manifest))):
            raise ValueError('Desktop publisher signature mismatch')
    if doctor:
        output = ROOT / 'artifacts/release-doctor.json'
        subprocess.run([str(path), 'doctor', '--report', str(output)], check=True, timeout=120)
        result = json.loads(output.read_text(encoding='utf-8'))
        runtime = result['runtime']
        if (not result['ok'] or runtime['version'] != version or runtime['source_sha256'] != source_digest(hashes)
                or runtime['executable_sha256'] != checksum or runtime['mode'] != 'BUNDLED'):
            raise ValueError('The executable did not run the expected bundled sources')
        with tempfile.TemporaryDirectory(prefix='a2n-release-trial-') as tmp:
            trial = Path(tmp) / 'trial.json'
            subprocess.run([str(path), 'first-trade', '--quantity', '51', '--report', str(trial)],
                           check=True, timeout=120)
            trade = json.loads(trial.read_text(encoding='utf-8'))
            if (not trade['ok'] or trade['version'] != version or not trade['verified_delivery']
                    or trade['result']['lowest_complete'] != ['A'] or trade['result']['total_cents'] != 5700
                    or trade['executions'] != 1 or trade['public_samples'] != 1
                    or not trade['replay_reused'] or trade['settlement'] != 'NOT_REQUIRED'):
                raise ValueError('The packaged first trade did not produce the expected public sample')
            check_provider(path, Path(tmp), version)
    return {'sha256': checksum, 'signed': bool(signature), 'doctor': doctor,
            'first_trade': doctor, 'provider_check': doctor}


def check_provider(executable, directory, version):
    """Require the packaged CLI to make one real call to an isolated local service."""
    import importlib.util
    import threading
    from http.server import ThreadingHTTPServer

    example = ROOT / 'examples/text_inspector'
    spec = importlib.util.spec_from_file_location('release_text_inspector', example / 'agent.py')
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    with ThreadingHTTPServer(('127.0.0.1', 0), agent.Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for execute in (False, True):
                out = directory / ('delivery.json' if execute else 'offline.json')
                args = [str(executable), 'check-provider', '--case', str(example / 'check.json'),
                        '--endpoint', f'http://127.0.0.1:{server.server_port}/invoke', '--report', str(out)]
                subprocess.run(args + (['--execute'] if execute else []), check=True, timeout=120)
                raw = out.read_text(encoding='utf-8')
                check_result = json.loads(raw)
                if (not check_result['ok'] or check_result['version'] != version
                        or check_result['executions'] != int(execute)
                        or agent.Handler.counts['requests'] != int(execute)
                        or any(s in raw for s in ('Hello', '127.0.0.1', 'did:a2n:', 'task_id'))):
                    raise ValueError('Unexpected packaged provider check')
            if (not check_result['expected_matched'] or not check_result['verified_delivery']
                    or not check_result['replay_reused'] or check_result['public_samples'] != 1
                    or check_result['settlement'] != 'NOT_REQUIRED'):
                raise ValueError('Provider check did not verify a single free delivery')
        finally:
            server.shutdown()
            thread.join(5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', action='store_true')
    parser.add_argument('--desktop', action='store_true')
    parser.add_argument('--doctor', action='store_true')
    parser.add_argument('--require-signed', action='store_true')
    args = parser.parse_args(argv)
    version = check_metadata()
    hashes = source_hashes(release_files())
    result = {'ok': True, 'version': version, 'packages': len(PACKAGES), 'source_sha256': source_digest(hashes)}
    if args.artifacts:
        result['source_archive'] = check(ROOT / 'artifacts/a2n-sdk-server.tar.gz', hashes)['sha256']
    if args.desktop or args.doctor or args.require_signed:
        result['desktop'] = check_desktop(version, hashes, doctor=args.doctor, require_signed=args.require_signed)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    main()
