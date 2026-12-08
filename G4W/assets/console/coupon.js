"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const couponId = location.pathname.split("/").filter(Boolean).at(-1);
  const ticket = new URLSearchParams(location.search).get("ticket") || "";
  const time = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value || "—") : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
    }).format(date);
  };
  const labels = {unused: "未使用", redeemed: "已使用", expired: "已过期"};

  const load = async () => {
    const query = new URLSearchParams({ticket});
    const response = await fetch(`/api/coupons/${encodeURIComponent(couponId)}/detail?${query}`);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "无法打开这张优惠券。");
    const coupon = data.coupon || data;
    const state = coupon.status || coupon.state || "unused";
    $("coupon-name").textContent = coupon.name || "优惠券";
    $("coupon-state").textContent = coupon.state_label || coupon.status_label || labels[state] || "状态未知";
    $("coupon-state").className = "coupon-state " + state;
    $("coupon-code").textContent = coupon.code || coupon.coupon_code || "—";
    $("coupon-expiry").textContent = time(coupon.valid_until || coupon.expires_at);
    $("coupon-instructions").textContent = coupon.instructions || "请到店出示本券码。";
    const usedAt = coupon.used_at || coupon.redeemed_at;
    $("coupon-used-label").hidden = !usedAt;
    $("coupon-used-at").hidden = !usedAt;
    $("coupon-used-at").textContent = usedAt ? time(usedAt) : "—";
    $("qr-section").hidden = state !== "unused";
    $("coupon-qr").src = `/api/coupons/${encodeURIComponent(couponId)}/qr.svg?${query}`;
    $("coupon-message").textContent = state === "unused" ? "请在有效期内使用；核销后本页面会自动更新。" : state === "redeemed" ? "此券已核销，页面显示的是实际核销结果。" : "此券已过期，无法使用。";
  };
  const fail = (error) => {
    $("coupon-name").textContent = "无法打开优惠券";
    $("coupon-state").textContent = "请在微信中发送活动关键词，获取属于您的个人券码。";
    $("coupon-code").textContent = "—";
    $("coupon-message").textContent = error.message || "个人券码链接无效。";
    $("qr-section").hidden = true;
  };
  if (!couponId || !ticket) fail(new Error("个人券码链接缺少领取凭据。"));
  else {
    load().catch(fail);
    window.setInterval(() => { if (!document.hidden) load().catch(fail); }, 2500);
  }
})();
