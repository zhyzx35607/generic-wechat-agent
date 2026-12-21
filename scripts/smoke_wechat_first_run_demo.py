#!/usr/bin/env python3
"""在干净虚拟环境中冒烟验证微信群待办首次体验演示。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


REPO_ROOT = Path(__file__).resolve().parents[1]
COMMAND_TIMEOUT_SECONDS = 240


def _show_output(label: str, value: str | bytes | None) -> None:
    print(f"--- {label} ---", flush=True)
    if value is None or value == "":
        print("（无输出）", flush=True)
        return
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    print(value, end="" if value.endswith("\n") else "\n", flush=True)


def _run_command(
    label: str,
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    print(f"\n=== {label} ===", flush=True)
    print(f"工作目录：{cwd}", flush=True)
    print(f"命令：{json.dumps(command, ensure_ascii=False)}", flush=True)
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
        _show_output("标准输出（超时前已捕获）", error.stdout)
        _show_output("标准错误（超时前已捕获）", error.stderr)
        raise RuntimeError(
            f"子命令超过 {COMMAND_TIMEOUT_SECONDS} 秒：{json.dumps(command, ensure_ascii=False)}"
        ) from error
    except OSError as error:
        print(f"启动子命令失败：{type(error).__name__}: {error}", flush=True)
        raise

    _show_output("标准输出", process.stdout)
    _show_output("标准错误", process.stderr)
    print(f"退出码：{process.returncode}", flush=True)
    if process.returncode != 0:
        raise RuntimeError(
            f"子命令失败，退出码 {process.returncode}："
            f"{json.dumps(command, ensure_ascii=False)}"
        )
    return process


def _clean_environment(root: Path, venv_bin: Path) -> dict[str, str]:
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    environment = {
        "HOME": str(home),
        "PATH": os.pathsep.join((str(venv_bin), os.defpath)),
        "TMPDIR": str(root),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_CACHE_DIR": str(root / "pip-cache"),
        "UV_CACHE_DIR": str(root / "uv-cache"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_INPUT": "1",
    }
    for variable in (
        "PIP_INDEX_URL",
        "PIP_EXTRA_INDEX_URL",
        "PIP_FIND_LINKS",
        "PIP_TRUSTED_HOST",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        if variable in os.environ:
            environment[variable] = os.environ[variable]
    return environment


def _stage_demo(temp_root: Path) -> Path:
    staging = temp_root / "staging"
    for relative_path in (
        "scripts/demo_group_todos.py",
        "scripts/demo_wechat_actions.py",
        "scripts/smoke_wechat_digest.py",
        "examples/group_todo_demo/messages.json",
    ):
        destination = staging / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / relative_path, destination)
    return staging / "scripts" / "demo_group_todos.py"


def _check_demo_result(stdout: str, workspace: Path) -> None:
    for marker in (
        "实际发送内容",
        "Markdown 待办清单已导出",
        "日期范围：2026-12-18 至 2026-12-18",
        "负责人筛选：姓名:合成负责人甲",
        "正式来源回查命令：/群摘要 2026-12-18 2026-12-18 负责人 姓名:合成负责人甲 回查 2",
        "回放完成：群聊待办摘要、筛选与已启用的回查和导出均已在本机执行。",
    ):
        if marker not in stdout:
            raise AssertionError(f"演示输出缺少预期内容：{marker}")

    markdown_path = workspace / "runs" / "demo-outputs" / "群聊待办清单.md"
    markdown = markdown_path.read_text(encoding="utf-8")
    checklist_items = re.findall(r"(?m)^- \[ \] (.+)$", markdown)
    if len(checklist_items) != 2:
        raise AssertionError(f"默认筛选应导出两条待办，实际为 {len(checklist_items)} 条")
    for (task, deadline), item in zip(
        (
            ("整理支付迁移检查表", "期限：明天（2026-12-19）"),
            ("提交灰度验收记录", "期限：大后天（2026-12-21）"),
        ),
        checklist_items,
    ):
        if task not in item or "负责人：合成负责人甲" not in item or deadline not in item:
            raise AssertionError(f"待办清单未正确保留负责人甲的事项：{item}")
    for excluded in ("复核数据回滚步骤", "合成负责人乙", "整理日期范围外的演示备注"):
        if excluded in markdown:
            raise AssertionError(f"待办清单错误包含已被负责人或日期筛选排除的内容：{excluded}")

    _, lookup_separator, lookup_tail = stdout.partition("\n待办来源回查结果：\n")
    if not lookup_separator:
        raise AssertionError("演示没有输出待办来源回查结果")
    lookup_reply = lookup_tail.partition("\nMarkdown 待办清单已导出到：")[0]
    if "- 待办编号：2" not in lookup_reply:
        raise AssertionError("来源回查结果没有对应默认待办编号 2")
    original_message = lookup_reply.partition("## 原始消息")[2].partition("## 相邻消息上下文")[0]
    for expected in (
        "first-run-action-005",
        "行动项：提交灰度验收记录。负责人：合成负责人甲。期限：大后天。",
    ):
        if expected not in original_message:
            raise AssertionError(f"编号 2 未回查到正确的消息 ID 或原文：{expected}")
    neighbors = lookup_reply.partition("## 相邻消息上下文")[2]
    for relation, message_id, text in (
        ("上一条", "first-run-context-004", "补充：检查表要保留版本号和复核状态，方便后续成员交接。"),
        ("下一条", "first-run-context-006", "确认：验收记录提交后，仍要回看来源消息及相邻上下文。"),
    ):
        if not re.search(rf"### {relation} · [^\n]*{message_id}", neighbors) or text not in neighbors:
            raise AssertionError(f"来源回查缺少正确的{relation}消息上下文：{message_id}")

    print(f"Markdown 清单：{markdown_path}", flush=True)
    print(f"Markdown 清单项数：{len(checklist_items)}", flush=True)
    print("体验核验通过：正式回放、负责人和日期筛选、编号 2 原文与相邻消息回查。", flush=True)


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="wechat-first-run-smoke-", dir=temporary_parent) as temp_name:
        temp_root = Path(temp_name)
        venv_path = temp_root / "venv"
        workspace = temp_root / "workspace"
        workspace.mkdir()
        demo_script = _stage_demo(temp_root)
        venv_bin = venv_path / "bin"
        clean_environment = _clean_environment(temp_root, venv_bin)

        _run_command(
            "建立独立虚拟环境",
            [sys.executable, "-m", "venv", str(venv_path)],
            cwd=workspace,
            environment=clean_environment,
        )
        venv_python = venv_bin / "python"
        venv_pip = [str(venv_python), "-m", "pip"]
        _run_command(
            "按项目 setuptools 配置安装非 editable 项目",
            [*venv_pip, "install", "--disable-pip-version-check", "--no-input", str(REPO_ROOT)],
            cwd=workspace,
            environment=clean_environment,
        )

        _run_command(
            "通过 venv 安装包预检导入位置",
            [
                str(venv_python),
                "-c",
                (
                    "from pathlib import Path\n"
                    "import sys, sysconfig\n"
                    "import G4W.wechat.group_digest as digest\n"
                    "import generic_wechat_agent.conversation_todos as todos\n"
                    "site_packages = Path(sysconfig.get_paths()['purelib']).resolve()\n"
                    "assert sys.prefix != sys.base_prefix, '未使用独立虚拟环境'\n"
                    "for module in (digest, todos):\n"
                    "    source = Path(module.__file__).resolve()\n"
                    "    assert source.is_relative_to(site_packages), f'{module.__name__}: {source}'\n"
                    "    print(f'{module.__name__} → {source}')\n"
                ),
            ],
            cwd=workspace,
            environment=clean_environment,
        )
        for attempt in (1, 2):
            demo = _run_command(
                f"从临时工作目录运行首次体验演示（第 {attempt} 次，同一工作区）",
                [str(venv_python), str(demo_script), "--workspace", str(workspace)],
                cwd=workspace,
                environment=clean_environment,
            )
            _check_demo_result(demo.stdout, workspace)
            run_directories = [path for path in (workspace / "runs").glob("run-*") if path.is_dir()]
            if len(run_directories) != attempt:
                raise AssertionError("每次演示应在同一工作区新建独立的运行目录")

    print("PASS：干净 venv 安装与微信群待办首次体验演示冒烟验证通过。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
