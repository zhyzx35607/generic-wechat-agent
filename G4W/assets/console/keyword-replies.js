"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  let rules = [];
  let selectedId = "";

  const authHeaders = () => {
    const token = sessionStorage.getItem(tokenKey);
    return token ? {Authorization: "Bearer " + token} : {};
  };
  const api = async (path, options = {}) => {
    const response = await fetch(path, {
      ...options,
      headers: {"Content-Type": "application/json", ...authHeaders(), ...(options.headers || {})},
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) $("auth-form").hidden = false;
      const detail = typeof data.detail === "string" ? data.detail : "请求失败，请检查网络或控制台访问令牌。";
      throw new Error(detail);
    }
    return data;
  };
  const showNotice = (message) => { $("notice").textContent = message || ""; };
  const modeLabel = (mode) => mode === "contains" ? "包含关键词" : "完全匹配";
  const parseKeywords = (value) => [...new Set(value.split(/[\n,，]/).map((item) => item.trim()).filter(Boolean))];

  const clearEditor = () => {
    selectedId = "";
    $("rule-name").value = "";
    $("rule-keywords").value = "";
    $("match-mode").value = "exact";
    $("rule-reply").value = "";
    $("rule-enabled").checked = true;
    $("editor-heading").textContent = "新建规则";
    $("editor-state").textContent = "新规则";
    $("editor-state").className = "state-tag";
    $("delete-rule").hidden = true;
    updateMatchHint();
    renderRules();
  };
  const selectRule = (rule) => {
    selectedId = rule.id;
    $("rule-name").value = rule.name || "";
    $("rule-keywords").value = Array.isArray(rule.keywords) ? rule.keywords.join("\n") : "";
    $("match-mode").value = rule.match_mode === "contains" ? "contains" : "exact";
    $("rule-reply").value = rule.reply || "";
    $("rule-enabled").checked = Boolean(rule.enabled);
    $("editor-heading").textContent = rule.name || "编辑规则";
    $("editor-state").textContent = rule.enabled ? "已启用" : "已停用";
    $("editor-state").className = "state-tag" + (rule.enabled ? " active" : "");
    $("delete-rule").hidden = false;
    updateMatchHint();
    renderRules();
  };
  const renderRules = () => {
    const host = $("rule-list");
    host.replaceChildren();
    host.classList.toggle("empty", rules.length === 0);
    if (!rules.length) {
      const empty = document.createElement("p");
      empty.className = "empty-state";
      empty.textContent = "还没有关键词规则。新建规则后，用户即可在微信中触发自动回复。";
      host.append(empty);
      return;
    }
    for (const rule of rules) {
      const card = document.createElement("article");
      card.className = "rule-item" + (rule.id === selectedId ? " selected" : "");
      const select = document.createElement("button");
      select.type = "button";
      select.className = "rule-item-select";
      const heading = document.createElement("span");
      heading.className = "rule-item-heading";
      const name = document.createElement("strong");
      name.textContent = rule.name || "未命名规则";
      const state = document.createElement("span");
      state.className = "state-tag" + (rule.enabled ? " active" : "");
      state.textContent = rule.enabled ? "已启用" : "已停用";
      heading.append(name, state);
      const keywords = document.createElement("span");
      keywords.className = "rule-item-keywords";
      keywords.textContent = "关键词：" + (Array.isArray(rule.keywords) ? rule.keywords.join("、") : "");
      const mode = document.createElement("span");
      mode.className = "rule-item-mode";
      mode.textContent = "匹配方式：" + modeLabel(rule.match_mode);
      select.append(heading, keywords, mode);
      select.addEventListener("click", () => selectRule(rule));
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "button " + (rule.enabled ? "subtle" : "secondary") + " rule-toggle";
      toggle.textContent = rule.enabled ? "停用" : "启用";
      toggle.setAttribute("aria-label", (rule.enabled ? "停用" : "启用") + "规则：" + (rule.name || "未命名规则"));
      toggle.addEventListener("click", async () => {
        toggle.disabled = true;
        try {
          await api("/api/keyword-replies/" + encodeURIComponent(rule.id), {
            method: "PATCH",
            body: JSON.stringify({enabled: !rule.enabled}),
          });
          await loadRules();
          showNotice(rule.enabled ? "规则已停用。" : "规则已启用。");
        } catch (error) {
          showNotice(error.message);
        } finally {
          toggle.disabled = false;
        }
      });
      card.append(select, toggle);
      host.append(card);
    }
  };
  const loadRules = async () => {
    const data = await api("/api/keyword-replies");
    rules = Array.isArray(data.rules) ? data.rules : [];
    renderRules();
    if (selectedId) {
      const updated = rules.find((rule) => rule.id === selectedId);
      if (updated) selectRule(updated);
      else clearEditor();
    }
    return rules;
  };
  const updateMatchHint = () => {
    $("match-hint").textContent = $("match-mode").value === "contains"
      ? "忽略空白和英文大小写后，消息中包含任一关键词时命中。"
      : "用户消息去除空白字符后与任一关键词相同（英文忽略大小写）时命中。";
  };
  const rulePayload = () => ({
    name: $("rule-name").value.trim(),
    keywords: parseKeywords($("rule-keywords").value),
    match_mode: $("match-mode").value,
    reply: $("rule-reply").value.trim(),
    enabled: $("rule-enabled").checked,
  });
  const renderPreview = (result) => {
    const host = $("preview-result");
    host.replaceChildren();
    host.classList.remove("empty");
    const status = document.createElement("strong");
    status.className = result.matched ? "preview-status matched" : "preview-status unmatched";
    status.textContent = result.matched
      ? (result.draft ? "已命中当前草稿" : "已命中已保存规则")
      : "未命中当前草稿或已启用规则";
    host.append(status);
    if (!result.matched) {
      const message = document.createElement("p");
      message.textContent = "检查关键词、匹配方式和启用状态后，可修改内容再试问。";
      host.append(message);
      return;
    }
    const rule = result.rule || {};
    const detail = document.createElement("p");
    detail.className = "preview-rule";
    detail.textContent = "规则：" + (rule.name || "未命名规则") + " · " + modeLabel(result.match_mode || rule.match_mode);
    const reply = document.createElement("div");
    reply.className = "preview-reply";
    reply.textContent = result.reply || "";
    host.append(detail, reply);
  };

  $("rule-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = rulePayload();
    if (!payload.keywords.length) {
      showNotice("请至少填写一个关键词。");
      return;
    }
    const button = $("save-rule");
    button.disabled = true;
    try {
      const path = selectedId ? "/api/keyword-replies/" + encodeURIComponent(selectedId) : "/api/keyword-replies";
      const saved = await api(path, {method: selectedId ? "PATCH" : "POST", body: JSON.stringify(payload)});
      const rule = saved.rule || saved;
      await loadRules();
      const current = rules.find((item) => item.id === (rule.id || selectedId));
      if (current) selectRule(current);
      showNotice("关键词回复规则已保存。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      button.disabled = false;
    }
  });
  $("delete-rule").addEventListener("click", async () => {
    if (!selectedId || !window.confirm("确定删除这条关键词回复规则吗？")) return;
    const id = selectedId;
    try {
      await api("/api/keyword-replies/" + encodeURIComponent(id), {method: "DELETE"});
      rules = rules.filter((rule) => rule.id !== id);
      clearEditor();
      showNotice("关键词回复规则已删除。");
    } catch (error) {
      showNotice(error.message);
    }
  });
  $("new-rule").addEventListener("click", () => { clearEditor(); showNotice(""); });
  $("refresh-rules").addEventListener("click", () => loadRules().then(() => showNotice("规则列表已刷新。")).catch((error) => showNotice(error.message)));
  $("match-mode").addEventListener("change", updateMatchHint);
  $("preview-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = $("preview-message").value.trim();
    if (!text) {
      showNotice("请输入要测试的用户消息。");
      return;
    }
    const draft = rulePayload();
    if (!draft.name || !draft.keywords.length || !draft.reply) {
      showNotice("请先填写规则名称、至少一个关键词和自动回复，再进行试问。");
      return;
    }
    try {
      const result = await api("/api/keyword-replies/preview", {
        method: "POST",
        body: JSON.stringify({text, draft, rule_id: selectedId || null}),
      });
      renderPreview(result);
      showNotice("");
    } catch (error) {
      showNotice(error.message);
    }
  });
  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    try {
      await loadRules();
      $("auth-form").hidden = true;
      showNotice("控制台已解锁。");
    } catch (error) {
      sessionStorage.removeItem(tokenKey);
      showNotice(error.message);
    }
  });

  loadRules().catch((error) => {
    showNotice(error.message);
  });
  updateMatchHint();
})();
