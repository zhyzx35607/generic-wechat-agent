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

## Round 2：首试 CLI 与 CI 复核

最终复核日期：2026-12-21（UTC；洛杉矶当地为 2026-12-20）。按 `.github/workflows/ci.yml` 原有顺序重跑完整 `G4W CI` 命令，没有跳过、删减或放宽检查。失败发生在修复前 `ruff check .`（退出码 `1`）：

```text
F401 [*] `datetime.timedelta` imported but unused
 --> scripts/demo_wechat_actions.py:6:32
  |
5 | import argparse
6 | from datetime import datetime, timedelta
  |                                ^^^^^^^^^
7 | import json
8 | import os
  |
help: Remove unused import: `datetime.timedelta`
  |
5 | import argparse
  - from datetime import datetime, timedelta
6 + from datetime import datetime
7 | import json
  |

Found 1 error.
[*] 1 fixable with `--fix`.
```

根因是演示脚本遗留未使用的 `timedelta` 导入；移除它后，以同一命令 `ruff check .` 复核，输出 `All checks passed!`，退出码 `0`。完整 CI 结果：公开树检查 `0 findings`；原有 smoke 全部通过；`pytest -v` 为 `726 passed, 1 warning`（Starlette `BlockingPortal` 弃用警告）；`python -m benchmarks.long_horizon_eval --check` 为 100/100 场景通过。完整逐命令本地输出及退出码保存在运行环境 `/tmp/g4w-ci-round2-final.log`，修复前的原始输出另存于 `/tmp/g4w-ruff-before-fix.log`。

### CLI 自动化烟测

烟测调用 CLI 时显式增加 `--json`，与既有机器可读输出模式一致，避免将默认的人类可读演示输出直接当成 JSON 解析；原有完整性和退出码断言未删减。执行：

```bash
python scripts/smoke_wechat_first_try.py
```

结果：默认数据 `4` 条消息、捕获 `6` 次发送；`--input` 自建 UTF-8 JSON 文件提供 `4` 条长消息，CLI 随后生成正式 `/群摘要` 命令，回放共 `5` 条消息、捕获 `12` 次发送。长回复分为 `8` 段，段长为 `2981、2063、2063、2128、1982、1981、1981、2198` 字符；均未超过 `3800` 字符限制。烟测逐段重组并核对四项行动、负责人、具体日期、每条完整原文来源及顺序，全部通过；每条任务和其完整原文在同一段。默认和 `--input` 两次 CLI 进程均退出码 `0`，服务子进程也正常停止、无残留。执行输出记录在运行环境 `/tmp/g4w-first-try-smoke-round2-final.log`。

### README 原命令与真实进程验收

另行在 Python 3.12 隔离虚拟环境中执行不带 `--json` 的 README 原命令，自带文件使用上述烟测 `_custom_messages()` 生成的四条合成长消息：

```bash
source /tmp/g4w-round2-venv/bin/activate
export G4W_GROUP_DIGEST_TIMEZONE=Asia/Shanghai
python scripts/demo_wechat_actions.py
python scripts/demo_wechat_actions.py --input /tmp/g4w-round2-cli-evidence.6gxJ1h/messages.json
```

两次执行均用 `strace -f -qq -s 512 -e trace=connect,openat,newfstatat,execve,exit_group,wait4` 跟踪 CLI 和服务子进程，未替换正式适配器或跳过真实进程启动。执行记录：

| 模式 | 捕获发送 | 摘要分段长度（字符） | CLI / 服务退出码 |
| --- | --- | --- | --- |
| 默认演示 | 6 次 | 3693、2859、2875 | 0 / 0 |
| `--input` 自带文件 | 12 次 | 2981、2063、2063、2128、1982、1981、1981、2160 | 0 / 0 |

逐段核对完整原文与对应行动同段保留；自带文件的四项行动、负责人、明确期限各自唯一且顺序正确，均通过。两次 stderr 均为空，`wait4` / `exit_group(0)` 确认服务正常退出，进程和临时状态均已清理。上述段长属于这次人类可读命令的独立执行，不与前述 JSON 烟测混用。原始 stdout、stderr、系统调用跟踪及输入文件保存在运行环境 `/tmp/g4w-round2-cli-evidence.6gxJ1h/`，断言结果为 `/tmp/g4w-round2-cli-verification.log`；这些临时诊断文件未加入公开仓库。

### 默认离线与凭据边界

系统调用跟踪覆盖父子进程：观察到的全部 IPv4/IPv6 `connect` 均指向 `127.0.0.1`；演示临时根目录外的账号、凭据及 `.env` 文件探测为 `0`。服务仅接收 `HOME`、`PATH`、`PYTHONPATH`、`PYTHONIOENCODING`、`TMPDIR`、`G4W_GROUP_DIGEST_TIMEZONE` 六个白名单环境变量，账号状态、HOME 和工作区位于演示临时根目录；只读写合成账号，不继承生产模型或微信凭据。

演示 CLI 启动正式 `G4WService`，经既有 Weixin/iLink adapter 的 `/ilink/bot/getupdates` 收取本机 fixture 合成消息，并实际发出 `/ilink/bot/sendmessage` 请求；fixture 捕获的发送请求为 HTTP `200`、`ret: 0`，本地 outbox 为 `sent`。摘要使用正式 `/群摘要` 命令和既有待办链路；普通消息由固定离线 BoundaryAgent 应答，不调用外部模型。结合临时状态、白名单环境与上述系统调用记录，确认默认不连接微信平台、不调用外部模型、不读取生产凭据。上述成功仅证明本地适配收发链路，不等于微信平台投递成功。
