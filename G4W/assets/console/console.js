"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  let stream = null;
  let cursor = 0;
  let refreshSequence = 0;
  let displayedConversation = "";
  let latestErasure = null;
  let serviceMenu = null;
  let appointmentSettings = null;
  const appointmentDays = [
    {key: "mon", label: "星期一"}, {key: "tue", label: "星期二"}, {key: "wed", label: "星期三"},
    {key: "thu", label: "星期四"}, {key: "fri", label: "星期五"}, {key: "sat", label: "星期六"},
    {key: "sun", label: "星期日"},
  ];
  let leadCapture = {forms: [], keyword_triggers: []};
  let renderedLeadFormId = "";
  let previewPath = [];
  let previewAnswer = null;
  let previewExited = false;
  let orderCsv = "";
  let orderMapping = {};
  let orderPreviewSequence = 0;
  let orderCanPublish = false;
  let orderPublishPending = false;
  let serviceOrders = [];
  let beginResourceEdit = null;
  let readerPolls = [];
  const orderFields = [
    {key: "order_number", label: "订单编号", required: true},
    {key: "phone_suffix", label: "手机号后几位", required: true},
    {key: "status", label: "当前状态", required: true},
    {key: "tracking_info", label: "物流信息"},
    {key: "carrier", label: "承运方"},
    {key: "tracking_number", label: "物流单号"},
    {key: "tracking_url", label: "物流网址"},
    {key: "next_step", label: "后续步骤"},
    {key: "support_instructions", label: "支持说明"},
  ];
  const tokenKey = "g4w-console-token";
  const authHeaders = () => {
    const token = sessionStorage.getItem(tokenKey);
    return token ? {"Authorization": "Bearer " + token} : {};
  };
  const api = async (path, options = {}) => {
    const response = await fetch(path, { ...options, headers: {"Content-Type": "application/json", ...authHeaders(), ...(options.headers || {})} });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) { const error = new Error(data.detail || "请求失败。"); error.status = response.status; throw error; }
    return data;
  };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
  const message = (who, text) => {
    const el = document.createElement("article"); el.className = "message " + who;
    const avatar = document.createElement("div"); avatar.className = "avatar"; avatar.textContent = who === "user" ? "我" : "G";
    const body = document.createElement("div"); const name = document.createElement("span"); name.className = "speaker"; name.textContent = who === "user" ? "您" : "G4W";
    const p = document.createElement("p"); p.textContent = text; body.append(name, p); el.append(avatar, body); return el;
  };
  let toastTimer;
  const toast = (text) => {
    const dialog = $("toast");
    dialog.textContent = text;
    if (!dialog.open) dialog.show();
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => dialog.close(), 2200);
  };
  const showError = (error) => toast(error.message || "出了点问题，请稍后重试。");
  const starterServiceMenu = () => ({
    title: "访客帮助",
    entry_keywords: ["访客帮助", "帮助菜单"],
    welcome: "欢迎咨询。请选择一个数字查看帮助。",
    nodes: [
      {number: "1", label: "营业时间", answer: "示例：工作日 9:00–18:00。请发布前改为实际营业时间，并补充节假日安排。"},
      {number: "2", label: "预约办理", children: [
        {number: "1", label: "预约方式", answer: "请填写实际预约渠道和办理流程。"},
        {number: "2", label: "预约所需信息", answer: "请准备姓名、联系电话和希望办理的日期。"},
      ]},
      {number: "3", label: "联系工作人员", answer: "请填写服务号资料页公布的联系电话或其他联系渠道。"},
    ],
  });
  const normalizeServiceMenu = (value) => {
    if (!value || typeof value !== "object" || !Array.isArray(value.nodes)) {
      throw new Error("菜单 JSON 必须包含 nodes 数组。");
    }
    const normalizeNodes = (nodes) => nodes.map((node) => {
      if (!node || typeof node !== "object") throw new Error("每个菜单选项都必须是对象。");
      const normalized = {number: String(node.number ?? ""), label: String(node.label ?? "")};
      if (Array.isArray(node.children)) normalized.children = normalizeNodes(node.children);
      else {
        normalized.answer = String(node.answer ?? "");
        if (node.lead_form_id) normalized.lead_form_id = String(node.lead_form_id);
      }
      return normalized;
    });
    return {
      title: String(value.title ?? ""),
      entry_keywords: Array.isArray(value.entry_keywords) ? value.entry_keywords.map(String) : [],
      welcome: String(value.welcome ?? ""),
      nodes: normalizeNodes(value.nodes),
    };
  };
  const setMenuStatus = (text, published = false) => {
    const status = $("menu-publish-status");
    status.textContent = text;
    status.classList.toggle("menu-published", published);
  };
  const markMenuDraft = () => {
    setMenuStatus("有未发布的修改", false);
  };
  const addMenuField = (labelText, value, onInput, options = {}) => {
    const label = document.createElement("label");
    label.className = "menu-node-field";
    label.textContent = labelText;
    const input = options.multiline ? document.createElement("textarea") : document.createElement("input");
    input.value = value;
    input.maxLength = options.maxLength || 1000;
    input.setAttribute("aria-label", labelText);
    if (options.multiline) input.rows = 2;
    input.addEventListener("input", () => onInput(input.value));
    label.append(input);
    return label;
  };
  const fillLeadFormSelect = (select, value, emptyLabel = "不关联需求表单") => {
    select.replaceChildren();
    const none = document.createElement("option");
    none.value = "";
    none.textContent = emptyLabel;
    select.append(none);
    for (const form of leadCapture.forms || []) {
      const option = document.createElement("option");
      option.value = String(form.id);
      option.textContent = form.name || form.id;
      select.append(option);
    }
    select.value = value || "";
    if (value && select.value !== value) {
      const missing = document.createElement("option");
      missing.value = value;
      missing.textContent = "表单不可用（" + value + ")";
      select.append(missing);
      select.value = value;
    }
  };
  const nextMenuNumber = (nodes) => String(Math.max(0, ...nodes.map((node) => Number.parseInt(node.number, 10) || 0)) + 1);
  const renderMenuTree = () => {
    const tree = $("menu-tree");
    tree.replaceChildren();
    const renderNodes = (nodes, parent, depth) => {
      nodes.forEach((node, index) => {
        const card = document.createElement("div");
        card.className = "menu-node" + (depth ? " nested" : "");
        const row = document.createElement("div");
        row.className = "menu-node-row";
        const number = addMenuField("序号", node.number, (value) => { node.number = value; markMenuDraft(); renderMenuPreview(); }, {maxLength: 12});
        number.classList.add("menu-number-field");
        const label = addMenuField("选项名称", node.label, (value) => { node.label = value; markMenuDraft(); renderMenuPreview(); }, {maxLength: 120});
        label.classList.add("menu-label-field");
        const kind = document.createElement("span");
        kind.className = "menu-node-kind";
        kind.textContent = Array.isArray(node.children) ? "分组" : "回复";
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "menu-remove";
        remove.textContent = "删除";
        remove.setAttribute("aria-label", "删除" + (node.label || "菜单选项"));
        remove.addEventListener("click", () => {
          nodes.splice(index, 1);
          markMenuDraft();
          previewPath = [];
          previewAnswer = null;
          renderServiceMenuEditor();
        });
        row.append(number, label, kind, remove);
        card.append(row);
        if (Array.isArray(node.children)) {
          const children = document.createElement("div");
          children.className = "menu-children";
          const childActions = document.createElement("div");
          childActions.className = "menu-actions menu-child-actions";
          const addAnswer = document.createElement("button");
          addAnswer.type = "button";
          addAnswer.className = "secondary";
          addAnswer.textContent = "添加回复";
          addAnswer.addEventListener("click", () => {
            node.children.push({number: nextMenuNumber(node.children), label: "新回复", answer: ""});
            markMenuDraft();
            renderServiceMenuEditor();
          });
          const addBranch = document.createElement("button");
          addBranch.type = "button";
          addBranch.className = "secondary";
          addBranch.textContent = "添加分组";
          addBranch.addEventListener("click", () => {
            node.children.push({number: nextMenuNumber(node.children), label: "新分组", children: []});
            markMenuDraft();
            renderServiceMenuEditor();
          });
          childActions.append(addAnswer, addBranch);
          children.append(childActions);
          renderNodes(node.children, children, depth + 1);
          card.append(children);
        } else {
          const answer = addMenuField("回复内容", node.answer, (value) => { node.answer = value; markMenuDraft(); renderMenuPreview(); }, {multiline: true, maxLength: 2000});
          answer.classList.add("menu-answer-field");
          const action = document.createElement("label");
          action.className = "menu-node-field menu-lead-form-field";
          action.textContent = "需求表单操作";
          const form = document.createElement("select");
          fillLeadFormSelect(form, node.lead_form_id);
          form.setAttribute("aria-label", "需求表单操作");
          form.addEventListener("change", () => {
            if (form.value) node.lead_form_id = form.value;
            else delete node.lead_form_id;
            markMenuDraft();
            renderMenuPreview();
          });
          action.append(form);
          card.append(answer, action);
        }
        parent.append(card);
      });
    };
    renderNodes(serviceMenu.nodes, tree, 0);
    if (!serviceMenu.nodes.length) {
      const empty = document.createElement("p");
      empty.className = "menu-tree-empty";
      empty.textContent = "请添加回复或分组来创建菜单。";
      tree.append(empty);
    }
  };
  const renderMenuPreview = () => {
    const preview = $("menu-preview");
    preview.replaceChildren();
    const heading = document.createElement("strong");
    heading.textContent = serviceMenu.title || "服务菜单";
    preview.append(heading);
    if (previewExited) {
      const closed = document.createElement("p");
      closed.textContent = "用户已退出菜单。";
      const restart = document.createElement("button");
      restart.type = "button";
      restart.className = "menu-preview-control";
      restart.textContent = "再次预览";
      restart.addEventListener("click", () => { previewExited = false; previewPath = []; previewAnswer = null; renderMenuPreview(); });
      preview.append(closed, restart);
      return;
    }
    if (!previewPath.length && !previewAnswer) {
      const welcome = document.createElement("p");
      welcome.textContent = serviceMenu.welcome || "请回复数字继续。";
      preview.append(welcome);
    }
    if (previewAnswer !== null) {
      const answer = document.createElement("p");
      answer.className = "menu-preview-answer";
      answer.textContent = previewAnswer;
      preview.append(answer);
    }
    let choices = serviceMenu.nodes;
    for (const index of previewPath) choices = choices[index]?.children || [];
    const choiceList = document.createElement("ol");
    choiceList.className = "menu-preview-choices";
    for (const [index, node] of choices.entries()) {
      const item = document.createElement("li");
      const select = document.createElement("button");
      select.type = "button";
      select.className = "menu-preview-choice";
      select.textContent = node.number + ". " + node.label;
      select.addEventListener("click", () => {
        if (Array.isArray(node.children)) previewPath.push(index);
      else previewAnswer = node.lead_form_id
        ? "开始填写“" + ((leadCapture.forms || []).find((form) => form.id === node.lead_form_id)?.name || node.lead_form_id) + "”需求表单。"
        : node.answer || "";
        renderMenuPreview();
      });
      item.append(select);
      choiceList.append(item);
    }
    if (!choices.length) {
      const empty = document.createElement("li");
      empty.className = "menu-tree-empty";
      empty.textContent = "此分组中暂无选项。";
      choiceList.append(empty);
    }
    preview.append(choiceList);
    const controls = document.createElement("div");
    controls.className = "menu-preview-controls";
    const addControl = (label, action, disabled = false) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "menu-preview-control";
      button.textContent = label;
      button.disabled = disabled;
      button.addEventListener("click", action);
      controls.append(button);
    };
    addControl("返回", () => {
      previewAnswer = null;
      previewPath.pop();
      renderMenuPreview();
    }, !previewPath.length);
    addControl("首页", () => { previewPath = []; previewAnswer = null; renderMenuPreview(); });
    addControl("退出（0）", () => { previewExited = true; previewAnswer = null; renderMenuPreview(); });
    preview.append(controls);
    const hint = document.createElement("small");
    hint.textContent = "用户端指令：回复“返回”或“首页”，发送“0”退出。";
    preview.append(hint);
  };
  const renderServiceMenuEditor = () => {
    $("menu-title").value = serviceMenu.title;
    $("menu-keywords").value = serviceMenu.entry_keywords.join(", ");
    $("menu-welcome").value = serviceMenu.welcome;
    renderMenuTree();
    renderMenuPreview();
  };
  const loadServiceMenu = async () => {
    const data = await api("/api/service-menu");
    serviceMenu = data.menu ? normalizeServiceMenu(data.menu) : starterServiceMenu();
    setMenuStatus(data.published ? "已发布" : "草稿", Boolean(data.published));
    renderServiceMenuEditor();
  };
  const bindServiceMenuEditor = () => {
    $("menu-title").addEventListener("input", (event) => { serviceMenu.title = event.currentTarget.value; markMenuDraft(); renderMenuPreview(); });
    $("menu-keywords").addEventListener("input", (event) => {
      serviceMenu.entry_keywords = event.currentTarget.value.split(/[\n,，]/).map((word) => word.trim()).filter(Boolean);
      markMenuDraft();
    });
    $("menu-welcome").addEventListener("input", (event) => { serviceMenu.welcome = event.currentTarget.value; markMenuDraft(); renderMenuPreview(); });
    $("menu-add-answer").addEventListener("click", () => {
      serviceMenu.nodes.push({number: nextMenuNumber(serviceMenu.nodes), label: "新回复", answer: ""});
      markMenuDraft();
      renderServiceMenuEditor();
    });
    $("menu-add-branch").addEventListener("click", () => {
      serviceMenu.nodes.push({number: nextMenuNumber(serviceMenu.nodes), label: "新分组", children: []});
      markMenuDraft();
      renderServiceMenuEditor();
    });
    $("menu-publish").addEventListener("click", async () => {
      const button = $("menu-publish");
      button.disabled = true;
      try {
        const published = await api("/api/service-menu", {method: "PUT", body: JSON.stringify(serviceMenu)});
        if (published.menu) serviceMenu = normalizeServiceMenu(published.menu);
        setMenuStatus("已发布", true);
        renderServiceMenuEditor();
        toast("服务菜单已发布");
      } catch (error) {
        showError(error);
      } finally {
        button.disabled = false;
      }
    });
    $("menu-export-button").addEventListener("click", () => {
      const file = new Blob([JSON.stringify(serviceMenu, null, 2) + "\n"], {type: "application/json"});
      const url = URL.createObjectURL(file);
      const link = document.createElement("a");
      link.href = url;
      link.download = "service-menu.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    $("menu-import-button").addEventListener("click", () => $("menu-import-file").click());
    $("menu-import-file").addEventListener("change", async (event) => {
      const file = event.currentTarget.files[0];
      if (!file) return;
      try {
        serviceMenu = normalizeServiceMenu(JSON.parse(await file.text()));
        previewPath = [];
        previewAnswer = null;
        previewExited = false;
        markMenuDraft();
        renderServiceMenuEditor();
        toast("菜单已导入，请发布后生效。");
      } catch (error) {
        showError(new Error("导入菜单 JSON 失败：" + error.message));
      } finally {
        event.currentTarget.value = "";
      }
    });
  };
  const workflowStatusLabel = (status) => ({
    pending: "等待执行", awaiting_approval: "等待确认", running: "运行中", succeeded: "已完成",
    completed: "已完成", needs_input: "需要补充信息", sleeping: "休眠中", failed: "失败",
    cancelled: "已取消", blocked: "已阻塞",
  }[status] || "其他状态");
  const eventKindLabel = (kind) => ({
    timeline: "日程事件", chat: "网页对话", "webhook.reply": "接口回复", reminder: "提醒",
  }[kind] || "其他事件");
  const eventChannelLabel = (channel) => ({
    web: "网页聊天", webhook: "接口", cli: "命令行", weixin: "微信",
  }[channel] || "");
  const historyStatusLabel = (status) => ({
    superseded: "已更新", erased: "已删除", expired: "已过期",
  }[status] || "历史记录");
  const auditToolLabel = (tool) => ({
    knowledge_search: "搜索知识库", memory_lookup: "查询记忆", summarize_results: "整理结果",
    archive_timeline: "归档到日程", schedule_follow_up: "设置后续提醒", erase_topic: "删除主题",
  }[tool] || "其他操作");
  const auditValueLabel = (value) => ({
    allowed: "已允许", denied: "已拒绝", read_only: "只读", local_write: "本地写入",
    destructive: "高风险操作", unregistered_tool: "工具未登记", policy_changed: "策略已变更",
    approval_required: "需要确认", quota_exhausted: "已达操作上限",
  }[value] || "其他状态");
  const render = (state, events = []) => {
    const conversation = events.filter((item) => item.kind === "chat" && item.data.channel === "web");
    const signature = conversation.map((item) => item.id).join(",");
    if (displayedConversation !== signature) {
      displayedConversation = signature;
      const messages = $("messages");
      messages.replaceChildren(messages.firstElementChild, ...conversation.flatMap((item) => [
        message("user", item.data.text), message("assistant", item.data.reply),
      ]));
      messages.scrollTop = messages.scrollHeight;
    }
    const erasure = events.filter((event) => event.kind === "privacy.erased").at(-1)?.id;
    if (latestErasure !== null && erasure && latestErasure !== erasure) {
      $("search-results").classList.add("empty");
      $("search-results").textContent = "搜索已索引的资料。";
    }
    latestErasure = erasure || 0;
    renderApprovals(state.workflows || []);
    const current = state.current || []; $("fact-count").textContent = String(current.length); $("facts").classList.toggle("empty", current.length === 0);
    $("facts").innerHTML = current.length ? current.map((fact) => '<div class="fact"><strong>' + esc(fact.subject) + ' · ' + esc(fact.predicate) + '</strong><small>' + esc(fact.object) + ' · ' + Math.round((fact.confidence || 0) * 100) + '% 置信度</small></div>').join("") : "暂无已保存的信息。";
    $("history").innerHTML = (state.history || []).filter((fact) => fact.status !== "current").slice().reverse().slice(0,5).map((fact) => '<div class="history-item">' + esc(fact.subject) + ' · ' + esc(fact.predicate) + ': ' + esc(fact.object) + '（' + esc(historyStatusLabel(fact.status)) + '）</div>').join("");
    const entries = []; for (const day of state.timeline || []) for (const item of day.events || []) entries.push({kind:"timeline",title:item.title,when:item.startAt,note:item.note});
    for (const event of events) {
      if (event.kind === "erased") continue;
      entries.push({kind:event.kind,title:event.data?.text || event.data?.reply || "",when:new Date(event.created_at * 1000).toISOString(),note:eventChannelLabel(event.data?.channel)});
    }
    entries.sort((a,b) => Date.parse(b.when || 0) - Date.parse(a.when || 0)); $("event-count").textContent = String(entries.length); $("timeline").classList.toggle("empty",entries.length === 0);
    $("timeline").innerHTML = entries.slice(0,25).map((item) => '<div class="event"><span class="tag">' + esc(eventKindLabel(item.kind)) + '</span><strong>' + esc(item.title) + '</strong><time>' + esc(item.when ? new Date(item.when).toLocaleString("zh-CN") : "") + ' ' + esc(item.note || "") + '</time></div>').join("") || "事件记录会显示在这里。";
    $("workflow-list").classList.toggle("empty",!(state.workflows || []).length); $("workflow-list").innerHTML = (state.workflows || []).slice().reverse().slice(0,5).map((run) => '<div class="workflow"><strong>' + esc(run.id) + ' <span>' + esc(workflowStatusLabel(run.status)) + '</span></strong><ol>' + (run.steps || []).map((step) => '<li>' + esc(auditToolLabel(step.tool)) + ' — ' + esc(workflowStatusLabel(step.status)) + (step.error ? '（执行错误：' + esc(step.error) + '）' : '') + '</li>').join("") + '</ol></div>').join("") || "暂无近期任务。";
    $("audit").innerHTML = (state.audit || []).slice().reverse().slice(0,20).map((item) => '<div class="audit-item">' + esc(auditToolLabel(item.tool || item.action)) + ' · ' + esc(auditValueLabel(item.decision || item.level)) + '<small>' + esc(item.reason ? auditValueLabel(item.reason) : item.created_at || "") + '</small></div>').join("");
    const jobs = (state.reminders || []).filter((job) => job.status === "scheduled"); $("reminders").classList.toggle("empty",!jobs.length);
    $("reminders").innerHTML = jobs.map((job) => '<div class="reminder"><span>' + esc(job.content) + '<br><small>' + esc(new Date(job.dueAt * 1000).toLocaleString("zh-CN")) + '</small></span><button data-cancel="' + esc(job.id) + '" aria-label="取消提醒">×</button></div>').join("") || "暂无待办提醒。";
    $("reminders").querySelectorAll("[data-cancel]").forEach((button) => button.addEventListener("click", async () => { try { await api("/api/reminders/" + encodeURIComponent(button.dataset.cancel),{method:"DELETE"}); await refresh(); toast("提醒已取消"); } catch(error) { showError(error); } }));
  };
  const refresh = async () => {
    const sequence = ++refreshSequence;
    const [state, result] = await Promise.all([api("/api/state"), api("/api/events?recent=true")]);
    if (sequence === refreshSequence) render(state, result.events);
    cursor = Math.max(cursor, result.events.at(-1)?.id || 0);
  };
  const submitForm = (id, callback) => $(id).addEventListener("submit", async (event) => { event.preventDefault(); try { await callback(new FormData(event.currentTarget), event.currentTarget); } catch(error) { showError(error); } });
  const selectedLeadForm = () => (leadCapture.forms || []).find((form) => String(form.id) === $("lead-form-select").value);
  const readLeadFormFields = () => [...$("lead-form-fields").querySelectorAll(".lead-form-field")].map((row) => ({
    key: row.querySelector(".lead-field-key").value.trim(),
    label: row.querySelector(".lead-field-label").value.trim(),
    required: row.querySelector(".lead-field-required").checked,
  }));
  const readLeadTriggers = () => [...$("lead-keyword-triggers").querySelectorAll(".lead-trigger-row")].map((row) => ({
    keyword: row.querySelector(".lead-trigger-keyword").value.trim(),
    form_id: row.querySelector(".lead-trigger-form").value,
  }));
  const renderLeadFormEditor = () => {
    const selector = $("lead-form-select");
    const selected = selector.value;
    selector.replaceChildren();
    if (!leadCapture.forms.length) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "请先添加需求表单";
      selector.append(empty);
    } else {
      for (const form of leadCapture.forms) {
        const option = document.createElement("option");
        option.value = String(form.id);
        option.textContent = form.name || form.id;
        selector.append(option);
      }
      selector.value = leadCapture.forms.some((form) => String(form.id) === selected)
        ? selected : String(leadCapture.forms[0].id);
    }
    const form = selectedLeadForm();
    renderedLeadFormId = form ? String(form.id) : "";
    $("lead-form-name").value = form?.name || "";
    $("lead-form-consent").value = form?.consent_text || "";
    $("lead-form-name").disabled = !form;
    $("lead-form-consent").disabled = !form;
    $("lead-field-add").disabled = !form;
    $("lead-trigger-add").disabled = !leadCapture.forms.length;
    const fields = $("lead-form-fields");
    fields.replaceChildren();
    for (const [index, value] of (form?.fields || []).entries()) {
      const row = document.createElement("div");
      row.className = "lead-form-field";
      const addInput = (labelText, className, content, type = "text") => {
        const label = document.createElement("label");
        label.textContent = labelText;
        const input = document.createElement("input");
        input.type = type;
        input.value = type === "checkbox" ? "" : content || "";
        if (type === "checkbox") input.checked = Boolean(content);
        input.className = className;
        label.append(input);
        row.append(label);
      };
      addInput("字段标识", "lead-field-key", value.key || "field_" + (index + 1));
      addInput("显示名称", "lead-field-label", value.label || "");
      addInput("必填", "lead-field-required", value.required, "checkbox");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "lead-remove";
      remove.textContent = "删除";
      remove.addEventListener("click", () => {
        form.fields = readLeadFormFields();
        form.fields.splice(index, 1);
        renderLeadFormEditor();
      });
      row.append(remove);
      fields.append(row);
    }
    const triggers = $("lead-keyword-triggers");
    triggers.replaceChildren();
    for (const [index, trigger] of (leadCapture.keyword_triggers || []).entries()) {
      const row = document.createElement("div");
      row.className = "lead-trigger-row";
      const keywordLabel = document.createElement("label");
      keywordLabel.textContent = "关键词";
      const keyword = document.createElement("input");
      keyword.className = "lead-trigger-keyword";
      keyword.maxLength = 80;
      keyword.value = trigger.keyword || "";
      keywordLabel.append(keyword);
      const formLabel = document.createElement("label");
      formLabel.textContent = "表单";
      const formSelect = document.createElement("select");
      formSelect.className = "lead-trigger-form";
      fillLeadFormSelect(formSelect, trigger.form_id, "选择表单");
      formLabel.append(formSelect);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "lead-remove";
      remove.textContent = "删除";
      remove.addEventListener("click", () => {
        leadCapture.keyword_triggers = readLeadTriggers();
        leadCapture.keyword_triggers.splice(index, 1);
        renderLeadFormEditor();
      });
      row.append(keywordLabel, formLabel, remove);
      triggers.append(row);
    }
  };
  const loadLeadForms = async () => {
    const data = await api("/api/lead-capture/forms");
    leadCapture = {forms: data.forms || [], keyword_triggers: data.keyword_triggers || []};
    renderLeadFormEditor();
    $("lead-capture-status").textContent = "已就绪";
  };
  const saveLeadForms = async () => {
    const form = selectedLeadForm();
    if (form) {
      form.name = $("lead-form-name").value.trim();
      form.consent_text = $("lead-form-consent").value.trim();
      form.fields = readLeadFormFields();
    }
    leadCapture.keyword_triggers = readLeadTriggers();
    if (!leadCapture.forms.length) throw new Error("请至少添加一个需求表单后再保存。");
    for (const item of leadCapture.forms) {
      if (!item.id || !item.name || !item.consent_text || !item.fields.length || item.fields.some((field) => !field.key || !field.label)) {
        throw new Error("每个表单都必须填写名称和授权说明，并至少添加一个带字段标识的字段。");
      }
    }
    if (leadCapture.keyword_triggers.some((trigger) => !trigger.keyword || !trigger.form_id)) {
      throw new Error("每个关键词触发规则都必须填写关键词并选择表单。");
    }
    const saved = await api("/api/lead-capture/forms", {
      method: "PUT", body: JSON.stringify(leadCapture),
    });
    leadCapture = {forms: saved.forms || [], keyword_triggers: saved.keyword_triggers || []};
    renderLeadFormEditor();
    renderFaqGroups(readFaqGroups());
    if (serviceMenu) renderServiceMenuEditor();
    $("lead-capture-status").textContent = "已保存";
    toast("需求表单已保存");
  };
  $("lead-form-select").addEventListener("change", () => {
    const previousForm = leadCapture.forms.find((form) => String(form.id) === renderedLeadFormId);
    if (previousForm) {
      previousForm.name = $("lead-form-name").value.trim();
      previousForm.consent_text = $("lead-form-consent").value.trim();
      previousForm.fields = readLeadFormFields();
    }
    leadCapture.keyword_triggers = readLeadTriggers();
    renderLeadFormEditor();
  });
  $("lead-form-add").addEventListener("click", () => {
    leadCapture.forms.push({
      id: "form-" + Date.now(), name: "需求登记表", consent_text: "请同意我们为处理本次请求收集并使用您提供的信息。",
      fields: [
        {key: "name", label: "姓名", required: true},
        {key: "phone", label: "联系电话", required: true},
        {key: "request_type", label: "需求类型", required: true},
        {key: "preferred_time", label: "方便联系时间", required: false},
        {key: "requirements", label: "其他要求", required: false},
      ],
    });
    renderLeadFormEditor();
    $("lead-form-select").value = String(leadCapture.forms.at(-1).id);
    renderLeadFormEditor();
  });
  $("lead-field-add").addEventListener("click", () => {
    const form = selectedLeadForm();
    if (!form) return;
    form.fields = readLeadFormFields();
    form.fields.push({key: "field_" + (form.fields.length + 1), label: "新字段", required: false});
    renderLeadFormEditor();
  });
  $("lead-trigger-add").addEventListener("click", () => {
    leadCapture.keyword_triggers = readLeadTriggers();
    leadCapture.keyword_triggers.push({keyword: "", form_id: String(selectedLeadForm()?.id || leadCapture.forms[0]?.id || "")});
    renderLeadFormEditor();
  });
  $("lead-form-save").addEventListener("click", () => saveLeadForms().catch(showError));
  const readFaqGroups = () => [...$("faq-groups").querySelectorAll(".faq-group")].map((row) => ({
    name: row.querySelector(".faq-name").value.trim(),
    keywords: row.querySelector(".faq-keywords").value.split(",").map((item) => item.trim()).filter(Boolean),
    answer: row.querySelector(".faq-answer").value.trim(),
    lead_form_id: row.querySelector(".faq-lead-form").value || undefined,
  }));
  const renderFaqGroups = (groups) => {
    const container = $("faq-groups");
    container.replaceChildren();
    if (!groups.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "暂无常见问题。可添加营业时间、价格、地址或联系方式等信息。";
      container.append(empty);
    }
    for (const [index, group] of groups.entries()) {
      const row = document.createElement("article");
      row.className = "faq-group";
      const heading = document.createElement("div");
      heading.className = "faq-group-heading";
      const title = document.createElement("span");
      title.textContent = group.name || "新主题";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "删除";
      remove.addEventListener("click", () => {
        const updated = readFaqGroups();
        updated.splice(index, 1);
        renderFaqGroups(updated);
      });
      heading.append(title, remove);
      const addField = (labelText, className, value, placeholder, multiline = false) => {
        const label = document.createElement("label");
        label.append(document.createTextNode(labelText));
        const input = document.createElement(multiline ? "textarea" : "input");
        input.className = className;
        input.value = value || "";
        input.placeholder = placeholder;
        if (multiline) input.rows = 3;
        label.append(input);
        row.append(label);
        if (className === "faq-name") input.addEventListener("input", () => { title.textContent = input.value || "新主题"; });
      };
      row.append(heading);
      addField("主题名称", "faq-name", group.name, "营业时间");
      addField("关键词，多个词语请用逗号分隔", "faq-keywords", (group.keywords || []).join(", "), "营业时间, 几点营业");
      addField("回复内容", "faq-answer", group.answer, "填写希望回复给用户的内容。", true);
      const actionLabel = document.createElement("label");
      actionLabel.className = "faq-lead-action";
      actionLabel.append(document.createTextNode("开始填写需求表单"));
      const action = document.createElement("select");
      action.className = "faq-lead-form";
      fillLeadFormSelect(action, group.lead_form_id);
      actionLabel.append(action);
      row.append(actionLabel);
      container.append(row);
    }
  };
  const loadFaqGroups = async () => {
    const config = await api("/api/keyword-faq");
    renderFaqGroups(config.groups || []);
  };
  const saveFaqGroups = async (groups, successMessage) => {
    if (groups.some((group) => !group.name || !group.keywords.length || (!group.answer && !group.lead_form_id))) {
      throw new Error("请为每个主题填写名称和关键词，再添加回复或选择需求表单。");
    }
    const config = await api("/api/keyword-faq", {method: "PUT", body: JSON.stringify({groups})});
    renderFaqGroups(config.groups || []);
    toast(successMessage);
  };
  const renderOrderMapping = (headers) => {
    const container = $("order-mapping");
    container.replaceChildren();
    for (const field of orderFields) {
      const label = document.createElement("label");
      label.className = "order-map-field";
      label.append(document.createTextNode(field.label + (field.required ? " *" : "")));
      const select = document.createElement("select");
      select.setAttribute("aria-label", field.label + " CSV 列");
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = field.required ? "请选择列" : "不使用";
      select.append(empty);
      for (const header of headers) {
        const option = document.createElement("option");
        option.value = header;
        option.textContent = header;
        select.append(option);
      }
      select.value = orderMapping[field.key] || "";
      select.addEventListener("change", () => {
        if (select.value) orderMapping[field.key] = select.value;
        else delete orderMapping[field.key];
        previewOrderCsv().catch(showError);
      });
      label.append(select);
      container.append(label);
    }
    container.hidden = false;
  };
  const renderOrderPreview = (data) => {
    const errorBox = $("order-import-errors");
    errorBox.replaceChildren();
    if (data.errors?.length) {
      errorBox.hidden = false;
      for (const error of data.errors) {
        const line = document.createElement("div");
        line.textContent = error;
        errorBox.append(line);
      }
    } else {
      errorBox.hidden = true;
    }
    $("order-preview-wrap").hidden = false;
    $("order-preview-count").textContent = (data.count || 0) + " 个订单";
    const table = document.createElement("table");
    table.className = "order-preview-table";
    const head = document.createElement("tr");
    for (const field of orderFields) {
      if (field.key in orderMapping) {
        const th = document.createElement("th");
        th.textContent = field.label;
        head.append(th);
      }
    }
    const thead = document.createElement("thead");
    thead.append(head);
    const tbody = document.createElement("tbody");
    for (const row of data.preview || []) {
      const tr = document.createElement("tr");
      for (const field of orderFields) {
        if (field.key in orderMapping) {
          const td = document.createElement("td");
          td.textContent = row[field.key] || "";
          tr.append(td);
        }
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    $("order-preview").replaceChildren(table);
    orderCanPublish = !data.errors?.length && Boolean(data.count);
    $("order-publish").disabled = !orderCanPublish || orderPublishPending;
  };
  const previewOrderCsv = async () => {
    const sequence = ++orderPreviewSequence;
    orderCanPublish = false;
    $("order-publish").disabled = true;
    const data = await api("/api/order-lookup/preview", {
      method: "POST",
      body: JSON.stringify({csv_text: orderCsv, mapping: orderMapping}),
    });
    if (sequence !== orderPreviewSequence) return;
    orderMapping = data.mapping || orderMapping;
    renderOrderMapping(data.headers || []);
    renderOrderPreview(data);
  };
  const loadOrderLookupStatus = async () => {
    const data = await api("/api/order-lookup");
    const status = $("order-lookup-status");
    status.textContent = data.active ? "已发布 " + data.count + " 个订单" : "尚未发布数据";
    status.classList.toggle("menu-published", Boolean(data.active));
  };
  $("order-csv-file").addEventListener("change", async (event) => {
    // Ignore any preview that was started for the previous file.
    orderPreviewSequence += 1;
    const file = event.currentTarget.files[0];
    if (!file) return;
    orderCsv = "";
    orderMapping = {};
    orderCanPublish = false;
    $("order-publish").disabled = true;
    $("order-mapping").hidden = true;
    $("order-preview-wrap").hidden = true;
    $("order-import-errors").hidden = true;
    $("order-file-name").textContent = file.name;
    if (file.size > 2 * 1024 * 1024) {
      showError(new Error("CSV 文件大小不能超过 2 MiB。"));
      event.currentTarget.value = "";
      return;
    }
    try {
      orderCsv = await file.text();
      await previewOrderCsv();
    } catch (error) {
      showError(error);
    }
  });
  $("order-publish").addEventListener("click", async () => {
    orderPublishPending = true;
    $("order-publish").disabled = true;
    try {
      const result = await api("/api/order-lookup/publish", {
        method: "POST",
        body: JSON.stringify({csv_text: orderCsv, mapping: orderMapping}),
      });
      await loadOrderLookupStatus();
      toast("已发布 " + result.count + " 个订单，原有数据已替换。");
    } catch (error) {
      showError(error);
    } finally {
      orderPublishPending = false;
      $("order-publish").disabled = !orderCanPublish;
    }
  });
  const serviceOrderStatuses = ["待处理", "进行中", "已完成"];
  const customerServiceOrderMessage = (order) => {
    const milestones = Array.isArray(order.milestones) ? order.milestones : [];
    const latest = order.latest_update || (milestones.length
      ? [milestones[milestones.length - 1].updated_at, `${milestones[milestones.length - 1].title}（${milestones[milestones.length - 1].status}）`].filter(Boolean).join(" · ")
      : "暂无更新");
    const timeline = milestones.length
      ? milestones.map((item) => `• ${item.title}：${item.status}`).join("\n")
      : "• 暂无更新";
    return `订单进度：${order.order_number}\n服务内容：${order.title}\n当前状态：${order.status || "待处理"}\n预计完成：${order.expected_completion || "待确认"}\n进度时间线：\n${timeline}\n最新更新：${latest}`;
  };
  const serviceOrderField = (labelText, value, type = "text", maxLength = 160) => {
    const label = document.createElement("label");
    label.className = "service-order-field";
    label.textContent = labelText;
    const input = document.createElement("input");
    input.type = type;
    input.maxLength = maxLength;
    input.value = value || "";
    input.required = true;
    label.append(input);
    return {label, input};
  };
  const serviceOrderStatusSelect = (value) => {
    const select = document.createElement("select");
    select.setAttribute("aria-label", "进度状态");
    for (const status of serviceOrderStatuses) {
      const option = document.createElement("option");
      option.value = status;
      option.textContent = status;
      select.append(option);
    }
    select.value = serviceOrderStatuses.includes(value) ? value : "待处理";
    return select;
  };
  const renderServiceOrders = () => {
    const container = $("service-order-list");
    container.replaceChildren();
    container.classList.toggle("empty", !serviceOrders.length);
    if (!serviceOrders.length) {
      container.textContent = "暂无服务订单。";
      return;
    }
    for (const order of serviceOrders) {
      const card = document.createElement("article");
      card.className = "service-order-card";
      const heading = document.createElement("div");
      heading.className = "service-order-card-heading";
      const headingText = document.createElement("div");
      const number = document.createElement("strong");
      number.textContent = `${order.order_number} · ${order.title}`;
      const customer = document.createElement("small");
      customer.textContent = `微信用户标识：${order.customer_id}`;
      headingText.append(number, customer);
      const state = document.createElement("span");
      state.className = "service-order-state" + (order.status === "已完成" ? " completed" : "");
      state.textContent = order.status || "进行中";
      heading.append(headingText, state);

      const editForm = document.createElement("form");
      editForm.className = "service-order-edit-form";
      const customerField = serviceOrderField("微信用户标识", order.customer_id, "text", 200);
      const numberField = serviceOrderField("订单编号", order.order_number, "text", 100);
      const titleField = serviceOrderField("服务名称", order.title, "text", 200);
      const expectedField = serviceOrderField("预计完成日期", order.expected_completion, "date", 10);
      const fields = [customerField, numberField, titleField, expectedField];
      for (const field of fields) editForm.append(field.label);
      const timelineHeading = document.createElement("div");
      timelineHeading.className = "service-order-timeline-heading";
      const timelineLabel = document.createElement("strong");
      timelineLabel.textContent = "可编辑进度节点";
      timelineHeading.append(timelineLabel);
      const milestoneList = document.createElement("div");
      milestoneList.className = "service-order-milestones";
      const milestones = Array.isArray(order.milestones) ? order.milestones : [];
      milestones.forEach((milestone, index) => {
        const row = document.createElement("div");
        row.className = "service-order-milestone-row";
        const title = document.createElement("input");
        title.type = "text";
        title.maxLength = 120;
        title.value = milestone.title || "";
        title.setAttribute("aria-label", `第 ${index + 1} 个进度节点名称`);
        title.required = true;
        const status = serviceOrderStatusSelect(milestone.status);
        const updated = document.createElement("small");
        updated.textContent = milestone.updated_at || "";
        row.append(title, status, updated);
        milestoneList.append(row);
        milestone._titleInput = title;
        milestone._statusInput = status;
        milestone._updatedLabel = updated;
      });
      const saveRow = document.createElement("div");
      saveRow.className = "service-order-save-row";
      const save = document.createElement("button");
      save.type = "submit";
      save.className = "primary";
      save.textContent = "保存订单与进度";
      saveRow.append(save);
      editForm.append(timelineHeading, milestoneList, saveRow);
      const previewWrap = document.createElement("section");
      previewWrap.className = "service-order-preview-wrap";
      const previewTitle = document.createElement("strong");
      previewTitle.textContent = "用户消息预览";
      const preview = document.createElement("pre");
      preview.className = "service-order-preview";
      let previewHasEdits = false;
      const updatePreview = () => {
        const previewMilestones = milestones.map((item) => ({
          title: item._titleInput.value,
          status: item._statusInput.value,
          updated_at: item.updated_at,
        }));
        const latestMilestone = previewMilestones[previewMilestones.length - 1];
        const previewOrder = {
          ...order,
          customer_id: customerField.input.value,
          order_number: numberField.input.value,
          title: titleField.input.value,
          expected_completion: expectedField.input.value,
          status: previewMilestones.at(-1)?.status || order.status || "待处理",
          latest_update: previewHasEdits && latestMilestone
            ? [latestMilestone.updated_at, `${latestMilestone.title}（${latestMilestone.status}）`].filter(Boolean).join(" · ")
            : order.latest_update,
          milestones: previewMilestones,
        };
        preview.textContent = customerServiceOrderMessage(previewOrder);
      };
      milestones.forEach((milestone) => {
        const markMilestoneUpdated = () => {
          milestone.updated_at = new Date().toISOString();
          milestone._updatedLabel.textContent = milestone.updated_at;
          previewHasEdits = true;
          updatePreview();
        };
        milestone._titleInput.addEventListener("input", markMilestoneUpdated);
        milestone._statusInput.addEventListener("change", markMilestoneUpdated);
      });
      fields.forEach((field) => field.input.addEventListener("input", () => { previewHasEdits = true; updatePreview(); }));
      milestoneList.addEventListener("input", () => { previewHasEdits = true; updatePreview(); });
      milestoneList.addEventListener("change", () => { previewHasEdits = true; updatePreview(); });
      updatePreview();
      previewWrap.append(previewTitle, preview);
      editForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const payload = {
          customer_id: customerField.input.value.trim(),
          order_number: numberField.input.value.trim(),
          title: titleField.input.value.trim(),
          expected_completion: expectedField.input.value,
          milestones: milestones.map((item) => ({
            title: item._titleInput.value.trim(),
            status: item._statusInput.value,
            ...(item.updated_at ? {updated_at: item.updated_at} : {}),
          })),
        };
        try {
          await api("/api/service-orders/" + encodeURIComponent(order.id), {method: "PUT", body: JSON.stringify(payload)});
          await loadServiceOrders();
          toast("服务订单已保存");
        } catch (error) { showError(error); }
      });

      const progressForm = document.createElement("form");
      progressForm.className = "service-order-progress-form";
      const progressTitle = document.createElement("input");
      progressTitle.type = "text";
      progressTitle.maxLength = 120;
      progressTitle.placeholder = "填写最新进度";
      progressTitle.setAttribute("aria-label", "最新进度");
      progressTitle.required = true;
      const progressStatus = serviceOrderStatusSelect("进行中");
      const progressButton = document.createElement("button");
      progressButton.type = "submit";
      progressButton.className = "secondary";
      progressButton.textContent = "添加进度";
      progressForm.append(progressTitle, progressStatus, progressButton);
      progressForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await api("/api/service-orders/" + encodeURIComponent(order.id) + "/milestones", {
            method: "POST",
            body: JSON.stringify({title: progressTitle.value.trim(), status: progressStatus.value}),
          });
          await loadServiceOrders();
          toast("进度已更新");
        } catch (error) { showError(error); }
      });
      const complete = document.createElement("button");
      complete.type = "button";
      complete.className = "secondary service-order-complete";
      complete.textContent = order.status === "已完成" ? "订单已完成" : "标记为已完成";
      complete.disabled = order.status === "已完成";
      complete.addEventListener("click", async () => {
        try {
          await api("/api/service-orders/" + encodeURIComponent(order.id) + "/milestones", {
            method: "POST",
            body: JSON.stringify({title: "服务完成", status: "已完成"}),
          });
          await loadServiceOrders();
          toast("订单已完成");
        } catch (error) { showError(error); }
      });
      card.append(heading, editForm, progressForm, complete, previewWrap);
      container.append(card);
    }
  };
  const loadServiceOrders = async () => {
    const data = await api("/api/service-orders");
    serviceOrders = Array.isArray(data) ? data : data.orders || [];
    renderServiceOrders();
    const status = $("service-orders-status");
    status.textContent = `${serviceOrders.length} 个服务订单`;
    status.classList.toggle("menu-published", serviceOrders.length > 0);
  };
  $("service-orders-refresh").addEventListener("click", () => loadServiceOrders().catch(showError));
  $("service-order-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const milestones = String(values.get("milestones") || "").split(/\r?\n/).map((title) => title.trim()).filter(Boolean)
      .map((title) => ({title, status: "待处理"}));
    if (!milestones.length) {
      showError(new Error("请至少添加一个进度节点。"));
      return;
    }
    const payload = {
      customer_id: String(values.get("customer_id") || "").trim(),
      order_number: String(values.get("order_number") || "").trim(),
      title: String(values.get("title") || "").trim(),
      expected_completion: String(values.get("expected_completion") || ""),
      milestones,
    };
    try {
      await api("/api/service-orders", {method: "POST", body: JSON.stringify(payload)});
      form.reset();
      await loadServiceOrders();
      toast("服务订单已创建");
    } catch (error) { showError(error); }
  });
  const feedbackStatuses = [
    ["待跟进", "待跟进"], ["跟进中", "跟进中"], ["已完成", "已完成"],
  ];
  const feedbackFilterQuery = () => {
    const params = new URLSearchParams();
    const from = $("feedback-filter-from").value;
    const to = $("feedback-filter-to").value;
    const score = $("feedback-filter-score").value;
    const customer = $("feedback-filter-customer").value.trim();
    const status = $("feedback-filter-status").value;
    if (from) params.set("from", from);
    if (to) params.set("to", to);
    if (score) params.set("score", score);
    if (customer) params.set("follower_id", customer);
    if (status) params.set("status", status);
    return params;
  };
  const safeCustomerUrl = (value) => {
    if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return null;
    try {
      const url = new URL(value, window.location.origin);
      return url.origin === window.location.origin ? url.pathname + url.search + url.hash : null;
    } catch (_) { return null; }
  };
  const renderFeedbackDistribution = (distribution = {}) => {
    const container = $("feedback-distribution");
    container.replaceChildren();
    let total = Number(distribution.total) || 0;
    const counts = [5, 4, 3, 2, 1].map((score) => Number(distribution[score]) || 0);
    if (!total) total = counts.reduce((sum, count) => sum + count, 0);
    $("feedback-total").textContent = `${total} 条评分`;
    for (const [index, score] of [5, 4, 3, 2, 1].entries()) {
      const count = counts[index];
      const row = document.createElement("div");
      row.className = "feedback-distribution-row";
      row.setAttribute("role", "listitem");
      const label = document.createElement("span");
      label.textContent = `${score} 星`;
      const track = document.createElement("div");
      track.className = "feedback-bar-track";
      const bar = document.createElement("span");
      bar.className = "feedback-bar";
      bar.style.width = `${total ? Math.min(100, (count / total) * 100) : 0}%`;
      bar.setAttribute("aria-hidden", "true");
      track.append(bar);
      const value = document.createElement("span");
      value.className = "feedback-distribution-count";
      value.textContent = String(count);
      row.append(label, track, value);
      container.append(row);
    }
  };
  const feedbackStatusSelect = (value) => {
    const select = document.createElement("select");
    select.setAttribute("aria-label", "反馈跟进状态");
    for (const [key, label] of feedbackStatuses) {
      const option = document.createElement("option");
      option.value = key;
      option.textContent = label;
      select.append(option);
    }
    if (!feedbackStatuses.some(([key]) => key === value)) {
      const option = document.createElement("option");
      option.value = value || "待跟进";
      option.textContent = value || "待跟进";
      select.prepend(option);
    }
    select.value = value || "待跟进";
    return select;
  };
  const feedbackReplyDraft = (item) => {
    const comment = String(item.comment || "").trim();
    const note = comment ? `您提到“${comment}”，我们会认真跟进。` : "我们会继续改进服务体验。";
    return `您好，感谢您为本次体验打 ${item.score} 分。${note}如您愿意补充，也欢迎继续联系我们。`;
  };
  const renderFeedback = (items) => {
    const list = $("feedback-list");
    list.replaceChildren();
    list.classList.toggle("empty", !items.length);
    if (!items.length) {
      list.textContent = "没有符合筛选条件的反馈。";
      return;
    }
    for (const item of items) {
      const card = document.createElement("article");
      card.className = "feedback-card";
      const heading = document.createElement("div");
      heading.className = "feedback-card-heading";
      const title = document.createElement("strong");
      title.textContent = `${item.score} / 5 分`;
      const statusPill = document.createElement("span");
      statusPill.className = "feedback-status-pill";
      statusPill.textContent = feedbackStatuses.find(([key]) => key === item.follow_up_status)?.[1] || item.follow_up_status || "待跟进";
      heading.append(title, statusPill);

      const metadata = document.createElement("p");
      metadata.className = "feedback-metadata";
      metadata.textContent = [item.created_at || "", item.follower_id ? `微信用户标识：${item.follower_id}` : ""].filter(Boolean).join(" · ");
      card.append(heading, metadata);
      if (item.comment) {
        const comment = document.createElement("p");
        comment.className = "feedback-comment";
        comment.textContent = item.comment;
        card.append(comment);
      }
      const customerUrl = safeCustomerUrl(item.customer_url);
      if (customerUrl) {
        const customerLink = document.createElement("a");
        customerLink.className = "feedback-customer-link";
        customerLink.href = customerUrl;
        customerLink.textContent = "查看用户记录";
        card.append(customerLink);
      }

      const controls = document.createElement("div");
      controls.className = "feedback-controls";
      const status = feedbackStatusSelect(item.follow_up_status);
      const note = document.createElement("textarea");
      note.maxLength = 2000;
      note.rows = 2;
      note.value = item.internal_note || "";
      note.placeholder = "内部跟进备注";
      note.setAttribute("aria-label", "内部跟进备注");
      const save = document.createElement("button");
      save.type = "button";
      save.className = "secondary";
      save.textContent = "保存跟进记录";
      save.addEventListener("click", async () => {
        save.disabled = true;
        try {
          await api("/api/customer-feedback/" + encodeURIComponent(item.id), {
            method: "PATCH", body: JSON.stringify({follow_up_status: status.value, internal_note: note.value.trim()}),
          });
          await loadCustomerFeedback();
          toast("跟进记录已保存");
        } catch (error) { showError(error); }
        finally { save.disabled = false; }
      });
      controls.append(status, note, save);

      const reply = document.createElement("div");
      reply.className = "feedback-reply-draft";
      const replyLabel = document.createElement("label");
      replyLabel.textContent = "回复草稿（复制后可通过微信发送）";
      const draft = document.createElement("textarea");
      draft.readOnly = true;
      draft.rows = 2;
      draft.value = feedbackReplyDraft(item);
      replyLabel.append(draft);
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "secondary";
      copy.textContent = "复制回复草稿";
      copy.addEventListener("click", async () => {
        try {
          if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(draft.value);
          else {
            draft.focus();
            draft.select();
            if (!document.execCommand("copy")) throw new Error("无法自动复制，请手动选中并复制草稿。");
          }
          toast("草稿已复制，请在微信中发送。");
        } catch (error) {
          draft.focus();
          draft.select();
          showError(error);
        }
      });
      reply.append(replyLabel, copy);
      card.append(controls, reply);
      list.append(card);
    }
  };
  const loadCustomerFeedback = async () => {
    const params = feedbackFilterQuery();
    const query = params.size ? "?" + params.toString() : "";
    const result = await api("/api/customer-feedback" + query);
    renderFeedback(Array.isArray(result) ? result : result.feedback || []);
    renderFeedbackDistribution(result.distribution || {});
    const count = Array.isArray(result) ? result.length : (result.feedback || []).length;
    $("feedback-status").textContent = `${count} 条反馈`;
  };
  const loadFeedbackSettings = async () => {
    const result = await api("/api/customer-feedback/settings");
    const settings = result.settings || result;
    $("feedback-invitation").value = settings.invitation_text || "";
  };
  const loadCustomerFeedbackPanel = async () => {
    await Promise.all([loadCustomerFeedback(), loadFeedbackSettings()]);
  };
  const downloadFeedbackCsv = async () => {
    const params = feedbackFilterQuery();
    const response = await fetch("/api/customer-feedback.csv" + (params.size ? "?" + params.toString() : ""), {headers: authHeaders()});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || "CSV 导出失败。");
    }
    const file = new Blob([await response.blob()], {type: "text/csv;charset=utf-8"});
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = "customer-feedback.csv";
    link.click();
    URL.revokeObjectURL(url);
  };
  $("feedback-filters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadCustomerFeedback().catch(showError);
  });
  $("feedback-refresh").addEventListener("click", () => loadCustomerFeedbackPanel().catch(showError));
  $("feedback-export").addEventListener("click", () => downloadFeedbackCsv().catch(showError));
  $("feedback-invitation-save").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const saved = await api("/api/customer-feedback/settings", {
        method: "PUT", body: JSON.stringify({invitation_text: $("feedback-invitation").value.trim()}),
      });
      $("feedback-invitation").value = (saved.settings || saved).invitation_text || "";
      toast("邀请语已保存");
    } catch (error) { showError(error); }
    finally { button.disabled = false; }
  });
  $("faq-add").addEventListener("click", () => renderFaqGroups([...readFaqGroups(), {name: "", keywords: [], answer: ""}]));
  $("faq-save").addEventListener("click", async () => {
    try { await saveFaqGroups(readFaqGroups(), "常见问题已保存"); } catch(error) { showError(error); }
  });
  $("faq-export").addEventListener("click", async () => {
    try {
      const config = await api("/api/keyword-faq");
      const file = new Blob([JSON.stringify(config, null, 2) + "\n"], {type: "application/json"});
      const url = URL.createObjectURL(file);
      const link = document.createElement("a");
      link.href = url;
      link.download = "keyword-faq.json";
      link.click();
      URL.revokeObjectURL(url);
    } catch(error) { showError(error); }
  });
  $("faq-import").addEventListener("click", () => $("faq-file").click());
  $("faq-file").addEventListener("change", async (event) => {
    try {
      const file = event.currentTarget.files[0];
      if (!file) return;
      const imported = JSON.parse(await file.text());
      if (!imported || !Array.isArray(imported.groups)) throw new Error("常见问题文件必须包含 groups 数组。");
      await saveFaqGroups(imported.groups, "常见问题已导入并保存");
    } catch(error) { showError(error); }
    finally { event.currentTarget.value = ""; }
  });
  submitForm("faq-preview-form", async (form) => {
    const text = String(form.get("text") || "");
    const groups = readFaqGroups().filter((group) => group.name && group.keywords.length && (group.answer || group.lead_form_id));
    const result = await api("/api/keyword-faq/preview", {
      method: "POST",
      body: JSON.stringify({groups, text}),
    });
    const preview = $("faq-preview");
    preview.classList.remove("empty");
    const matched = groups.find((group) => group.name === result.group);
    const activeForm = (leadCapture.forms || []).find((item) => item.id === matched?.lead_form_id);
    preview.textContent = "用户：" + text + "\nG4W：" + (
      activeForm ? "开始填写“" + activeForm.name + "”需求表单。"
        : result.matched ? result.reply : "未匹配到关键词常见问题。系统将继续匹配已发布的问题库，若仍无可靠答案，则创建人工处理工单。"
    );
  });
  const leadStatuses = [
    ["in_progress", "进行中"], ["new", "新建"], ["qualified", "已确认"],
    ["completed", "已完成"], ["declined", "已拒绝"],
  ];
  const leadFilterQuery = () => {
    const params = new URLSearchParams();
    for (const [key, id] of [["status", "lead-filter-status"], ["tag", "lead-filter-tag"], ["assignee", "lead-filter-assignee"], ["q", "lead-filter-customer"]]) {
      const value = $(id).value.trim();
      if (value) params.set(key, value);
    }
    return params;
  };
  const initialCustomerId = new URLSearchParams(window.location.search).get("customer");
  if (initialCustomerId) $("lead-filter-customer").value = initialCustomerId;
  const leadDate = (value) => {
    if (!value) return "";
    const date = typeof value === "number" ? new Date(value < 10_000_000_000 ? value * 1000 : value) : new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN");
  };
  const renderLeadList = (leads) => {
    const list = $("lead-list");
    list.replaceChildren();
    list.classList.toggle("empty", leads.length === 0);
    if (!leads.length) {
      list.textContent = "没有符合筛选条件的需求记录。";
      return;
    }
    const statusLabel = new Map(leadStatuses);
    for (const lead of leads) {
      const card = document.createElement("article");
      card.className = "lead-card";
      const data = lead.data && typeof lead.data === "object" ? lead.data : {};
      const formConfig = (leadCapture.forms || []).find((item) => String(item.id) === String(lead.form_id));
      const heading = document.createElement("div");
      heading.className = "lead-card-heading";
      const title = document.createElement("strong");
      title.textContent = data.name || data.contact_name || data.phone || lead.id || "需求记录";
      const status = document.createElement("span");
      status.className = "lead-status";
      status.textContent = statusLabel.get(lead.status) || lead.status || "未知状态";
      heading.append(title, status);
      const metadata = document.createElement("p");
      metadata.className = "lead-metadata";
      metadata.textContent = [formConfig?.name || lead.form_id || "需求表单", lead.follower_id ? "微信用户标识：" + lead.follower_id : "", lead.source_menu ? "来源菜单：" + lead.source_menu : "直接提交", leadDate(lead.created_at || lead.started_at)].filter(Boolean).join(" · ");
      card.append(heading, metadata);
      const fields = document.createElement("dl");
      fields.className = "lead-data";
      for (const [key, value] of Object.entries(data)) {
        if (value === null || value === undefined || value === "") continue;
        const field = (formConfig?.fields || []).find((item) => item.key === key);
        const term = document.createElement("dt");
        term.textContent = field?.label || key;
        const detail = document.createElement("dd");
        detail.textContent = String(value);
        fields.append(term, detail);
      }
      if (fields.childElementCount) card.append(fields);
      if (lead.consent_text) {
        const consent = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = "授权与会话时间";
        const consentText = document.createElement("p");
        consentText.className = "lead-consent";
        consentText.textContent = lead.consent_text;
        const time = document.createElement("small");
        time.textContent = [lead.consent_at && "授权时间 " + leadDate(lead.consent_at), lead.updated_at && "更新时间 " + leadDate(lead.updated_at), lead.completed_at && "完成时间 " + leadDate(lead.completed_at)].filter(Boolean).join(" · ");
        consent.append(summary, consentText, time);
        card.append(consent);
      }
      const controls = document.createElement("div");
      controls.className = "lead-card-controls";
      const statusSelect = document.createElement("select");
      statusSelect.setAttribute("aria-label", "需求状态");
      for (const [value, label] of leadStatuses) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        statusSelect.append(option);
      }
      if (!leadStatuses.some(([value]) => value === lead.status)) {
        const option = document.createElement("option");
        option.value = lead.status;
        option.textContent = lead.status || "未知状态";
        statusSelect.append(option);
      }
      statusSelect.value = lead.status || "new";
      const tag = document.createElement("input");
      tag.maxLength = 80;
      tag.value = lead.tag || "";
      tag.placeholder = "标签";
      tag.setAttribute("aria-label", "需求标签");
      const assignee = document.createElement("input");
      assignee.maxLength = 120;
      assignee.value = lead.assigned_to || "";
      assignee.placeholder = "分配给";
      assignee.setAttribute("aria-label", "负责人");
      const save = document.createElement("button");
      save.type = "button";
      save.className = "secondary";
      save.textContent = "更新";
      save.addEventListener("click", async () => {
        save.disabled = true;
        try {
          await api("/api/leads/" + encodeURIComponent(lead.id), {
            method: "PATCH", body: JSON.stringify({status: statusSelect.value, tag: tag.value.trim(), assigned_to: assignee.value.trim()}),
          });
          await loadLeads();
          toast("需求记录已更新");
        } catch (error) {
          showError(error);
        } finally {
          save.disabled = false;
        }
      });
      controls.append(statusSelect, tag, assignee, save);
      card.append(controls);
      list.append(card);
    }
  };
  const loadLeads = async () => {
    const params = leadFilterQuery();
    const result = await api("/api/leads" + (params.size ? "?" + params.toString() : ""));
    renderLeadList(Array.isArray(result) ? result : result.leads || []);
  };
  const downloadLeads = async () => {
    const params = leadFilterQuery();
    const response = await fetch("/api/leads/export.csv" + (params.size ? "?" + params.toString() : ""), {headers: authHeaders()});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || "无法导出需求记录。");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "leads.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  $("lead-filters").addEventListener("submit", async (event) => {
    event.preventDefault();
    try { await loadLeads(); } catch (error) { showError(error); }
  });
  $("lead-reload").addEventListener("click", () => loadLeads().catch(showError));
  $("lead-export").addEventListener("click", () => downloadLeads().catch(showError));
  let editingFaqId = "";
  const resetFaqCatalogEditor = () => {
    editingFaqId = "";
    $("faq-catalog-editor-title").textContent = "新增常见问题";
    $("faq-catalog-category").value = "";
    $("faq-catalog-question").value = "";
    $("faq-catalog-keywords").value = "";
    $("faq-catalog-answer").value = "";
    $("faq-catalog-source").value = "";
    $("faq-catalog-effective-date").value = new Date().toISOString().slice(0, 10);
  };
  const renderFaqCatalog = (faqs) => {
    const list = $("faq-catalog-list");
    list.replaceChildren();
    list.classList.toggle("empty", faqs.length === 0);
    $("faq-catalog-count").textContent = faqs.length + " 条常见问题";
    if (!faqs.length) {
      list.textContent = "请添加常见问题，或导入 CSV/JSON 文件。";
      return;
    }
    for (const faq of faqs) {
      const card = document.createElement("article");
      card.className = "faq-catalog-card";
      const heading = document.createElement("div");
      heading.className = "faq-catalog-card-heading";
      const title = document.createElement("strong");
      title.textContent = faq.question || faq.category || "常见问题";
      const status = document.createElement("span");
      status.className = "faq-catalog-status " + (faq.status || "draft");
      status.textContent = ({draft: "草稿", published: "已发布", archived: "已归档"}[faq.status] || faq.status || "草稿");
      heading.append(title, status);
      const details = document.createElement("p");
      details.className = "faq-catalog-meta";
      details.textContent = [faq.category, "生效日期 " + (faq.effective_date || "—"), Array.isArray(faq.keywords) ? faq.keywords.join(", ") : ""].filter(Boolean).join(" · ");
      const answer = document.createElement("p");
      answer.className = "faq-catalog-answer-preview";
      answer.textContent = faq.answer || "";
      const source = document.createElement("a");
      source.className = "faq-catalog-source-link";
      source.href = faq.source_url || "#";
      source.textContent = faq.source_url || "未提供来源网址";
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      const actions = document.createElement("div");
      actions.className = "faq-catalog-card-actions";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "secondary";
      edit.textContent = "编辑";
      edit.addEventListener("click", () => {
        editingFaqId = faq.id;
        $("faq-catalog-editor-title").textContent = "编辑常见问题";
        $("faq-catalog-category").value = faq.category || "";
        $("faq-catalog-question").value = faq.question || "";
        $("faq-catalog-keywords").value = Array.isArray(faq.keywords) ? faq.keywords.join(", ") : "";
        $("faq-catalog-answer").value = faq.answer || "";
        $("faq-catalog-source").value = faq.source_url || "";
        $("faq-catalog-effective-date").value = faq.effective_date || "";
        $("faq-catalog-category").focus();
      });
      actions.append(edit);
      if (faq.status === "draft") {
        const publish = document.createElement("button");
        publish.type = "button";
        publish.className = "secondary";
        publish.textContent = "发布";
        publish.addEventListener("click", async () => {
          publish.disabled = true;
          try {
            await api("/api/faq-handoff/faqs/" + encodeURIComponent(faq.id) + "/publish", {method: "POST", body: JSON.stringify({})});
            await loadFaqCatalog();
            toast("常见问题已发布");
          } catch (error) {
            showError(error);
          } finally {
            publish.disabled = false;
          }
        });
        actions.append(publish);
      }
      if (faq.status !== "archived") {
        const archive = document.createElement("button");
        archive.type = "button";
        archive.className = "danger";
        archive.textContent = "归档";
        archive.addEventListener("click", async () => {
          archive.disabled = true;
          try {
            await api("/api/faq-handoff/faqs/" + encodeURIComponent(faq.id) + "/archive", {method: "POST", body: JSON.stringify({})});
            await loadFaqCatalog();
            toast("常见问题已归档");
          } catch (error) {
            showError(error);
          } finally {
            archive.disabled = false;
          }
        });
        actions.append(archive);
      }
      card.append(heading, details, answer, source, actions);
      list.append(card);
    }
  };
  const loadFaqCatalog = async () => {
    const result = await api("/api/faq-handoff/faqs");
    renderFaqCatalog(Array.isArray(result) ? result : result.faqs || []);
  };
  $("faq-catalog-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = {
      category: $("faq-catalog-category").value.trim(),
      question: $("faq-catalog-question").value.trim(),
      keywords: $("faq-catalog-keywords").value.split(",").map((word) => word.trim()).filter(Boolean),
      answer: $("faq-catalog-answer").value.trim(),
      source_url: $("faq-catalog-source").value.trim(),
      effective_date: $("faq-catalog-effective-date").value,
    };
    const save = event.currentTarget.querySelector('button[type="submit"]');
    save.disabled = true;
    try {
      await api(editingFaqId ? "/api/faq-handoff/faqs/" + encodeURIComponent(editingFaqId) : "/api/faq-handoff/faqs", {
        method: editingFaqId ? "PATCH" : "POST", body: JSON.stringify(payload),
      });
      resetFaqCatalogEditor();
      await loadFaqCatalog();
      toast("常见问题已保存");
    } catch (error) {
      showError(error);
    } finally {
      save.disabled = false;
    }
  });
  $("faq-catalog-new").addEventListener("click", resetFaqCatalogEditor);
  $("faq-catalog-cancel").addEventListener("click", resetFaqCatalogEditor);
  $("faq-catalog-refresh").addEventListener("click", () => loadFaqCatalog().catch(showError));
  $("faq-catalog-import-button").addEventListener("click", () => $("faq-catalog-import-file").click());
  $("faq-catalog-import-file").addEventListener("change", async (event) => {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    try {
      const content = await file.text();
      const result = await api("/api/faq-handoff/faqs/import", {method: "POST", body: JSON.stringify({content})});
      await loadFaqCatalog();
      toast("已导入 " + (result.imported ?? result.faqs?.length ?? 0) + " 条常见问题");
    } catch (error) {
      showError(error);
    } finally {
      event.currentTarget.value = "";
    }
  });
  resetFaqCatalogEditor();
  const handoffStatuses = [["open", "待处理"], ["assigned", "已分配"], ["resolved", "已解决"]];
  const handoffDate = (value) => {
    if (!value) return "";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN");
  };
  const renderHandoffTickets = (tickets) => {
    const list = $("faq-handoff-list");
    list.replaceChildren();
    list.classList.toggle("empty", tickets.length === 0);
    $("faq-handoff-count").textContent = tickets.length + " 个工单";
    if (!tickets.length) {
      list.textContent = "暂无需要回复的未解决会话。";
      return;
    }
    for (const ticket of tickets) {
      const card = document.createElement("article");
      card.className = "handoff-ticket";
      const heading = document.createElement("div");
      heading.className = "handoff-ticket-heading";
      const title = document.createElement("strong");
      title.textContent = ticket.question || "用户问题";
      const status = document.createElement("span");
      status.className = "handoff-status";
      status.textContent = handoffStatuses.find(([value]) => value === ticket.status)?.[1] || ticket.status || "待处理";
      heading.append(title, status);
      card.append(heading);

      const metadata = document.createElement("p");
      metadata.className = "handoff-metadata";
      metadata.textContent = [
        ticket.customer_id || ticket.follower_id || "用户",
        ticket.reason,
        handoffDate(ticket.created_at),
      ].filter(Boolean).join(" · ");
      card.append(metadata);

      const conversationMessages = Array.isArray(ticket.messages) ? ticket.messages : [];
      if (conversationMessages.length > 1) {
        const conversation = document.createElement("details");
        conversation.className = "handoff-conversation";
        const summary = document.createElement("summary");
        summary.textContent = "会话（" + conversationMessages.length + " 条消息）";
        const history = document.createElement("div");
        history.className = "handoff-conversation-history";
        for (const entry of conversationMessages) {
          const item = document.createElement("p");
          item.textContent = [entry.text || "", handoffDate(entry.created_at)].filter(Boolean).join(" · ");
          history.append(item);
        }
        conversation.append(summary, history);
        card.append(conversation);
      }

      const controls = document.createElement("div");
      controls.className = "handoff-controls";
      const assignee = document.createElement("input");
      assignee.maxLength = 120;
      assignee.value = ticket.assigned_to || "";
      assignee.placeholder = "分配给客服";
      assignee.setAttribute("aria-label", "接待客服");
      const statusSelect = document.createElement("select");
      statusSelect.setAttribute("aria-label", "工单状态");
      for (const [value, label] of handoffStatuses) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        statusSelect.append(option);
      }
      statusSelect.value = handoffStatuses.some(([value]) => value === ticket.status) ? ticket.status : "open";
      const update = document.createElement("button");
      update.type = "button";
      update.className = "secondary";
      update.textContent = "保存";
      update.addEventListener("click", async () => {
        update.disabled = true;
        try {
          const assignedTo = assignee.value.trim();
          const statusValue = assignedTo
            ? (statusSelect.value === "open" ? "assigned" : statusSelect.value)
            : (statusSelect.value === "assigned" ? "open" : statusSelect.value);
          const updateFields = {status: statusValue};
          if (assignedTo !== (ticket.assigned_to || "")) updateFields.assigned_to = assignedTo;
          await api("/api/faq-handoff/tickets/" + encodeURIComponent(ticket.id), {
            method: "PATCH", body: JSON.stringify(updateFields),
          });
          await loadHandoffTickets();
          toast("人工处理工单已更新");
        } catch (error) {
          showError(error);
        } finally {
          update.disabled = false;
        }
      });
      controls.append(assignee, statusSelect, update);
      card.append(controls);

      const notes = document.createElement("details");
      notes.className = "handoff-notes";
      const notesSummary = document.createElement("summary");
      const existingNotes = Array.isArray(ticket.notes) ? ticket.notes : [];
      notesSummary.textContent = "内部备注（" + existingNotes.length + ")";
      notes.append(notesSummary);
      const noteList = document.createElement("div");
      noteList.className = "handoff-note-list";
      for (const note of existingNotes) {
        const item = document.createElement("p");
        item.textContent = [note.text || "", handoffDate(note.created_at)].filter(Boolean).join(" · ");
        noteList.append(item);
      }
      if (!existingNotes.length) {
        const emptyNote = document.createElement("p");
        emptyNote.textContent = "暂无内部备注。";
        noteList.append(emptyNote);
      }
      notes.append(noteList);
      const noteForm = document.createElement("form");
      noteForm.className = "handoff-note-form";
      const noteInput = document.createElement("input");
      noteInput.name = "text";
      noteInput.maxLength = 2000;
      noteInput.placeholder = "添加内部备注";
      noteInput.setAttribute("aria-label", "内部备注");
      noteInput.required = true;
      const noteButton = document.createElement("button");
      noteButton.type = "submit";
      noteButton.className = "secondary";
      noteButton.textContent = "添加备注";
      noteForm.append(noteInput, noteButton);
      noteForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        noteButton.disabled = true;
        try {
          await api("/api/faq-handoff/tickets/" + encodeURIComponent(ticket.id) + "/notes", {
            method: "POST", body: JSON.stringify({text: noteInput.value.trim()}),
          });
          await loadHandoffTickets();
          toast("已添加内部备注");
        } catch (error) {
          showError(error);
        } finally {
          noteButton.disabled = false;
        }
      });
      notes.append(noteForm);
      card.append(notes);

      const replyLabel = document.createElement("label");
      replyLabel.className = "handoff-reply-label";
      replyLabel.textContent = "建议回复";
      const reply = document.createElement("textarea");
      reply.className = "handoff-reply";
      reply.rows = 3;
      reply.maxLength = 2000;
      reply.value = ticket.suggested_reply || "";
      reply.setAttribute("aria-label", "建议回复内容");
      replyLabel.append(reply);
      card.append(replyLabel);
      const replyActions = document.createElement("div");
      replyActions.className = "handoff-reply-actions";
      const generate = document.createElement("button");
      generate.type = "button";
      generate.className = "secondary";
      generate.textContent = "生成回复";
      generate.addEventListener("click", async () => {
        generate.disabled = true;
        try {
          const result = await api("/api/faq-handoff/tickets/" + encodeURIComponent(ticket.id) + "/response", {
            method: "POST", body: JSON.stringify({}),
          });
          reply.value = result.response || "";
          toast("回复已生成");
        } catch (error) {
          showError(error);
        } finally {
          generate.disabled = false;
        }
      });
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "secondary";
      copy.textContent = "复制回复";
      copy.addEventListener("click", async () => {
        if (!reply.value.trim()) {
          toast("请先生成回复。");
          return;
        }
        try {
          await navigator.clipboard.writeText(reply.value);
          toast("回复已复制");
        } catch (error) {
          showError(error);
        }
      });
      replyActions.append(generate, copy);
      card.append(replyActions);
      list.append(card);
    }
  };
  const loadHandoffTickets = async () => {
    const status = $("faq-handoff-filter").value;
    const query = status ? "?status=" + encodeURIComponent(status) : "";
    const result = await api("/api/faq-handoff/tickets" + query);
    renderHandoffTickets(Array.isArray(result) ? result : result.tickets || []);
  };
  $("faq-handoff-filter").addEventListener("change", () => loadHandoffTickets().catch(showError));
  $("faq-handoff-refresh").addEventListener("click", () => loadHandoffTickets().catch(showError));
  let serviceInboxStatus = "pending";
  let serviceInboxReadStatus = "all";
  let serviceInboxSort = "activity";
  let serviceInboxUnansweredHours = "";
  const serviceInboxStartDateInput = $("service-inbox-start-date");
  const serviceInboxEndDateInput = $("service-inbox-end-date");
  const serviceInboxOperatorInput = $("service-inbox-operator");
  const serviceInboxOperatorStorageKey = "g4w-console-service-inbox-operator";
  const serviceInboxSelectionStorageKey = (operator) => "g4w-console-service-inbox-selected:" + encodeURIComponent(operator);
  const storedServiceInboxOperator = localStorage.getItem(serviceInboxOperatorStorageKey);
  let serviceInboxOperator = (storedServiceInboxOperator || serviceInboxOperatorInput.value).trim() || "控制台客服";
  serviceInboxOperatorInput.value = serviceInboxOperator;
  let serviceInboxSelectedId = localStorage.getItem(serviceInboxSelectionStorageKey(serviceInboxOperator)) || "";
  let serviceInboxHasDraft = false;
  let serviceInboxLabelFilter = [];
  let serviceInboxConversations = [];
  let serviceInboxPinnedConversations = [];
  let serviceInboxDrafts = [];
  let serviceInboxUnreadCount = 0;
  let serviceInboxCurrentCount = 0;
  let serviceConversationLabels = [];
  let serviceInboxEditingLabelId = "";
  let serviceFollowUpStatus = "";
  let serviceFollowUpDue = "due";
  let serviceFollowUpConversations = [];
  let serviceInboxCapability = {available: false, reason: "正在检查微信客服消息权限。"};
  let serviceInboxDetailSignature = "";
  let serviceInboxScheduledEditor = null;
  const serviceInboxTodoResults = new Map();
  let serviceInboxTodoRequestId = 0;
  let serviceInboxSelectionGeneration = 0;
  let serviceReplySnippetCategories = [];
  let serviceReplySnippets = [];
  let serviceReplySnippetsLoaded = false;
  let serviceReplySnippetsError = "";
  const serviceInboxPendingDraftSaves = new Map();
  const serviceInboxDraftWrites = new Map();
  let serviceInboxOperatorChange = 0;
  let serviceInboxOperatorSwitchControlStates = null;
  let serviceInboxListRequest = 0;
  let serviceInboxDraftListRequest = 0;
  const serviceInboxDeepLink = new URLSearchParams(window.location.search);
  let serviceInboxJumpConversationId = serviceInboxDeepLink.get("conversation") || "";
  let serviceInboxJumpMessageIndex = Number.parseInt(serviceInboxDeepLink.get("message_index"), 10);
  if (!Number.isInteger(serviceInboxJumpMessageIndex) || serviceInboxJumpMessageIndex < 0) {
    serviceInboxJumpMessageIndex = null;
  }
  const serviceInboxLabels = {pending: "待处理", active: "接待中", closed: "已结束"};
  const serviceInboxReadLabels = {all: "全部", unread: "未读", read: "已读"};
  const serviceFollowUpLabels = {todo: "待跟进", in_progress: "跟进中", done: "已完成"};
  const serviceFollowUpDueLabels = {due: "已到期", scheduled: "尚未到期"};
  const serviceInboxDateRange = () => {
    const startDate = serviceInboxStartDateInput.value;
    const endDate = serviceInboxEndDateInput.value;
    serviceInboxStartDateInput.setCustomValidity("");
    serviceInboxEndDateInput.setCustomValidity("");
    if (startDate && endDate && startDate > endDate) {
      serviceInboxEndDateInput.setCustomValidity("结束日期不能早于开始日期。");
      serviceInboxEndDateInput.reportValidity();
      throw new Error("开始日期不能晚于结束日期。");
    }
    return {startDate, endDate};
  };
  const setServiceInboxSelectedId = (conversationId, operator = serviceInboxOperator) => {
    if (operator !== serviceInboxOperator) return;
    if (serviceInboxSelectedId !== (conversationId || "")) {
      serviceInboxTodoRequestId++;
      serviceInboxSelectionGeneration++;
    }
    serviceInboxSelectedId = conversationId || "";
    localStorage.setItem(serviceInboxSelectionStorageKey(operator), serviceInboxSelectedId);
  };
  const clearServiceInboxSelectedId = () => {
    if (serviceInboxSelectedId) {
      serviceInboxTodoRequestId++;
      serviceInboxSelectionGeneration++;
    }
    serviceInboxSelectedId = "";
  };
  const selectServiceInboxConversation = async (conversationId) => {
    const operator = serviceInboxOperator;
    const previousConversationId = serviceInboxSelectedId;
    if (previousConversationId !== conversationId) {
      serviceInboxTodoRequestId++;
      serviceInboxSelectionGeneration++;
    }
    if (previousConversationId && previousConversationId !== conversationId) {
      await flushServiceInboxDraftSave(operator, previousConversationId);
    }
    if (operator !== serviceInboxOperator) return false;
    setServiceInboxSelectedId(conversationId, operator);
    serviceInboxDetailSignature = "";
    renderServiceInboxList();
    return true;
  };
  const serviceInboxDraftKey = (operator, conversationId) => JSON.stringify([operator, conversationId]);
  const serviceInboxTodoKey = (operator, conversationId) => JSON.stringify([operator, conversationId]);
  const renderServiceInboxTodoResults = (container, result, identity) => {
    container.replaceChildren();
    const notice = document.createElement("p");
    notice.className = "service-inbox-todos-notice";
    notice.textContent = String(result?.notice || "待办提取完成。");
    container.append(notice);
    for (const item of Array.isArray(result?.items) ? result.items : []) {
      const card = document.createElement("article");
      card.className = "service-inbox-todo-card";
      const task = document.createElement("p");
      task.className = "service-inbox-todo-task";
      task.textContent = String(item?.task || "");
      const details = document.createElement("p");
      details.className = "service-inbox-todo-details";
      details.textContent = [
        "负责人：" + String(item?.assignee || "未明确"),
        "时间：" + String(item?.time_requirement || "未明确"),
        "消息 ID：" + String(item?.source_message_id || "未提供"),
        "发言人：" + String(item?.speaker || "未知"),
        "记录时间：" + String(item?.created_at || "未提供"),
      ].join(" · ");
      const evidence = document.createElement("blockquote");
      evidence.className = "service-inbox-todo-evidence";
      evidence.textContent = String(item?.source_text || "");
      card.append(task, details, evidence);

      const sourceMessageId = String(item?.source_message_id || "").trim();
      if (!sourceMessageId) {
        const missingSource = document.createElement("p");
        missingSource.className = "service-inbox-todo-context-error";
        missingSource.textContent = "未提供来源消息 ID，无法查看来源上下文。";
        card.append(missingSource);
        container.append(card);
        continue;
      }

      card.dataset.conversationId = identity.conversationId;
      card.dataset.operator = identity.operator;
      card.dataset.selectionGeneration = String(identity.selectionGeneration);
      const contextToggle = document.createElement("button");
      contextToggle.type = "button";
      contextToggle.className = "secondary service-inbox-todo-context-toggle";
      contextToggle.textContent = "查看来源上下文";
      contextToggle.setAttribute("aria-expanded", "false");
      const contextPanel = document.createElement("div");
      contextPanel.className = "service-inbox-todo-context";
      contextPanel.hidden = true;
      const contextStatus = document.createElement("p");
      contextStatus.className = "service-inbox-todo-context-status";
      contextStatus.setAttribute("role", "status");
      const retryContext = document.createElement("button");
      retryContext.type = "button";
      retryContext.className = "secondary service-inbox-todo-context-retry";
      retryContext.textContent = "重试";
      retryContext.hidden = true;
      const contextPagination = document.createElement("div");
      contextPagination.className = "service-inbox-todo-context-pagination";
      const contextMessages = document.createElement("div");
      contextMessages.className = "service-inbox-todo-context-messages";
      contextPanel.append(contextStatus, retryContext, contextPagination, contextMessages);

      let beforeCount = 5;
      let afterCount = 5;
      let contextRequestId = 0;
      let contextLoading = false;
      let contextData = null;
      const isCurrentCard = () => card.isConnected
        && card.dataset.conversationId === identity.conversationId
        && card.dataset.operator === identity.operator
        && card.dataset.selectionGeneration === String(identity.selectionGeneration)
        && identity.conversationId === serviceInboxSelectedId
        && identity.operator === serviceInboxOperator
        && identity.selectionGeneration === serviceInboxSelectionGeneration;
      const renderContextMessages = () => {
        contextMessages.replaceChildren();
        for (const message of Array.isArray(contextData?.messages) ? contextData.messages : []) {
          const entry = document.createElement("article");
          entry.className = "service-inbox-todo-context-message";
          if (message?.is_source === true) entry.classList.add("source");
          const heading = document.createElement("div");
          heading.className = "service-inbox-todo-context-message-heading";
          const sender = document.createElement("strong");
          sender.textContent = String(message?.sender || "未知发言人");
          heading.append(sender);
          if (message?.is_source === true) {
            const sourceLabel = document.createElement("span");
            sourceLabel.className = "service-inbox-todo-context-source-label";
            sourceLabel.textContent = "待办来源";
            heading.append(sourceLabel);
          }
          const createdAt = document.createElement("time");
          createdAt.className = "service-inbox-todo-context-message-time";
          createdAt.textContent = String(message?.created_at || "");
          heading.append(createdAt);
          const text = document.createElement("p");
          text.textContent = String(message?.text || "");
          entry.append(heading, text);
          contextMessages.append(entry);
        }
        contextPagination.replaceChildren();
        const addPaginationButton = (label, nextBefore, nextAfter) => {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "secondary";
          button.textContent = label;
          button.disabled = contextLoading;
          button.addEventListener("click", () => loadContext(nextBefore, nextAfter));
          contextPagination.append(button);
        };
        if (contextData?.has_more_before && beforeCount < 100) {
          addPaginationButton("查看更早消息", Math.min(100, beforeCount + 5), afterCount);
        }
        if (contextData?.has_more_after && afterCount < 100) {
          addPaginationButton("查看更新消息", beforeCount, Math.min(100, afterCount + 5));
        }
      };
      const loadContext = async (nextBefore, nextAfter) => {
        if (contextLoading || !isCurrentCard()) return;
        beforeCount = nextBefore;
        afterCount = nextAfter;
        contextLoading = true;
        const requestId = ++contextRequestId;
        contextToggle.disabled = true;
        retryContext.disabled = true;
        retryContext.hidden = true;
        contextStatus.textContent = "正在加载来源上下文…";
        contextStatus.classList.remove("error");
        renderContextMessages();
        try {
          const query = new URLSearchParams({before: String(beforeCount), after: String(afterCount)});
          const data = await api(
            "/api/service-inbox/" + encodeURIComponent(identity.conversationId)
              + "/messages/" + encodeURIComponent(sourceMessageId) + "/context?" + query,
            {method: "GET"},
          );
          if (requestId !== contextRequestId || !isCurrentCard()) return;
          contextData = data;
          const limitNotices = [];
          if (contextData?.has_more_before && beforeCount === 100) {
            limitNotices.push("较早消息已达到单次展示上限。");
          }
          if (contextData?.has_more_after && afterCount === 100) {
            limitNotices.push("较新消息已达到单次展示上限。");
          }
          contextStatus.textContent = limitNotices.join(" ");
          contextLoading = false;
          contextToggle.disabled = false;
          retryContext.disabled = false;
          renderContextMessages();
        } catch (error) {
          if (requestId !== contextRequestId || !isCurrentCard()) return;
          contextLoading = false;
          contextToggle.disabled = false;
          retryContext.disabled = false;
          contextStatus.textContent = error.status === 404
            ? "未找到该会话或来源消息，无法显示上下文。"
            : "来源上下文加载失败：" + (error.message || "请重试。");
          contextStatus.classList.add("error");
          retryContext.hidden = false;
          renderContextMessages();
        }
      };
      contextToggle.addEventListener("click", () => {
        contextPanel.hidden = !contextPanel.hidden;
        const isExpanded = !contextPanel.hidden;
        contextToggle.textContent = isExpanded ? "隐藏来源上下文" : "查看来源上下文";
        contextToggle.setAttribute("aria-expanded", String(isExpanded));
        if (isExpanded && !contextData && !contextLoading) loadContext(beforeCount, afterCount);
      });
      retryContext.addEventListener("click", () => loadContext(beforeCount, afterCount));
      card.append(contextToggle, contextPanel);
      container.append(card);
    }
  };
  const serviceInboxDraftUrl = (conversationId, operator) => (
    "/api/service-inbox/" + encodeURIComponent(conversationId) + "/draft?" + new URLSearchParams({operator})
  );
  const setServiceInboxDraftStatus = (operator, conversationId, status) => {
    if (operator === serviceInboxOperator && conversationId === serviceInboxSelectedId) {
      const statusElement = $("service-inbox-draft-status");
      if (statusElement) statusElement.textContent = status;
    }
  };
  const updateServiceInboxDraftPresence = (conversationId, hasDraft) => {
    for (const conversation of [...serviceInboxPinnedConversations, ...serviceInboxConversations]) {
      if (conversation.id === conversationId) conversation.has_draft = hasDraft;
    }
    if (serviceInboxHasDraft && !hasDraft) {
      serviceInboxPinnedConversations = serviceInboxPinnedConversations.filter((item) => item.id !== conversationId);
      serviceInboxConversations = serviceInboxConversations.filter((item) => item.id !== conversationId);
    }
    renderServiceInboxList();
  };
  const renderServiceInboxDraftList = () => {
    const list = $("service-inbox-draft-list");
    const count = $("service-inbox-draft-count");
    count.textContent = serviceInboxDrafts.length + " 条";
    list.replaceChildren();
    list.classList.toggle("empty", serviceInboxDrafts.length === 0);
    if (!serviceInboxDrafts.length) {
      list.textContent = "暂无未发送草稿。";
      return;
    }
    for (const draft of serviceInboxDrafts) {
      const open = document.createElement("button");
      open.type = "button";
      open.className = "service-inbox-draft-item";
      const conversationName = String(draft.conversation_name || "").trim();
      open.setAttribute("aria-label", "打开会话草稿：" + (conversationName || draft.conversation_id));
      const conversation = document.createElement("strong");
      conversation.textContent = conversationName || "微信用户";
      const preview = document.createElement("span");
      preview.textContent = draft.text.length > 80 ? draft.text.slice(0, 80) + "…" : draft.text;
      const conversationId = document.createElement("small");
      conversationId.textContent = "会话 " + draft.conversation_id;
      const updated = document.createElement("small");
      updated.textContent = inboxDate(draft.updated_at);
      open.append(conversation, preview, conversationId, updated);
      open.addEventListener("click", async () => {
        try {
          if (await selectServiceInboxConversation(draft.conversation_id)) await loadServiceInboxDetail();
        } catch (error) {
          showError(error);
        }
      });
      list.append(open);
    }
  };
  const updateServiceInboxDraftList = (operator, conversationId, draft) => {
    if (operator !== serviceInboxOperator) return;
    serviceInboxDraftListRequest++;
    const existingDraft = serviceInboxDrafts.find((item) => item.conversation_id === conversationId);
    const conversation = [...serviceInboxPinnedConversations, ...serviceInboxConversations]
      .find((item) => item.id === conversationId);
    serviceInboxDrafts = serviceInboxDrafts.filter((item) => item.conversation_id !== conversationId);
    if (draft) {
      const conversationName = draft.conversation_name
        || existingDraft?.conversation_name
        || conversation?.display_name
        || conversation?.nickname
        || conversation?.follower_id
        || "";
      serviceInboxDrafts.unshift({...draft, conversation_name: conversationName});
    }
    renderServiceInboxDraftList();
    updateServiceInboxDraftPresence(conversationId, Boolean(draft));
  };
  const loadServiceInboxDrafts = async (operator = serviceInboxOperator) => {
    const request = ++serviceInboxDraftListRequest;
    const params = new URLSearchParams({operator});
    const result = await api("/api/conversation-drafts?" + params.toString());
    if (operator !== serviceInboxOperator || request !== serviceInboxDraftListRequest) return;
    serviceInboxDrafts = Array.isArray(result.drafts) ? result.drafts : [];
    renderServiceInboxDraftList();
  };
  const queueServiceInboxDraftSave = (operator, conversationId, draft) => {
    const key = serviceInboxDraftKey(operator, conversationId);
    const previousWrite = serviceInboxDraftWrites.get(key) || Promise.resolve();
    const write = previousWrite.catch(() => {}).then(async () => {
      const result = await api(serviceInboxDraftUrl(conversationId, operator), {
        method: "PUT",
        body: JSON.stringify({
          text: draft.text,
          selection_start: draft.selectionStart,
          selection_end: draft.selectionEnd,
        }),
      });
      updateServiceInboxDraftList(operator, conversationId, result.draft);
      setServiceInboxDraftStatus(operator, conversationId, result.draft ? "已保存" : "草稿已清除");
      return result.draft;
    });
    serviceInboxDraftWrites.set(key, write);
    write.finally(() => {
      if (serviceInboxDraftWrites.get(key) === write) serviceInboxDraftWrites.delete(key);
    }).catch(() => {});
    return write;
  };
  const scheduleServiceInboxDraftSave = (operator, conversationId, input) => {
    const key = serviceInboxDraftKey(operator, conversationId);
    const existing = serviceInboxPendingDraftSaves.get(key);
    if (existing) clearTimeout(existing.timer);
    const pending = {
      operator,
      conversationId,
      draft: {
        text: input.value,
        selectionStart: input.selectionStart ?? input.value.length,
        selectionEnd: input.selectionEnd ?? input.value.length,
      },
      timer: null,
    };
    pending.timer = setTimeout(() => {
      if (serviceInboxPendingDraftSaves.get(key) === pending) {
        serviceInboxPendingDraftSaves.delete(key);
        queueServiceInboxDraftSave(operator, conversationId, pending.draft).catch((error) => {
          setServiceInboxDraftStatus(operator, conversationId, "保存失败");
          if (operator === serviceInboxOperator) showError(error);
        });
      }
    }, 450);
    serviceInboxPendingDraftSaves.set(key, pending);
    setServiceInboxDraftStatus(operator, conversationId, input.value ? "正在保存…" : "正在清除…");
  };
  const flushServiceInboxDraftSave = (operator, conversationId) => {
    const key = serviceInboxDraftKey(operator, conversationId);
    const pending = serviceInboxPendingDraftSaves.get(key);
    if (!pending) return serviceInboxDraftWrites.get(key) || Promise.resolve();
    clearTimeout(pending.timer);
    serviceInboxPendingDraftSaves.delete(key);
    return queueServiceInboxDraftSave(operator, conversationId, pending.draft);
  };
  const flushServiceInboxDraftSaves = async (operator) => {
    const keys = Array.from(serviceInboxPendingDraftSaves.values())
      .filter((pending) => pending.operator === operator)
      .map((pending) => pending.conversationId);
    const writes = Array.from(serviceInboxDraftWrites.entries())
      .filter(([key]) => JSON.parse(key)[0] === operator)
      .map(([, write]) => write.catch(() => {}));
    await Promise.all([...keys.map((conversationId) => flushServiceInboxDraftSave(operator, conversationId)), ...writes]);
  };
  const clearServiceInboxDraft = async (operator, conversationId) => {
    const key = serviceInboxDraftKey(operator, conversationId);
    const pending = serviceInboxPendingDraftSaves.get(key);
    if (pending) {
      clearTimeout(pending.timer);
      serviceInboxPendingDraftSaves.delete(key);
    }
    const previousWrite = serviceInboxDraftWrites.get(key) || Promise.resolve();
    const clear = previousWrite.catch(() => {}).then(() => api(serviceInboxDraftUrl(conversationId, operator), {method: "DELETE"}));
    serviceInboxDraftWrites.set(key, clear);
    clear.finally(() => {
      if (serviceInboxDraftWrites.get(key) === clear) serviceInboxDraftWrites.delete(key);
    }).catch(() => {});
    await clear;
    updateServiceInboxDraftList(operator, conversationId, null);
    setServiceInboxDraftStatus(operator, conversationId, "草稿已清除");
  };
  const loadServiceReplySnippets = async () => {
    const result = await api("/api/reply-snippets");
    serviceReplySnippetCategories = Array.isArray(result.categories) ? result.categories : [];
    serviceReplySnippets = Array.isArray(result.snippets) ? result.snippets : [];
    serviceReplySnippetsLoaded = true;
    serviceReplySnippetsError = "";
  };
  const setServiceInboxStatus = (status) => {
    serviceInboxStatus = status;
    document.querySelectorAll(".service-inbox-filter").forEach((filter) => {
      const selected = filter.dataset.inboxStatus === status;
      filter.classList.toggle("active", selected);
      filter.setAttribute("aria-pressed", String(selected));
    });
  };
  const setServiceInboxReadStatus = (status) => {
    serviceInboxReadStatus = status;
    document.querySelectorAll(".service-inbox-read-filter").forEach((filter) => {
      const selected = filter.dataset.readStatus === status;
      filter.classList.toggle("active", selected);
      filter.setAttribute("aria-pressed", String(selected));
    });
  };
  const setServiceInboxHasDraft = (hasDraft) => {
    serviceInboxHasDraft = Boolean(hasDraft);
    $("service-inbox-has-draft-filter").checked = serviceInboxHasDraft;
  };
  const labelChip = (label, removable, onRemove) => {
    const chip = document.createElement(removable ? "button" : "span");
    chip.className = "service-inbox-label-chip";
    chip.textContent = label.name;
    chip.style.setProperty("--label-color", label.color || "#64748b");
    if (removable) {
      chip.type = "button";
      chip.title = "移除标签";
      chip.setAttribute("aria-label", "移除标签：" + label.name);
      chip.addEventListener("click", onRemove);
    }
    return chip;
  };
  const renderServiceInboxLabelFilter = () => {
    const filter = $("service-inbox-label-filter");
    const selected = new Set(serviceInboxLabelFilter);
    filter.replaceChildren();
    for (const label of serviceConversationLabels) {
      const option = document.createElement("option");
      option.value = label.id;
      option.textContent = label.name;
      option.selected = selected.has(label.id);
      filter.append(option);
    }
    serviceInboxLabelFilter = serviceInboxLabelFilter.filter((id) =>
      serviceConversationLabels.some((label) => label.id === id),
    );
  };
  const renderServiceInboxLabelManager = () => {
    const list = $("service-inbox-label-list");
    list.replaceChildren();
    list.classList.toggle("empty", serviceConversationLabels.length === 0);
    if (!serviceConversationLabels.length) {
      list.textContent = "暂无自定义标签。";
      return;
    }
    for (const label of serviceConversationLabels) {
      const row = document.createElement("div");
      row.className = "service-inbox-label-row";
      const name = document.createElement("span");
      name.className = "service-inbox-label-row-name";
      name.append(labelChip(label, false));
      const actions = document.createElement("span");
      actions.className = "service-inbox-label-row-actions";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "secondary";
      edit.textContent = "编辑";
      edit.addEventListener("click", () => {
        serviceInboxEditingLabelId = label.id;
        $("service-inbox-label-name").value = label.name;
        $("service-inbox-label-color").value = label.color || "#64748b";
        $("service-inbox-label-form-title").textContent = "编辑标签";
        $("service-inbox-label-save").textContent = "保存修改";
        $("service-inbox-label-cancel").hidden = false;
        $("service-inbox-label-name").focus();
      });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "danger";
      remove.textContent = "删除";
      remove.addEventListener("click", async () => {
        if (!window.confirm("删除“" + label.name + "”并从所有会话移除？")) return;
        remove.disabled = true;
        try {
          await api("/api/conversation-labels/" + encodeURIComponent(label.id), {method: "DELETE"});
          await loadServiceInboxLabels();
          clearServiceInboxSelectedId();
          serviceInboxDetailSignature = "";
          await loadServiceInbox();
          toast("标签已删除");
        } catch (error) {
          showError(error);
          remove.disabled = false;
        }
      });
      actions.append(edit, remove);
      row.append(name, actions);
      list.append(row);
    }
  };
  const loadServiceInboxLabels = async () => {
    const result = await api("/api/conversation-labels");
    serviceConversationLabels = Array.isArray(result) ? result : result.labels || [];
    renderServiceInboxLabelFilter();
    renderServiceInboxLabelManager();
  };
  const resetServiceInboxLabelForm = () => {
    serviceInboxEditingLabelId = "";
    $("service-inbox-label-form").reset();
    $("service-inbox-label-color").value = "#64748b";
    $("service-inbox-label-form-title").textContent = "新建标签";
    $("service-inbox-label-save").textContent = "创建标签";
    $("service-inbox-label-cancel").hidden = true;
  };
  const inboxDate = (value) => {
    if (!value) return "";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN");
  };
  const localDateTimeInputValue = (value) => {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 16);
  };
  const scheduledMessageDate = (value) => {
    if (!value) return null;
    const numeric = typeof value === "number" || (typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value));
    const timestamp = numeric ? Number(value) : value;
    const date = new Date(numeric && timestamp < 1e12 ? timestamp * 1000 : timestamp);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const scheduledMessageDateText = (value) => {
    const date = scheduledMessageDate(value);
    return date ? date.toLocaleString("zh-CN") : String(value || "");
  };
  const inboxMessageDate = (entry) => inboxDate(entry.created_at || entry.timestamp || entry.time);
  const serviceInboxWaitDuration = (seconds) => {
    if (seconds == null || seconds === "") return "";
    const totalSeconds = Number(seconds);
    if (!Number.isFinite(totalSeconds) || totalSeconds < 0) return "";
    const totalMinutes = Math.floor(totalSeconds / 60);
    if (totalMinutes < 1) return "不足 1 分钟";
    const totalHours = Math.floor(totalMinutes / 60);
    const days = Math.floor(totalHours / 24);
    if (days) {
      const remainingHours = totalHours % 24;
      return days + " 天" + (remainingHours ? " " + remainingHours + " 小时" : "");
    }
    if (totalHours) {
      const remainingMinutes = totalMinutes % 60;
      return totalHours + " 小时" + (remainingMinutes ? " " + remainingMinutes + " 分钟" : "");
    }
    return totalMinutes + " 分钟";
  };
  const inboxReplyState = (conversation) => {
    const availability = conversation.reply_availability || {};
    const expiresAt = conversation.reply_window_expires_at || conversation.reply_expires_at || availability.window_expires_at || serviceInboxCapability.window_expires_at;
    const expired = expiresAt && !Number.isNaN(new Date(expiresAt).getTime()) && new Date(expiresAt).getTime() <= Date.now();
    const available = conversation.reply_available ?? conversation.can_reply ?? availability.available ?? serviceInboxCapability.available;
    const reason = conversation.reply_unavailable_reason || conversation.reply_reason || availability.reason || serviceInboxCapability.reason;
    const permissionState = conversation.reply_permission_state || serviceInboxCapability.permission_state || "unverified";
    return {available: Boolean(available) && !expired, expired, reason, permissionState};
  };
  const renderServiceInboxList = () => {
    const list = $("service-inbox-list");
    const pinnedList = $("service-inbox-pinned-list");
    const visiblePinned = serviceInboxPinnedConversations.filter((conversation) => (
      serviceInboxReadStatus === "all"
      || Boolean(conversation.unread) === (serviceInboxReadStatus === "unread")
    ));
    $("service-inbox-status").textContent = serviceInboxCurrentCount + " 条" + (serviceInboxLabels[serviceInboxStatus] || "咨询");
    $("service-inbox-unread-count").textContent = "未读 " + serviceInboxUnreadCount;
    $("service-inbox-pinned-count").textContent = visiblePinned.length + " 条";

    const renderCards = (target, conversations, emptyText) => {
      target.replaceChildren();
      target.classList.toggle("empty", conversations.length === 0);
      if (!conversations.length) {
        target.textContent = emptyText;
        return;
      }
      for (const conversation of conversations) {
        const card = document.createElement("article");
        card.className = "service-inbox-card" + (conversation.id === serviceInboxSelectedId ? " selected" : "");
        const open = document.createElement("button");
        open.type = "button";
        open.className = "service-inbox-card-open";
        open.setAttribute("aria-current", conversation.id === serviceInboxSelectedId ? "true" : "false");
        const heading = document.createElement("span");
        heading.className = "service-inbox-card-heading";
        const customer = document.createElement("strong");
        customer.textContent = conversation.display_name || conversation.nickname || conversation.follower_id || conversation.customer_id || "微信用户";
        const flags = document.createElement("span");
        flags.className = "service-inbox-card-flags";
        if (conversation.pinned) {
          const pinned = document.createElement("span");
          pinned.className = "service-inbox-flag pinned";
          pinned.textContent = "置顶";
          flags.append(pinned);
        }
        if (conversation.unread) {
          const unread = document.createElement("span");
          unread.className = "service-inbox-flag unread";
          unread.textContent = "未读";
          flags.append(unread);
        }
        if (conversation.has_draft) {
          const draft = document.createElement("span");
          draft.className = "service-inbox-flag draft";
          draft.textContent = "有草稿";
          flags.append(draft);
        }
        const state = document.createElement("span");
        state.className = "service-inbox-state " + (conversation.status || "pending");
        state.textContent = serviceInboxLabels[conversation.status] || conversation.status || "待处理";
        heading.append(customer, flags, state);
        const latest = Array.isArray(conversation.messages) ? conversation.messages.at(-1) : null;
        const preview = document.createElement("span");
        preview.className = "service-inbox-preview";
        preview.textContent = latest?.text || conversation.last_message || conversation.original_question || "暂无消息内容";
        const labelList = document.createElement("span");
        labelList.className = "service-inbox-card-labels";
        for (const label of conversation.labels || []) labelList.append(labelChip(label, false));
        const metadata = document.createElement("span");
        metadata.className = "service-inbox-card-meta";
        metadata.textContent = [conversation.assigned_to ? "接待人：" + conversation.assigned_to : "", inboxDate(conversation.last_customer_message_at || conversation.last_message_at || conversation.updated_at)].filter(Boolean).join(" · ");
        const waiting = serviceInboxWaitDuration(conversation.unanswered_seconds);
        const waitLabel = document.createElement("span");
        waitLabel.className = "service-inbox-card-wait";
        waitLabel.textContent = waiting ? "等待回复 " + waiting : "";
        const openLabel = document.createElement("span");
        openLabel.className = "service-inbox-card-open-label";
        openLabel.textContent = "打开会话";
        open.append(heading, preview);
        if (labelList.childElementCount) open.append(labelList);
        if (waiting) open.append(waitLabel);
        open.append(metadata, openLabel);
        open.addEventListener("click", async () => {
          try {
            if (await selectServiceInboxConversation(conversation.id)) await loadServiceInboxDetail();
          } catch (error) {
            showError(error);
          }
        });

        const actions = document.createElement("div");
        actions.className = "service-inbox-card-actions";
        const pin = document.createElement("button");
        pin.type = "button";
        pin.className = "secondary";
        pin.textContent = conversation.pinned ? "取消置顶" : "置顶";
        pin.addEventListener("click", () => updateServiceInbox(
          conversation.id, conversation.pinned ? "unpin" : "pin", pin,
          conversation.pinned ? "已取消置顶" : "会话已置顶",
        ));
        const read = document.createElement("button");
        read.type = "button";
        read.className = conversation.unread ? "secondary unread-action" : "secondary";
        read.textContent = conversation.unread ? "标记已读" : "标记未读";
        read.addEventListener("click", () => updateServiceInbox(
          conversation.id, conversation.unread ? "mark-read" : "mark-unread", read,
          conversation.unread ? "已标记为已读" : "已标记为未读",
        ));
        actions.append(pin, read);
        card.append(open, actions);
        target.append(card);
      }
    };

    const hasDateFilter = serviceInboxStartDateInput.value || serviceInboxEndDateInput.value;
    const emptyText = hasDateFilter
      ? visiblePinned.length
        ? "当前筛选范围内暂无其他会话，匹配的置顶会话显示在置顶区"
        : "当前接待状态和创建日期范围内暂无符合条件的会话"
      : serviceInboxReadStatus === "all"
        ? (serviceInboxStatus === "pending" ? "暂无待处理咨询" : "此状态下暂无会话")
        : "此阅读状态下暂无" + (serviceInboxLabels[serviceInboxStatus] || "咨询") + "会话";
    const emptyPinnedText = hasDateFilter
      ? "当前接待状态和创建日期范围内暂无符合条件的置顶会话"
      : serviceInboxReadStatus === "all" ? "暂无置顶会话" : "没有符合当前阅读筛选的置顶会话";
    renderCards(pinnedList, visiblePinned, emptyPinnedText);
    renderCards(list, serviceInboxConversations, emptyText);
  };
  const renderServiceFollowUpList = (conversations) => {
    serviceFollowUpConversations = conversations;
    const list = $("service-followup-list");
    list.replaceChildren();
    list.classList.toggle("empty", conversations.length === 0);
    $("service-followup-status").textContent = conversations.length + " 条" + (serviceFollowUpLabels[serviceFollowUpStatus] || "跟进") + serviceFollowUpDueLabels[serviceFollowUpDue];
    if (!conversations.length) {
      list.textContent = serviceFollowUpStatus
        ? "此跟进状态下暂无" + serviceFollowUpDueLabels[serviceFollowUpDue] + "会话"
        : "暂无" + serviceFollowUpDueLabels[serviceFollowUpDue] + "的跟进会话";
      return;
    }
    for (const conversation of conversations) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "service-followup-card" + (conversation.id === serviceInboxSelectedId ? " selected" : "");
      const customerName = conversation.display_name || conversation.nickname || conversation.follower_id || conversation.customer_id || "微信用户";
      button.setAttribute("aria-label", "打开会话：" + customerName);
      const heading = document.createElement("span");
      heading.className = "service-followup-card-heading";
      const customer = document.createElement("strong");
      customer.textContent = customerName;
      const status = document.createElement("span");
      status.className = "service-followup-state " + (conversation.follow_up_status || "todo");
      status.textContent = serviceFollowUpLabels[conversation.follow_up_status] || "待跟进";
      heading.append(customer, status);
      const metadata = document.createElement("span");
      metadata.className = "service-followup-card-meta";
      metadata.textContent = [
        conversation.follow_up_assignee ? "负责人：" + conversation.follow_up_assignee : "未分配负责人",
        conversation.follow_up_due_at ? "计划跟进：" + inboxDate(conversation.follow_up_due_at) : "",
        inboxDate(conversation.last_customer_message_at || conversation.last_message_at || conversation.updated_at),
      ].filter(Boolean).join(" · ");
      button.append(heading, metadata);
      if (conversation.follow_up_note) {
        const note = document.createElement("span");
        note.className = "service-followup-note";
        note.textContent = conversation.follow_up_note;
        button.append(note);
      }
      const open = document.createElement("span");
      open.className = "service-followup-open";
      open.textContent = "查看会话 →";
      button.append(open);
      button.addEventListener("click", async () => {
        try {
          if (!await selectServiceInboxConversation(conversation.id)) return;
          setServiceInboxStatus(serviceInboxLabels[conversation.status] ? conversation.status : "pending");
          renderServiceFollowUpList(serviceFollowUpConversations);
          await loadServiceInbox();
        } catch (error) {
          showError(error);
        }
      });
      list.append(button);
    }
  };
  const renderServiceInboxDetail = (conversation, draft, scheduledItems = []) => {
    const replyState = inboxReplyState(conversation);
    const signature = JSON.stringify({
      id: conversation.id, operator: serviceInboxOperator, draft,
      status: conversation.status, assigned_to: conversation.assigned_to,
      messages: conversation.messages, capability: serviceInboxCapability,
      reply_available: conversation.reply_available, can_reply: conversation.can_reply,
      reply_availability: conversation.reply_availability,
      reply_unavailable_reason: conversation.reply_unavailable_reason, reply_reason: conversation.reply_reason,
      reply_permission_state: conversation.reply_permission_state,
      reply_window_expires_at: conversation.reply_window_expires_at, reply_expires_at: conversation.reply_expires_at,
      reply_expired: replyState.expired,
      labels: conversation.labels,
      follow_up_status: conversation.follow_up_status,
      follow_up_assignee: conversation.follow_up_assignee,
      follow_up_note: conversation.follow_up_note,
      follow_up_due_at: conversation.follow_up_due_at,
      scheduled_messages: scheduledItems,
    });
    if (signature === serviceInboxDetailSignature) return;
    const detail = $("service-inbox-detail");
    const previousInput = detail.querySelector("#service-inbox-reply-input");
    const previousForm = previousInput?.closest(".service-inbox-reply-form");
    const sameReplyEditor = previousForm?.dataset.conversationId === conversation.id
      && previousForm.dataset.operator === serviceInboxOperator;
    const previousText = sameReplyEditor ? previousInput.value : (draft?.text || "");
    const restoreFocus = sameReplyEditor && previousInput === document.activeElement;
    const selectionStart = sameReplyEditor ? previousInput.selectionStart : draft?.selection_start;
    const selectionEnd = sameReplyEditor ? previousInput.selectionEnd : draft?.selection_end;
    const previousSnippetSearch = detail.querySelector("#service-inbox-reply-search")?.value || "";
    const previousSnippetCategory = detail.querySelector("#service-inbox-reply-category")?.value || "";
    const previousFollowUpForm = detail.querySelector(".service-inbox-followup-form");
    const keepFollowUpInput = previousFollowUpForm?.dataset.conversationId === conversation.id;
    const previousFollowUpControl = keepFollowUpInput && previousFollowUpForm.contains(document.activeElement)
      ? document.activeElement : null;
    const previousFollowUpValues = keepFollowUpInput ? {
      status: $("service-inbox-followup-status")?.value,
      assignee: $("service-inbox-followup-assignee")?.value,
      dueAt: $("service-inbox-followup-due-at")?.value,
      note: $("service-inbox-followup-note")?.value,
    } : null;
    const previousExportForm = detail.querySelector(".service-inbox-export-form");
    const keepExportDates = previousExportForm?.dataset.conversationId === conversation.id;
    const previousExportStart = keepExportDates ? previousExportForm.querySelector("[name='start']")?.value || "" : "";
    const previousExportEnd = keepExportDates ? previousExportForm.querySelector("[name='end']")?.value || "" : "";
    const previousHandoff = detail.querySelector(".service-inbox-handoff");
    const keepHandoffRedaction = previousHandoff?.dataset.conversationId === String(conversation.id)
      && previousHandoff.dataset.operator === serviceInboxOperator;
    const previousHandoffRedact = keepHandoffRedaction
      ? previousHandoff.querySelector("[name='redact']")?.checked !== false
      : true;
    const followUpSelectionStart = previousFollowUpControl?.selectionStart;
    const followUpSelectionEnd = previousFollowUpControl?.selectionEnd;
    detail.replaceChildren();
    detail.classList.toggle("empty", false);
    const heading = document.createElement("div");
    heading.className = "service-inbox-thread-heading";
    const identity = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = conversation.display_name || conversation.nickname || "微信用户";
    const customerId = document.createElement("small");
    customerId.textContent = conversation.follower_id || conversation.customer_id || "";
    identity.append(title, customerId);
    const actions = document.createElement("div");
    actions.className = "service-inbox-actions";
    if (conversation.status === "pending") {
      const claim = document.createElement("button");
      claim.type = "button";
      claim.className = "primary";
      claim.textContent = "领取接待";
      claim.addEventListener("click", () => updateServiceInbox(conversation.id, "claim", claim, "已领取接待"));
      actions.append(claim);
    } else if (conversation.status === "active") {
      const finish = document.createElement("button");
      finish.type = "button";
      finish.className = "secondary";
      finish.textContent = "结束接待";
      finish.addEventListener("click", () => updateServiceInbox(conversation.id, "finish", finish, "已结束接待"));
      actions.append(finish);
    }
    heading.append(identity, actions);
    detail.append(heading);

    const exportForm = document.createElement("form");
    exportForm.className = "service-inbox-export-form";
    exportForm.dataset.conversationId = conversation.id;
    const exportStartLabel = document.createElement("label");
    exportStartLabel.textContent = "起始日期";
    const exportStart = document.createElement("input");
    exportStart.type = "date";
    exportStart.name = "start";
    exportStart.value = previousExportStart;
    exportStartLabel.append(exportStart);
    const exportEndLabel = document.createElement("label");
    exportEndLabel.textContent = "结束日期";
    const exportEnd = document.createElement("input");
    exportEnd.type = "date";
    exportEnd.name = "end";
    exportEnd.value = previousExportEnd;
    exportEndLabel.append(exportEnd);
    const exportButton = document.createElement("button");
    exportButton.type = "submit";
    exportButton.className = "secondary";
    exportButton.textContent = "导出 Markdown";
    exportForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      exportButton.disabled = true;
      try {
        const params = new URLSearchParams();
        if (exportStart.value) params.set("start", exportStart.value);
        if (exportEnd.value) params.set("end", exportEnd.value);
        const query = params.size ? "?" + params.toString() : "";
        const response = await fetch(
          "/api/service-inbox/" + encodeURIComponent(conversation.id) + "/export.md" + query,
          {headers: authHeaders()},
        );
        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          throw new Error(typeof error.detail === "string" ? error.detail : "Markdown 导出失败。");
        }
        const file = new Blob([await response.blob()], {type: "text/markdown;charset=utf-8"});
        const url = URL.createObjectURL(file);
        const link = document.createElement("a");
        const safeConversationId = String(conversation.id).replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 80) || "conversation";
        link.href = url;
        link.download = "service-conversation-" + safeConversationId + ".md";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (error) {
        showError(error);
      } finally {
        exportButton.disabled = false;
      }
    });
    exportForm.append(exportStartLabel, exportEndLabel, exportButton);
    detail.append(exportForm);

    const handoffSection = document.createElement("section");
    handoffSection.className = "service-inbox-handoff";
    handoffSection.dataset.conversationId = String(conversation.id);
    handoffSection.dataset.operator = serviceInboxOperator;
    const handoffHeading = document.createElement("strong");
    handoffHeading.className = "service-inbox-handoff-title";
    handoffHeading.textContent = "交接单导出";
    const handoffDescription = document.createElement("p");
    handoffDescription.className = "service-inbox-handoff-description";
    handoffDescription.textContent = "先预览交接单内容，再确认导出 Markdown。";
    const redactLabel = document.createElement("label");
    redactLabel.className = "service-inbox-handoff-redact";
    const redactCheckbox = document.createElement("input");
    redactCheckbox.type = "checkbox";
    redactCheckbox.name = "redact";
    redactCheckbox.checked = previousHandoffRedact;
    const redactText = document.createElement("span");
    redactText.textContent = "脱敏敏感信息";
    redactLabel.append(redactCheckbox, redactText);
    const handoffActions = document.createElement("div");
    handoffActions.className = "service-inbox-handoff-actions";
    const previewButton = document.createElement("button");
    previewButton.type = "button";
    previewButton.className = "secondary";
    previewButton.textContent = "预览交接单";
    const confirmExportButton = document.createElement("button");
    confirmExportButton.type = "button";
    confirmExportButton.className = "primary";
    confirmExportButton.textContent = "确认并导出 Markdown";
    confirmExportButton.disabled = true;
    handoffActions.append(previewButton, confirmExportButton);
    const handoffStatus = document.createElement("p");
    handoffStatus.className = "service-inbox-handoff-status";
    handoffStatus.setAttribute("role", "status");
    handoffStatus.textContent = "请先预览交接单。";
    const handoffPreview = document.createElement("pre");
    handoffPreview.className = "service-inbox-handoff-preview";
    handoffPreview.hidden = true;
    handoffSection.append(
      handoffHeading,
      handoffDescription,
      redactLabel,
      handoffActions,
      handoffStatus,
      handoffPreview,
    );
    detail.append(handoffSection);

    const handoffIdentity = {
      conversationId: String(conversation.id),
      operator: serviceInboxOperator,
      selectionGeneration: serviceInboxSelectionGeneration,
    };
    const isCurrentHandoff = () => handoffSection.isConnected
      && handoffIdentity.conversationId === String(serviceInboxSelectedId)
      && handoffIdentity.operator === serviceInboxOperator
      && handoffIdentity.selectionGeneration === serviceInboxSelectionGeneration
      && handoffSection.dataset.conversationId === handoffIdentity.conversationId
      && handoffSection.dataset.operator === handoffIdentity.operator;
    const localizeHandoffError = (error, action) => {
      const errorText = String(error?.message || "");
      if (/[\u4e00-\u9fff]/.test(errorText)) return errorText;
      return action === "preview" ? "交接单预览失败，请稍后重试。" : "交接单导出失败，请稍后重试。";
    };
    let handoffDigest = "";
    let handoffPreviewRedact = null;
    let handoffRequestPending = false;
    const setHandoffStatus = (text, isError = false) => {
      handoffStatus.textContent = text;
      handoffStatus.classList.toggle("error", isError);
    };
    const clearHandoffPreview = (statusText = "设置已更改，请重新预览。") => {
      handoffDigest = "";
      handoffPreviewRedact = null;
      handoffPreview.textContent = "";
      handoffPreview.hidden = true;
      confirmExportButton.disabled = true;
      setHandoffStatus(statusText);
    };
    redactCheckbox.addEventListener("change", () => clearHandoffPreview());
    previewButton.addEventListener("click", async () => {
      if (handoffRequestPending || !isCurrentHandoff()) return;
      const redact = redactCheckbox.checked;
      handoffRequestPending = true;
      previewButton.disabled = true;
      confirmExportButton.disabled = true;
      redactCheckbox.disabled = true;
      handoffDigest = "";
      handoffPreviewRedact = null;
      handoffPreview.textContent = "";
      handoffPreview.hidden = true;
      setHandoffStatus("正在生成交接单预览…");
      try {
        const result = await api(
          "/api/service-inbox/" + encodeURIComponent(handoffIdentity.conversationId) + "/handoff/preview",
          {method: "POST", body: JSON.stringify({redact})},
        );
        if (!isCurrentHandoff()) return;
        if (typeof result?.markdown !== "string" || typeof result?.digest !== "string") {
          throw new Error("交接单预览响应格式无效，请重新尝试。");
        }
        handoffDigest = result.digest;
        handoffPreviewRedact = redact;
        handoffPreview.textContent = result.markdown;
        handoffPreview.hidden = false;
        confirmExportButton.disabled = false;
        setHandoffStatus(result.redacted ? "已生成脱敏预览，请确认内容后导出。" : "已生成预览，请确认内容后导出。");
      } catch (error) {
        if (!isCurrentHandoff()) return;
        clearHandoffPreview(localizeHandoffError(error, "preview"));
        handoffStatus.classList.add("error");
      } finally {
        handoffRequestPending = false;
        if (isCurrentHandoff()) {
          previewButton.disabled = false;
          redactCheckbox.disabled = false;
        }
      }
    });
    confirmExportButton.addEventListener("click", async () => {
      if (handoffRequestPending || !isCurrentHandoff() || !handoffDigest
          || handoffPreviewRedact !== redactCheckbox.checked) return;
      const redact = redactCheckbox.checked;
      const digest = handoffDigest;
      handoffRequestPending = true;
      previewButton.disabled = true;
      confirmExportButton.disabled = true;
      redactCheckbox.disabled = true;
      setHandoffStatus("正在导出交接单…");
      try {
        const response = await fetch(
          "/api/service-inbox/" + encodeURIComponent(handoffIdentity.conversationId) + "/handoff/export",
          {
            method: "POST",
            headers: {"Content-Type": "application/json", ...authHeaders()},
            body: JSON.stringify({redact, digest}),
          },
        );
        if (!isCurrentHandoff()) return;
        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          throw new Error(typeof error.detail === "string" ? error.detail : "交接单导出失败，请稍后重试。");
        }
        let file;
        if ((response.headers.get("Content-Type") || "").toLowerCase().includes("application/json")) {
          const result = await response.json().catch(() => ({}));
          if (typeof result.markdown !== "string") throw new Error("导出响应中未包含 Markdown 内容。");
          file = new Blob([result.markdown], {type: "text/markdown;charset=utf-8"});
        } else {
          file = new Blob([await response.blob()], {type: "text/markdown;charset=utf-8"});
        }
        if (!isCurrentHandoff()) return;
        const url = URL.createObjectURL(file);
        const link = document.createElement("a");
        link.href = url;
        const safeConversationId = handoffIdentity.conversationId.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 80) || "conversation";
        link.download = redact ? "service-handoff.md" : "service-handoff-" + safeConversationId + ".md";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        setHandoffStatus("交接单已导出。");
      } catch (error) {
        if (!isCurrentHandoff()) return;
        setHandoffStatus(localizeHandoffError(error, "export"), true);
      } finally {
        handoffRequestPending = false;
        if (isCurrentHandoff()) {
          previewButton.disabled = false;
          confirmExportButton.disabled = !handoffDigest;
          redactCheckbox.disabled = false;
        }
      }
    });

    const todos = document.createElement("section");
    todos.className = "service-inbox-todos";
    todos.dataset.conversationId = conversation.id;
    todos.dataset.operator = serviceInboxOperator;
    const todoIdentity = {
      conversationId: String(conversation.id),
      operator: serviceInboxOperator,
      selectionGeneration: serviceInboxSelectionGeneration,
    };
    const todosHeading = document.createElement("div");
    todosHeading.className = "service-inbox-todos-heading";
    const todosTitle = document.createElement("strong");
    todosTitle.textContent = "会话待办";
    const extractTodos = document.createElement("button");
    extractTodos.type = "button";
    extractTodos.className = "secondary";
    extractTodos.textContent = "提取待办";
    const todoKey = serviceInboxTodoKey(serviceInboxOperator, conversation.id);
    const todoState = serviceInboxTodoResults.get(todoKey) || {loading: false, data: null, error: ""};
    extractTodos.disabled = todoState.loading;
    todosHeading.append(todosTitle, extractTodos);
    const todosStatus = document.createElement("p");
    todosStatus.className = "service-inbox-todos-status";
    todosStatus.setAttribute("role", "status");
    todosStatus.textContent = todoState.loading ? "正在提取待办…" : todoState.error;
    const todosResults = document.createElement("div");
    todosResults.className = "service-inbox-todos-results";
    if (todoState.data) renderServiceInboxTodoResults(todosResults, todoState.data, todoIdentity);
    extractTodos.addEventListener("click", async () => {
      if (extractTodos.disabled) return;
      const requestId = ++serviceInboxTodoRequestId;
      const operator = serviceInboxOperator;
      const conversationId = conversation.id;
      const identity = {
        conversationId: String(conversationId),
        operator,
        selectionGeneration: serviceInboxSelectionGeneration,
      };
      const isCurrentRequest = () => requestId === serviceInboxTodoRequestId
        && conversationId === serviceInboxSelectedId
        && operator === serviceInboxOperator
        && identity.selectionGeneration === serviceInboxSelectionGeneration;
      serviceInboxTodoResults.set(todoKey, {loading: true, data: todoState.data, error: "", requestId});
      extractTodos.disabled = true;
      todosStatus.textContent = "正在提取待办…";
      todosStatus.classList.remove("error");
      const clearStaleLoadingState = () => {
        const currentState = serviceInboxTodoResults.get(todoKey);
        if (currentState?.requestId !== requestId) return;
        serviceInboxTodoResults.set(todoKey, {
          loading: false, data: currentState.data, error: "",
        });
        const currentTodos = detail.querySelector(".service-inbox-todos");
        if (currentTodos?.dataset.conversationId !== conversationId
            || currentTodos.dataset.operator !== operator) return;
        const currentButton = currentTodos.querySelector("button");
        const currentStatus = currentTodos.querySelector(".service-inbox-todos-status");
        if (currentButton) currentButton.disabled = false;
        if (currentStatus) {
          currentStatus.textContent = "";
          currentStatus.classList.remove("error");
        }
      };
      try {
        const result = await api(
          "/api/service-inbox/" + encodeURIComponent(conversationId) + "/todos",
          {method: "POST"},
        );
        if (!isCurrentRequest()) {
          clearStaleLoadingState();
          return;
        }
        const data = {
          notice: String(result?.notice || "待办提取完成。"),
          items: Array.isArray(result?.items) ? result.items : [],
        };
        serviceInboxTodoResults.set(todoKey, {loading: false, data, error: ""});
        const currentTodos = detail.querySelector(".service-inbox-todos");
        if (currentTodos?.dataset.conversationId !== conversationId
            || currentTodos.dataset.operator !== operator) return;
        const currentButton = currentTodos.querySelector("button");
        const currentStatus = currentTodos.querySelector(".service-inbox-todos-status");
        if (currentButton) currentButton.disabled = false;
        if (currentStatus) {
          currentStatus.textContent = "";
          currentStatus.classList.remove("error");
        }
        renderServiceInboxTodoResults(currentTodos.querySelector(".service-inbox-todos-results"), data, identity);
      } catch (error) {
        if (!isCurrentRequest()) {
          clearStaleLoadingState();
          return;
        }
        serviceInboxTodoResults.set(todoKey, {loading: false, data: todoState.data, error: error.message || "待办提取失败。"});
        const currentTodos = detail.querySelector(".service-inbox-todos");
        if (currentTodos?.dataset.conversationId !== conversationId
            || currentTodos.dataset.operator !== operator) return;
        const currentButton = currentTodos.querySelector("button");
        const currentStatus = currentTodos.querySelector(".service-inbox-todos-status");
        if (currentButton) currentButton.disabled = false;
        if (currentStatus) {
          currentStatus.textContent = error.message || "待办提取失败。";
          currentStatus.classList.add("error");
        }
      }
    });
    todos.append(todosHeading, todosStatus, todosResults);
    detail.append(todos);

    const labelSection = document.createElement("section");
    labelSection.className = "service-inbox-conversation-labels";
    labelSection.setAttribute("aria-label", "会话标签");
    const labelHeading = document.createElement("strong");
    labelHeading.textContent = "会话标签";
    const labelList = document.createElement("div");
    labelList.className = "service-inbox-detail-labels";
    const assignedLabels = conversation.labels || [];
    if (assignedLabels.length) {
      for (const label of assignedLabels) {
        labelList.append(labelChip(label, true, async () => {
          try {
            await api("/api/service-inbox/" + encodeURIComponent(conversation.id) + "/labels/" + encodeURIComponent(label.id), {method: "DELETE"});
            serviceInboxDetailSignature = "";
            await loadServiceInbox();
            toast("已移除标签：" + label.name);
          } catch (error) {
            showError(error);
          }
        }));
      }
    } else {
      const emptyLabels = document.createElement("span");
      emptyLabels.className = "service-inbox-label-empty";
      emptyLabels.textContent = "暂无标签";
      labelList.append(emptyLabels);
    }
    const assignForm = document.createElement("form");
    assignForm.className = "service-inbox-label-assign";
    const labelSelect = document.createElement("select");
    labelSelect.setAttribute("aria-label", "选择要添加的标签");
    const availableLabels = serviceConversationLabels.filter((label) => !assignedLabels.some((assigned) => assigned.id === label.id));
    const chooseLabel = document.createElement("option");
    chooseLabel.value = "";
    chooseLabel.textContent = availableLabels.length ? "选择标签…" : "没有可添加的标签";
    labelSelect.append(chooseLabel);
    for (const label of availableLabels) {
      const option = document.createElement("option");
      option.value = label.id;
      option.textContent = label.name;
      labelSelect.append(option);
    }
    const assignButton = document.createElement("button");
    assignButton.type = "submit";
    assignButton.className = "secondary";
    assignButton.textContent = "添加标签";
    assignButton.disabled = !availableLabels.length;
    assignForm.append(labelSelect, assignButton);
    assignForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!labelSelect.value) return;
      assignButton.disabled = true;
      try {
        await api("/api/service-inbox/" + encodeURIComponent(conversation.id) + "/labels/" + encodeURIComponent(labelSelect.value), {method: "POST"});
        serviceInboxDetailSignature = "";
        await loadServiceInbox();
        toast("已添加会话标签");
      } catch (error) {
        showError(error);
        assignButton.disabled = false;
      }
    });
    labelSection.append(labelHeading, labelList, assignForm);
    detail.append(labelSection);

    const followUpForm = document.createElement("form");
    followUpForm.className = "service-inbox-followup-form";
    followUpForm.dataset.conversationId = conversation.id;
    const followUpHeading = document.createElement("h3");
    followUpHeading.textContent = "会话跟进";
    const followUpFields = document.createElement("div");
    followUpFields.className = "service-inbox-followup-fields";
    const followUpStatusLabel = document.createElement("label");
    followUpStatusLabel.textContent = "跟进状态";
    const followUpStatus = document.createElement("select");
    followUpStatus.id = "service-inbox-followup-status";
    followUpStatus.name = "status";
    for (const [value, text] of Object.entries(serviceFollowUpLabels)) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      followUpStatus.append(option);
    }
    followUpStatus.value = previousFollowUpValues?.status || conversation.follow_up_status || "todo";
    followUpStatusLabel.append(followUpStatus);
    const followUpAssigneeLabel = document.createElement("label");
    followUpAssigneeLabel.textContent = "负责人";
    const followUpAssignee = document.createElement("input");
    followUpAssignee.id = "service-inbox-followup-assignee";
    followUpAssignee.name = "assignee";
    followUpAssignee.maxLength = 120;
    followUpAssignee.placeholder = "填写负责人";
    followUpAssignee.value = previousFollowUpValues?.assignee ?? conversation.follow_up_assignee ?? "";
    followUpAssigneeLabel.append(followUpAssignee);
    const followUpDueField = document.createElement("div");
    followUpDueField.className = "service-inbox-followup-due-field";
    const followUpDueLabel = document.createElement("label");
    followUpDueLabel.htmlFor = "service-inbox-followup-due-at";
    followUpDueLabel.textContent = "计划跟进时间（本地时间）";
    const followUpDueAt = document.createElement("input");
    followUpDueAt.id = "service-inbox-followup-due-at";
    followUpDueAt.name = "due_at";
    followUpDueAt.type = "datetime-local";
    followUpDueAt.value = previousFollowUpValues?.dueAt ?? localDateTimeInputValue(conversation.follow_up_due_at);
    const clearFollowUpDue = document.createElement("button");
    clearFollowUpDue.type = "button";
    clearFollowUpDue.className = "secondary service-inbox-followup-clear-due";
    clearFollowUpDue.textContent = "清除时间";
    clearFollowUpDue.setAttribute("aria-label", "清除计划跟进时间");
    clearFollowUpDue.addEventListener("click", () => {
      followUpDueAt.value = "";
      followUpDueAt.focus();
    });
    followUpDueField.append(followUpDueLabel, followUpDueAt, clearFollowUpDue);
    const followUpNoteLabel = document.createElement("label");
    followUpNoteLabel.className = "service-inbox-followup-note-field";
    followUpNoteLabel.textContent = "备注";
    const followUpNote = document.createElement("textarea");
    followUpNote.id = "service-inbox-followup-note";
    followUpNote.name = "note";
    followUpNote.rows = 2;
    followUpNote.maxLength = 2000;
    followUpNote.placeholder = "记录联系情况或下一步处理事项";
    followUpNote.value = previousFollowUpValues?.note ?? conversation.follow_up_note ?? "";
    followUpNoteLabel.append(followUpNote);
    followUpFields.append(followUpStatusLabel, followUpAssigneeLabel, followUpDueField, followUpNoteLabel);
    const saveFollowUp = document.createElement("button");
    saveFollowUp.type = "submit";
    saveFollowUp.className = "primary";
    saveFollowUp.textContent = "保存跟进";
    followUpForm.append(followUpHeading, followUpFields, saveFollowUp);
    followUpForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      saveFollowUp.disabled = true;
      try {
        const result = await api("/api/service-inbox/" + encodeURIComponent(conversation.id) + "/follow-up", {
          method: "PATCH",
          body: JSON.stringify({
            status: followUpStatus.value,
            assignee: followUpAssignee.value.trim(),
            follow_up_due_at: followUpDueAt.value ? new Date(followUpDueAt.value).toISOString() : null,
            note: followUpNote.value.trim(),
          }),
        });
        if (result.success === false) throw new Error(result.detail || "跟进信息保存失败。");
        serviceInboxDetailSignature = "";
        await Promise.all([loadServiceInbox(), loadServiceFollowUps()]);
        toast("跟进信息已保存");
      } catch (error) {
        showError(error);
        saveFollowUp.disabled = false;
      }
    });
    detail.append(followUpForm);
    if (previousFollowUpControl) {
      const control = $(previousFollowUpControl.id);
      control?.focus();
      if (control && Number.isInteger(followUpSelectionStart) && Number.isInteger(followUpSelectionEnd)) {
        control.setSelectionRange(followUpSelectionStart, followUpSelectionEnd);
      }
    }

    const capability = document.createElement("p");
    capability.className = "service-inbox-capability" + (
      !replyState.available ? " unavailable" : replyState.permissionState === "available" ? " available" : " unverified"
    );
    if (!replyState.available) {
      capability.textContent = replyState.expired
        ? "已超出微信允许的客服消息回复时限，无法发送。" + (replyState.reason ? " " + replyState.reason : "")
        : "当前微信账号暂不可主动回复。" + (replyState.reason ? " " + replyState.reason : "") ;
    } else if (replyState.permissionState === "available") {
      capability.textContent = "该公众号客服消息接口已通过真实发送验证，且当前仍在回复窗口内。";
    } else {
      capability.textContent = "用户消息仍在回复窗口内，公众号接口权限尚未验证。发送后以微信实际响应为准。";
    }
    detail.append(capability);

    const messages = document.createElement("div");
    messages.className = "service-inbox-messages";
    const entries = Array.isArray(conversation.messages) ? conversation.messages : [];
    if (!entries.length) {
      messages.classList.add("empty");
      messages.textContent = "暂无会话消息";
    }
    entries.forEach((entry, messageIndex) => {
      const item = document.createElement("article");
      item.dataset.messageIndex = String(messageIndex);
      const fromStaff = ["operator", "staff", "agent", "客服"].includes(String(entry.role || entry.direction || "").toLowerCase());
      const isJumpTarget = conversation.id === serviceInboxJumpConversationId && messageIndex === serviceInboxJumpMessageIndex;
      item.className = "service-inbox-message " + (fromStaff ? "staff" : "customer") + (isJumpTarget ? " jump-target" : "");
      const label = document.createElement("span");
      label.textContent = fromStaff ? (entry.author || entry.operator || "客服") : "客户";
      const text = document.createElement("p");
      text.textContent = entry.text || entry.content || "";
      const time = document.createElement("time");
      time.textContent = inboxMessageDate(entry);
      item.append(label, text, time);
      messages.append(item);
      if (isJumpTarget) {
        requestAnimationFrame(() => item.scrollIntoView({behavior: "smooth", block: "center"}));
        serviceInboxJumpConversationId = "";
        serviceInboxJumpMessageIndex = null;
      }
    });
    detail.append(messages);

    const scheduledSection = document.createElement("section");
    scheduledSection.className = "service-inbox-scheduled-messages";
    const scheduledHeading = document.createElement("div");
    scheduledHeading.className = "service-inbox-scheduled-heading";
    const scheduledTitle = document.createElement("h3");
    scheduledTitle.textContent = "预约发送";
    const scheduledCount = document.createElement("span");
    scheduledCount.textContent = (scheduledItems.length || 0) + " 条计划";
    scheduledHeading.append(scheduledTitle, scheduledCount);

    const scheduledForm = document.createElement("form");
    scheduledForm.className = "service-inbox-scheduled-form";
    scheduledForm.dataset.conversationId = conversation.id;
    const activeEditor = serviceInboxScheduledEditor?.conversationId === conversation.id
      ? serviceInboxScheduledEditor : null;
    const scheduledLabel = document.createElement("label");
    scheduledLabel.htmlFor = "service-inbox-scheduled-text";
    scheduledLabel.textContent = activeEditor?.messageId ? "编辑预约消息" : "消息内容（单条不超过 2048 字节）";
    const scheduledText = document.createElement("textarea");
    scheduledText.id = "service-inbox-scheduled-text";
    scheduledText.rows = 2;
    scheduledText.maxLength = 2048;
    scheduledText.required = true;
    scheduledText.placeholder = "输入要发送给该会话的内容";
    scheduledText.value = activeEditor?.text || "";
    const scheduledAtLabel = document.createElement("label");
    scheduledAtLabel.htmlFor = "service-inbox-scheduled-at";
    scheduledAtLabel.textContent = "发送时间";
    const scheduledAt = document.createElement("input");
    scheduledAt.id = "service-inbox-scheduled-at";
    scheduledAt.type = "datetime-local";
    scheduledAt.required = true;
    const localDateTime = (date) => {
      const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
      return local.toISOString().slice(0, 16);
    };
    scheduledAt.min = localDateTime(new Date());
    scheduledAt.value = activeEditor?.scheduledAt || localDateTime(new Date(Date.now() + 5 * 60000));
    const scheduledActions = document.createElement("div");
    scheduledActions.className = "service-inbox-scheduled-actions";
    const scheduledSave = document.createElement("button");
    scheduledSave.type = "submit";
    scheduledSave.className = "primary";
    scheduledSave.textContent = activeEditor?.messageId ? "保存修改" : "创建预约";
    const scheduledCancelEdit = document.createElement("button");
    scheduledCancelEdit.type = "button";
    scheduledCancelEdit.className = "secondary";
    scheduledCancelEdit.textContent = "取消编辑";
    scheduledCancelEdit.hidden = !activeEditor?.messageId;
    scheduledActions.append(scheduledSave, scheduledCancelEdit);
    const preserveScheduledEditor = () => {
      serviceInboxScheduledEditor = {
        conversationId: conversation.id,
        messageId: activeEditor?.messageId || "",
        text: scheduledText.value,
        scheduledAt: scheduledAt.value,
      };
    };
    scheduledText.addEventListener("input", preserveScheduledEditor);
    scheduledAt.addEventListener("input", preserveScheduledEditor);
    scheduledText.addEventListener("input", () => {
      scheduledText.setCustomValidity(new TextEncoder().encode(scheduledText.value).length > 2048
        ? "消息内容不能超过 2048 个 UTF-8 字节，请缩短后重试。" : "");
    });
    scheduledCancelEdit.addEventListener("click", () => {
      serviceInboxScheduledEditor = null;
      serviceInboxDetailSignature = "";
      loadServiceInboxDetail().catch(showError);
    });
    scheduledForm.append(scheduledLabel, scheduledText, scheduledAtLabel, scheduledAt, scheduledActions);
    scheduledForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = scheduledText.value.trim();
      if (!text || !scheduledForm.reportValidity()) return;
      if (new TextEncoder().encode(text).length > 2048) {
        scheduledText.setCustomValidity("消息内容不能超过 2048 个 UTF-8 字节，请缩短后重试。");
        scheduledText.reportValidity();
        return;
      }
      scheduledSave.disabled = true;
      try {
        const editingId = activeEditor?.messageId;
        const base = "/api/service-inbox/" + encodeURIComponent(conversation.id) + "/scheduled-messages";
        const result = await api(editingId ? base + "/" + encodeURIComponent(editingId) : base, {
          method: editingId ? "PUT" : "POST",
          body: JSON.stringify({text, scheduled_at: new Date(scheduledAt.value).toISOString(), operator: serviceInboxOperator}),
        });
        if (result.success === false) throw new Error(result.detail || "预约消息保存失败。");
        serviceInboxScheduledEditor = null;
        serviceInboxDetailSignature = "";
        await loadServiceInbox();
        toast(editingId ? "预约消息已修改" : "预约消息已创建");
      } catch (error) {
        showError(error);
        scheduledSave.disabled = false;
      }
    });
    if (conversation.status === "active") {
      scheduledSection.append(scheduledForm);
    } else {
      const unavailable = document.createElement("p");
      unavailable.className = "service-inbox-scheduled-unavailable";
      unavailable.textContent = "请先领取待处理咨询，再创建或编辑预约消息。";
      scheduledSection.append(unavailable);
    }

    const scheduledList = document.createElement("div");
    scheduledList.className = "service-inbox-scheduled-list" + (scheduledItems.length ? "" : " empty");
    if (!scheduledItems.length) scheduledList.textContent = "暂无预约消息。";
    const scheduledStates = {
      scheduled: "待发送", pending: "待发送", sending: "发送中", sent: "已发送",
      failed: "发送失败", cancelled: "已取消", canceled: "已取消",
    };
    for (const item of scheduledItems) {
      const card = document.createElement("article");
      card.className = "service-inbox-scheduled-card";
      const cardHeading = document.createElement("div");
      cardHeading.className = "service-inbox-scheduled-card-heading";
      const state = document.createElement("span");
      state.className = "service-inbox-scheduled-state " + (item.status || "scheduled");
      state.textContent = scheduledStates[item.status] || item.status || "待发送";
      const time = document.createElement("time");
      time.textContent = scheduledMessageDateText(item.scheduled_at || item.send_at);
      cardHeading.append(state, time);
      const content = document.createElement("p");
      content.className = "service-inbox-scheduled-content";
      content.textContent = item.text || item.content || "";
      card.append(cardHeading, content);
      const resultText = item.error || item.result?.error || item.result?.detail || item.result_message;
      if (resultText) {
        const result = document.createElement("p");
        result.className = "service-inbox-scheduled-result" + (item.status === "failed" ? " failed" : "");
        result.textContent = item.status === "failed" ? "发送失败：" + resultText : resultText;
        card.append(result);
      } else if (item.status === "sent") {
        const result = document.createElement("p");
        result.className = "service-inbox-scheduled-result success";
        result.textContent = "微信客服消息已发送" + (item.result?.sent_at ? "（" + scheduledMessageDateText(item.result.sent_at) + "）" : "。");
        card.append(result);
      }
      if (item.status === "scheduled" || item.status === "pending") {
        const cardActions = document.createElement("div");
        cardActions.className = "service-inbox-scheduled-card-actions";
        const edit = document.createElement("button");
        edit.type = "button";
        edit.className = "secondary";
        edit.textContent = "编辑";
        edit.addEventListener("click", () => {
          serviceInboxScheduledEditor = {
            conversationId: conversation.id,
            messageId: item.id,
            text: item.text || item.content || "",
            scheduledAt: localDateTime(scheduledMessageDate(item.scheduled_at || item.send_at) || new Date()),
          };
          serviceInboxDetailSignature = "";
          loadServiceInboxDetail().catch(showError);
        });
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "secondary";
        cancel.textContent = "取消预约";
        cancel.addEventListener("click", async () => {
          cancel.disabled = true;
          try {
            const result = await api("/api/service-inbox/" + encodeURIComponent(conversation.id)
              + "/scheduled-messages/" + encodeURIComponent(item.id), {method: "DELETE"});
            if (result.success === false) throw new Error(result.detail || "预约消息取消失败。");
            serviceInboxScheduledEditor = null;
            serviceInboxDetailSignature = "";
            await loadServiceInbox();
            toast("预约消息已取消");
          } catch (error) {
            showError(error);
            cancel.disabled = false;
          }
        });
        if (conversation.status === "active") cardActions.append(edit);
        cardActions.append(cancel);
        card.append(cardActions);
      }
      scheduledList.append(card);
    }
    scheduledSection.prepend(scheduledHeading);
    scheduledSection.append(scheduledList);
    detail.append(scheduledSection);

    if (conversation.status === "active" || draft) {
      const form = document.createElement("form");
      form.className = "service-inbox-reply-form";
      form.dataset.conversationId = conversation.id;
      form.dataset.operator = serviceInboxOperator;
      const label = document.createElement("label");
      label.htmlFor = "service-inbox-reply-input";
      label.textContent = "回复客户（单条不超过 2048 字节）";
      const input = document.createElement("textarea");
      input.id = "service-inbox-reply-input";
      input.name = "text";
      input.rows = 3;
      input.maxLength = 2048;
      input.required = true;
      input.placeholder = "输入要发送给客户的内容";
      input.value = previousText;
      const replyIdentity = {
        conversationId: String(conversation.id),
        operator: serviceInboxOperator,
        selectionGeneration: serviceInboxSelectionGeneration,
      };
      let pendingReplyConfirmation = null;
      const confirmation = document.createElement("section");
      confirmation.className = "service-inbox-reply-confirmation";
      confirmation.hidden = true;
      confirmation.setAttribute("aria-label", "发送前确认");
      const confirmationHeading = document.createElement("strong");
      confirmationHeading.textContent = "请确认发送内容";
      const confirmationTarget = document.createElement("p");
      confirmationTarget.className = "service-inbox-reply-confirmation-target";
      const confirmationText = document.createElement("pre");
      confirmationText.className = "service-inbox-reply-confirmation-text";
      const confirmationActions = document.createElement("div");
      confirmationActions.className = "service-inbox-reply-confirmation-actions";
      const cancelConfirmation = document.createElement("button");
      cancelConfirmation.type = "button";
      cancelConfirmation.className = "secondary";
      cancelConfirmation.textContent = "取消，不发送";
      const confirmSend = document.createElement("button");
      confirmSend.type = "button";
      confirmSend.className = "primary";
      confirmSend.textContent = "确认发送";
      confirmationActions.append(cancelConfirmation, confirmSend);
      confirmation.append(confirmationHeading, confirmationTarget, confirmationText, confirmationActions);
      const dismissReplyConfirmation = () => {
        pendingReplyConfirmation = null;
        confirmation.hidden = true;
        send.disabled = !canSend;
      };
      const replyConfirmationIsCurrent = (snapshot) => form.isConnected
        && detail.contains(form)
        && form.dataset.conversationId === snapshot.conversationId
        && form.dataset.operator === snapshot.operator
        && String(serviceInboxSelectedId) === snapshot.conversationId
        && serviceInboxOperator === snapshot.operator
        && serviceInboxSelectionGeneration === snapshot.selectionGeneration;
      const draftControls = document.createElement("div");
      draftControls.className = "service-inbox-draft-controls";
      const draftStatus = document.createElement("span");
      draftStatus.id = "service-inbox-draft-status";
      draftStatus.setAttribute("role", "status");
      draftStatus.setAttribute("aria-live", "polite");
      draftStatus.textContent = draft ? "已保存" : "暂无草稿";
      const clearDraft = document.createElement("button");
      clearDraft.id = "service-inbox-draft-clear";
      clearDraft.type = "button";
      clearDraft.className = "secondary";
      clearDraft.textContent = "清除草稿";
      clearDraft.addEventListener("click", async () => {
        dismissReplyConfirmation();
        clearDraft.disabled = true;
        input.disabled = true;
        try {
          await clearServiceInboxDraft(serviceInboxOperator, conversation.id);
          input.value = "";
          input.setSelectionRange(0, 0);
          draftStatus.textContent = "草稿已清除";
          serviceInboxDetailSignature = "";
        } catch (error) {
          showError(error);
          scheduleServiceInboxDraftSave(serviceInboxOperator, conversation.id, input);
        } finally {
          clearDraft.disabled = false;
          input.disabled = false;
        }
      });
      draftControls.append(draftStatus, clearDraft);
      const saveDraftPosition = () => scheduleServiceInboxDraftSave(serviceInboxOperator, conversation.id, input);
      const validateReplyLength = () => {
        const byteLength = new TextEncoder().encode(input.value).length;
        input.setCustomValidity(byteLength > 2048
          ? "回复内容不能超过 2048 个 UTF-8 字节，请缩短后重试。"
          : "");
      };
      input.addEventListener("input", () => {
        if (pendingReplyConfirmation) dismissReplyConfirmation();
        validateReplyLength();
        saveDraftPosition();
      });
      input.addEventListener("select", saveDraftPosition);
      input.addEventListener("keyup", saveDraftPosition);
      input.addEventListener("pointerup", saveDraftPosition);
      validateReplyLength();
      const snippetPicker = document.createElement("div");
      snippetPicker.className = "service-inbox-snippet-picker";
      snippetPicker.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229
          && event.target instanceof HTMLInputElement
          && (event.target.type === "text" || event.target.type === "search")) {
          event.preventDefault();
        }
      });
      const pickerFilters = document.createElement("div");
      pickerFilters.className = "service-inbox-snippet-filters";
      const categorySelect = document.createElement("select");
      categorySelect.id = "service-inbox-reply-category";
      categorySelect.setAttribute("aria-label", "按分类筛选常用回复");
      const allCategories = document.createElement("option");
      allCategories.value = "";
      allCategories.textContent = "全部分类";
      categorySelect.append(allCategories);
      for (const category of serviceReplySnippetCategories) {
        const option = document.createElement("option");
        option.value = category.id;
        option.textContent = category.name;
        categorySelect.append(option);
      }
      categorySelect.value = serviceReplySnippetCategories.some((category) => category.id === previousSnippetCategory)
        ? previousSnippetCategory : "";
      const snippetSearch = document.createElement("input");
      snippetSearch.id = "service-inbox-reply-search";
      snippetSearch.type = "search";
      snippetSearch.maxLength = 120;
      snippetSearch.placeholder = "搜索标题、内容或分类";
      snippetSearch.setAttribute("aria-label", "搜索常用回复标题、内容或分类");
      snippetSearch.value = previousSnippetSearch;
      const refreshSnippets = document.createElement("button");
      refreshSnippets.type = "button";
      refreshSnippets.className = "secondary service-inbox-snippet-refresh";
      refreshSnippets.textContent = "刷新";
      const snippetHeading = document.createElement("h3");
      snippetHeading.className = "service-inbox-snippet-heading";
      snippetHeading.textContent = "常用回复";
      const snippetResults = document.createElement("div");
      snippetResults.className = "service-inbox-snippet-results empty";
      snippetResults.setAttribute("aria-live", "polite");
      const snippetFill = document.createElement("div");
      snippetFill.className = "service-inbox-snippet-fill";
      snippetFill.hidden = true;
      snippetFill.setAttribute("aria-live", "polite");
      const getSnippetPlaceholders = (content) => Array.from(new Set(
        Array.from(content.matchAll(/\{\{\s*([A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff -]{0,39}?)\s*\}\}/g),
          (match) => match[1].trim()),
      ));
      const fillSnippetTemplate = (content, values) => content.replace(
        /\{\{\s*([A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff -]{0,39}?)\s*\}\}/g,
        (placeholder, name) => values.get(name.trim())?.trim() || placeholder,
      );
      const insertSnippetContent = (content) => {
        const start = input.selectionStart ?? input.value.length;
        const end = input.selectionEnd ?? start;
        input.setRangeText(content, start, end, "end");
        input.focus();
        input.dispatchEvent(new Event("input", {bubbles: true}));
      };
      const showSnippetVariables = (snippet, names) => {
        const heading = document.createElement("strong");
        heading.textContent = "填写话术变量";
        const fields = document.createElement("div");
        fields.className = "service-inbox-snippet-fields";
        const values = new Map();
        const previewHeading = document.createElement("strong");
        previewHeading.textContent = "填写预览";
        const preview = document.createElement("p");
        preview.className = "service-inbox-snippet-preview";
        preview.setAttribute("aria-label", "填写后的话术预览");
        const missingHint = document.createElement("small");
        missingHint.className = "service-inbox-snippet-missing";
        const fill = document.createElement("button");
        fill.type = "button";
        fill.className = "primary";
        fill.textContent = "填入草稿";
        fill.disabled = true;
        const controls = new Map();
        for (const name of names) {
          const label = document.createElement("label");
          label.className = "service-inbox-snippet-field";
          label.textContent = name;
          const control = document.createElement("input");
          control.type = "text";
          control.maxLength = 120;
          control.setAttribute("aria-label", name);
          label.append(control);
          fields.append(label);
          controls.set(name, control);
        }
        const renderPreview = () => {
          for (const [name, control] of controls) values.set(name, control.value.trim());
          const missing = names.filter((name) => !values.get(name));
          preview.textContent = fillSnippetTemplate(snippet.content, values);
          missingHint.textContent = missing.length ? "请补齐：" + missing.join("、") : "变量已填写，请检查预览。";
          fill.disabled = missing.length > 0;
          return {missing};
        };
        for (const control of controls.values()) control.addEventListener("input", renderPreview);
        fill.addEventListener("click", () => {
          const {missing} = renderPreview();
          if (missing.length) return;
          insertSnippetContent(fillSnippetTemplate(snippet.content, values));
          snippetFill.replaceChildren();
          snippetFill.hidden = true;
        });
        snippetFill.replaceChildren(heading, fields, previewHeading, preview, missingHint, fill);
        snippetFill.hidden = false;
        renderPreview();
        controls.values().next().value?.focus();
      };
      const renderSnippetResults = () => {
        const query = snippetSearch.value.trim().toLocaleLowerCase();
        const categoryId = categorySelect.value;
        const matching = serviceReplySnippets.filter((snippet) => {
          const matchesCategory = !categoryId || snippet.category_id === categoryId;
          const categoryName = serviceReplySnippetCategories.find((category) => category.id === snippet.category_id)?.name || "未分类";
          const matchesQuery = !query || (snippet.title + "\n" + snippet.content + "\n" + categoryName).toLocaleLowerCase().includes(query);
          return matchesCategory && matchesQuery;
        });
        snippetResults.replaceChildren();
        snippetResults.classList.toggle("empty", matching.length === 0);
        if (!matching.length) {
          snippetResults.textContent = serviceReplySnippetsError || (serviceReplySnippetsLoaded
            ? "暂无符合条件的常用回复。"
            : "正在加载常用回复…");
          return;
        }
        for (const snippet of matching) {
          const insert = document.createElement("button");
          insert.type = "button";
          insert.className = "service-inbox-snippet-option";
          const placeholders = getSnippetPlaceholders(snippet.content);
          insert.setAttribute("aria-label", (placeholders.length ? "填写常用回复：" : "插入常用回复：") + snippet.title);
          const title = document.createElement("strong");
          title.textContent = snippet.title;
          const category = document.createElement("small");
          category.textContent = serviceReplySnippetCategories.find((item) => item.id === snippet.category_id)?.name || "未分类";
          const content = document.createElement("span");
          content.textContent = snippet.content;
          insert.append(title, category, content);
          insert.addEventListener("click", () => {
            if (placeholders.length) {
              showSnippetVariables(snippet, placeholders);
              return;
            }
            snippetFill.replaceChildren();
            snippetFill.hidden = true;
            insertSnippetContent(snippet.content);
          });
          snippetResults.append(insert);
        }
      };
      categorySelect.addEventListener("change", renderSnippetResults);
      snippetSearch.addEventListener("input", renderSnippetResults);
      refreshSnippets.addEventListener("click", async () => {
        refreshSnippets.disabled = true;
        try {
          await loadServiceReplySnippets();
          serviceInboxDetailSignature = "";
          await loadServiceInboxDetail();
        } catch (error) {
          serviceReplySnippetsError = error.message;
          renderSnippetResults();
          showError(error);
        } finally {
          refreshSnippets.disabled = false;
        }
      });
      pickerFilters.append(categorySelect, snippetSearch, refreshSnippets);
      snippetPicker.append(snippetHeading, pickerFilters, snippetResults, snippetFill);
      renderSnippetResults();
      const send = document.createElement("button");
      send.type = "submit";
      send.className = "primary";
      send.textContent = "发送回复";
      const canSend = conversation.status === "active" && replyState.available;
      send.disabled = !canSend;
      if (!canSend) {
        send.title = conversation.status !== "active"
          ? "请先领取接待，再发送回复。"
          : replyState.reason || capability.textContent;
      }
      form.append(label, snippetPicker, draftControls, input, send, confirmation);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const text = input.value.trim();
        if (!text || !canSend || pendingReplyConfirmation) return;
        if (!replyConfirmationIsCurrent(replyIdentity)) {
          showError(new Error("当前会话已切换，请重新检查发送目标。"));
          return;
        }
        pendingReplyConfirmation = {...replyIdentity, text};
        const displayName = conversation.display_name || conversation.nickname || "微信用户";
        const customerId = conversation.follower_id || conversation.customer_id || "会话 " + conversation.id;
        confirmationTarget.textContent = "目标会话：" + displayName + "（" + customerId + "）";
        confirmationText.textContent = text;
        confirmation.hidden = false;
        send.disabled = true;
      });
      cancelConfirmation.addEventListener("click", () => {
        dismissReplyConfirmation();
      });
      confirmSend.addEventListener("click", async () => {
        const snapshot = pendingReplyConfirmation;
        if (!snapshot) return;
        if (!replyConfirmationIsCurrent(snapshot)) {
          dismissReplyConfirmation();
          showError(new Error("当前会话或接待人员已变更，请重新检查发送目标。"));
          return;
        }
        confirmSend.disabled = true;
        cancelConfirmation.disabled = true;
        clearDraft.disabled = true;
        input.disabled = true;
        try {
          await flushServiceInboxDraftSave(snapshot.operator, snapshot.conversationId);
          if (!replyConfirmationIsCurrent(snapshot)) {
            throw new Error("当前会话或接待人员已变更，未发送消息。请重新检查发送目标。");
          }
          const result = await api("/api/service-inbox/" + encodeURIComponent(snapshot.conversationId) + "/reply", {
            method: "POST", body: JSON.stringify({text: snapshot.text, operator: snapshot.operator}),
          });
          if (result.sent === false || result.success === false) {
            throw new Error(result.detail || result.reason || "微信客服消息未发送。");
          }
          await clearServiceInboxDraft(snapshot.operator, snapshot.conversationId);
          input.value = "";
          serviceInboxDetailSignature = "";
          await loadServiceInbox();
          toast("微信客服消息已发送");
        } catch (error) {
          showError(error);
          pendingReplyConfirmation = null;
          confirmation.hidden = true;
          input.disabled = false;
          clearDraft.disabled = false;
          cancelConfirmation.disabled = false;
          confirmSend.disabled = false;
          send.disabled = !canSend;
          serviceInboxDetailSignature = "";
          try {
            await loadServiceInboxDetail();
          } catch (refreshError) {
            showError(refreshError);
          }
        }
      });
      detail.append(form);
      if (restoreFocus) {
        input.focus();
      }
      if (Number.isInteger(selectionStart) && Number.isInteger(selectionEnd)) {
        input.setSelectionRange(selectionStart, selectionEnd);
      }
    }
    serviceInboxDetailSignature = signature;
  };
  const loadServiceInboxDetail = async () => {
    if (!serviceInboxSelectedId) return;
    const conversationId = serviceInboxSelectedId;
    const operator = serviceInboxOperator;
    const result = await api("/api/service-inbox/" + encodeURIComponent(conversationId));
    if (conversationId !== serviceInboxSelectedId || operator !== serviceInboxOperator) return;
    const draftResult = await api(serviceInboxDraftUrl(conversationId, operator));
    if (conversationId !== serviceInboxSelectedId || operator !== serviceInboxOperator) return;
    const scheduledResult = await api("/api/service-inbox/" + encodeURIComponent(conversationId) + "/scheduled-messages");
    if (conversationId !== serviceInboxSelectedId || operator !== serviceInboxOperator) return;
    if (result.capability) serviceInboxCapability = result.capability;
    const conversation = result.conversation || result;
    renderServiceInboxDetail(conversation, draftResult.draft, Array.isArray(scheduledResult) ? scheduledResult : scheduledResult.items || []);
  };
  const loadServiceInbox = async () => {
    const operator = serviceInboxOperator;
    const request = ++serviceInboxListRequest;
    const {startDate, endDate} = serviceInboxDateRange();
    const params = new URLSearchParams({
      status: serviceInboxStatus,
      read_status: serviceInboxReadStatus,
      operator,
      sort_by: serviceInboxSort,
    });
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    const unansweredHours = Number(serviceInboxUnansweredHours);
    if (Number.isInteger(unansweredHours) && unansweredHours >= 1) {
      params.set("unanswered_over_hours", String(unansweredHours));
    }
    serviceInboxLabelFilter.forEach((labelId) => params.append("label_id", labelId));
    if (serviceInboxHasDraft) params.set("has_draft", "true");
    const result = await api("/api/service-inbox?" + params.toString());
    if (operator !== serviceInboxOperator || request !== serviceInboxListRequest) return;
    serviceInboxCapability = result.capability || serviceInboxCapability;
    const conversations = Array.isArray(result) ? result : result.conversations || [];
    serviceInboxCurrentCount = conversations.length;
    serviceInboxUnreadCount = Number(result.unread_count) || 0;
    serviceInboxPinnedConversations = Array.isArray(result.pinned_conversations)
      ? result.pinned_conversations
      : conversations.filter((conversation) => conversation.pinned);
    serviceInboxConversations = conversations.filter((conversation) => !conversation.pinned);
    const visiblePinned = serviceInboxPinnedConversations.filter((conversation) => (
      serviceInboxReadStatus === "all"
      || Boolean(conversation.unread) === (serviceInboxReadStatus === "unread")
    ));
    const visibleConversations = [...visiblePinned, ...serviceInboxConversations];
    const selectedIsDeepLink = serviceInboxJumpConversationId
      && serviceInboxSelectedId === serviceInboxJumpConversationId;
    if (!visibleConversations.some((item) => item.id === serviceInboxSelectedId) && !selectedIsDeepLink) {
      const nextConversationId = visiblePinned[0]?.id || serviceInboxConversations[0]?.id || "";
      if (!await selectServiceInboxConversation(nextConversationId)) return;
      if (operator !== serviceInboxOperator || request !== serviceInboxListRequest) return;
    }
    renderServiceInboxList();
    if (serviceInboxSelectedId) {
      await loadServiceInboxDetail();
    } else {
      const detail = $("service-inbox-detail");
      detail.classList.add("empty");
      detail.textContent = "选择一条咨询查看会话内容。";
      serviceInboxDetailSignature = "";
    }
  };
  serviceInboxOperatorInput.addEventListener("change", async () => {
    const operator = serviceInboxOperatorInput.value.trim() || "控制台客服";
    serviceInboxOperatorInput.value = operator;
    const change = ++serviceInboxOperatorChange;
    if (operator === serviceInboxOperator) {
      serviceInboxOperatorSwitchControlStates?.forEach(([control, wasDisabled]) => {
        if (control.isConnected) control.disabled = wasDisabled;
      });
      serviceInboxOperatorSwitchControlStates = null;
      return;
    }
    serviceInboxTodoRequestId++;
    serviceInboxSelectionGeneration++;
    const previousOperator = serviceInboxOperator;
    if (!serviceInboxOperatorSwitchControlStates) {
      const replyForm = $("service-inbox-reply-input")?.closest(".service-inbox-reply-form");
      serviceInboxOperatorSwitchControlStates = Array.from(replyForm?.querySelectorAll("button, input, select, textarea") || [])
        .map((control) => [control, control.disabled]);
      serviceInboxOperatorSwitchControlStates.forEach(([control]) => { control.disabled = true; });
    }
    try {
      await flushServiceInboxDraftSaves(previousOperator);
      if (change !== serviceInboxOperatorChange) return;
      serviceInboxOperator = operator;
      localStorage.setItem(serviceInboxOperatorStorageKey, operator);
      serviceInboxSelectedId = localStorage.getItem(serviceInboxSelectionStorageKey(operator)) || "";
      serviceInboxDrafts = [];
      serviceInboxConversations = [];
      serviceInboxPinnedConversations = [];
      serviceInboxUnreadCount = 0;
      serviceInboxCurrentCount = 0;
      serviceInboxDetailSignature = "";
      serviceInboxListRequest++;
      serviceInboxDraftListRequest++;
      renderServiceInboxDraftList();
      renderServiceInboxList();
      const detail = $("service-inbox-detail");
      detail.replaceChildren();
      detail.classList.add("empty");
      detail.textContent = "选择一条咨询查看会话内容。";
      serviceInboxOperatorSwitchControlStates = null;
      await Promise.all([loadServiceInboxDrafts(), loadServiceInbox()]);
    } catch (error) {
      if (change !== serviceInboxOperatorChange) return;
      serviceInboxOperatorSwitchControlStates?.forEach(([control, wasDisabled]) => {
        if (control.isConnected) control.disabled = wasDisabled;
      });
      serviceInboxOperatorSwitchControlStates = null;
      serviceInboxOperatorInput.value = serviceInboxOperator;
      showError(error);
    }
  });
  const resolveServiceInboxDeepLink = async () => {
    if (!serviceInboxJumpConversationId) return;
    try {
      const result = await api("/api/service-inbox/" + encodeURIComponent(serviceInboxJumpConversationId));
      const conversation = result.conversation || result;
      if (!["pending", "active", "closed"].includes(conversation.status)) throw new Error("无法识别该会话的接待状态。");
      if (!await selectServiceInboxConversation(conversation.id)) return;
      serviceInboxLabelFilter = [];
      Array.from($("service-inbox-label-filter").options).forEach((option) => { option.selected = false; });
      setServiceInboxStatus(conversation.status);
      serviceInboxDetailSignature = "";
    } catch (error) {
      serviceInboxJumpConversationId = "";
      serviceInboxJumpMessageIndex = null;
      toast("无法打开搜索结果对应的会话：" + error.message);
    }
  };
  const loadServiceFollowUps = async () => {
    const params = new URLSearchParams({follow_up_due: serviceFollowUpDue});
    if (serviceFollowUpStatus) params.set("follow_up_status", serviceFollowUpStatus);
    const result = await api("/api/service-inbox?" + params.toString());
    const conversations = Array.isArray(result) ? result : result.conversations || [];
    renderServiceFollowUpList(conversations);
  };
  const updateServiceInbox = async (conversationId, action, button, successText) => {
    button.disabled = true;
    try {
      const result = await api("/api/service-inbox/" + encodeURIComponent(conversationId) + "/" + action, {
        method: "POST", body: JSON.stringify({}),
      });
      if (result.success === false) throw new Error(result.detail || "接待状态更新失败。");
      serviceInboxDetailSignature = "";
      await loadServiceInbox();
      toast(successText);
    } catch (error) {
      showError(error);
      button.disabled = false;
    }
  };
  document.querySelectorAll(".service-inbox-filter").forEach((button) => button.addEventListener("click", () => {
    setServiceInboxStatus(button.dataset.inboxStatus);
    clearServiceInboxSelectedId();
    serviceInboxDetailSignature = "";
    loadServiceInbox().catch(showError);
  }));
  const applyServiceInboxDateFilter = () => {
    try {
      serviceInboxDateRange();
    } catch (error) {
      showError(error);
      return;
    }
    clearServiceInboxSelectedId();
    serviceInboxDetailSignature = "";
    loadServiceInbox().catch(showError);
  };
  serviceInboxStartDateInput.addEventListener("change", applyServiceInboxDateFilter);
  serviceInboxEndDateInput.addEventListener("change", applyServiceInboxDateFilter);
  $("service-inbox-clear-dates").addEventListener("click", () => {
    serviceInboxStartDateInput.value = "";
    serviceInboxEndDateInput.value = "";
    serviceInboxStartDateInput.setCustomValidity("");
    serviceInboxEndDateInput.setCustomValidity("");
    clearServiceInboxSelectedId();
    serviceInboxDetailSignature = "";
    loadServiceInbox().catch(showError);
  });
  const downloadServiceInboxCsv = async (button) => {
    const {startDate, endDate} = serviceInboxDateRange();
    const params = new URLSearchParams({status: serviceInboxStatus});
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    button.disabled = true;
    try {
      const response = await fetch("/api/service-inbox/export.csv?" + params.toString(), {headers: authHeaders()});
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        if (response.status === 404) {
          throw new Error(startDate || endDate
            ? "当前接待状态和创建日期范围内没有可导出的会话。"
            : "当前接待状态下没有可导出的会话。");
        }
        throw new Error(error.detail || "咨询收件箱 CSV 导出失败。");
      }
      const file = new Blob([await response.blob()], {type: "text/csv;charset=utf-8"});
      const url = URL.createObjectURL(file);
      const link = document.createElement("a");
      link.href = url;
      link.download = "service-inbox.csv";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } finally {
      button.disabled = false;
    }
  };
  $("service-inbox-export-csv").addEventListener("click", (event) => {
    downloadServiceInboxCsv(event.currentTarget).catch(showError);
  });
  document.querySelectorAll(".service-inbox-read-filter").forEach((button) => button.addEventListener("click", () => {
    setServiceInboxReadStatus(button.dataset.readStatus);
    clearServiceInboxSelectedId();
    serviceInboxDetailSignature = "";
    loadServiceInbox().catch(showError);
  }));
  document.querySelectorAll(".service-followup-filter").forEach((button) => button.addEventListener("click", () => {
    if (button.hasAttribute("data-followup-status")) {
      serviceFollowUpStatus = button.dataset.followupStatus;
      document.querySelectorAll("[data-followup-status]").forEach((filter) => {
        const selected = filter === button;
        filter.classList.toggle("active", selected);
        filter.setAttribute("aria-pressed", String(selected));
      });
      loadServiceFollowUps().catch(showError);
    }
  }));
  document.querySelectorAll("[data-followup-due]").forEach((button) => button.addEventListener("click", () => {
    serviceFollowUpDue = button.dataset.followupDue;
    document.querySelectorAll("[data-followup-due]").forEach((filter) => {
      const selected = filter === button;
      filter.classList.toggle("active", selected);
      filter.setAttribute("aria-pressed", String(selected));
    });
    loadServiceFollowUps().catch(showError);
  }));
  $("service-inbox-refresh").addEventListener("click", () => {
    (async () => {
      await loadServiceInboxLabels();
      await Promise.all([loadServiceInbox(), loadServiceFollowUps()]);
    })().catch(showError);
  });
  $("service-inbox-sort").addEventListener("change", (event) => {
    serviceInboxSort = event.target.value === "unanswered" ? "unanswered" : "activity";
    loadServiceInbox().catch(showError);
  });
  $("service-inbox-unanswered-hours").addEventListener("change", (event) => {
    serviceInboxUnansweredHours = event.target.value;
    loadServiceInbox().catch(showError);
  });
  $("service-inbox-label-filter").addEventListener("change", (event) => {
    serviceInboxLabelFilter = Array.from(event.target.selectedOptions, (option) => option.value);
    clearServiceInboxSelectedId();
    serviceInboxDetailSignature = "";
    loadServiceInbox().catch(showError);
  });
  $("service-inbox-label-manage-toggle").addEventListener("click", (event) => {
    const manager = $("service-inbox-label-manager");
    manager.hidden = !manager.hidden;
    event.currentTarget.setAttribute("aria-expanded", String(!manager.hidden));
  });
  $("service-inbox-label-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = $("service-inbox-label-name").value.trim();
    if (!name) return;
    const save = $("service-inbox-label-save");
    save.disabled = true;
    try {
      const labelId = serviceInboxEditingLabelId;
      await api(labelId ? "/api/conversation-labels/" + encodeURIComponent(labelId) : "/api/conversation-labels", {
        method: labelId ? "PUT" : "POST",
        body: JSON.stringify({name, color: $("service-inbox-label-color").value}),
      });
      resetServiceInboxLabelForm();
      await loadServiceInboxLabels();
      await loadServiceInbox();
      toast(labelId ? "标签已更新" : "标签已创建");
    } catch (error) {
      showError(error);
    } finally {
      save.disabled = false;
    }
  });
  $("service-inbox-label-cancel").addEventListener("click", resetServiceInboxLabelForm);
  let broadcastUsers = [];
  let broadcastJobs = [];
  let broadcastEditingId = "";
  let broadcastPreviewed = false;
  const shanghaiDate = (seconds) => {
    const date = new Date(Number(seconds) * 1000);
    if (!Number.isFinite(date.getTime())) return "时间未知";
    const parts = new Intl.DateTimeFormat("zh-CN", {
      timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(date);
    const part = (type) => parts.find((item) => item.type === type)?.value || "";
    return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
  };
  const shanghaiInputDate = (seconds) => shanghaiDate(seconds).replace(" ", "T");
  const setBroadcastDefaultTime = () => {
    const minimum = Math.ceil(Date.now() / 60000) * 60;
    $("broadcast-send-at").min = shanghaiInputDate(minimum);
    $("broadcast-send-at").value = shanghaiInputDate(minimum + 3600);
  };
  const selectedBroadcastIds = () => new Set(
    Array.from(document.querySelectorAll("#broadcast-users input:checked"), (input) => input.value),
  );
  const updateBroadcastRecipientCount = () => {
    const selected = selectedBroadcastIds().size;
    const sendable = broadcastUsers.filter((user) => user.can_send).length;
    $("broadcast-user-count").textContent = `${broadcastUsers.length} 位联系人 · ${sendable} 位当前可发送 · 已选 ${selected} 位`;
  };
  const renderBroadcastUsers = (selectedIds = selectedBroadcastIds()) => {
    const container = $("broadcast-users");
    container.replaceChildren();
    if (!broadcastUsers.length) {
      container.classList.add("empty");
      container.textContent = "暂无可选微信用户。用户先向公众号发送消息后，会出现在这里。";
      updateBroadcastRecipientCount();
      return;
    }
    container.classList.remove("empty");
    for (const user of broadcastUsers) {
      const row = document.createElement("label");
      row.className = "broadcast-user" + (user.can_send ? "" : " unavailable");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = user.id;
      checkbox.checked = selectedIds.has(user.id);
      checkbox.disabled = !user.can_send && !checkbox.checked;
      checkbox.addEventListener("change", () => {
        updateBroadcastRecipientCount();
        if (broadcastPreviewed) $("broadcast-preview").textContent = "目标用户已修改，请重新预览通知。";
      });
      const identity = document.createElement("span");
      identity.className = "broadcast-user-identity";
      const name = document.createElement("strong");
      name.textContent = user.name || user.id;
      const info = document.createElement("small");
      info.textContent = user.can_send
        ? `最近联系：${shanghaiDate(Date.parse(user.last_customer_message_at) / 1000)}`
        : (user.reason || "当前不在可发送时间窗口内");
      identity.append(name, info);
      row.append(checkbox, identity);
      container.append(row);
    }
    updateBroadcastRecipientCount();
  };
  const broadcastPayload = () => {
    const selected = selectedBroadcastIds();
    return {
      title: $("broadcast-title").value.trim(),
      content: $("broadcast-content").value.trim(),
      send_at: $("broadcast-send-at").value,
      recipients: broadcastUsers.filter((user) => selected.has(user.id)).map((user) => ({id: user.id, name: user.name || user.id})),
    };
  };
  const setBroadcastStatus = (text, error = false) => {
    const status = $("broadcast-status");
    status.textContent = text;
    status.classList.toggle("broadcast-error", error);
  };
  const clearBroadcastEditor = () => {
    broadcastEditingId = "";
    broadcastPreviewed = false;
    $("broadcast-form").reset();
    $("broadcast-editor-title").textContent = "编写通知";
    $("broadcast-save-button").textContent = "创建预约";
    $("broadcast-edit-cancel").hidden = true;
    $("broadcast-preview").classList.add("empty");
    $("broadcast-preview").textContent = "预览会显示通知内容、接收人数和发送时间。";
    renderBroadcastUsers(new Set());
    setBroadcastDefaultTime();
  };
  const renderBroadcastJobs = () => {
    const container = $("broadcast-list");
    container.replaceChildren();
    const pending = broadcastJobs.filter((job) => job.status === "scheduled").length;
    setBroadcastStatus(`${pending} 条待发送 · 共 ${broadcastJobs.length} 条记录`);
    if (!broadcastJobs.length) {
      container.classList.add("empty");
      container.textContent = "暂无预约通知。";
      return;
    }
    container.classList.remove("empty");
    for (const job of [...broadcastJobs].reverse()) {
      const card = document.createElement("article");
      card.className = "broadcast-card";
      const heading = document.createElement("div");
      heading.className = "broadcast-card-heading";
      const title = document.createElement("strong");
      title.textContent = job.title;
      const state = document.createElement("span");
      state.className = "broadcast-state " + (job.status || "");
      state.textContent = ({scheduled: "待发送", sending: "发送中", sent: "已发送", partial: "部分成功", failed: "发送失败", cancelled: "已取消"})[job.status] || job.status;
      heading.append(title, state);
      const metadata = document.createElement("div");
      metadata.className = "broadcast-card-meta";
      const names = (job.recipients || []).map((recipient) => recipient.name || recipient.id).join("、");
      const resultText = job.status === "scheduled" || job.status === "sending"
        ? `接收用户 ${job.recipients?.length || 0} 位`
        : `发送成功 ${job.sent_count || 0} 位 · 失败 ${job.failed_count || 0} 位`;
      metadata.textContent = `发送时间：${shanghaiDate(job.send_at)}（北京时间） · ${resultText} · ${names}`;
      const content = document.createElement("p");
      content.className = "broadcast-card-content";
      content.textContent = job.content;
      card.append(heading, metadata, content);
      if (job.results?.length) {
        const details = document.createElement("details");
        details.className = "broadcast-results";
        const summary = document.createElement("summary");
        summary.textContent = `查看发送结果（${job.results.length}）`;
        const list = document.createElement("ul");
        for (const result of job.results) {
          const item = document.createElement("li");
          const resultStatus = result.status === "sent" ? "已发送" : "发送失败";
          item.textContent = `${result.name || result.user_id}：${resultStatus}${result.error ? `，${result.error}` : ""}`;
          list.append(item);
        }
        details.append(summary, list);
        card.append(details);
      }
      if (job.status === "scheduled") {
        const actions = document.createElement("div");
        actions.className = "broadcast-card-actions";
        const edit = document.createElement("button");
        edit.type = "button";
        edit.className = "secondary";
        edit.textContent = "编辑";
        edit.addEventListener("click", () => editBroadcastJob(job));
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "secondary";
        cancel.textContent = "取消预约";
        cancel.addEventListener("click", () => cancelBroadcastJob(job).catch(showError));
        actions.append(edit, cancel);
        card.append(actions);
      }
      container.append(card);
    }
  };
  const loadBroadcastScheduler = async () => {
    try {
      const [usersResult, schedulesResult] = await Promise.all([
        api("/api/broadcast-users"), api("/api/broadcast-schedules"),
      ]);
      broadcastUsers = usersResult.users || [];
      broadcastJobs = schedulesResult.schedules || [];
      renderBroadcastUsers();
      renderBroadcastJobs();
    } catch (error) {
      setBroadcastStatus("加载失败", true);
      throw error;
    }
  };
  const editBroadcastJob = (job) => {
    broadcastEditingId = job.id;
    broadcastPreviewed = false;
    $("broadcast-title").value = job.title;
    $("broadcast-content").value = job.content;
    $("broadcast-send-at").value = shanghaiInputDate(job.send_at);
    $("broadcast-send-at").min = shanghaiInputDate(Math.ceil(Date.now() / 60000) * 60);
    $("broadcast-editor-title").textContent = "编辑预约通知";
    $("broadcast-save-button").textContent = "保存修改";
    $("broadcast-edit-cancel").hidden = false;
    $("broadcast-preview").classList.add("empty");
    $("broadcast-preview").textContent = "编辑后请预览并保存修改。";
    renderBroadcastUsers(new Set((job.recipients || []).map((recipient) => recipient.id)));
    $("broadcast-scheduler-panel").scrollIntoView({behavior: "smooth", block: "start"});
  };
  const cancelBroadcastJob = async (job) => {
    if (!window.confirm(`确认取消“${job.title}”预约通知？`)) return;
    await api(`/api/broadcast-schedules/${encodeURIComponent(job.id)}/cancel`, {method: "POST", body: JSON.stringify({})});
    await loadBroadcastScheduler();
    toast("预约通知已取消。");
  };
  $("broadcast-preview-button").addEventListener("click", async () => {
    try {
      const result = await api("/api/broadcast-schedules/preview", {method: "POST", body: JSON.stringify(broadcastPayload())});
      const preview = result.preview;
      const container = $("broadcast-preview");
      container.classList.remove("empty");
      container.textContent = `${preview.title} · ${result.recipient_count} 位接收用户 · ${shanghaiDate(preview.send_at)}（北京时间）\n${preview.content}`;
      broadcastPreviewed = true;
    } catch (error) { showError(error); }
  });
  $("broadcast-select-sendable").addEventListener("click", () => {
    renderBroadcastUsers(new Set(broadcastUsers.filter((user) => user.can_send).map((user) => user.id)));
  });
  $("broadcast-edit-cancel").addEventListener("click", clearBroadcastEditor);
  $("broadcast-refresh").addEventListener("click", () => loadBroadcastScheduler().catch(showError));
  submitForm("broadcast-form", async (_form, element) => {
    const payload = broadcastPayload();
    const endpoint = broadcastEditingId
      ? `/api/broadcast-schedules/${encodeURIComponent(broadcastEditingId)}`
      : "/api/broadcast-schedules";
    await api(endpoint, {method: broadcastEditingId ? "PUT" : "POST", body: JSON.stringify(payload)});
    clearBroadcastEditor();
    await loadBroadcastScheduler();
    toast("预约通知已保存。");
  });
  setBroadcastDefaultTime();
  submitForm("chat-form", async (form) => {
    const text = String(form.get("text") || "");
    if (!text.trim() || $("send").disabled) return;
    $("send").disabled = true;
    try {
      await api("/api/chat", {method: "POST", body: JSON.stringify({text})});
      $("chat-input").value = "";
      await refresh();
    } finally {
      $("send").disabled = false;
      $("chat-input").focus();
    }
  });
  $("chat-input").addEventListener("keydown",(event) => { if(event.key === "Enter" && !event.shiftKey && !event.isComposing && !$("send").disabled){event.preventDefault();$("chat-form").requestSubmit();} });
  submitForm("memory-form",async(form,element)=>{await api("/api/memory",{method:"POST",body:JSON.stringify(Object.fromEntries(form))});element.reset();await refresh();toast("信息已保存");});
  const renderApprovals = (workflows) => {
    const pending = workflows.filter((run) => run.status === "awaiting_approval" && run.steps[0]?.tool === "erase_topic");
    const box = $("approval");
    const signature = pending.map((run) => run.id).join(",");
    if (box.dataset.signature === signature) return;
    box.dataset.signature = signature;
    box.hidden = !pending.length;
    box.replaceChildren();
    for (const run of pending) {
      const group = document.createElement("div");
      const text = document.createElement("p");
      text.textContent = "永久删除“" + run.steps[0].args.topic + "”？";
      const approve = document.createElement("button");
      approve.className = "confirm";
      approve.textContent = "确认永久删除";
      const cancel = document.createElement("button");
      cancel.textContent = "取消请求";
      const act = async (action, body) => {
        approve.disabled = cancel.disabled = true;
        try {
          await api("/api/workflows/" + encodeURIComponent(run.id) + "/" + action, {
            method: "POST", body: body && JSON.stringify(body),
          });
          await refresh();
        } catch (error) {
          showError(error);
        } finally {
          approve.disabled = cancel.disabled = false;
        }
      };
      approve.addEventListener("click", () => act("approve", {confirm: true}));
      cancel.addEventListener("click", () => act("cancel"));
      group.append(text, approve, cancel);
      box.append(group);
    }
  };
  submitForm("erase-form", async (form, element) => {
    await api("/api/memory/erase", {method: "POST", body: JSON.stringify({topic: form.get("topic")})});
    element.reset();
    await refresh();
  });
  submitForm("search-form", async (form) => {
    const result = await api("/api/search?q=" + encodeURIComponent(form.get("query")) + "&limit=8");
    const terms = new Set(String(form.get("query")).toLowerCase().match(/[\p{L}\p{N}]+/gu) || []);
    const results = $("search-results");
    results.classList.toggle("empty", !result.hits.length);
    results.replaceChildren();
    if (!result.hits.length) results.textContent = "没有匹配的内容片段。";
    for (const hit of result.hits) {
      const item = document.createElement("div");
      item.className = "result";
      const title = document.createElement("strong");
      title.textContent = hit.title + " · " + (hit.section || "来源");
      const excerpt = document.createElement("span");
      for (const part of hit.text.split(/([\p{L}\p{N}]+)/gu)) {
        if (terms.has(part.toLowerCase())) {
          const match = document.createElement("mark");
          match.textContent = part;
          excerpt.append(match);
        } else {
          excerpt.append(part);
        }
      }
      item.append(title, excerpt);
      results.append(item);
    }
  });
  submitForm("ingest-form",async(form,element)=>{const result=await api("/api/documents",{method:"POST",body:JSON.stringify(Object.fromEntries(form))});element.reset();toast("已建立索引，共 "+(result.chunk_count || result.chunks || 1)+" 个文本片段");});
  submitForm("reminder-form",async(form,element)=>{const date=new Date(form.get("due_at"));await api("/api/reminders",{method:"POST",body:JSON.stringify({content:form.get("content"),due_at:date.toISOString()})});element.reset();await refresh();toast("提醒已设置");});
  submitForm("research-form",async(form,element)=>{const result=await api("/api/workflows",{method:"POST",body:JSON.stringify({query:form.get("query")})});element.reset();toast("后台任务 "+result.run_id+" 已启动");await refresh();});
  const emptyAppointmentSettings = () => ({
    services: [], weekly_availability: {}, blackout_dates: [], slot_capacity: 1,
    confirmation_template: "预约成功：{date} {time}，服务项目：{service}，姓名：{name}，电话：{phone}。",
  });
  const markAppointmentDraft = () => { $("appointment-status").textContent = "有未保存的修改"; };
  const normalizeAppointmentSettings = (value) => {
    const settings = value?.settings || value || {};
    return {
      services: Array.isArray(settings.services) ? settings.services.map((service) => ({
        id: String(service.id || ""), name: String(service.name || ""), description: String(service.description || ""),
        duration_minutes: Number(service.duration_minutes) || 30, active: service.active !== false,
      })) : [],
      weekly_availability: settings.weekly_availability && typeof settings.weekly_availability === "object" ? settings.weekly_availability : {},
      blackout_dates: Array.isArray(settings.blackout_dates) ? settings.blackout_dates.map(String) : [],
      slot_capacity: Number(settings.slot_capacity) || 1,
      confirmation_template: String(settings.confirmation_template || emptyAppointmentSettings().confirmation_template),
    };
  };
  const appointmentField = (labelText, value, onInput, options = {}) => {
    const label = document.createElement("label");
    label.className = "appointment-field";
    label.textContent = labelText;
    const input = options.multiline ? document.createElement("textarea") : document.createElement("input");
    input.value = value;
    input.maxLength = options.maxLength || 300;
    input.setAttribute("aria-label", labelText);
    if (options.multiline) input.rows = 2;
    if (options.type) input.type = options.type;
    if (options.min !== undefined) input.min = String(options.min);
    if (options.max !== undefined) input.max = String(options.max);
    input.addEventListener("input", () => { onInput(input.value); markAppointmentDraft(); });
    label.append(input);
    return label;
  };
  const renderAppointmentServices = () => {
    const container = $("appointment-services");
    container.replaceChildren();
    for (const service of appointmentSettings.services) {
      const card = document.createElement("article");
      card.className = "appointment-service-card";
      const heading = document.createElement("div");
      heading.className = "appointment-service-heading";
      const activeLabel = document.createElement("label");
      activeLabel.className = "appointment-active";
      const active = document.createElement("input");
      active.type = "checkbox";
      active.checked = service.active;
      active.addEventListener("change", () => { service.active = active.checked; markAppointmentDraft(); });
      activeLabel.append(active, document.createTextNode("可预约"));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "menu-remove";
      remove.textContent = "删除服务项目";
      remove.addEventListener("click", () => {
        appointmentSettings.services = appointmentSettings.services.filter((item) => item.id !== service.id);
        markAppointmentDraft();
        renderAppointmentServices();
      });
      heading.append(activeLabel, remove);
      card.append(heading);
      card.append(appointmentField("服务名称", service.name, (value) => { service.name = value; }, {maxLength: 100}));
      card.append(appointmentField("说明", service.description, (value) => { service.description = value; }, {maxLength: 500, multiline: true}));
      card.append(appointmentField("时长（分钟）", service.duration_minutes, (value) => {
        service.duration_minutes = Number(value) || 0;
      }, {type: "number", min: 5, max: 480}));
      container.append(card);
    }
    container.classList.toggle("empty", appointmentSettings.services.length === 0);
    if (!appointmentSettings.services.length) container.textContent = "请添加服务项目，用户即可开始预约。";
  };
  const setWeeklyHours = (day, intervals) => {
    appointmentSettings.weekly_availability[day] = intervals;
    markAppointmentDraft();
  };
  const timeToMinutes = (value) => {
    const [hours, minutes] = value.split(":").map(Number);
    return hours * 60 + minutes;
  };
  const minutesToTime = (value) => {
    const hours = Math.floor(value / 60).toString().padStart(2, "0");
    const minutes = (value % 60).toString().padStart(2, "0");
    return hours + ":" + minutes;
  };
  const nextWeeklyInterval = (intervals) => {
    const sorted = [...intervals].sort((left, right) => left.start.localeCompare(right.start));
    if (!sorted.length) return {start: "09:00", end: "17:00"};
    const latestEnd = timeToMinutes(sorted[sorted.length - 1].end);
    const duration = Math.max(60, timeToMinutes(sorted[sorted.length - 1].end) - timeToMinutes(sorted[sorted.length - 1].start));
    if (latestEnd + duration <= 23 * 60 + 59) {
      return {start: minutesToTime(latestEnd), end: minutesToTime(latestEnd + duration)};
    }
    for (let index = 0; index < sorted.length - 1; index += 1) {
      const gapStart = timeToMinutes(sorted[index].end);
      const gapEnd = timeToMinutes(sorted[index + 1].start);
      if (gapEnd - gapStart >= 60) {
        return {start: minutesToTime(gapStart), end: minutesToTime(gapStart + 60)};
      }
    }
    return null;
  };
  const renderAppointmentWeekly = () => {
    const container = $("appointment-weekly");
    container.replaceChildren();
    for (const day of appointmentDays) {
      const intervals = appointmentSettings.weekly_availability[day.key] || [];
      const daySection = document.createElement("section");
      daySection.className = "appointment-day";
      const heading = document.createElement("div");
      heading.className = "appointment-day-heading";
      const label = document.createElement("label");
      label.className = "appointment-day-name";
      const enabled = document.createElement("input");
      enabled.type = "checkbox";
      enabled.checked = intervals.length > 0;
      label.append(enabled, document.createTextNode(day.label));
      const add = document.createElement("button");
      add.type = "button";
      add.className = "secondary appointment-add-interval";
      add.textContent = "添加时段";
      add.disabled = intervals.length >= 12;
      add.addEventListener("click", () => {
        const next = nextWeeklyInterval(appointmentSettings.weekly_availability[day.key] || []);
        if (!next) {
          toast(day.label + "没有可添加的时段。");
          return;
        }
        const updated = [...(appointmentSettings.weekly_availability[day.key] || []), next]
          .sort((left, right) => left.start.localeCompare(right.start));
        setWeeklyHours(day.key, updated);
        renderAppointmentWeekly();
      });
      heading.append(label, add);
      const ranges = document.createElement("div");
      ranges.className = "appointment-day-ranges";
      for (const [index, range] of intervals.entries()) {
        const row = document.createElement("div");
        row.className = "appointment-day-row";
        const start = document.createElement("input");
        start.type = "time";
        start.value = range.start || "09:00";
        start.setAttribute("aria-label", day.label + "时段" + (index + 1) + "开始时间");
        const end = document.createElement("input");
        end.type = "time";
        end.value = range.end || "17:00";
        end.setAttribute("aria-label", day.label + "时段" + (index + 1) + "结束时间");
        const update = () => {
          const updated = [...(appointmentSettings.weekly_availability[day.key] || [])];
          updated[index] = {start: start.value || "09:00", end: end.value || "17:00"};
          setWeeklyHours(day.key, updated);
        };
        start.addEventListener("input", update);
        end.addEventListener("input", update);
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "menu-remove appointment-remove-interval";
        remove.textContent = "删除";
        remove.setAttribute("aria-label", "删除" + day.label + "时段" + (index + 1));
        remove.addEventListener("click", () => {
          const updated = (appointmentSettings.weekly_availability[day.key] || []).filter((_, rangeIndex) => rangeIndex !== index);
          setWeeklyHours(day.key, updated);
          renderAppointmentWeekly();
        });
        row.append(start, document.createTextNode("至"), end, remove);
        ranges.append(row);
      }
      enabled.addEventListener("change", () => {
        setWeeklyHours(day.key, enabled.checked ? [{start: "09:00", end: "17:00"}] : []);
        renderAppointmentWeekly();
      });
      daySection.append(heading, ranges);
      container.append(daySection);
    }
  };
  const renderAppointmentBlackouts = () => {
    const container = $("appointment-blackouts");
    container.replaceChildren();
    for (const date of appointmentSettings.blackout_dates) {
      const chip = document.createElement("div");
      chip.className = "appointment-blackout";
      const text = document.createElement("span");
      text.textContent = date;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.setAttribute("aria-label", "删除不可预约日期 " + date);
      remove.textContent = "×";
      remove.addEventListener("click", () => {
        appointmentSettings.blackout_dates = appointmentSettings.blackout_dates.filter((item) => item !== date);
        markAppointmentDraft();
        renderAppointmentBlackouts();
      });
      chip.append(text, remove);
      container.append(chip);
    }
  };
  const renderAppointmentEditor = () => {
    renderAppointmentServices();
    renderAppointmentWeekly();
    renderAppointmentBlackouts();
    $("appointment-capacity").value = appointmentSettings.slot_capacity;
    $("appointment-template").value = appointmentSettings.confirmation_template;
  };
  const loadAppointmentSettings = async () => {
    const data = await api("/api/appointments/settings");
    appointmentSettings = normalizeAppointmentSettings(data.settings || data);
    renderAppointmentEditor();
    $("appointment-status").textContent = "设置已加载";
  };
  const dateTimeLabel = (booking) => {
    const value = booking.start || booking.starts_at || booking.slot_start || booking.date_time || "";
    if (!value) return [booking.date || "", booking.time || ""].filter(Boolean).join(" · ") || "未设置时间";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return String(value).replace("T", " ");
    return new Intl.DateTimeFormat("zh-CN", {dateStyle: "medium", timeStyle: "short"}).format(parsed);
  };
  const updateAppointment = async (booking, action, button) => {
    button.disabled = true;
    try {
      await api("/api/appointments/" + encodeURIComponent(booking.id) + "/" + action, {method: "POST"});
      toast(action === "confirm" ? "预约已确认" : "预约已取消");
      await loadAppointments();
    } catch (error) {
      showError(error);
    } finally {
      button.disabled = false;
    }
  };
  const renderAppointments = (appointments) => {
    const container = $("appointment-list");
    container.replaceChildren();
    container.classList.toggle("empty", !appointments.length);
    if (!appointments.length) {
      container.textContent = "暂无预约记录。";
      return;
    }
    for (const booking of appointments) {
      const item = document.createElement("article");
      item.className = "appointment-booking";
      const top = document.createElement("div");
      top.className = "appointment-booking-top";
      const service = document.createElement("strong");
      service.textContent = booking.service_name || booking.service || booking.service_id || "预约";
      const status = document.createElement("span");
      const bookingStatus = String(booking.status || "confirmed").toLowerCase();
      status.className = "appointment-booking-status" +
        (bookingStatus === "pending" ? " pending" : (["cancelled", "canceled"].includes(bookingStatus) ? " cancelled" : ""));
      status.textContent = ({pending: "待确认", confirmed: "已确认", cancelled: "已取消", canceled: "已取消"}[bookingStatus] || bookingStatus);
      top.append(service, status);
      const details = document.createElement("p");
      details.textContent = dateTimeLabel(booking);
      const contact = document.createElement("p");
      contact.textContent = [
        booking.code ? "预约编号 " + booking.code : "",
        booking.name,
        booking.phone,
        booking.follower_id,
      ].filter(Boolean).join(" · ") || "未提供联系方式";
      item.append(top, details, contact);
      if (["pending", "confirmed"].includes(bookingStatus)) {
        const actions = document.createElement("div");
        actions.className = "appointment-actions";
        if (bookingStatus === "pending") {
          const confirm = document.createElement("button");
          confirm.type = "button";
          confirm.className = "primary";
          confirm.textContent = "确认预约";
          confirm.addEventListener("click", () => updateAppointment(booking, "confirm", confirm));
          actions.append(confirm);
        }
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "danger";
        cancel.textContent = "取消预约";
        cancel.addEventListener("click", () => updateAppointment(booking, "cancel", cancel));
        actions.append(cancel);
        item.append(actions);
      }
      container.append(item);
    }
  };
  const loadAppointments = async () => {
    const data = await api("/api/appointments");
    renderAppointments(Array.isArray(data) ? data : data.appointments || []);
  };
  const bindAppointments = () => {
    $("appointment-add-service").addEventListener("click", () => {
      const id = globalThis.crypto?.randomUUID?.() || (Date.now().toString(36) + Math.random().toString(36).slice(2, 8));
      appointmentSettings.services.push({id, name: "", description: "", duration_minutes: 30, active: true});
      markAppointmentDraft();
      renderAppointmentServices();
    });
    $("appointment-weekly").addEventListener("change", markAppointmentDraft);
    $("appointment-weekly").addEventListener("input", markAppointmentDraft);
    $("appointment-blackout-input").addEventListener("change", (event) => {
      const date = event.currentTarget.value;
      if (date && !appointmentSettings.blackout_dates.includes(date)) {
        appointmentSettings.blackout_dates.push(date);
        appointmentSettings.blackout_dates.sort();
        markAppointmentDraft();
        renderAppointmentBlackouts();
      }
      event.currentTarget.value = "";
    });
    $("appointment-capacity").addEventListener("input", (event) => { appointmentSettings.slot_capacity = Number(event.currentTarget.value) || 1; markAppointmentDraft(); });
    $("appointment-template").addEventListener("input", (event) => { appointmentSettings.confirmation_template = event.currentTarget.value; markAppointmentDraft(); });
    $("appointment-save").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const result = await api("/api/appointments/settings", {method: "PUT", body: JSON.stringify(appointmentSettings)});
        appointmentSettings = normalizeAppointmentSettings(result.settings || result);
        renderAppointmentEditor();
        $("appointment-status").textContent = "已保存";
        toast("预约设置已保存");
      } catch (error) {
        showError(error);
      } finally {
        button.disabled = false;
      }
    });
    $("appointment-refresh").addEventListener("click", () => loadAppointments().catch(showError));
  };
  const setResourceStatus = (text, ready = false) => {
    const status = $("resource-pickup-status");
    status.textContent = text;
    status.classList.toggle("resource-ready", ready);
  };
  const renderResources = (resources) => {
    const list = $("resource-list");
    list.replaceChildren();
    list.classList.toggle("empty", resources.length === 0);
    if (!resources.length) {
      list.textContent = "暂无资料，请在左侧新增并上架。";
      return;
    }
    for (const resource of resources) {
      const card = document.createElement("article");
      card.className = "resource-card";
      const heading = document.createElement("div");
      heading.className = "resource-card-heading";
      const name = document.createElement("strong");
      name.textContent = resource.name || "未命名资料";
      const state = document.createElement("span");
      state.className = "resource-state" + (resource.active ? " active" : "");
      state.textContent = resource.active ? "已上架" : "已下架";
      heading.append(name, state);
      card.append(heading);

      if (resource.description) {
        const description = document.createElement("p");
        description.className = "resource-description";
        description.textContent = resource.description;
        card.append(description);
      }

      const metadata = document.createElement("div");
      metadata.className = "resource-metadata";
      const keyword = document.createElement("span");
      keyword.textContent = "关键词：" + (resource.keyword || "");
      const delivery = document.createElement("span");
      if (resource.delivery_type === "file") {
        delivery.textContent = "文件：" + (resource.file_name || "已上传");
      } else {
        delivery.textContent = "形式：下载链接";
      }
      const claims = document.createElement("span");
      claims.textContent = "领取 " + (Number(resource.claim_count) || 0) + " 次";
      metadata.append(keyword, delivery, claims);
      card.append(metadata);

      if (resource.delivery_type !== "file" && resource.download_url) {
        const url = document.createElement("p");
        url.className = "resource-url";
        if (/^https?:\/\//i.test(resource.download_url)) {
          url.innerHTML = '<a href="' + esc(resource.download_url) + '" target="_blank" rel="noopener noreferrer">' + esc(resource.download_url) + "</a>";
        } else {
          url.textContent = resource.download_url;
        }
        card.append(url);
      }

      const actions = document.createElement("div");
      actions.className = "resource-card-actions";
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = resource.active ? "danger" : "secondary";
      toggle.textContent = resource.active ? "下架资料" : "立即上架";
      toggle.addEventListener("click", async () => {
        toggle.disabled = true;
        try {
          await api("/api/resources/" + encodeURIComponent(resource.id) + (resource.active ? "/unpublish" : "/publish"), {method: "POST"});
          await loadResources();
          toast(resource.active ? "资料已下架" : "资料已上架");
        } catch (error) {
          showError(error);
        } finally {
          toggle.disabled = false;
        }
      });
      actions.append(toggle);
      card.append(actions);
      list.append(card);
    }
  };
  const loadResources = async () => {
    const data = await api("/api/resources");
    const resources = Array.isArray(data.resources) ? data.resources : [];
    renderResources(resources);
    const activeCount = resources.filter((resource) => resource.active).length;
    setResourceStatus(resources.length + " 项资料 · " + activeCount + " 项上架", true);
  };
  const bindResourcePickup = () => {
    const form = $("resource-create-form");
    const linkField = $("resource-link-field");
    const fileField = $("resource-file-field");
    const fileHelp = $("resource-file-help");
    const updateDeliveryFields = () => {
      const isFile = document.querySelector('input[name="resource-delivery-kind"]:checked').value === "file";
      linkField.hidden = isFile;
      fileField.hidden = !isFile;
      fileHelp.hidden = !isFile;
      $("resource-download-url").required = !isFile;
      $("resource-file").required = isFile;
    };
    document.querySelectorAll('input[name="resource-delivery-kind"]').forEach((input) => {
      input.addEventListener("change", updateDeliveryFields);
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = $("resource-create-button");
      button.disabled = true;
      setResourceStatus("正在保存…");
      try {
        const fields = {
          name: $("resource-name").value.trim(),
          description: $("resource-description").value.trim(),
          keyword: $("resource-keyword").value.trim(),
        };
        const kind = document.querySelector('input[name="resource-delivery-kind"]:checked').value;
        if (kind === "file") {
          const file = $("resource-file").files[0];
          if (!file) throw new Error("请选择要上传的文件。");
          const query = new URLSearchParams(fields);
          await api("/api/resources/upload?" + query.toString(), {
            method: "POST",
            body: file,
            headers: {"Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(file.name)},
          });
        } else {
          await api("/api/resources", {
            method: "POST",
            body: JSON.stringify({...fields, download_url: $("resource-download-url").value.trim()}),
          });
        }
        form.reset();
        updateDeliveryFields();
        await loadResources();
        toast("资料已保存并上架");
      } catch (error) {
        setResourceStatus("保存失败");
        showError(error);
      } finally {
        button.disabled = false;
      }
    });
    $("resource-pickup-refresh").addEventListener("click", () => loadResources().catch(showError));
  };
  const couponDate = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value || "") : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
    }).format(date);
  };
  const loadCoupons = async () => {
    const data = await api("/api/coupons");
    const campaigns = Array.isArray(data.campaigns) ? data.campaigns : [];
    const list = $("coupon-list");
    list.replaceChildren();
    list.classList.toggle("empty", campaigns.length === 0);
    if (!campaigns.length) list.textContent = "暂无优惠券活动。";
    for (const campaign of campaigns) {
      const card = document.createElement("article");
      card.className = "coupon-campaign";
      const heading = document.createElement("div");
      heading.className = "coupon-campaign-heading";
      const name = document.createElement("strong");
      name.textContent = campaign.name || "优惠券活动";
      const state = document.createElement("span");
      state.className = "coupon-campaign-state";
      state.textContent = campaign.status === "expired" ? "已结束" : campaign.status === "upcoming" ? "未开始" : "进行中";
      heading.append(name, state);
      const meta = document.createElement("p");
      meta.className = "coupon-campaign-meta";
      meta.textContent = `关键词：${campaign.keyword || ""} · 有效期：${couponDate(campaign.valid_from || campaign.starts_at)} 至 ${couponDate(campaign.valid_until || campaign.ends_at)} · 领取 ${Number(campaign.claim_count) || 0} 张 · 未使用 ${Number(campaign.unused_count) || 0} 张 · 已核销 ${Number(campaign.redeemed_count) || 0} 张 · 已过期 ${Number(campaign.expired_count) || 0} 张`;
      card.append(heading, meta);
      if (campaign.instructions) {
        const instructions = document.createElement("p");
        instructions.className = "coupon-campaign-instructions";
        instructions.textContent = campaign.instructions;
        card.append(instructions);
      }
      list.append(card);
    }
    $("coupon-totals").textContent = `领取 ${Number(data.claimed_count) || 0} 张 · 未使用 ${Number(data.unused_count) || 0} 张 · 已核销 ${Number(data.redeemed_count) || 0} 张 · 已过期 ${Number(data.expired_count) || 0} 张`;
    $("coupon-status").textContent = `${campaigns.length} 个活动`;
  };
  const bindCoupons = () => {
    $("coupon-create-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = $("coupon-create-button");
      button.disabled = true;
      try {
        await api("/api/coupons", {
          method: "POST",
          body: JSON.stringify({
            name: $("coupon-name").value.trim(),
            keyword: $("coupon-keyword").value.trim(),
            valid_from: new Date($("coupon-valid-from").value).toISOString(),
            valid_until: new Date($("coupon-valid-until").value).toISOString(),
            instructions: $("coupon-instructions").value.trim(),
          }),
        });
        event.currentTarget.reset();
        await loadCoupons();
        toast("优惠券活动已创建");
      } catch (error) {
        showError(error);
      } finally {
        button.disabled = false;
      }
    });
    $("coupon-refresh").addEventListener("click", () => loadCoupons().catch(showError));
  };
  const setConnection = (label, online = false) => {
    $("connection").textContent = label;
    document.querySelector(".pulse").classList.toggle("online", online);
  };
  const showLogin = () => {
    setConnection("需要验证访问令牌");
    $("auth-form").hidden = false;
  };
  const followEvents = async (signal) => {
    while (!signal.aborted) {
      try {
        const response = await fetch("/api/stream?after=" + cursor, {headers: authHeaders(), signal});
        if (response.status === 401) {
          sessionStorage.removeItem(tokenKey);
          showLogin();
          return;
        }
        if (!response.ok || !response.body) throw new Error("实时事件连接不可用。");
        setConnection("已连接", true);
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let pending = "";
        try {
          for (;;) {
            const {value, done} = await reader.read();
            if (done) break;
            pending += decoder.decode(value, {stream: true});
            const frames = pending.split("\n\n");
            pending = frames.pop();
            if (frames.some((frame) => frame.startsWith("id: "))) await refresh();
          }
        } finally {
          await reader.cancel();
        }
      } catch (error) {
        if (signal.aborted) return;
        setConnection("正在重新连接…");
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    }
  };
  const connect = async () => {
    stream?.abort();
    stream = new AbortController();
    try {
      const info = await api("/api/info");
      $("mode").textContent = info.mode === "model" ? "已启用模型" : "本地模式";
      if (info.token_required && !sessionStorage.getItem(tokenKey)) {
        showLogin();
        return;
      }
      await refresh();
      await loadLeadForms();
      await loadFaqGroups();
      await loadServiceMenu();
      await loadResources();
      await loadCoupons();
      await loadAppointmentSettings();
      await loadAppointments();
      await loadLeads();
      await loadFaqCatalog();
      await loadHandoffTickets();
      await resolveServiceInboxDeepLink();
      await loadServiceInboxLabels();
      await loadServiceReplySnippets();
      await Promise.all([loadServiceInbox(), loadServiceInboxDrafts()]);
      await loadServiceFollowUps();
      await loadBroadcastScheduler();
      await loadOrderLookupStatus();
      await loadServiceOrders();
      await loadCustomerFeedbackPanel();
      $("auth-form").hidden = true;
      setConnection("已连接", true);
      void followEvents(stream.signal);
    } catch (error) {
      if (error.status === 401) {
        sessionStorage.removeItem(tokenKey);
        showLogin();
      } else {
        setConnection("离线");
      }
      showError(error);
    }
  };
  submitForm("auth-form", async (form, element) => {
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    element.reset();
    await connect();
  });
  bindServiceMenuEditor();
  bindResourcePickup();
  bindCoupons();
  bindAppointments();
  // Workflows can make progress between chat and reminder events.
  setInterval(() => {
    if ($("connection").textContent === "已连接" && !document.hidden) {
      refresh().catch(showError);
      loadAppointments().catch(showError);
      loadHandoffTickets().catch(showError);
      loadServiceInbox().catch(showError);
      loadServiceFollowUps().catch(showError);
      loadBroadcastScheduler().catch(showError);
      loadCoupons().catch(showError);
    }
  }, 2000);
  void connect();
})();
