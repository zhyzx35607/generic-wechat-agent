"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  const queryInput = $("search-query");
  const contactInput = $("search-contact");
  const startTimeInput = $("search-start-time");
  const endTimeInput = $("search-end-time");

  const api = async (path) => {
    const token = sessionStorage.getItem(tokenKey);
    const response = await fetch(path, {headers: token ? {Authorization: "Bearer " + token} : {}});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) $("auth-form").hidden = false;
      throw new Error(typeof data.detail === "string" ? data.detail : "搜索失败，请检查网络或控制台访问令牌。");
    }
    return data;
  };
  const formatTime = (value) => {
    if (value === null || value === undefined || value === "") return "时间未知";
    const numeric = typeof value === "number" ? value : Number.NaN;
    const date = new Date(Number.isFinite(numeric) ? (numeric < 1e12 ? numeric * 1000 : numeric) : value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat("zh-CN", {year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"}).format(date);
  };
  const statusLabel = (status) => ({pending: "待处理", active: "接待中", closed: "已结束"}[status] || "会话");
  const messageSender = (message, contact) => message.sender || message.operator || (message.role === "customer" ? contact : "客服");
  const contextLine = (message, label, contact) => {
    const line = document.createElement("span");
    line.className = "result-context";
    line.textContent = `${label}第 ${(message.message_index ?? 0) + 1} 条 · ${messageSender(message, contact) || "未知发送人"} · ${formatTime(message.created_at)}：${message.text || "（无消息内容）"}`;
    return line;
  };
  const render = (items, emptyMessage = "没有找到匹配消息。请检查联系人和时间范围，或尝试其他关键词。") => {
    const results = $("results");
    results.replaceChildren();
    results.classList.toggle("empty", items.length === 0);
    $("result-count").textContent = items.length ? items.length + " 条结果" : "";
    if (!items.length) {
      results.textContent = emptyMessage;
      return;
    }
    for (const match of items) {
      const link = document.createElement("a");
      link.className = "result-card";
      const target = new URLSearchParams({conversation: String(match.conversation_id || ""), message_index: String(match.message_index ?? 0)});
      link.href = "/?" + target.toString();
      const heading = document.createElement("span");
      heading.className = "result-heading";
      const sender = document.createElement("strong");
      sender.textContent = "发送人：" + (match.sender || (match.role === "customer" ? "客户" : "客服"));
      const status = document.createElement("span");
      status.className = "result-status";
      status.textContent = statusLabel(match.status);
      heading.append(sender, status);
      const snippet = document.createElement("span");
      snippet.className = "result-snippet";
      snippet.textContent = match.snippet || match.text || "（无消息内容）";
      const metadata = document.createElement("span");
      metadata.className = "result-meta";
      metadata.textContent = `命中第 ${(match.message_index ?? 0) + 1} 条 · ${formatTime(match.created_at)} · 点击打开会话`;
      link.append(heading, metadata);
      for (const message of match.before || []) link.append(contextLine(message, "前文", match.follower_id));
      const original = document.createElement("span");
      original.className = "result-snippet result-match";
      original.textContent = "命中原文：" + (match.text || "（无消息内容）");
      link.append(original);
      for (const message of match.after || []) link.append(contextLine(message, "后文", match.follower_id));
      results.append(link);
    }
  };
  const search = async (query) => {
    const term = query.trim();
    if (!term) {
      render([]);
      $("results").textContent = "请输入要搜索的关键词。";
      $("result-count").textContent = "";
      return;
    }
    $("notice").textContent = "正在搜索…";
    $("results").classList.add("empty");
    $("results").textContent = "正在搜索会话消息…";
    try {
      const params = new URLSearchParams({q: term});
      if (contactInput.value.trim()) params.set("contact", contactInput.value.trim());
      if (startTimeInput.value) params.set("start_time", startTimeInput.value);
      if (endTimeInput.value) params.set("end_time", endTimeInput.value);
      const data = await api("/api/conversation-search?" + params.toString());
      render(Array.isArray(data.results) ? data.results : [], data.message);
      $("notice").textContent = data.message || "关键词：“" + term + "”";
    } catch (error) {
      $("results").classList.add("empty");
      $("results").textContent = "搜索未完成。";
      $("notice").textContent = error.message;
    }
  };

  $("search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const term = queryInput.value.trim();
    const url = new URL(window.location.href);
    const filters = {
      q: term,
      contact: contactInput.value.trim(),
      start_time: startTimeInput.value,
      end_time: endTimeInput.value,
    };
    for (const [key, value] of Object.entries(filters)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    window.history.replaceState(null, "", url);
    void search(term);
  });
  $("auth-form").addEventListener("submit", (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    $("auth-form").hidden = true;
    void search(queryInput.value);
  });
  const initialQuery = new URLSearchParams(window.location.search).get("q") || "";
  const initialParams = new URLSearchParams(window.location.search);
  queryInput.value = initialQuery;
  contactInput.value = initialParams.get("contact") || "";
  startTimeInput.value = initialParams.get("start_time") || "";
  endTimeInput.value = initialParams.get("end_time") || "";
  if (initialQuery) void search(initialQuery);
})();
