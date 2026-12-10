"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  const faqMode = window.location.pathname === "/faq-manager";
  const collectionPath = faqMode ? "/api/faq-manager/faqs" : "/api/keyword-replies";
  const previewPath = faqMode ? "/api/faq-manager/preview" : "/api/keyword-replies/preview";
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
  const faqId = (faq) => faq.id || faq.faq_id || "";
  const editorRule = (rule) => faqMode
    ? {...rule, id: faqId(rule), name: rule.question || "", reply: rule.answer || ""}
    : rule;
  const endpointFor = (id) => collectionPath + (id ? "/" + encodeURIComponent(id) : "");

  const setLegacyCopy = () => {
    document.title = "关键词自动回复 · G4W";
    document.querySelector(".page-heading .eyebrow").textContent = "微信自动回复";
    document.querySelector(".page-heading h1").textContent = "关键词回复";
    document.querySelector(".intro").textContent = "用户消息命中已启用的规则后，机器人会自动发送对应回复。";
    $("new-rule").textContent = "新建规则";
    document.querySelector(".rules-panel").setAttribute("aria-label", "关键词规则列表");
    document.querySelector(".rules-panel .eyebrow").textContent = "规则列表";
    document.querySelector(".rules-panel h2").textContent = "已保存规则";
    document.querySelector(".editor-panel").setAttribute("aria-label", "关键词规则编辑器");
    document.querySelector(".editor-panel .eyebrow").textContent = "规则内容";
    $("editor-heading").textContent = "新建规则";
    $("editor-state").textContent = "新规则";
    $("rule-name").parentElement.firstChild.textContent = "规则名称";
    $("rule-name").maxLength = 80;
    $("rule-name").placeholder = "例如：营业时间";
    $("rule-reply").parentElement.firstChild.textContent = "自动回复";
    $("rule-reply").placeholder = "输入机器人要发送给用户的内容";
    $("rule-enabled").parentElement.lastChild.textContent = " 保存后立即启用";
    $("save-rule").textContent = "保存规则";
    $("delete-rule").textContent = "删除规则";
    document.querySelector(".preview-panel").setAttribute("aria-label", "关键词回复测试预览");
    document.querySelector(".preview-panel .eyebrow").textContent = "发送前测试";
    document.querySelector(".preview-panel h2").textContent = "回复预览";
    $("preview-message").parentElement.firstChild.textContent = "测试用户消息";
    $("preview-message").placeholder = "例如：你们几点营业？";
    $("preview-form").querySelector("button").textContent = "测试匹配";
    $("preview-result").textContent = "输入一条消息，查看是否命中规则及对应回复。";
    document.querySelector("#rule-list .empty-state").textContent = "正在加载规则…";
  };

  const clearEditor = () => {
    selectedId = "";
    $("rule-name").value = "";
    $("rule-keywords").value = "";
    $("match-mode").value = "exact";
    $("rule-reply").value = "";
    $("rule-enabled").checked = true;
    $("editor-heading").textContent = faqMode ? "新增问题" : "新建规则";
    $("editor-state").textContent = faqMode ? "新问题" : "新规则";
    $("editor-state").className = "state-tag";
    $("delete-rule").hidden = true;
    updateMatchHint();
    renderRules();
  };
  const selectRule = (storedRule) => {
    const rule = editorRule(storedRule);
    selectedId = rule.id;
    $("rule-name").value = rule.name || "";
    $("rule-keywords").value = Array.isArray(rule.keywords) ? rule.keywords.join("\n") : "";
    $("match-mode").value = rule.match_mode === "contains" ? "contains" : "exact";
    $("rule-reply").value = rule.reply || "";
    $("rule-enabled").checked = Boolean(rule.enabled);
    $("editor-heading").textContent = rule.name || (faqMode ? "编辑问题" : "编辑规则");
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
      empty.textContent = faqMode
        ? "还没有常见问题。新增问题并配置关键词和标准答复后，即可在微信中自动回复。"
        : "还没有关键词规则。新建规则后，用户即可在微信中触发自动回复。";
      host.append(empty);
      return;
    }
    for (const storedRule of rules) {
      const rule = editorRule(storedRule);
      const card = document.createElement("article");
      card.className = "rule-item" + (rule.id === selectedId ? " selected" : "");
      const select = document.createElement("button");
      select.type = "button";
      select.className = "rule-item-select";
      const heading = document.createElement("span");
      heading.className = "rule-item-heading";
      const name = document.createElement("strong");
      name.textContent = rule.name || (faqMode ? "未命名问题" : "未命名规则");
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
      select.addEventListener("click", () => selectRule(storedRule));
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "button " + (rule.enabled ? "subtle" : "secondary") + " rule-toggle";
      toggle.textContent = rule.enabled ? "停用" : "启用";
      toggle.setAttribute("aria-label", (rule.enabled ? "停用" : "启用") + (faqMode ? "问题：" : "规则：") + rule.name);
      toggle.addEventListener("click", async () => {
        toggle.disabled = true;
        try {
          const path = faqMode ? endpointFor(rule.id) + "/enabled" : endpointFor(rule.id);
          const method = faqMode ? "POST" : "PATCH";
          await api(path, {
            method,
            body: JSON.stringify({enabled: !rule.enabled}),
          });
          await loadRules();
          showNotice(rule.enabled ? (faqMode ? "问题已停用。" : "规则已停用。") : (faqMode ? "问题已启用。" : "规则已启用。"));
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
    const data = await api(collectionPath);
    const entries = faqMode ? data.faqs : data.rules;
    rules = Array.isArray(entries) ? entries : [];
    renderRules();
    if (selectedId) {
      const updated = rules.find((rule) => faqId(rule) === selectedId);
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
  const editorPayload = () => ({
    name: $("rule-name").value.trim(),
    keywords: parseKeywords($("rule-keywords").value),
    match_mode: $("match-mode").value,
    reply: $("rule-reply").value.trim(),
    enabled: $("rule-enabled").checked,
  });
  const storedPayload = (payload) => faqMode ? {
    question: payload.name,
    keywords: payload.keywords,
    match_mode: payload.match_mode,
    answer: payload.reply,
    enabled: payload.enabled,
  } : payload;
  const renderPreview = (result) => {
    const host = $("preview-result");
    host.replaceChildren();
    host.classList.remove("empty");
    const status = document.createElement("strong");
    status.className = "preview-status" + (result.matched ? " matched" : " unmatched");
    status.textContent = result.matched
      ? (result.draft ? (faqMode ? "已命中当前问题草稿" : "已命中当前草稿") : (faqMode ? "已命中已保存问题" : "已命中已保存规则"))
      : (faqMode ? "未命中当前草稿或已启用问题" : "未命中当前草稿或已启用规则");
    host.append(status);
    if (!result.matched) {
      const message = document.createElement("p");
      message.textContent = "检查关键词、匹配方式和启用状态后，可修改内容再试问。";
      host.append(message);
      return;
    }
    const matchedEntry = result.faq || result.rule || {};
    const name = matchedEntry.question || matchedEntry.name || (faqMode ? "常见问题" : "未命名规则");
    const detail = document.createElement("p");
    detail.className = "preview-rule";
    detail.textContent = (faqMode ? "问题：" : "规则：") + name + " · " + modeLabel(result.match_mode || matchedEntry.match_mode);
    const reply = document.createElement("div");
    reply.className = "preview-reply";
    reply.textContent = result.answer || result.reply || matchedEntry.answer || matchedEntry.reply || "";
    host.append(detail, reply);
  };

  if (!faqMode) setLegacyCopy();

  $("rule-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = editorPayload();
    if (!payload.keywords.length) {
      showNotice("请至少填写一个关键词。");
      return;
    }
    const button = $("save-rule");
    button.disabled = true;
    try {
      const path = endpointFor(selectedId);
      const saved = await api(path, {method: selectedId ? "PATCH" : "POST", body: JSON.stringify(storedPayload(payload))});
      const item = faqMode ? (saved.faq || saved) : (saved.rule || saved);
      await loadRules();
      const current = rules.find((entry) => faqId(entry) === (faqId(item) || selectedId));
      if (current) selectRule(current);
      showNotice(faqMode ? "常见问题已保存。" : "关键词回复规则已保存。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      button.disabled = false;
    }
  });
  $("delete-rule").addEventListener("click", async () => {
    if (!selectedId || !window.confirm(faqMode ? "确定删除这条常见问题吗？" : "确定删除这条关键词回复规则吗？")) return;
    const id = selectedId;
    try {
      await api(endpointFor(id), {method: "DELETE"});
      rules = rules.filter((rule) => faqId(rule) !== id);
      clearEditor();
      showNotice(faqMode ? "常见问题已删除。" : "关键词回复规则已删除。");
    } catch (error) {
      showNotice(error.message);
    }
  });
  $("new-rule").addEventListener("click", () => { clearEditor(); showNotice(""); });
  $("refresh-rules").addEventListener("click", () => loadRules().then(() => showNotice(faqMode ? "常见问题列表已刷新。" : "规则列表已刷新。")).catch((error) => showNotice(error.message)));
  $("match-mode").addEventListener("change", updateMatchHint);
  $("preview-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = $("preview-message").value.trim();
    if (!text) {
      showNotice("请输入要测试的用户消息。");
      return;
    }
    const draft = editorPayload();
    if (!draft.name || !draft.keywords.length || !draft.reply) {
      showNotice(faqMode ? "请先填写问题、至少一个关键词和标准答复，再进行试问。" : "请先填写规则名称、至少一个关键词和自动回复，再进行试问。");
      return;
    }
    try {
      const requestBody = faqMode
        ? {text, draft: storedPayload(draft), faq_id: selectedId || null}
        : {text, draft, rule_id: selectedId || null};
      const result = await api(previewPath, {
        method: "POST",
        body: JSON.stringify(requestBody),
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
