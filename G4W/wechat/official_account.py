from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import requests


REPLY_WINDOW_SECONDS = 48 * 60 * 60
_API_ROOT = "https://api.weixin.qq.com/cgi-bin"


class OfficialAccountCustomerService:
    """Send customer-service text through a WeChat Official Account."""

    def __init__(
        self, app_id: str = "", app_secret: str = "", api_root: str | None = None,
    ) -> None:
        self.app_id = str(app_id or "").strip()
        self.app_secret = str(app_secret or "").strip()
        self.api_root = str(api_root or "").strip().rstrip("/") or _API_ROOT
        self._access_token = ""
        self._expires_at = 0.0
        self._token_lock = threading.Lock()
        self._permission_state = "unverified" if self.configured else "unconfigured"
        self._permission_reason = "客服消息接口权限尚未通过真实发送验证。"

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.app_secret)

    def capability_status(self) -> dict:
        if not self.configured:
            return {
                "configured": False,
                "available": False,
                "verified": False,
                "permission_state": "unconfigured",
                "reason": "未配置公众号 AppID 和 AppSecret。",
                "window_seconds": REPLY_WINDOW_SECONDS,
            }
        return {
            "configured": True,
            "available": self._permission_state == "available",
            "verified": self._permission_state == "available",
            "permission_state": self._permission_state,
            "reason": self._permission_reason,
            "window_seconds": REPLY_WINDOW_SECONDS,
        }

    def reply_status(self, last_customer_message_at: str, platform: str = "") -> dict:
        expires_at = ""
        try:
            received_at = datetime.fromisoformat(
                str(last_customer_message_at or "").replace("Z", "+00:00")
            )
            if received_at.tzinfo is None:
                received_at = received_at.replace(tzinfo=timezone.utc)
        except ValueError:
            return self._status(False, "缺少有效的微信用户最近消息时间，无法确认发送窗口。", expires_at)

        deadline = received_at.astimezone(timezone.utc) + timedelta(seconds=REPLY_WINDOW_SECONDS)
        expires_at = deadline.isoformat(timespec="seconds")
        remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            return self._status(False, "已超过微信客服消息允许的 48 小时回复窗口。", expires_at)
        if not self.configured:
            return self._status(False, "未配置公众号 AppID 和 AppSecret。", expires_at)
        if self._permission_state == "unavailable":
            return self._status(False, self._permission_reason, expires_at)
        if not str(platform or "").strip():
            return self._status(False, "缺少公众号标识，无法确认发送账号。", expires_at)
        reason = (
            "客服消息接口已通过真实发送验证，且最近一条用户消息仍在 48 小时窗口内。"
            if self._permission_state == "available"
            else "用户消息仍在 48 小时窗口内，微信客服接口权限尚未验证。"
        )
        return self._status(True, reason, expires_at)

    def send_text(self, follower_id: str, text: str) -> dict:
        access_token = self._get_access_token()
        try:
            response = requests.post(
                f"{self.api_root}/message/custom/send",
                params={"access_token": access_token},
                json={"touser": follower_id, "msgtype": "text", "text": {"content": text}},
                timeout=10,
            )
            result = response.json()
        except requests.RequestException:
            raise RuntimeError("连接微信客服消息接口失败，请检查服务器网络。") from None
        except ValueError:
            raise RuntimeError("微信客服消息接口返回了无法识别的响应。") from None
        if isinstance(result, dict):
            try:
                error_code = int(result.get("errcode", 0) or 0)
            except (TypeError, ValueError):
                error_code = -1
            if error_code in {48001, 48004}:
                self._permission_state = "unavailable"
                self._permission_reason = (
                    "微信已拒绝客服消息接口调用，请在公众平台核实该账号的接口权限。"
                )
        self._check_response(response.status_code, result, "发送客服消息")
        self._permission_state = "available"
        self._permission_reason = "客服消息接口已通过真实发送验证。"
        return result

    def _get_access_token(self) -> str:
        if not self.configured:
            raise RuntimeError("未配置公众号 AppID 和 AppSecret。")
        with self._token_lock:
            if self._access_token and time.monotonic() < self._expires_at:
                return self._access_token
            try:
                response = requests.get(
                    f"{self.api_root}/token",
                    params={
                        "grant_type": "client_credential",
                        "appid": self.app_id,
                        "secret": self.app_secret,
                    },
                    timeout=10,
                )
                result = response.json()
            except requests.RequestException:
                raise RuntimeError("连接微信令牌接口失败，请检查服务器网络。") from None
            except ValueError:
                raise RuntimeError("微信令牌接口返回了无法识别的响应。") from None
            self._check_response(response.status_code, result, "获取公众号访问令牌")
            token = str(result.get("access_token") or "").strip()
            if not token:
                raise RuntimeError("微信未返回公众号访问令牌，请核对 AppID 和 AppSecret。")
            try:
                lifetime = int(result.get("expires_in", 7200))
            except (TypeError, ValueError):
                lifetime = 7200
            self._access_token = token
            self._expires_at = time.monotonic() + max(0, lifetime - 300)
            return token

    @staticmethod
    def _check_response(status_code: int, result: object, action: str) -> None:
        if not isinstance(result, dict):
            raise RuntimeError(f"微信{action}失败，接口返回格式无效。")
        if status_code >= 400:
            raise RuntimeError(f"微信{action}失败，接口 HTTP 状态码为 {status_code}。")
        try:
            error_code = int(result.get("errcode", 0) or 0)
        except (TypeError, ValueError):
            error_code = -1
        if error_code:
            message = str(result.get("errmsg") or "未知错误").strip()[:240]
            raise RuntimeError(f"微信{action}失败（errcode {error_code}）：{message}")

    def _status(self, available: bool, reason: str, expires_at: str) -> dict:
        return {
            "available": available,
            "reason": reason,
            "window_seconds": REPLY_WINDOW_SECONDS,
            "window_expires_at": expires_at,
            "permission_state": self._permission_state,
        }


class OfficialAccountMenu:
    """Manage the official account's native clickable menu."""

    def __init__(self, app_id: str = "", app_secret: str = "") -> None:
        self.app_id = str(app_id or "").strip()
        self.app_secret = str(app_secret or "").strip()
        self._access_token = ""
        self._expires_at = 0.0
        self._token_lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.app_secret)

    def create_menu(self, wechat_payload: dict) -> dict:
        """Replace the native account menu with a WeChat ``button`` payload."""
        return self._request("POST", "menu/create", "创建公众号菜单", wechat_payload)

    def get_menu(self) -> dict:
        return self._request("GET", "menu/get", "读取公众号菜单")

    def delete_menu(self) -> dict:
        return self._request("GET", "menu/delete", "删除公众号菜单")

    def _request(self, method: str, endpoint: str, action: str, payload: dict | None = None) -> dict:
        token = self._get_access_token()
        try:
            response = requests.request(
                method,
                f"{_API_ROOT}/{endpoint}",
                params={"access_token": token},
                json=payload if method == "POST" else None,
                timeout=10,
            )
            result = response.json()
        except requests.RequestException:
            raise RuntimeError(f"连接微信接口失败，无法{action}。请检查服务器网络。") from None
        except ValueError:
            raise RuntimeError(f"微信接口返回了无法识别的响应，无法{action}。") from None
        OfficialAccountCustomerService._check_response(response.status_code, result, action)
        return result

    def _get_access_token(self) -> str:
        if not self.configured:
            raise RuntimeError("未配置公众号 AppID 和 AppSecret，无法同步菜单。")
        with self._token_lock:
            if self._access_token and time.monotonic() < self._expires_at:
                return self._access_token
            try:
                response = requests.get(
                    f"{_API_ROOT}/token",
                    params={
                        "grant_type": "client_credential",
                        "appid": self.app_id,
                        "secret": self.app_secret,
                    },
                    timeout=10,
                )
                result = response.json()
            except requests.RequestException:
                raise RuntimeError("连接微信令牌接口失败，请检查服务器网络。") from None
            except ValueError:
                raise RuntimeError("微信令牌接口返回了无法识别的响应。") from None
            OfficialAccountCustomerService._check_response(response.status_code, result, "获取公众号访问令牌")
            token = str(result.get("access_token") or "").strip()
            if not token:
                raise RuntimeError("微信未返回公众号访问令牌，请核对 AppID 和 AppSecret。")
            try:
                lifetime = int(result.get("expires_in", 7200))
            except (TypeError, ValueError):
                lifetime = 7200
            self._access_token = token
            self._expires_at = time.monotonic() + max(0, lifetime - 300)
            return token
