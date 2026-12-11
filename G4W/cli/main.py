import argparse
import json
import os
import signal
import subprocess
from pathlib import Path

from ..core.config import Config
from ..memory.migration import bind_legacy_user, migrate_legacy


def _read_pid(path: Path) -> int:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _write_pid(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_pid(path)
    if existing and existing != os.getpid() and _pid_is_running(existing):
        raise RuntimeError(f"G4W is already running (pid={existing})")
    path.write_text(f"{os.getpid()}\n", encoding="utf-8")


def _remove_own_pid(path: Path) -> None:
    if _read_pid(path) == os.getpid():
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def stop_service(config: Config) -> dict:
    pid = _read_pid(config.pid_file)
    if not pid:
        return {"ok": True, "stopped": False, "message": "G4W is not running"}
    if not _pid_is_running(pid):
        config.pid_file.unlink(missing_ok=True)
        return {"ok": True, "stopped": False, "pid": pid, "message": "Removed stale PID file"}
    config.stop_marker_file.write_text(json.dumps({"pid": pid, "requestedAt": __import__("time").time()}), encoding="utf-8")
    if os.name == "nt":
        result = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "taskkill failed").strip())
    else:
        os.kill(pid, signal.SIGTERM)
    config.pid_file.unlink(missing_ok=True)
    return {"ok": True, "stopped": True, "pid": pid}


def main():
    parser = argparse.ArgumentParser(
        prog="python -m G4W",
        description=(
            "运行 G4W 微信智能助手和管理命令。使用 web 启动本地控制台后，"
            "可在「咨询收件箱」置顶会话、筛选未读并手动标记已读或未读。"
        ),
        epilog=(
            "优惠券活动在本地控制台创建和管理：先运行 `python -m G4W web`，\n"
            "再打开 http://127.0.0.1:8765。用户通过公众号发送活动关键词领取，\n"
            "店员可在控制台打开核销页扫描券码。\n"
            "会话置顶与未读：运行 `python -m G4W web --host 127.0.0.1 --port 8765`，\n"
            "打开控制台的「咨询收件箱」，使用会话卡片上的「置顶／取消置顶」和\n"
            "「标记未读／标记已读」操作；置顶和未读状态刷新后仍会保留，列表顶部显示未读数量。\n"
            "优惠券详情见 docs/coupon-redemption.md。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "command",
        choices=("start", "stop", "monitor", "login", "accounts", "doctor", "prepare", "key", "init-env", "sync-runtime-paths", "migrate", "bind-legacy", "export-public-sops", "web", "cli"),
        nargs="?",
        default="start",
        help="要运行的命令；web 启动控制台以管理咨询会话置顶和未读状态（默认为 start）",
    )
    parser.add_argument("--source", default="", help="迁移或导入时使用的来源目录")
    parser.add_argument("--target", default="", help="导出时使用的目标目录")
    parser.add_argument("--sender", default="", help="当前微信用户标识")
    parser.add_argument("--legacy-sender", default="", help="旧数据中的微信用户标识")
    parser.add_argument("--host", default="localhost", help="控制台监听地址（默认 localhost）")
    parser.add_argument("--port", type=int, default=8765, help="控制台监听端口（默认 8765）")
    parser.add_argument("--use-model", action="store_true", help="为本地通道启用已配置的主控模型")
    args = parser.parse_args()
    if args.command == "web":
        import uvicorn

        from ..web.app import create_app

        if args.host not in {"localhost", "127.0.0.1", "::1"} and not os.getenv("G4W_WEB_TOKEN"):
            parser.error("监听非本机地址前，请先设置 G4W_WEB_TOKEN")
        uvicorn.run(create_app(use_model=args.use_model), host=args.host, port=args.port)
        return
    if args.command == "cli":
        import asyncio

        from ..channels.cli import run_cli

        asyncio.run(run_cli(Config.load(), use_model=args.use_model))
        return
    if args.command in ("prepare", "key", "init-env", "sync-runtime-paths"):
        from .initializer import interactive_env, interactive_ga_key, prepare_portable, safe_json, sync_runtime_paths
        if args.command == "prepare":
            result = prepare_portable()
        elif args.command == "key":
            result = interactive_ga_key()
        elif args.command == "init-env":
            result = interactive_env()
        else:
            result = sync_runtime_paths()
        print(safe_json(result))
        if not result.get("ok", False):
            raise SystemExit(1)
        return
    if args.command == "export-public-sops":
        if not args.target:
            parser.error("export-public-sops requires --target")
        from ..memory.sop_catalog import SopCatalog

        package = Path(__file__).resolve().parents[1]
        result = SopCatalog(package / "memory" / "sop").export_public(Path(args.target))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    config = Config.load()
    if args.command == "stop":
        print(json.dumps(stop_service(config), ensure_ascii=False, indent=2))
        return
    if args.command == "monitor":
        from .monitor import ModelLogMonitor
        raise SystemExit(ModelLogMonitor(config.state_dir, config.pid_file).run())
    if args.command == "migrate":
        if not args.source:
            parser.error("migrate requires --source")
        print(json.dumps(migrate_legacy(Path(args.source), config.state_dir), ensure_ascii=False, indent=2))
        return
    if args.command == "bind-legacy":
        if not args.sender or not args.legacy_sender:
            parser.error("bind-legacy requires --sender and --legacy-sender")
        print(json.dumps(bind_legacy_user(config.state_dir, args.sender, args.legacy_sender), ensure_ascii=False, indent=2))
        return
    from ..core.service import G4WService

    service = G4WService(config)
    if args.command == "login":
        print(json.dumps(service.login(), ensure_ascii=False, indent=2))
    elif args.command == "accounts":
        accounts = service.channel.accounts.read().get("accounts", {})
        print(json.dumps({"accounts": [{key: value.get(key) for key in ("accountId", "baseUrl", "userId", "savedAt")} for value in accounts.values()]}, ensure_ascii=False, indent=2))
    elif args.command == "doctor":
        print(json.dumps(service.doctor(), ensure_ascii=False, indent=2))
    else:
        config.stop_marker_file.unlink(missing_ok=True)
        _write_pid(config.pid_file)
        try:
            service.run()
        finally:
            _remove_own_pid(config.pid_file)
