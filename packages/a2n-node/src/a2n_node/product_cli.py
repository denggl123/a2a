"""Whole desktop SDK product entry; the dependency-free Python SDK remains a library."""
from __future__ import annotations

import argparse
import importlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
import webbrowser

from a2n_sdk import cli_i18n

MODULES = ("a2n_kernel", "a2n_p2p", "a2n_acceptance", "a2n_sdk", "a2n_node")


def runtime_info():
    from a2n_sdk.version import __version__
    bundled = bool(getattr(sys, "frozen", False))
    digest = None
    if bundled:
        hasher = hashlib.sha256()
        with Path(sys.executable).open("rb") as stream:
            while chunk := stream.read(262144):
                hasher.update(chunk)
        digest = hasher.hexdigest()
    from importlib.resources import files
    stamp = files("a2n_node").joinpath("build-info.json")
    build = json.loads(stamp.read_text(encoding="utf-8")) if stamp.is_file() else {}
    from .process_limits import status
    return {"mode": "BUNDLED" if bundled else "SOURCE", "pid": os.getpid(),
            "version": __version__, "source_sha256": build.get("source_sha256"),
            "executable_sha256": digest, "resource_limits": status()}


def runtime_command(module, arguments=(), *, executable=None):
    binary = executable or sys.executable
    bundled = getattr(sys, "frozen", False) or Path(binary).name.lower() == "a2n.exe"
    return ([binary, "internal-run", module] if bundled else [binary, "-m", module]) + list(arguments)


def default_home():
    if os.environ.get('A2N_HOME'):
        return Path(os.environ['A2N_HOME']).expanduser().resolve()
    # A portable installation can keep one shared home beside its launchers.
    # This also avoids different user-profile file views in scheduled sessions.
    config = Path.cwd() / '.a2n-local.json'
    if config.exists():
        home = Path(json.loads(config.read_text(encoding='utf-8-sig'))['home'])
        if not home.is_absolute():
            raise ValueError('Portable SDK home must be an absolute path')
        return home
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "A2N" / "node"


def health_snapshot(port):
    """Read one validated response so a stop cannot split readiness/home checks."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            result = json.loads(r.read(4096))
        return result if result.get("ok") is True and result.get("service") == "a2n-runtime" else None
    except (OSError, ValueError):
        return None


def health(port, home=None):
    result = health_snapshot(port)
    correct_home = home is None or (result or {}).get("instance_key") == hashlib.sha256(
        os.path.normcase(str(Path(home).expanduser().resolve())).encode()).hexdigest()
    return result is not None and correct_home


def doctor(report_path=None):
    """Import every installed package, then smoke test an isolated full node."""
    # A subprocess owns this temporary home. No existing identity/database is read.
    with tempfile.TemporaryDirectory(prefix="a2n-doctor-") as tmp:
        from .home import use_home
        use_home(tmp)
        for module in MODULES:
            importlib.import_module(module)
        # These native backends load lazily during ordinary node startup. Verify
        # them before advertising a complete installation or accepting an upgrade.
        from wasmtime import Engine, Module
        Module(Engine(), '(module)')
        from PIL import Image
        import io
        image_bytes = io.BytesIO()
        Image.new('RGB', (1, 1)).save(image_bytes, format='PNG')
        if not image_bytes.getvalue().startswith(b'\x89PNG\r\n\x1a\n'):
            raise RuntimeError('PRODUCT_IMAGE_BACKEND_UNAVAILABLE: 图像预览执行后端未就绪')
        from .x402.evm import self_test as x402_self_test
        x402_self_test()
        from .daemon import Daemon
        from .protection import system_protector
        # Real platform protection is part of install readiness (DPAPI on Windows).
        daemon = Daemon(tmp, port=0, protector=system_protector()).start()
        try:
            daemon.store.put("doctor", "roundtrip", {"ok": True})
            if daemon.store.get("doctor", "roundtrip") != {"ok": True}:
                raise RuntimeError("PRODUCT_ENCRYPTED_STORAGE_UNHEALTHY: 加密存储读写检查失败")
            port = urlsplit(daemon.runtime.local_base_url).port
            if not health(port):
                raise RuntimeError("PRODUCT_HTTP_ENTRY_UNAVAILABLE: 本机 HTTP 入口未就绪")
            request = daemon.coord_network._envelope("PROBE", {"nonce": "doctor"}, daemon.identity.did)
            from a2n_sdk.coordination import CoordFailure
            try:
                reply = daemon.public_coordination.handle("PROBE", request)
            except CoordFailure as exc:
                # 认证后的失败现在抛 CoordFailure（带已签名 ERROR 封套），不再是裸异常。
                raise RuntimeError(f"PRODUCT_COORD_SELFTEST_FAILED: 本机公共协调自检失败：{exc}") from exc
            daemon.coord_network._check_response(reply, request, daemon.identity.did)
            if not all((daemon.calls, daemon.trials, daemon.feedback, daemon.coordination,
                        daemon.public_coordination, daemon.coord_mailbox, daemon.coord_neighbors,
                        daemon.selection, daemon.selection_facts, daemon.selection_metadata,
                        daemon.task_quality, daemon.calibration)):
                raise RuntimeError("PRODUCT_WIRING_INCOMPLETE: 产品模块装配不完整")
            report = {"ok": True, "packages": len(MODULES), "product": "A2N desktop SDK", "runtime": runtime_info(),
                              "backends": {"wasm_compile": True, "png_encode": True, "x402_signatures": True},
                              "features": ["console", "supply", "projection", "signed_calls", "trials",
                                           "samples", "bilateral_feedback", "coordination", "coord_mailbox",
                                           "coord_neighbors", "public_experience", "reputation_shadow", "local_policy",
                                           "metadata_mailbox_v2", "local_selection_v1", "personal_selection_profiles",
                                           "bounded_selection_refresh", "feedback_v2", "task_rubric_reviews", "local_empirical_calibration",
                                           "portable_backup", "bilateral_negotiation",
                                           "fixed_free_contracts", "reconnect_sampling", "wasm_agent_packages", "private_assets", "encrypted_asset_mailbox", "x402_v2_exact_evm"],
                              "settlement": "not_configured"}
            if report_path:
                Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                             encoding="utf-8", newline="\n")
            print(json.dumps(report, ensure_ascii=False))
        finally:
            daemon.stop()
    return 0


def start_background(home, port, extra, *, open_browser=False, executable=None):
    if port <= 0:
        raise ValueError("PRODUCT_DAEMON_NEEDS_FIXED_PORT: 后台启动必须指定固定端口")
    url = f"http://127.0.0.1:{port}/console"
    if health(port):
        if not health(port, home):
            raise RuntimeError(f"PORT_TAKEN_BY_OTHER_NODE: 端口 {port} 已由另一份节点目录使用，请另选 --port")
        print(cli_i18n.t("cli.sdk.running", url=url))
        if open_browser:
            webbrowser.open(url)
        return 0
    home = Path(home).expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    log = home / "node.log"
    module = "a2n_node.desktop" if not extra else "a2n_node"
    command = runtime_command(module, [*(["serve"] if module == "a2n_node" else []),
        "--home", str(home), "--port", str(port), *extra], executable=executable)
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    if getattr(sys, "frozen", False):
        # The daemon outlives this launcher and needs its own extracted runtime.
        kwargs["env"] = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    with log.open("ab", buffering=0) as output:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=output, **kwargs)
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if health(port, home):
            print(cli_i18n.t("cli.sdk.started", url=url, home=home))
            if open_browser:
                webbrowser.open(url)
            return 0
        if process.poll() is not None:
            # A duplicate launcher may have exited normally after reusing the
            # serving process. Check that process before interpreting the exit.
            raise RuntimeError(f"PRODUCT_NODE_START_FAILED: 节点启动失败，查看日志：{log}")
        time.sleep(.1)
    # Keep a slow healthy startup observable; report failure instead of fake success.
    raise RuntimeError(f"PRODUCT_NODE_NOT_READY: 节点尚未就绪，查看日志：{log}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        # 语言必须在 argparse 之前定：`parse_known_args` 会把不认识的参数透传给
        # 子命令，`--lang` 留在 argv 里就会变成节点进程的启动参数。
        argv = cli_i18n.configure(argv)
    except ValueError as exc:
        print(cli_i18n.error_text(exc), file=sys.stderr)
        return 2
    t = cli_i18n.t
    parser = argparse.ArgumentParser(prog="a2n-sdk", description=t("cli.sdk.description"),
                                     epilog=t("cli.common.language_hint"))
    sub = parser.add_subparsers(dest="command")
    start = sub.add_parser("start", help=t("cli.sdk.start.help"))
    start.add_argument("--home")
    start.add_argument("--port", type=int, default=8771)
    start.add_argument("--background", action="store_true", help=t("cli.sdk.start.background"))
    start.add_argument("--open", action="store_true", help=t("cli.sdk.start.open"))
    doctor_parser = sub.add_parser("doctor", help=t("cli.sdk.doctor.help"))
    doctor_parser.add_argument("--report")
    first = sub.add_parser("first-trade", help=t("cli.sdk.first_trade.help"),
                           description=t("cli.sdk.first_trade.help"))
    first.add_argument("--quantity", type=int, default=100, help=t("cli.sdk.first_trade.quantity"))
    first.add_argument("--report", help=t("cli.sdk.first_trade.report"))
    provider = sub.add_parser("check-provider", allow_abbrev=False, help=t("cli.sdk.provider.help"),
                              description=t("cli.sdk.provider.help"))
    provider.add_argument("--case", required=True, help=t("cli.sdk.provider.case"))
    provider.add_argument("--endpoint", required=True, help=t("cli.sdk.provider.endpoint"))
    provider.add_argument("--execute", action="store_true", help=t("cli.sdk.provider.execute"))
    provider.add_argument("--report", help=t("cli.sdk.first_trade.report"))
    autostart = sub.add_parser("autostart", help=t("cli.sdk.autostart.help"))
    autostart.add_argument("--home")
    autostart.add_argument("--port", type=int, default=8771)
    autostart.add_argument("--dry-run", action="store_true")
    restore = sub.add_parser("restore", help=t("cli.sdk.restore.help"))
    restore.add_argument("path")
    restore.add_argument("--home")
    restore.add_argument("--replace-identity", action="store_true")
    restore.add_argument("--restore-network", action="store_true")
    restore.add_argument("--password-file", help=t("cli.sdk.restore.password_file"))
    for name in ("request", "stop"):
        command = sub.add_parser(name, help=t("cli.sdk.request.help") if name == "request"
                                 else t("cli.sdk.stop.help"),
            description=(t("cli.sdk.request.description") if name == "request" else None))
        command.add_argument("--home")
        command.add_argument("--port", type=int, default=os.environ.get("A2N_PORT", "8771"))
    args, extra = parser.parse_known_args(argv if argv is not None else sys.argv[1:] or ["start", "--open"])
    try:
        # A first trade must not read or depend on an existing node's portable home.
        if hasattr(args, "home") and args.home is None:
            args.home = str(default_home())
        if args.command == "check-provider":
            if extra:
                provider.error(t("cli.sdk.provider.help"))
            from .provider_check import check
            if args.report:
                # Reserve the output first. A failed write must never cause a
                # second call to the upstream when reusing the same report path.
                with Path(args.report).open("x", encoding="utf-8") as file:
                    result = check(args.case, args.endpoint, execute=args.execute)
                    json.dump(result, file, indent=2)
            else:
                result = check(args.case, args.endpoint, execute=args.execute)
            print(json.dumps(result))
            return 0 if result["ok"] else 1
        if args.command == "first-trade":
            if extra or not 1 <= args.quantity <= 10000:
                first.error(t("cli.sdk.first_trade.quantity"))
            from .first_trade import run
            result = run(args.quantity)
            if args.report:
                with Path(args.report).open("x", encoding="utf-8") as file:
                    json.dump(result, file, ensure_ascii=False, indent=2)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "autostart":
            from .autostart import enable
            print(json.dumps(enable(args.home, args.port, dry_run=args.dry_run), ensure_ascii=False))
            return 0
        if args.command == "restore":
            import getpass
            from .backups import restore_offline
            from .protection import system_protector
            if args.password_file:
                path = Path(args.password_file)
                if not 12 <= path.stat().st_size <= 8192:
                    raise ValueError("RESTORE_PASSWORD_FILE_LENGTH: 恢复口令文件长度不正确")
                password = path.read_text(encoding="utf-8-sig").rstrip("\r\n")
            elif getattr(sys, "frozen", False) and not sys.stdin:
                raise ValueError("RESTORE_PASSWORD_FILE_REQUIRED: 请双击 A2N.exe 使用恢复页面，或指定 --password-file")
            else:
                password = getpass.getpass(t("cli.sdk.restore.password_prompt"))
            print(json.dumps(restore_offline(args.path, password, args.home, system_protector(),
                replace_identity=args.replace_identity, restore_network=args.restore_network), ensure_ascii=False))
            return 0
        if args.command in {"request", "stop"}:
            from a2n_sdk.client import NodeClient
            from a2n_sdk.storage import LocalStore
            from .protection import system_protector
            if not health(args.port, args.home):
                raise RuntimeError("PRODUCT_NODE_UNREACHABLE: 指定节点尚未就绪，或端口与节点目录不匹配")
            store = LocalStore(Path(args.home) / "runtime.db", system_protector())
            try:
                access = store.get("runtime_control", "access") or {}
            finally:
                store.close()
            if not access.get("token"):
                raise RuntimeError("PRODUCT_CONTROL_CREDENTIAL_MISSING: 节点未保存本机控制凭据，请重启节点")
            client = NodeClient(f"http://127.0.0.1:{args.port}", token=access["token"])
            if args.command == "stop":
                print(json.dumps(client.request("POST", "/v1/node/stop", {})))
                return 0
            from a2n_sdk.__main__ import main as request
            return request(extra, client=client)
        if args.command == "doctor":
            if extra:
                parser.error(t("cli.sdk.doctor.extra_args"))
            return doctor(args.report)
        if args.command == "start":
            if args.background:
                return start_background(args.home, args.port, extra, open_browser=args.open)
            if (Path(args.home) / "network.json").exists() and not extra:
                from .desktop import main as desktop
                if args.open:
                    webbrowser.open(f"http://127.0.0.1:{args.port}/console")
                return desktop(["--home", args.home, "--port", str(args.port)])
            from .__main__ import main as serve
            return serve(["serve", "--home", args.home, "--port", str(args.port),
                          *(["--open"] if args.open else []), *extra])
        parser.print_help()
        return 2
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(t("cli.sdk.failed", error=cli_i18n.error_text(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
