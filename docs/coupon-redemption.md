# 微信优惠券领取与扫码核销

店主可在 G4W 控制台创建优惠券活动，设置活动名称、领取关键词、有效期和使用说明。每个微信 OpenID 在活动中领取自己的券和券码。已登录店员通过控制台的「优惠券核销」页面扫描二维码；核销结果会显示在券页和管理概览中。同一张券重复扫描时会返回首次核销结果，不重复计数。

券页 URL 中的 `ticket` 是访问该券详情和二维码的私密能力凭据，不会校验打开页面者当前登录的微信身份。任何获得完整链接的人都能查看对应券页，因此分享链接也会分享查看权限；店员核销仍需通过现有管理身份。另一个微信 OpenID 发送关键词会领取一张独立的券，但这不会撤销已分享链接的访问权限。

## 本地 HTTP 验收

本流程启动真实 G4W Web 应用，通过实际 HTTP 控制台 API 和 `/wechat/callback` 处理入口验收。它模拟微信发来的 XML 回调，不连接微信平台，也不需要微信凭据。下面的回调示例假设本地未设置 `G4W_WECHAT_CALLBACK_TOKEN`；若已设置，手动请求还需携带有效的 `signature`、`timestamp` 和 `nonce` 查询参数，签名算法与微信平台相同。若设置了 `G4W_WEB_TOKEN`，还需设置 `G4W_PUBLIC_BASE_URL` 为可信站点地址；优惠券页面链接会使用该地址，不采信回调请求的 Host 头。

在仓库根目录启动服务：

```bash
python -m G4W web --host 127.0.0.1 --port 8765
```

打开 `http://127.0.0.1:8765`，在优惠券面板创建一项活动。也可以直接调用同一个管理 API 创建；如果已设置 `G4W_WEB_TOKEN`，请求需要带 Bearer 令牌：

```bash
curl -sS -X POST http://127.0.0.1:8765/api/coupons \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $G4W_WEB_TOKEN" \
  -d '{"name":"本地验收券","keyword":"领取本地券","valid_from":"2020-01-01T00:00:00Z","valid_until":"2030-12-31T23:59:59Z","instructions":"到店出示此券，每人限用一次。"}'
```

仅在本机运行且没有设置 `G4W_WEB_TOKEN` 时，删除上面 curl 命令中的 `Authorization` 请求头即可。创建后可打开控制台或调用 `GET /api/coupons`，确认活动及领取数、核销数。

在另一个终端通过公众号实际使用的 XML 回调路由模拟用户发送关键词。请将 `FromUserName` 改为本次验收用户标识，并让 `Content` 与活动关键词完全一致：

```bash
curl -sS -X POST http://127.0.0.1:8765/wechat/callback \
  -H 'Content-Type: application/xml' \
  --data-binary '<xml><ToUserName><![CDATA[本地公众号]]></ToUserName><FromUserName><![CDATA[本地用户甲]]></FromUserName><CreateTime>1893456000</CreateTime><MsgType><![CDATA[text]]></MsgType><Content><![CDATA[领取本地券]]></Content><MsgId>coupon-local-001</MsgId></xml>'
```

回调响应中会包含 `/coupons/{券编号}?ticket=...` 地址。将这个完整地址粘贴到浏览器打开，确认券详情、二维码、未使用状态、有效期及说明均可见。浏览器页面通过 `GET /api/coupons/{券编号}/detail?ticket=...` 读取券详情；二维码 SVG 接口为 `GET /api/coupons/{券编号}/qr.svg?ticket=...`。这两个接口使用 URL 中的 ticket 校验券记录。

在同一浏览器打开 `http://127.0.0.1:8765/coupon-redemption`。如果控制台启用了访问令牌，先用现有控制台身份解锁，并在同一个站点会话中打开核销页。扫描券页二维码；无法使用摄像头时，也可把完整券页链接粘贴到核销页。确认店员页面显示核销成功，然后刷新用户券页和控制台：用户券状态应为「已使用」，管理端已核销数量应增加一次。

再次扫描同一二维码，或以店员管理令牌通过 `POST /api/coupons/redeem` 重复提交同一 ticket，确认系统显示原核销时间和结果，已核销数量不再增加：

```bash
curl -sS -X POST http://127.0.0.1:8765/api/coupons/redeem \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $G4W_WEB_TOKEN" \
  -d '{"ticket":"替换为券页链接中的 ticket"}'
```

若服务未设置 `G4W_WEB_TOKEN`，移除该请求头。再创建一项结束时间在当前时间之后一两分钟的测试活动，并在到期前通过回调领取；等待有效期结束后刷新券页，确认状态变为「已过期」，核销请求会被拒绝。换一个 `FromUserName` 再领取，确认新用户取得独立的券记录和不同券码。用另一个用户领取到的 ticket 配合原券编号调用券详情或二维码接口，应收到 `403` 和「此券不属于当前链接」提示；缺少 ticket 时也会收到 `403`，不会返回券主信息。完整券页 URL 的 ticket 仍可由任何持有该 URL 的人使用。

管理端核对活动统计：

```bash
curl -sS http://127.0.0.1:8765/api/coupons \
  -H "Authorization: Bearer $G4W_WEB_TOKEN"
```

若本地服务没有设置 `G4W_WEB_TOKEN`，同样移除该请求头。管理控制台使用的是同一接口和状态数据。

## 获准微信环境联调

真实手机发送必须使用获准的公众号测试账号和凭据。不要用本地模拟 HTTP 请求代替微信平台验收。

1. 将 G4W 部署在公众号平台可访问的 HTTPS 地址，设置 `G4W_PUBLIC_BASE_URL=https://你的域名`，并设置 `G4W_WECHAT_CALLBACK_TOKEN` 与公众号服务器配置中的令牌一致。将公众号回调 URL 配置为 `https://你的域名/wechat/callback`，通过平台 URL 验证。现有回调入口要求明文消息模式。
2. 用已登录店主身份打开控制台，创建一个未来有效的测试活动，并记下关键词。
3. 让测试用户从已获准的微信账号向公众号发送该关键词。确认手机收到专属券页链接，打开后显示该微信用户的券码、活动说明和未使用状态。
4. 店员使用现有管理身份进入 `https://你的域名/coupon-redemption` 并扫描用户券页二维码。摄像头扫码需要支持 `BarcodeDetector` 的浏览器（例如近期的 Chrome 或 Edge）和 HTTPS；若浏览器不支持，可输入券页链接或券码核销。确认店员页显示首次核销结果，刷新用户券页及店主控制台，确认两端状态同步且未使用、已核销、已过期数量正确。
5. 再扫同一张券，确认显示原核销结果且数量不变；让测试券在有效期内领取并在到期后查看，确认已过期且不能核销；使用另一个获准测试用户领取，确认其券码与首位用户不同。以另一个用户取得的 ticket 配合首张券编号访问详情，确认提示券与链接不匹配。不要把券页链接分享给非持券人：完整链接本身授予查看对应券码的权限。

本仓库未提供或保存公众号凭据。若当前环境没有获准的微信账号、回调配置或公网 HTTPS 地址，应把手机发送、公众号投递和实机扫码验收明确记录为待完成；本地测试只证明应用自身的 HTTP 流程。微信内置浏览器未必支持摄像头扫码，可将券页链接复制到支持扫码的浏览器，或手动输入券码。

## 相关检查

```bash
ruff check .
pytest -q tests/test_coupon_redemption.py
```

提交前的完整 CI 命令见根目录的 `.github/workflows/ci.yml`。
