from __future__ import annotations

import base64
import re
import secrets
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


_RESERVED_KEYWORDS = {
    "help", "/help", "帮助", "人工", "人工客服", "真人客服", "转人工", "客服", "预约", "预约服务",
    "我的预约", "查询预约", "取消预约", "查单", "订单进度", "评价", "反馈", "满意度",
    "资料", "资料列表", "领取列表", "可领取资料", "资料目录",
}


def _text(value, label: str, limit: int, *, optional: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    result = value.strip()
    if not result and optional:
        return ""
    if not result or len(result) > limit or any(ord(char) < 32 and char not in "\n\t" for char in result):
        raise ValueError(f"{label}长度必须为 1 到 {limit} 个字符。")
    return result


def _timestamp(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}必须是有效的日期时间。")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{label}必须是有效的 ISO 日期时间。") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _keyword(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


class CouponRedemptionStore:
    """持久化优惠券活动、微信用户领取记录和店员核销结果。"""

    def __init__(self, state_dir: str | Path) -> None:
        self._data = JsonStore(Path(state_dir) / "coupon-redemption.json", {"campaigns": [], "coupons": []})
        self._lock = threading.RLock()

    def list_campaigns(self) -> list[dict]:
        with self._lock:
            state = self._read()
            return [self._campaign_view(state, item) for item in sorted(
                state["campaigns"], key=lambda item: item.get("created_at", ""), reverse=True
            )]

    def create_campaign(
        self,
        name: str,
        keyword: str,
        valid_from: str,
        valid_until: str,
        instructions: str = "",
    ) -> dict:
        values = self._validate_campaign(name, keyword, valid_from, valid_until, instructions)
        with self._lock:
            state = self._read()
            self._ensure_keyword_available(state, values["keyword"], values["starts_at"], values["ends_at"])
            campaign = {
                "id": uuid.uuid4().hex,
                **values,
                "status": "active",
                "created_at": _now().isoformat(timespec="seconds"),
                "updated_at": _now().isoformat(timespec="seconds"),
            }
            state["campaigns"].append(campaign)
            self._write(state)
            return self._campaign_view(state, campaign)

    def update_campaign(self, campaign_id: str, **values) -> dict:
        with self._lock:
            state = self._read()
            campaign = self._find_campaign(state, campaign_id)
            merged = {
                "name": values.get("name", campaign["name"]),
                "keyword": values.get("keyword", campaign["keyword"]),
                "valid_from": values.get("valid_from", values.get("starts_at", campaign["starts_at"])),
                "valid_until": values.get("valid_until", values.get("ends_at", campaign["ends_at"])),
                "instructions": values.get("instructions", campaign["instructions"]),
            }
            normalized = self._validate_campaign(**merged)
            if campaign["status"] != "active":
                raise ValueError("已结束的优惠券活动不能修改。")
            self._ensure_keyword_available(
                state, normalized["keyword"], normalized["starts_at"], normalized["ends_at"], ignore_id=campaign_id,
            )
            campaign.update(normalized)
            campaign["updated_at"] = _now().isoformat(timespec="seconds")
            self._write(state)
            return self._campaign_view(state, campaign)

    def close_campaign(self, campaign_id: str) -> dict:
        with self._lock:
            state = self._read()
            campaign = self._find_campaign(state, campaign_id)
            campaign["status"] = "closed"
            campaign["updated_at"] = _now().isoformat(timespec="seconds")
            self._write(state)
            return self._campaign_view(state, campaign)

    def match_keyword(self, text: str) -> dict | None:
        value = _keyword(str(text or ""))
        if not value:
            return None
        with self._lock:
            state = self._read()
            now = _now()
            for campaign in state["campaigns"]:
                if (
                    campaign["status"] == "active"
                    and datetime.fromisoformat(campaign["starts_at"]) <= now <= datetime.fromisoformat(campaign["ends_at"])
                    and _keyword(campaign["keyword"]) == value
                ):
                    return self._campaign_view(state, campaign)
        return None

    def claim(self, follower_id: str, keyword: str, claimed_at: str | None = None) -> dict | None:
        campaign = self.match_keyword(keyword)
        if campaign is None:
            return None
        return self._claim(campaign["id"], follower_id, claimed_at=claimed_at)

    def claim_keyword(self, text: str, follower_id: str, message_id: str = "") -> dict | None:
        """兼容微信回调入口；同一用户同一活动只会得到一张券。"""
        del message_id  # 按活动和微信身份幂等，消息重投不会重复发券。
        return self.claim(follower_id, text)

    def _claim(self, campaign_id: str, follower_id: str, *, claimed_at: str | None = None) -> dict:
        follower = _text(str(follower_id or "").strip(), "微信用户标识", 200)
        issued_at = _timestamp(claimed_at, "领取时间") if claimed_at else _now().isoformat(timespec="seconds")
        with self._lock:
            state = self._read()
            campaign = self._find_campaign(state, campaign_id)
            existing = next((item for item in state["coupons"] if item["campaign_id"] == campaign_id and item["follower_id"] == follower), None)
            if existing:
                return self._coupon_view(state, existing)
            now = _now()
            if campaign["status"] != "active" or not (
                datetime.fromisoformat(campaign["starts_at"]) <= now <= datetime.fromisoformat(campaign["ends_at"])
            ):
                raise ValueError("该优惠券活动尚未开始或已经结束。")
            coupon = {
                "id": uuid.uuid4().hex,
                "campaign_id": campaign_id,
                "follower_id": follower,
                "code": self._new_code(state),
                "ticket": secrets.token_urlsafe(32),
                "status": "unused",
                "claimed_at": issued_at,
                "redeemed_at": "",
                "redeemed_by": "",
            }
            state["coupons"].append(coupon)
            self._write(state)
            return self._coupon_view(state, coupon)

    def list_user_coupons(self, follower_id: str) -> list[dict]:
        follower = _text(str(follower_id or "").strip(), "微信用户标识", 200)
        with self._lock:
            state = self._read()
            items = [item for item in state["coupons"] if item.get("follower_id") == follower]
            return [self._coupon_view(state, item) for item in sorted(
                items, key=lambda item: item.get("claimed_at", ""), reverse=True
            )]

    def get_user_coupon(self, coupon_id: str, follower_id: str) -> dict:
        follower = _text(str(follower_id or "").strip(), "微信用户标识", 200)
        with self._lock:
            state = self._read()
            coupon = self._find_coupon(state, coupon_id)
            if not secrets.compare_digest(coupon.get("follower_id", ""), follower):
                raise KeyError("未找到与此微信账号关联的优惠券。")
            return self._coupon_view(state, coupon)

    def get_coupon(self, coupon_id: str, ticket: str) -> dict:
        """使用微信关键词回复中签发的私有票据读取券详情。"""
        if not isinstance(ticket, str) or len(ticket) > 128:
            raise KeyError("优惠券链接无效或不属于当前用户。")
        with self._lock:
            state = self._read()
            coupon = self._find_coupon(state, coupon_id)
            if not secrets.compare_digest(coupon.get("ticket", ""), ticket):
                raise KeyError("优惠券链接无效或不属于当前用户。")
            return self._coupon_view(state, coupon)

    def get_coupon_by_ticket(self, ticket: str) -> dict:
        if not isinstance(ticket, str) or len(ticket) > 128:
            raise KeyError("优惠券链接无效。")
        with self._lock:
            state = self._read()
            coupon = next((item for item in state["coupons"] if secrets.compare_digest(item.get("ticket", ""), ticket)), None)
            if coupon is None:
                raise KeyError("优惠券链接无效。")
            return self._coupon_view(state, coupon)

    def redeem(self, ticket: str, staff_id: str = "控制台员工") -> dict:
        clean_code = _text(str(ticket or "").strip(), "券码", 128)
        staff = _text(str(staff_id or "").strip(), "店员身份", 120)
        with self._lock:
            state = self._read()
            coupon = next((item for item in state["coupons"] if (
                secrets.compare_digest(item.get("code", ""), clean_code)
                or secrets.compare_digest(item.get("ticket", ""), clean_code)
            )), None)
            if coupon is None:
                raise KeyError("未找到该券码，请确认顾客出示的是本店优惠券。")
            view = self._coupon_view(state, coupon)
            if coupon.get("redeemed_at"):
                return {"ok": True, "already_redeemed": True, "coupon": view, **view}
            if view["status"] == "expired":
                raise ValueError("该优惠券已过期，无法核销。")
            now = _now().isoformat(timespec="seconds")
            coupon.update({"status": "redeemed", "redeemed_at": now, "redeemed_by": staff})
            self._write(state)
            view = self._coupon_view(state, coupon)
            return {"ok": True, "already_redeemed": False, "coupon": view, **view}

    def overview(self) -> dict:
        with self._lock:
            state = self._read()
            return {
                "campaign_count": len(state["campaigns"]),
                "claim_count": len(state["coupons"]),
                "redeemed_count": sum(bool(item.get("redeemed_at")) for item in state["coupons"]),
            }

    def summary(self) -> dict:
        campaigns = self.list_campaigns()
        return {
            "campaigns": campaigns,
            "claimed_count": sum(item["claim_count"] for item in campaigns),
            "redeemed_count": sum(item["redeemed_count"] for item in campaigns),
            "unused_count": sum(item["unused_count"] for item in campaigns),
            "expired_count": sum(item["expired_count"] for item in campaigns),
        }

    def _read(self) -> dict:
        state = self._data.read()
        state.setdefault("campaigns", [])
        state.setdefault("coupons", [])
        return state

    def _write(self, state: dict) -> None:
        self._data.write({"campaigns": state["campaigns"], "coupons": state["coupons"]})

    @staticmethod
    def _find_campaign(state: dict, campaign_id: str) -> dict:
        campaign = next((item for item in state["campaigns"] if item.get("id") == campaign_id), None)
        if campaign is None:
            raise KeyError(f"未知优惠券活动：{campaign_id}")
        return campaign

    @staticmethod
    def _find_coupon(state: dict, coupon_id: str) -> dict:
        coupon = next((item for item in state["coupons"] if item.get("id") == coupon_id), None)
        if coupon is None:
            raise KeyError(f"未知优惠券：{coupon_id}")
        return coupon

    @staticmethod
    def _validate_campaign(name: str, keyword: str, valid_from: str, valid_until: str, instructions: str = "") -> dict:
        clean_name = _text(name, "活动名称", 120)
        clean_keyword = _text(keyword, "领取关键词", 80)
        if _keyword(clean_keyword) in {_keyword(item) for item in _RESERVED_KEYWORDS}:
            raise ValueError("领取关键词与现有微信指令冲突，请换一个关键词。")
        clean_starts = _timestamp(valid_from, "有效期开始时间")
        clean_ends = _timestamp(valid_until, "有效期结束时间")
        if clean_starts >= clean_ends:
            raise ValueError("有效期结束时间必须晚于开始时间。")
        clean_instructions = _text(instructions, "使用说明", 2000, optional=True)
        return {
            "name": clean_name,
            "keyword": clean_keyword,
            "starts_at": clean_starts,
            "ends_at": clean_ends,
            "instructions": clean_instructions,
        }

    @staticmethod
    def _ensure_keyword_available(
        state: dict, keyword: str, starts_at: str, ends_at: str, ignore_id: str = "",
    ) -> None:
        normalized = _keyword(keyword)
        starts = datetime.fromisoformat(starts_at)
        ends = datetime.fromisoformat(ends_at)
        if any(
            item.get("id") != ignore_id
            and item.get("status") == "active"
            and _keyword(item.get("keyword", "")) == normalized
            and starts < datetime.fromisoformat(item["ends_at"])
            and datetime.fromisoformat(item["starts_at"]) < ends
            for item in state["campaigns"]
        ):
            raise ValueError("已有活动使用该领取关键词。")

    @staticmethod
    def _new_code(state: dict) -> str:
        used = {item.get("code") for item in state["coupons"]}
        for _ in range(10):
            code = base64.b32encode(secrets.token_bytes(15)).decode("ascii").rstrip("=")
            if code not in used:
                return code
        raise RuntimeError("无法生成唯一优惠券码。")

    def _campaign_view(self, state: dict, campaign: dict) -> dict:
        coupons = [item for item in state["coupons"] if item.get("campaign_id") == campaign["id"]]
        statuses = [self._coupon_view(state, item)["status"] for item in coupons]
        status = campaign["status"]
        if status == "active":
            now = _now()
            if datetime.fromisoformat(campaign["ends_at"]) < now:
                status = "expired"
            elif datetime.fromisoformat(campaign["starts_at"]) > now:
                status = "upcoming"
        return {
            **campaign,
            "status": status,
            "claim_count": len(coupons),
            "redeemed_count": statuses.count("redeemed"),
            "unused_count": statuses.count("unused"),
            "expired_count": statuses.count("expired"),
        }

    def _coupon_view(self, state: dict, coupon: dict) -> dict:
        campaign = self._find_campaign(state, coupon["campaign_id"])
        status = "redeemed" if coupon.get("redeemed_at") else coupon.get("status", "unused")
        if status == "unused" and datetime.fromisoformat(campaign["ends_at"]) < _now():
            status = "expired"
        labels = {"unused": "未使用", "redeemed": "已使用", "expired": "已过期"}
        return {
            "id": coupon["id"],
            "campaign_id": campaign["id"],
            "campaign_name": campaign["name"],
            "name": campaign["name"],
            "keyword": campaign["keyword"],
            "starts_at": campaign["starts_at"],
            "ends_at": campaign["ends_at"],
            "valid_from": campaign["starts_at"],
            "valid_until": campaign["ends_at"],
            "instructions": campaign["instructions"],
            "follower_id": coupon["follower_id"],
            "code": coupon["code"],
            "coupon_code": coupon["code"],
            "ticket": coupon["ticket"],
            "access_token": coupon["ticket"],
            "status": status,
            "status_label": labels[status],
            "state": labels[status],
            "claimed_at": coupon["claimed_at"],
            "redeemed_at": coupon.get("redeemed_at", ""),
            "used_at": coupon.get("redeemed_at", ""),
            "redeemed_by": coupon.get("redeemed_by", ""),
            "staff_id": coupon.get("redeemed_by", ""),
        }
