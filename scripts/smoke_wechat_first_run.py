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
import json


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = REPO_ROOT / "examples" / "group_todo_demo" / "messages.json"
FIRST_RUN_FIXTURE = REPO_ROOT / "examples" / "first_run" / "group_messages.json"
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


def _check_first_run_output(
    stdout: str,
    expected_groups: tuple[str, ...],
    expected_message_ids: tuple[str, ...],
    fixture_messages: dict[str, dict],
) -> None:
    actual_groups = tuple(re.findall(r"(?m)^### 群：(.+)$", stdout))
    if actual_groups != expected_groups:
        raise AssertionError(f"unexpected first-run groups: {actual_groups!r}")

    todo_sections = re.findall(r"(?ms)^## 待办事项\s*(.*?)(?=^## |\Z)", stdout)
    actual_message_ids = tuple(
        message_id
        for section in todo_sections
        for message_id in re.findall(r"消息 ID：`([^`]+)`", section)
    )
    if actual_message_ids != expected_message_ids:
        raise AssertionError(
            f"unexpected first-run todo source IDs: {actual_message_ids!r}; "
            f"expected {expected_message_ids!r}"
        )

    for message_id in expected_message_ids:
        source_text = fixture_messages[message_id]["text"]
        if f"> {source_text}" not in stdout:
            raise AssertionError(f"first-run output is missing source quote: {message_id}")
    if "本地演示已结束；未建立任何外部连接，也未修改默认业务数据库。" not in stdout:
        raise AssertionError("first-run output is missing its local-only boundary marker")


def _check_installed_first_run_demo(
    venv_bin: Path,
    venv_python: Path,
    temp_root: Path,
    base_environment: dict[str, str],
) -> None:
    fixture_data = json.loads(FIRST_RUN_FIXTURE.read_text(encoding="utf-8"))
    fixture_messages = {
        message["messageId"]: message for message in fixture_data["messages"]
    }
    fixture_bytes = FIRST_RUN_FIXTURE.read_bytes()
    demo_workspace = temp_root / "first-run-workspace"
    demo_workspace.mkdir()
    demo_tmp = temp_root / "first-run-tmp"
    demo_tmp.mkdir()
    default_workspace = temp_root / "default-business-workspace"
    default_workspace.mkdir()
    environment = {
        **base_environment,
        "TMPDIR": str(demo_tmp),
        "G4W_WORKSPACE_ROOT": str(default_workspace),
    }

    console_script = venv_bin / (
        "g4w-wechat-todos-demo.exe" if os.name == "nt" else "g4w-wechat-todos-demo"
    )
    if not console_script.is_file():
        raise AssertionError(f"installed console script is missing: {console_script}")

    _run_command(
        "Verify installed first-run package and fixture",
        [
            str(venv_python),
            "-c",
            (
                "from pathlib import Path\n"
                "import sysconfig\n"
                "from G4W.wechat import first_run_demo\n"
                "source = Path(first_run_demo.__file__).resolve()\n"
                "site_packages = Path(sysconfig.get_paths()['purelib']).resolve()\n"
                "fixture = first_run_demo._fixture_path().resolve()\n"
                "installed_fixture = (Path(sysconfig.get_path('data')) / 'share' / "
                "'generic-wechat-agent' / 'examples' / 'first_run' / 'group_messages.json').resolve()\n"
                "assert source.is_relative_to(site_packages), source\n"
                "assert fixture == installed_fixture, fixture\n"
                "print('installed package and packaged fixture verified')\n"
            ),
        ],
        cwd=demo_workspace,
        environment=environment,
    )

    cases = (
        ("default", [], ("示例项目群", "示例讨论群"), (
            "first-run-ops-action-002",
            "first-run-ops-action-003",
            "first-run-support-action-002",
            "first-run-support-action-003",
        )),
        ("group filter", ["--group", "示例项目群"], ("示例项目群",), (
            "first-run-ops-action-002",
            "first-run-ops-action-003",
        )),
        ("assignee filter", ["--assignee", "小林"], ("示例项目群", "示例讨论群"), (
            "first-run-ops-action-002",
        )),
        ("combined filter", ["--group", "示例项目群", "--assignee", "小林"], ("示例项目群",), (
            "first-run-ops-action-002",
        )),
        ("non-matching combined filter", ["--group", "示例讨论群", "--assignee", "小林"], ("示例讨论群",), ()),
    )
    for label, arguments, expected_groups, expected_ids in cases:
        demo = _run_command(
            f"Run installed first-run demo: {label}",
            [str(console_script), "--offline", *arguments],
            cwd=demo_workspace,
            environment=environment,
        )
        _check_first_run_output(demo.stdout, expected_groups, expected_ids, fixture_messages)
        if str(REPO_ROOT) in demo.stdout:
            raise AssertionError("installed first-run demo unexpectedly read from the checkout")

    if list(demo_tmp.iterdir()):
        raise AssertionError("first-run demo left temporary data behind")
    if (default_workspace / "runtime" / "G4W-data").exists():
        raise AssertionError("first-run demo wrote into the default business database path")
    if FIRST_RUN_FIXTURE.read_bytes() != fixture_bytes:
        raise AssertionError("first-run demo modified the repository fixture")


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
        _check_installed_first_run_demo(venv_bin, venv_python, temp_root, environment)

    print(
        "PASS: offline install, legacy first-run demo, installed offline entry, "
        "group/assignee filters, source lookup, temp cleanup, and fixture integrity."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
