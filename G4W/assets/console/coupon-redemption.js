"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  let stream = null;
  let scanLoop = 0;
  let detector = null;
  const api = async (path, options = {}) => {
    const token = sessionStorage.getItem(tokenKey);
    const headers = {...(options.headers || {})};
    if (token) headers.Authorization = "Bearer " + token;
    const response = await fetch(path, {...options, headers});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.detail || "请求失败");
      error.status = response.status;
      throw error;
    }
    return data;
  };
  const setStatus = (text) => { $("staff-status").textContent = text; };
  const authorize = async () => {
    const info = await api("/api/info");
    if (info.token_required && !sessionStorage.getItem(tokenKey)) {
      $("staff-auth-form").hidden = false;
      setStatus("请输入现有控制台访问令牌。未配置令牌时，此页面沿用本机管理入口。" );
      return false;
    }
    if (info.token_required) {
      try { await api("/api/coupons"); }
      catch (error) {
        if (error.status === 401) {
          sessionStorage.removeItem(tokenKey);
          $("staff-auth-form").hidden = false;
          setStatus("控制台访问令牌无效，请重新登录。");
          return false;
        }
        throw error;
      }
    }
    $("staff-auth-form").hidden = true;
    $("scanner").hidden = false;
    setStatus("已连接现有管理身份，核销记录将保存为“控制台员工”。");
    return true;
  };
  const stopCamera = () => {
    clearTimeout(scanLoop);
    if (stream) stream.getTracks().forEach((track) => track.stop());
    stream = null;
    $("camera-preview").srcObject = null;
    $("camera-preview").hidden = true;
    $("camera-start").disabled = false;
    $("camera-stop").disabled = true;
  };
  const ticketFromValue = (value) => {
    const raw = value.trim();
    if (!raw) throw new Error("请扫描二维码或输入券码。");
    if (raw.startsWith("http://") || raw.startsWith("https://")) {
      const url = new URL(raw);
      if (url.origin !== location.origin || !url.pathname.startsWith("/coupons/")) {
        throw new Error("此二维码不属于当前优惠券服务。");
      }
      const ticket = url.searchParams.get("ticket");
      if (!ticket) throw new Error("二维码链接缺少个人券码凭据。");
      return ticket;
    }
    return raw;
  };
  const redeem = async (value) => {
    const result = $("redeem-result");
    const button = $("redeem-button");
    button.disabled = true;
    try {
      const response = await api("/api/coupons/redeem", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ticket: ticketFromValue(value)}),
      });
      const coupon = response.coupon || response;
      const code = coupon.code || coupon.coupon_code || "";
      const time = coupon.used_at || coupon.redeemed_at || "";
      const staff = coupon.staff_id || coupon.redeemed_by || "控制台员工";
      result.className = "redeem-result " + (response.already_redeemed ? "replayed" : "success");
      result.textContent = response.already_redeemed
        ? `此券此前已核销；保留原记录，没有再次记为使用。${code ? ` 券码：${code}。` : ""}${time ? ` 核销时间：${time}。` : ""}核销人：${staff}。`
        : `核销成功。${code ? ` 券码：${code}。` : ""}${time ? ` 核销时间：${time}。` : ""}核销人：${staff}。`;
      $("coupon-value").value = "";
    } catch (error) {
      result.className = "redeem-result error";
      result.textContent = error.message || "无法核销此券。";
    } finally {
      button.disabled = false;
    }
  };
  const startCamera = async () => {
    if (!("BarcodeDetector" in window)) {
      $("camera-hint").textContent = "当前浏览器不支持内置二维码扫描，请用券码或粘贴个人券页链接核销。";
      return;
    }
    try {
      detector = new BarcodeDetector({formats: ["qr_code"]});
      stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: {ideal: "environment"}}});
      const video = $("camera-preview");
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      $("camera-start").disabled = true;
      $("camera-stop").disabled = false;
      $("camera-hint").textContent = "将个人券码放入取景框内。";
      const scan = async () => {
        if (!stream) return;
        try {
          const codes = await detector.detect(video);
          if (codes.length) {
            const value = codes[0].rawValue;
            $("coupon-value").value = value;
            stopCamera();
            await redeem(value);
            return;
          }
        } catch (_) { /* Camera frames can be skipped while the video initializes. */ }
        scanLoop = setTimeout(scan, 250);
      };
      void scan();
    } catch (error) {
      stopCamera();
      $("camera-hint").textContent = error.message || "无法打开摄像头，请改用券码输入。";
    }
  };
  $("staff-auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("staff-token").value);
    try { await authorize(); } catch (error) { setStatus(error.message); }
  });
  $("camera-start").addEventListener("click", () => void startCamera());
  $("camera-stop").addEventListener("click", stopCamera);
  $("redeem-form").addEventListener("submit", (event) => {
    event.preventDefault();
    void redeem($("coupon-value").value);
  });
  window.addEventListener("pagehide", stopCamera);
  void authorize().catch((error) => setStatus(error.message));
})();
