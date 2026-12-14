# 微信消息回复恢复：失败证据与改动依据

## 原始失败

- 原始失败提交：`92d0644928b86786eaa58fe1342e7353c5faab45`。
- 完整测试结果：`1 failed, 325 passed`；失败用例为 `tests/test_coupon_redemption.py::test_wechat_claim_personal_page_staff_scan_repeat_privacy_and_expiry`。
- 失败位置：`tests/test_coupon_redemption.py:72` 对个人优惠券 SVG 二维码要求 HTTP `200`，实际返回 `503`。完整 pytest 失败栈如下；该断言捕获的是 HTTP 响应，不是向测试抛出的异常栈：

```text
_____ test_wechat_claim_personal_page_staff_scan_repeat_privacy_and_expiry _____

tmp_path = PosixPath('/data/factory-tmp/auto-20261214-wechat-current-pytest-recovery/pytest-of-root/pytest-18/test_wechat_claim_personal_pag0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x7b0882677620>

    def test_wechat_claim_personal_page_staff_scan_repeat_privacy_and_expiry(tmp_path, monkeypatch):
        monkeypatch.setenv("G4W_PUBLIC_BASE_URL", "http://testserver")
        config = Config(state_dir=tmp_path / "state")
        app = create_app(config=config, access_token="coupon-owner-token", runtime=PersonalRuntime(config.state_dir))
        admin = {"Authorization": "Bearer coupon-owner-token"}
        with TestClient(app) as client:
            assert client.get("/api/coupons").status_code == 401
            created = client.post("/api/coupons", headers=admin, json=campaign_body("咖啡券"))
            assert created.status_code == 201
            summary = client.get("/api/coupons", headers=admin).json()
            assert summary["claimed_count"] == 0
            assert summary["campaigns"][0]["keyword"] == "咖啡券"

            reply_a = callback(client, "openid-a", "咖啡券", "claim-a", host="attacker.example")
            link_a = reply_a.rsplit("\n", 1)[-1].split("：", 1)[-1]
            coupon_url_a = urlparse(link_a)
            coupon_id_a = coupon_url_a.path.rsplit("/", 1)[-1]
            ticket_a = parse_qs(coupon_url_a.query)["ticket"][0]
            assert "已为您领取" in reply_a
            assert "http://testserver/" in link_a and "attacker.example" not in link_a
            assert client.get(link_a).status_code == 200
            detail_url_a = f"/api/coupons/{coupon_id_a}/detail?ticket={ticket_a}"
            detail = client.get(detail_url_a).json()
            assert detail["status"] == "unused"
            assert detail["status_label"] == "未使用"
            qr = client.get(f"/api/coupons/{coupon_id_a}/qr.svg?ticket={ticket_a}")
>           assert qr.status_code == 200 and b"<svg" in qr.content
E           assert (503 == 200)
E            +  where 503 = <Response [503 Service Unavailable]>.status_code

tests/test_coupon_redemption.py:72: AssertionError
=========================== short test summary info ============================
FAILED tests/test_coupon_redemption.py::test_wechat_claim_personal_page_staff_scan_repeat_privacy_and_expiry - assert (503 == 200)
 +  where 503 = <Response [503 Service Unavailable]>.status_code
============= 1 failed, 325 passed, 1 warning in 107.48s (0:01:47) =============
```

`G4W/web/app.py` returns this `503` when importing `qrcode` fails. `qrcode>=7.4` is already a required runtime dependency in `pyproject.toml`; the original test environment did not have it installed (`import qrcode` raised `ModuleNotFoundError`). The fix is to install the declared project dependencies with the existing CI install command, not to change the test, weaken the response assertion, or make QR generation optional.

## 原始真实启动栈

The original `python -m G4W start` process failed before starting because `WorkerManager` imported the worker execution graph while migrating historical flat worker runs. The captured complete traceback was:

```text
Traceback (most recent call last):
  File "<frozen runpy>", line 198, in _run_module_as_main
  File "<frozen runpy>", line 88, in _run_code
  File "/tmp/g4w-round3-original/G4W/__main__.py", line 4, in <module>
    main()
  File "/tmp/g4w-round3-original/G4W/cli/main.py", line 184, in main
    service = G4WService(config)
              ^^^^^^^^^^^^^^^^^^
  File "/tmp/g4w-round3-original/G4W/core/service.py", line 109, in __init__
    self.workers = WorkerManager(
                   ^^^^^^^^^^^^^^
  File "/tmp/g4w-round3-original/G4W/agents/workers.py", line 87, in __init__
    self._migrate_flat_worker_runs()
  File "/tmp/g4w-round3-original/G4W/agents/workers.py", line 169, in _migrate_flat_worker_runs
    from .worker_runner import render_report
  File "/tmp/g4w-round3-original/G4W/agents/worker_runner.py", line 8, in <module>
    from .handlers import WorkerHandler
  File "/tmp/g4w-round3-original/G4W/agents/handlers.py", line 8, in <module>
    from agent_loop import StepOutcome
ModuleNotFoundError: No module named 'agent_loop'
```

## 工作流逐项依据

`.github/workflows/ci.yml` 保留全部既有质量门槛，并只增加本恢复分支触发与针对性的真实启动回放：

| 工作流步骤 | 保留或新增 | 必要性 |
| --- | --- | --- |
| Checkout、Python 3.12 setup 与 pip 缓存 | 保留 | 固定 CI 源码和测试运行时，复用安装缓存。 |
| `python -m pip install --upgrade pip` | 保留 | 使用可解析当前依赖元数据的安装器。 |
| `pip install -e '.[dev]'` | 保留 | 安装声明的运行与开发依赖，包括 `qrcode`，避免把环境缺包误判成应用回归。 |
| `ruff check .` | 保留 | 继续执行全仓静态风格与错误检查。 |
| `python tools/check_public_tree.py` | 保留 | 继续扫描密钥、私有凭据文件和本机路径。 |
| `pytest -v` | 保留 | 执行完整测试集，不跳过原失败测试或其他测试。 |
| `python -m benchmarks.long_horizon_eval --check` | 保留 | 不改变既有长期评测门槛。 |
| 恢复分支 push 触发器 | 新增 | 让该分支推送也能得到 CI 结果；原 `main` 和面向 `main` 的 PR 触发未删除。 |
| `python scripts/smoke_wechat_reply_recovery.py ...` | 新增 | 用合成 iLink HTTP 事件实际启动 `web/start/stop`，验证接收、处理、持久化、去重和 HTTP 发送的端到端链路。 |
| `upload-artifact`（`if: always()`） | 新增 | 成功或失败时均保留脱敏报告和应用日志；不上传账号、凭据或状态目录，缺少报告会令 job 失败。 |

没有新增 `continue-on-error`、跳过条件、失败忽略或更宽松的阈值；完整 pytest 与所有既有检查仍是必需步骤。

## 测试改动逐项依据

| 测试文件 | 改动 | 必要性与断言完整性 |
| --- | --- | --- |
| `tests/test_service_quoted_reply.py` | 移除伪造 `agent_loop`/`ga` 模块、`sys.modules` 改写，以及跳过 `_migrate_flat_worker_runs` 的 fixture mock。 | 使测试构造真实服务并暴露真实导入问题；原引用消息行为断言仍保留，没有删减或放宽。 |
| `tests/test_visible_reply.py` | 为回复清理、内部协议文本隐藏、静默输出、无效归档路径回退和有效归档恢复添加单元测试。 | 覆盖从 `handlers.py` 拆出的用户可见回复处理函数，确保真实服务可在不导入模型执行模块时使用此纯文本逻辑。 |
| `tests/test_wechat_reply_recovery_smoke.py` | 覆盖仓库外输出限制、拒绝 `.env`、凭据环境隔离，以及逐个气泡与 HTTP 发件记录的一致性；对正文、收件人、上下文、顺序和内容丢失分别注入失败。 | 防止烟测污染真实状态或只校验汇总文本；故障注入断言要求每类不一致都确实失败。 |

既有测试断言数量没有通过跳过、删除、放宽或 mock 真实处理链路来降低。新单元测试只补足此次拆分和烟测自身的正反向契约。
