"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  const queryInput = $("search-query");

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
  const render = (items) => {
    const results = $("results");
    results.replaceChildren();
    results.classList.toggle("empty", items.length === 0);
    $("result-count").textContent = items.length ? items.length + " 条结果" : "";
    if (!items.length) {
      results.textContent = "没有找到匹配消息。请尝试其他关键词。";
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
      metadata.textContent = formatTime(match.created_at) + " · 点击打开会话";
      link.append(heading, snippet, metadata);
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
      const data = await api("/api/conversation-search?q=" + encodeURIComponent(term));
      render(Array.isArray(data.results) ? data.results : []);
      $("notice").textContent = "关键词：“" + term + "”";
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
    if (term) url.searchParams.set("q", term);
    else url.searchParams.delete("q");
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
  queryInput.value = initialQuery;
  if (initialQuery) void search(initialQuery);
})();
