# 首次安装到群聊待办回复验收记录

记录日期：2026-12-20。此记录覆盖基础依赖全新安装、应用服务启动、合成群聊消息接收、`/群摘要` 回复交付及无账号诊断；本地 iLink fixture 不等于真实微信平台验收。

## 安装与消息回放

README 的独立清洁安装命令为 `python scripts/smoke_wechat_clean_start.py`。脚本创建临时虚拟环境、清理 `PYTHONHOME` / `PYTHONPATH` / `PYTHONUSERBASE`，执行 `python -m pip install -e .`，再从该环境启动 G4W 服务并在退出时清理临时状态。该命令在基线提交 `4fda69a`（包版本 `2.0.0`）和修复提交 `0293efdb625171f4a135400f6f977883bf453e5f`（包版本 `2.0.0`）均通过。

```bash
python scripts/smoke_wechat_clean_start.py
```

烟测通过既有 iLink 消息入口向合成群 `smoke-clean-start-group` 投递消息 ID `clean-start-task`，正文为 `SMOKE-CLEAN-START-TASK-724C 待办：提交灰度检查清单。负责人：林晓。期限：2026-12-23。`，随后投递 `/群摘要 2026-12-20`。服务将命令识别为 `wechat.command`，回复包含待办“提交灰度检查清单”、负责人“林晓”、期限 `2026-12-23`、来源 `2026-12-20 09:00:00 · smoke-clean-start-owner · 消息 ID：clean-start-task`，并逐字引用上述原始待办文本；本地发件箱状态为 `sent`，fixture 发送协议返回 HTTP 200 / `ret: 0`。该内容和群成员标识均为公开合成测试数据，不含真实用户聊天。

## 缺账号诊断

以下基线诊断对应包版本 `2.0.0`、提交 `4fda69a`；通过隔离状态目录和显式移除 `G4W_ACCOUNT_ID` 复现。该基线配置状态不是历史服务故障：

```bash
tmp_dir="$(mktemp -d)"
trap 'rm -r "$tmp_dir"' EXIT
env -u G4W_ACCOUNT_ID \
  G4W_STATE_DIR="$tmp_dir/state" \
  G4W_WORKSPACE_ROOT="$tmp_dir/workspace" \
  python -m G4W doctor | jq -r '.accountError'
```

基线输出：`No test WeChat account configured. Run: python -m G4W login`。

修复提交 `0293efdb625171f4a135400f6f977883bf453e5f` 后，在同样隔离条件复跑 `python -m G4W doctor` 的 `accountError` 检查，输出为：

```text
未配置微信机器人账号。请先运行 python -m G4W login 并使用微信扫码登录，再运行 python -m G4W start。
```

复现用的 Python 命令（自动清理临时目录并忽略外部账号选择）：

```bash
python - <<'PY'
import json
import os
import subprocess
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="g4w-doctor-clean-start-") as temp:
    root = Path(temp)
    env = os.environ.copy()
    env.pop("G4W_ACCOUNT_ID", None)
    env["G4W_STATE_DIR"] = str(root / "state")
    env["G4W_WORKSPACE_ROOT"] = str(root / "workspace")
    result = subprocess.run(
        ["python", "-m", "G4W", "doctor"], env=env,
        capture_output=True, text=True, check=True,
    )
    print(json.loads(result.stdout)["accountError"])
PY
```

当前状态：没有配置真实微信机器人账号时，服务仍不能连接真实微信；诊断现在用中文明确要求扫码登录，然后启动服务。已登录账号、真实群聊收发和平台侧送达仍需单独验收。

## 历史附件边界

`.artifacts/smoke-round2-baseline/` 是历史提交 `7112a37`（2026-12-17）的合成账号烟测状态快照。快照有 1 条事件、无失败、无账号错误；它不是缺账号日志，未保存该快照的复现命令或应用构建版本元数据，不能归因于此次修复。可复现的缺账号诊断是上文明确标注的 `2.0.0` / `4fda69a` 基线 `doctor` 输出，命令和当前状态均如上记录。

本地 iLink fixture 启动真实 G4W 服务进程并覆盖更新拉取、事件分发、命令处理和发件箱发送请求；不登录或连接真实微信账号、不调用模型。因此 `sent` 仅代表本地 fixture 接受发送请求，不代表真实平台验收，也不证明真实群成员已收到回复。真实平台验收需要获授权账号扫码登录并在微信客户端核对收发。
