from datetime import datetime, timedelta, timezone

import pytest

from generic_wechat_agent.coupon_redemption import CouponRedemptionStore


def _campaign(store, keyword="领取咖啡券", *, ends_at=None):
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=1)).isoformat()
    end = ends_at or (now + timedelta(days=1)).isoformat()
    return store.create_campaign("咖啡立减券", keyword, start, end, "到店出示使用")


def test_claim_is_private_idempotent_and_redemption_keeps_original_result(tmp_path):
    store = CouponRedemptionStore(tmp_path)
    campaign = _campaign(store)

    coupon = store.claim("openid-a", " 领取咖啡券 ")
    assert coupon["id"] == store.claim("openid-a", "领取咖啡券")["id"]
    assert store.get_coupon(coupon["id"], coupon["ticket"])["status"] == "unused"
    with pytest.raises(KeyError, match="不属于当前用户"):
        store.get_coupon(coupon["id"], store.claim("openid-b", "领取咖啡券")["ticket"])

    first = store.redeem(coupon["ticket"], "店员甲")
    repeated = store.redeem(coupon["ticket"], "店员乙")
    assert first["ok"] and not first["already_redeemed"]
    assert repeated["already_redeemed"]
    assert repeated["coupon"]["used_at"] == first["coupon"]["used_at"]
    assert repeated["coupon"]["staff_id"] == "店员甲"
    assert store.summary()["campaigns"][0]["id"] == campaign["id"]
    assert store.summary()["claimed_count"] == 2
    assert store.summary()["redeemed_count"] == 1
    assert store.summary()["unused_count"] == 1


def test_expired_campaign_does_not_issue_and_existing_coupon_is_expired_on_read(tmp_path):
    store = CouponRedemptionStore(tmp_path)
    now = datetime.now(timezone.utc)
    campaign = _campaign(store, ends_at=(now + timedelta(days=1)).isoformat())
    coupon = store.claim("openid-a", "领取咖啡券")

    state = store._data.read()
    state["campaigns"][0]["ends_at"] = (now - timedelta(days=1)).isoformat()
    store._data.write(state)
    assert store.get_coupon(coupon["id"], coupon["ticket"])["status"] == "expired"
    assert store.list_campaigns()[0]["status"] == "expired"
    assert store.summary()["expired_count"] == 1
    with pytest.raises(ValueError, match="已过期"):
        store.redeem(coupon["ticket"])
    assert store.claim("openid-b", campaign["keyword"]) is None


def test_active_keyword_conflicts_and_unrelated_keywords_are_ignored(tmp_path):
    store = CouponRedemptionStore(tmp_path)
    _campaign(store, "领取咖啡券")
    with pytest.raises(ValueError, match="已有活动使用该领取关键词"):
        _campaign(store, " 领取咖啡券 ")
    with pytest.raises(ValueError, match="与现有微信指令冲突"):
        _campaign(store, "帮助")
    assert store.claim("openid-a", "其他关键词") is None
