#!/usr/bin/env python3
"""Smoke-test the installed first-run demo from outside the checkout."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = REPO_ROOT / "examples" / "group_todo_demo" / "messages.json"
COMMAND_TIMEOUT_SECONDS = 240


def _run_command(
    label: str,
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    install: bool = False,
) -> subprocess.CompletedProcess[str]:
    print(f"\n=== {label} ===", flush=True)
    print(f"cwd: {cwd}", flush=True)
    print(f"command: {command!r}", flush=True)
    try:
        process = subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{label} exceeded {COMMAND_TIMEOUT_SECONDS} seconds") from error
    except OSError as error:
        raise RuntimeError(f"could not start {label}: {error}") from error

    if process.stdout:
        print(process.stdout, end="" if process.stdout.endswith("\n") else "\n", flush=True)
    if process.stderr:
        print(process.stderr, end="" if process.stderr.endswith("\n") else "\n", file=sys.stderr, flush=True)
    print(f"exit code: {process.returncode}", flush=True)
    if process.returncode:
        hint = ""
        if install:
            hint = (
                " Offline installation is intentional: make setuptools>=77 available to the "
                "base Python and install this project's runtime dependencies there first; "
                "this smoke does not access an index or resolve dependencies."
            )
        elif label.startswith("Run first-run demo"):
            hint = (
                " The demo uses the runner's already-installed runtime dependencies; "
                "install the project dependencies in the base Python and retry."
            )
        raise RuntimeError(f"{label} failed with exit code {process.returncode}.{hint}")
    return process


def _clean_environment(root: Path, venv_bin: Path) -> dict[str, str]:
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    return {
        "HOME": str(home),
        "PATH": os.pathsep.join((str(venv_bin), os.defpath)),
        "TMPDIR": str(root),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_NO_INDEX": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_INPUT": "1",
    }


def _stage_demo(temp_root: Path) -> tuple[Path, Path]:
    staging = temp_root / "staging"
    relative_paths = (
        "scripts/demo_group_todos.py",
        "scripts/demo_wechat_actions.py",
        "scripts/smoke_wechat_digest.py",
        "examples/group_todo_demo/messages.json",
    )
    for relative_path in relative_paths:
        destination = staging / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / relative_path, destination)
    return (
        staging / "scripts" / "demo_group_todos.py",
        staging / "examples" / "group_todo_demo" / "messages.json",
    )


def _check_demo_output(stdout: str, workspace: Path) -> None:
    for marker in (
        "日期范围：2026-12-18 至 2026-12-18",
        "负责人筛选：姓名:合成负责人甲",
        "first-run-action-005",
        "回放完成：群聊待办摘要、筛选与已启用的回查和导出均已在本机执行。",
    ):
        if marker not in stdout:
            raise AssertionError(f"demo output is missing expected marker: {marker}")

    markdown_path = workspace / "runs" / "demo-outputs" / "群聊待办清单.md"
    checklist_items = re.findall(
        r"(?m)^- \[ \] (.+)$", markdown_path.read_text(encoding="utf-8")
    )
    if len(checklist_items) != 2:
        raise AssertionError(f"expected two filtered tasks, found {len(checklist_items)}")
    for expected_task in ("整理支付迁移检查表", "提交灰度验收记录"):
        if not any(expected_task in item and "负责人：合成负责人甲" in item for item in checklist_items):
            raise AssertionError(f"filtered Markdown is missing task: {expected_task}")
    for excluded_task in ("复核数据回滚步骤", "整理日期范围外的演示备注"):
        if any(excluded_task in item for item in checklist_items):
            raise AssertionError(f"filtered Markdown unexpectedly contains task: {excluded_task}")


def main() -> int:
    original_fixture = DEFAULT_FIXTURE.read_bytes()
    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="wechat-first-run-local-", dir=temporary_parent) as name:
        temp_root = Path(name)
        workspace = temp_root / "workspace"
        workspace.mkdir()
        demo_script, staged_fixture = _stage_demo(temp_root)
        if staged_fixture.read_bytes() != original_fixture:
            raise AssertionError("staged default demo fixture differs from the repository fixture")

        venv_path = temp_root / "venv"
        venv_bin = venv_path / ("Scripts" if os.name == "nt" else "bin")
        venv_python = venv_bin / ("python.exe" if os.name == "nt" else "python")
        environment = _clean_environment(temp_root, venv_bin)
        _run_command(
            "Create temporary virtual environment",
            [sys.executable, "-m", "venv", "--system-site-packages", str(venv_path)],
            cwd=workspace,
            environment=environment,
        )
        _run_command(
            "Install local project without network or dependency resolution",
            [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-input",
                "--no-index",
                "--no-deps",
                "--no-build-isolation",
                str(REPO_ROOT),
            ],
            cwd=workspace,
            environment=environment,
            install=True,
        )
        _run_command(
            "Verify project import comes from temporary virtual environment",
            [
                str(venv_python),
                "-c",
                (
                    "from pathlib import Path\n"
                    "import sys, sysconfig\n"
                    "import G4W.wechat.group_digest as digest\n"
                    "site_packages = Path(sysconfig.get_paths()['purelib']).resolve()\n"
                    "assert sys.prefix != sys.base_prefix, 'not running in a virtual environment'\n"
                    "source = Path(digest.__file__).resolve()\n"
                    "assert source.is_relative_to(site_packages), f'project import is not installed in venv: {source}'\n"
                    "print(f'G4W.wechat.group_digest -> {source}')\n"
                ),
            ],
            cwd=workspace,
            environment=environment,
        )
        demo = _run_command(
            "Run first-run demo from outside repository",
            [str(venv_python), str(demo_script), "--workspace", str(workspace)],
            cwd=workspace,
            environment=environment,
        )

        if DEFAULT_FIXTURE.read_bytes() != original_fixture:
            raise AssertionError("repository default demo fixture changed during replay")
        if staged_fixture.read_bytes() != original_fixture:
            raise AssertionError("staged default demo fixture changed during replay")
        _check_demo_output(demo.stdout, workspace)

    print("PASS: offline install, external first-run demo, filtering, source lookup, and fixture integrity.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
