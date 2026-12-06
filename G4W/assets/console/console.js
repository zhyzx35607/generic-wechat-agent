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
    {key: "mon", label: "Monday"}, {key: "tue", label: "Tuesday"}, {key: "wed", label: "Wednesday"},
    {key: "thu", label: "Thursday"}, {key: "fri", label: "Friday"}, {key: "sat", label: "Saturday"},
    {key: "sun", label: "Sunday"},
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
    {key: "order_number", label: "Order number", required: true},
    {key: "phone_suffix", label: "Phone number suffix", required: true},
    {key: "status", label: "Current status", required: true},
    {key: "tracking_info", label: "Tracking information"},
    {key: "carrier", label: "Carrier"},
    {key: "tracking_number", label: "Tracking number"},
    {key: "tracking_url", label: "Tracking URL"},
    {key: "next_step", label: "Next step"},
    {key: "support_instructions", label: "Support instructions"},
  ];
  const tokenKey = "g4w-console-token";
  const authHeaders = () => {
    const token = sessionStorage.getItem(tokenKey);
    return token ? {"Authorization": "Bearer " + token} : {};
  };
  const api = async (path, options = {}) => {
    const response = await fetch(path, { ...options, headers: {"Content-Type": "application/json", ...authHeaders(), ...(options.headers || {})} });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) { const error = new Error(data.detail || "Request failed"); error.status = response.status; throw error; }
    return data;
  };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
  const message = (who, text) => {
    const el = document.createElement("article"); el.className = "message " + who;
    const avatar = document.createElement("div"); avatar.className = "avatar"; avatar.textContent = who === "user" ? "Y" : "G";
    const body = document.createElement("div"); const name = document.createElement("span"); name.className = "speaker"; name.textContent = who === "user" ? "You" : "G4W";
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
  const showError = (error) => toast(error.message || "Something went wrong");
  const starterServiceMenu = () => ({
    title: "访客帮助",
    entry_keywords: ["访客帮助", "visitor help", "help menu"],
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
      throw new Error("Menu JSON must include a nodes array.");
    }
    const normalizeNodes = (nodes) => nodes.map((node) => {
      if (!node || typeof node !== "object") throw new Error("Each menu choice must be an object.");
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
    setMenuStatus("Unpublished edits", false);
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
  const fillLeadFormSelect = (select, value, emptyLabel = "No lead form") => {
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
      missing.textContent = "Unavailable form (" + value + ")";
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
        const number = addMenuField("Number", node.number, (value) => { node.number = value; markMenuDraft(); renderMenuPreview(); }, {maxLength: 12});
        number.classList.add("menu-number-field");
        const label = addMenuField("Choice label", node.label, (value) => { node.label = value; markMenuDraft(); renderMenuPreview(); }, {maxLength: 120});
        label.classList.add("menu-label-field");
        const kind = document.createElement("span");
        kind.className = "menu-node-kind";
        kind.textContent = Array.isArray(node.children) ? "Branch" : "Answer";
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "menu-remove";
        remove.textContent = "Remove";
        remove.setAttribute("aria-label", "Remove " + (node.label || "menu choice"));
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
          addAnswer.textContent = "Add answer";
          addAnswer.addEventListener("click", () => {
            node.children.push({number: nextMenuNumber(node.children), label: "New answer", answer: ""});
            markMenuDraft();
            renderServiceMenuEditor();
          });
          const addBranch = document.createElement("button");
          addBranch.type = "button";
          addBranch.className = "secondary";
          addBranch.textContent = "Add branch";
          addBranch.addEventListener("click", () => {
            node.children.push({number: nextMenuNumber(node.children), label: "New branch", children: []});
            markMenuDraft();
            renderServiceMenuEditor();
          });
          childActions.append(addAnswer, addBranch);
          children.append(childActions);
          renderNodes(node.children, children, depth + 1);
          card.append(children);
        } else {
          const answer = addMenuField("Answer", node.answer, (value) => { node.answer = value; markMenuDraft(); renderMenuPreview(); }, {multiline: true, maxLength: 2000});
          answer.classList.add("menu-answer-field");
          const action = document.createElement("label");
          action.className = "menu-node-field menu-lead-form-field";
          action.textContent = "Lead form action";
          const form = document.createElement("select");
          fillLeadFormSelect(form, node.lead_form_id);
          form.setAttribute("aria-label", "Lead form action");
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
      empty.textContent = "Add an answer or branch to start the menu.";
      tree.append(empty);
    }
  };
  const renderMenuPreview = () => {
    const preview = $("menu-preview");
    preview.replaceChildren();
    const heading = document.createElement("strong");
    heading.textContent = serviceMenu.title || "Guided help";
    preview.append(heading);
    if (previewExited) {
      const closed = document.createElement("p");
      closed.textContent = "The follower has exited the menu.";
      const restart = document.createElement("button");
      restart.type = "button";
      restart.className = "menu-preview-control";
      restart.textContent = "Preview again";
      restart.addEventListener("click", () => { previewExited = false; previewPath = []; previewAnswer = null; renderMenuPreview(); });
      preview.append(closed, restart);
      return;
    }
    if (!previewPath.length && !previewAnswer) {
      const welcome = document.createElement("p");
      welcome.textContent = serviceMenu.welcome || "Choose a number to continue.";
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
        ? "Starts the “" + ((leadCapture.forms || []).find((form) => form.id === node.lead_form_id)?.name || node.lead_form_id) + "” request form."
        : node.answer || "";
        renderMenuPreview();
      });
      item.append(select);
      choiceList.append(item);
    }
    if (!choices.length) {
      const empty = document.createElement("li");
      empty.className = "menu-tree-empty";
      empty.textContent = "No choices in this branch yet.";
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
    addControl("Back", () => {
      previewAnswer = null;
      previewPath.pop();
      renderMenuPreview();
    }, !previewPath.length);
    addControl("Home", () => { previewPath = []; previewAnswer = null; renderMenuPreview(); });
    addControl("Exit (0)", () => { previewExited = true; previewAnswer = null; renderMenuPreview(); });
    preview.append(controls);
    const hint = document.createElement("small");
    hint.textContent = "Follower commands: back · home · 0 to exit";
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
    setMenuStatus(data.published ? "Published" : "Draft", Boolean(data.published));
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
      serviceMenu.nodes.push({number: nextMenuNumber(serviceMenu.nodes), label: "New answer", answer: ""});
      markMenuDraft();
      renderServiceMenuEditor();
    });
    $("menu-add-branch").addEventListener("click", () => {
      serviceMenu.nodes.push({number: nextMenuNumber(serviceMenu.nodes), label: "New branch", children: []});
      markMenuDraft();
      renderServiceMenuEditor();
    });
    $("menu-publish").addEventListener("click", async () => {
      const button = $("menu-publish");
      button.disabled = true;
      try {
        const published = await api("/api/service-menu", {method: "PUT", body: JSON.stringify(serviceMenu)});
        if (published.menu) serviceMenu = normalizeServiceMenu(published.menu);
        setMenuStatus("Published", true);
        renderServiceMenuEditor();
        toast("Guided menu published");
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
        toast("Menu imported. Publish it to make it live.");
      } catch (error) {
        showError(new Error("Could not import menu JSON: " + error.message));
      } finally {
        event.currentTarget.value = "";
      }
    });
  };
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
      $("search-results").textContent = "Search indexed documents.";
    }
    latestErasure = erasure || 0;
    renderApprovals(state.workflows || []);
    const current = state.current || []; $("fact-count").textContent = String(current.length); $("facts").classList.toggle("empty", current.length === 0);
    $("facts").innerHTML = current.length ? current.map((fact) => '<div class="fact"><strong>' + esc(fact.subject) + ' · ' + esc(fact.predicate) + '</strong><small>' + esc(fact.object) + ' · ' + Math.round((fact.confidence || 0) * 100) + '% confidence</small></div>').join("") : "No saved facts yet.";
    $("history").innerHTML = (state.history || []).filter((fact) => fact.status !== "current").slice().reverse().slice(0,5).map((fact) => '<div class="history-item">' + esc(fact.subject) + ' · ' + esc(fact.predicate) + ': ' + esc(fact.object) + ' (' + esc(fact.status) + ')</div>').join("");
    const entries = []; for (const day of state.timeline || []) for (const item of day.events || []) entries.push({kind:"timeline",title:item.title,when:item.startAt,note:item.note});
    for (const event of events) {
      if (event.kind === "erased") continue;
      entries.push({kind:event.kind,title:event.data?.text || event.data?.reply || event.kind,when:new Date(event.created_at * 1000).toISOString(),note:event.data?.channel || ""});
    }
    entries.sort((a,b) => Date.parse(b.when || 0) - Date.parse(a.when || 0)); $("event-count").textContent = String(entries.length); $("timeline").classList.toggle("empty",entries.length === 0);
    $("timeline").innerHTML = entries.slice(0,25).map((item) => '<div class="event"><span class="tag">' + esc(item.kind) + '</span><strong>' + esc(item.title) + '</strong><time>' + esc(item.when ? new Date(item.when).toLocaleString() : "") + ' ' + esc(item.note || "") + '</time></div>').join("") || "The event stream will appear here.";
    $("workflow-list").classList.toggle("empty",!(state.workflows || []).length); $("workflow-list").innerHTML = (state.workflows || []).slice().reverse().slice(0,5).map((run) => '<div class="workflow"><strong>' + esc(run.id) + ' <span>' + esc(run.status) + '</span></strong><ol>' + (run.steps || []).map((step) => '<li>' + esc(step.tool) + ' — ' + esc(step.status) + (step.error ? ' (' + esc(step.error) + ')' : '') + '</li>').join("") + '</ol></div>').join("") || "No recent workflows.";
    $("audit").innerHTML = (state.audit || []).slice().reverse().slice(0,20).map((item) => '<div class="audit-item">' + esc(item.tool || item.action || "Tool") + ' · ' + esc(item.decision || item.level || "") + '<small>' + esc(item.reason || item.created_at || "") + '</small></div>').join("");
    const jobs = (state.reminders || []).filter((job) => job.status === "scheduled"); $("reminders").classList.toggle("empty",!jobs.length);
    $("reminders").innerHTML = jobs.map((job) => '<div class="reminder"><span>' + esc(job.content) + '<br><small>' + esc(new Date(job.dueAt * 1000).toLocaleString()) + '</small></span><button data-cancel="' + esc(job.id) + '" aria-label="Cancel reminder">×</button></div>').join("") || "No upcoming reminders.";
    $("reminders").querySelectorAll("[data-cancel]").forEach((button) => button.addEventListener("click", async () => { try { await api("/api/reminders/" + encodeURIComponent(button.dataset.cancel),{method:"DELETE"}); await refresh(); toast("Reminder cancelled"); } catch(error) { showError(error); } }));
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
      empty.textContent = "Add a form to begin";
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
      addInput("Field key", "lead-field-key", value.key || "field_" + (index + 1));
      addInput("Prompt label", "lead-field-label", value.label || "");
      addInput("Required", "lead-field-required", value.required, "checkbox");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "lead-remove";
      remove.textContent = "Remove";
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
      keywordLabel.textContent = "Keyword";
      const keyword = document.createElement("input");
      keyword.className = "lead-trigger-keyword";
      keyword.maxLength = 80;
      keyword.value = trigger.keyword || "";
      keywordLabel.append(keyword);
      const formLabel = document.createElement("label");
      formLabel.textContent = "Form";
      const formSelect = document.createElement("select");
      formSelect.className = "lead-trigger-form";
      fillLeadFormSelect(formSelect, trigger.form_id, "Choose form");
      formLabel.append(formSelect);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "lead-remove";
      remove.textContent = "Remove";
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
    $("lead-capture-status").textContent = "Ready";
  };
  const saveLeadForms = async () => {
    const form = selectedLeadForm();
    if (form) {
      form.name = $("lead-form-name").value.trim();
      form.consent_text = $("lead-form-consent").value.trim();
      form.fields = readLeadFormFields();
    }
    leadCapture.keyword_triggers = readLeadTriggers();
    if (!leadCapture.forms.length) throw new Error("Add at least one lead form before saving.");
    for (const item of leadCapture.forms) {
      if (!item.id || !item.name || !item.consent_text || !item.fields.length || item.fields.some((field) => !field.key || !field.label)) {
        throw new Error("Each form needs a name, consent text, and at least one labeled field with a key.");
      }
    }
    if (leadCapture.keyword_triggers.some((trigger) => !trigger.keyword || !trigger.form_id)) {
      throw new Error("Each keyword trigger needs a keyword and form.");
    }
    const saved = await api("/api/lead-capture/forms", {
      method: "PUT", body: JSON.stringify(leadCapture),
    });
    leadCapture = {forms: saved.forms || [], keyword_triggers: saved.keyword_triggers || []};
    renderLeadFormEditor();
    renderFaqGroups(readFaqGroups());
    if (serviceMenu) renderServiceMenuEditor();
    $("lead-capture-status").textContent = "Saved";
    toast("Lead forms saved");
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
      id: "form-" + Date.now(), name: "New request form", consent_text: "请同意我们为处理本次请求收集并使用您提供的信息。",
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
    form.fields.push({key: "field_" + (form.fields.length + 1), label: "New field", required: false});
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
      empty.textContent = "No FAQ topics yet. Add one for your hours, pricing, directions, or contact details.";
      container.append(empty);
    }
    for (const [index, group] of groups.entries()) {
      const row = document.createElement("article");
      row.className = "faq-group";
      const heading = document.createElement("div");
      heading.className = "faq-group-heading";
      const title = document.createElement("span");
      title.textContent = group.name || "New topic";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Remove";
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
        if (className === "faq-name") input.addEventListener("input", () => { title.textContent = input.value || "New topic"; });
      };
      row.append(heading);
      addField("Topic name", "faq-name", group.name, "营业时间");
      addField("Keywords, separated by commas", "faq-keywords", (group.keywords || []).join(", "), "营业时间, 几点营业");
      addField("Reply text", "faq-answer", group.answer, "Enter the answer customers should receive.", true);
      const actionLabel = document.createElement("label");
      actionLabel.className = "faq-lead-action";
      actionLabel.append(document.createTextNode("Start a guided request form"));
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
      throw new Error("Fill in each topic name and keyword, then add a reply or choose a lead form.");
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
      select.setAttribute("aria-label", field.label + " CSV column");
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = field.required ? "Choose a column" : "Not used";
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
    $("order-preview-count").textContent = (data.count || 0) + " order(s)";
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
    status.textContent = data.active ? data.count + " orders published" : "No dataset published";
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
      showError(new Error("CSV files must be 2 MiB or smaller."));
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
      toast("Published " + result.count + " orders; previous dataset replaced");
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
    select.setAttribute("aria-label", "Milestone status");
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
      container.textContent = "No service orders yet.";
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
      customer.textContent = `WeChat customer ID: ${order.customer_id}`;
      headingText.append(number, customer);
      const state = document.createElement("span");
      state.className = "service-order-state" + (order.status === "已完成" ? " completed" : "");
      state.textContent = order.status || "进行中";
      heading.append(headingText, state);

      const editForm = document.createElement("form");
      editForm.className = "service-order-edit-form";
      const customerField = serviceOrderField("WeChat customer ID", order.customer_id, "text", 200);
      const numberField = serviceOrderField("Order number", order.order_number, "text", 100);
      const titleField = serviceOrderField("Service title", order.title, "text", 200);
      const expectedField = serviceOrderField("Expected completion", order.expected_completion, "date", 10);
      const fields = [customerField, numberField, titleField, expectedField];
      for (const field of fields) editForm.append(field.label);
      const timelineHeading = document.createElement("div");
      timelineHeading.className = "service-order-timeline-heading";
      const timelineLabel = document.createElement("strong");
      timelineLabel.textContent = "Editable milestones";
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
        title.setAttribute("aria-label", `Milestone ${index + 1} title`);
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
      save.textContent = "Save order and milestones";
      saveRow.append(save);
      editForm.append(timelineHeading, milestoneList, saveRow);
      const previewWrap = document.createElement("section");
      previewWrap.className = "service-order-preview-wrap";
      const previewTitle = document.createElement("strong");
      previewTitle.textContent = "Customer message preview";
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
          toast("Service order saved");
        } catch (error) { showError(error); }
      });

      const progressForm = document.createElement("form");
      progressForm.className = "service-order-progress-form";
      const progressTitle = document.createElement("input");
      progressTitle.type = "text";
      progressTitle.maxLength = 120;
      progressTitle.placeholder = "Describe the latest update";
      progressTitle.setAttribute("aria-label", "Latest progress update");
      progressTitle.required = true;
      const progressStatus = serviceOrderStatusSelect("进行中");
      const progressButton = document.createElement("button");
      progressButton.type = "submit";
      progressButton.className = "secondary";
      progressButton.textContent = "Add progress update";
      progressForm.append(progressTitle, progressStatus, progressButton);
      progressForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await api("/api/service-orders/" + encodeURIComponent(order.id) + "/milestones", {
            method: "POST",
            body: JSON.stringify({title: progressTitle.value.trim(), status: progressStatus.value}),
          });
          await loadServiceOrders();
          toast("Progress updated");
        } catch (error) { showError(error); }
      });
      const complete = document.createElement("button");
      complete.type = "button";
      complete.className = "secondary service-order-complete";
      complete.textContent = order.status === "已完成" ? "Order completed" : "Mark order complete";
      complete.disabled = order.status === "已完成";
      complete.addEventListener("click", async () => {
        try {
          await api("/api/service-orders/" + encodeURIComponent(order.id) + "/milestones", {
            method: "POST",
            body: JSON.stringify({title: "服务完成", status: "已完成"}),
          });
          await loadServiceOrders();
          toast("Order completed");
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
    status.textContent = `${serviceOrders.length} service orders`;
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
      showError(new Error("Add at least one milestone."));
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
      toast("Service order created");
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
    $("feedback-total").textContent = `${total} ${total === 1 ? "rating" : "ratings"}`;
    for (const [index, score] of [5, 4, 3, 2, 1].entries()) {
      const count = counts[index];
      const row = document.createElement("div");
      row.className = "feedback-distribution-row";
      row.setAttribute("role", "listitem");
      const label = document.createElement("span");
      label.textContent = `${score} stars`;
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
    select.setAttribute("aria-label", "Feedback follow-up status");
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
      list.textContent = "No feedback matches these filters.";
      return;
    }
    for (const item of items) {
      const card = document.createElement("article");
      card.className = "feedback-card";
      const heading = document.createElement("div");
      heading.className = "feedback-card-heading";
      const title = document.createElement("strong");
      title.textContent = `${item.score} / 5 stars`;
      const statusPill = document.createElement("span");
      statusPill.className = "feedback-status-pill";
      statusPill.textContent = feedbackStatuses.find(([key]) => key === item.follow_up_status)?.[1] || item.follow_up_status || "待跟进";
      heading.append(title, statusPill);

      const metadata = document.createElement("p");
      metadata.className = "feedback-metadata";
      metadata.textContent = [item.created_at || "", item.follower_id ? `WeChat ID: ${item.follower_id}` : ""].filter(Boolean).join(" · ");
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
        customerLink.textContent = "Open customer record";
        card.append(customerLink);
      }

      const controls = document.createElement("div");
      controls.className = "feedback-controls";
      const status = feedbackStatusSelect(item.follow_up_status);
      const note = document.createElement("textarea");
      note.maxLength = 2000;
      note.rows = 2;
      note.value = item.internal_note || "";
      note.placeholder = "Internal follow-up note";
      note.setAttribute("aria-label", "Internal follow-up note");
      const save = document.createElement("button");
      save.type = "button";
      save.className = "secondary";
      save.textContent = "Save follow-up";
      save.addEventListener("click", async () => {
        save.disabled = true;
        try {
          await api("/api/customer-feedback/" + encodeURIComponent(item.id), {
            method: "PATCH", body: JSON.stringify({follow_up_status: status.value, internal_note: note.value.trim()}),
          });
          await loadCustomerFeedback();
          toast("Follow-up saved");
        } catch (error) { showError(error); }
        finally { save.disabled = false; }
      });
      controls.append(status, note, save);

      const reply = document.createElement("div");
      reply.className = "feedback-reply-draft";
      const replyLabel = document.createElement("label");
      replyLabel.textContent = "Reply draft (copy and send through your usual WeChat workflow)";
      const draft = document.createElement("textarea");
      draft.readOnly = true;
      draft.rows = 2;
      draft.value = feedbackReplyDraft(item);
      replyLabel.append(draft);
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "secondary";
      copy.textContent = "Copy reply draft";
      copy.addEventListener("click", async () => {
        try {
          if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(draft.value);
          else {
            draft.focus();
            draft.select();
            if (!document.execCommand("copy")) throw new Error("Copy is unavailable. Select and copy the draft manually.");
          }
          toast("Draft copied; send it through WeChat when ready");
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
    $("feedback-status").textContent = `${count} feedback entries`;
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
      throw new Error(error.detail || "CSV export failed");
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
      toast("Invitation saved");
    } catch (error) { showError(error); }
    finally { button.disabled = false; }
  });
  $("faq-add").addEventListener("click", () => renderFaqGroups([...readFaqGroups(), {name: "", keywords: [], answer: ""}]));
  $("faq-save").addEventListener("click", async () => {
    try { await saveFaqGroups(readFaqGroups(), "FAQ saved"); } catch(error) { showError(error); }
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
      if (!imported || !Array.isArray(imported.groups)) throw new Error("The FAQ file must contain a groups array.");
      await saveFaqGroups(imported.groups, "FAQ imported and saved");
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
    preview.textContent = "Customer: " + text + "\nG4W: " + (
      activeForm ? "Starts the “" + activeForm.name + "” guided request form."
        : result.matched ? result.reply : "No keyword FAQ match. The message continues through published FAQ matching and creates a handoff ticket if no reliable answer matches."
    );
  });
  const leadStatuses = [
    ["in_progress", "In progress"], ["new", "New"], ["qualified", "Qualified"],
    ["completed", "Completed"], ["declined", "Declined"],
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
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
  };
  const renderLeadList = (leads) => {
    const list = $("lead-list");
    list.replaceChildren();
    list.classList.toggle("empty", leads.length === 0);
    if (!leads.length) {
      list.textContent = "No requests match these filters.";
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
      title.textContent = data.name || data.contact_name || data.phone || lead.id || "Request";
      const status = document.createElement("span");
      status.className = "lead-status";
      status.textContent = statusLabel.get(lead.status) || lead.status || "Unknown";
      heading.append(title, status);
      const metadata = document.createElement("p");
      metadata.className = "lead-metadata";
      metadata.textContent = [formConfig?.name || lead.form_id || "Lead form", lead.follower_id ? "WeChat ID: " + lead.follower_id : "", lead.source_menu ? "Source menu: " + lead.source_menu : "Direct request", leadDate(lead.created_at || lead.started_at)].filter(Boolean).join(" · ");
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
        summary.textContent = "Consent and conversation times";
        const consentText = document.createElement("p");
        consentText.className = "lead-consent";
        consentText.textContent = lead.consent_text;
        const time = document.createElement("small");
        time.textContent = [lead.consent_at && "Consent " + leadDate(lead.consent_at), lead.updated_at && "Updated " + leadDate(lead.updated_at), lead.completed_at && "Completed " + leadDate(lead.completed_at)].filter(Boolean).join(" · ");
        consent.append(summary, consentText, time);
        card.append(consent);
      }
      const controls = document.createElement("div");
      controls.className = "lead-card-controls";
      const statusSelect = document.createElement("select");
      statusSelect.setAttribute("aria-label", "Request status");
      for (const [value, label] of leadStatuses) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        statusSelect.append(option);
      }
      if (!leadStatuses.some(([value]) => value === lead.status)) {
        const option = document.createElement("option");
        option.value = lead.status;
        option.textContent = lead.status || "Unknown";
        statusSelect.append(option);
      }
      statusSelect.value = lead.status || "new";
      const tag = document.createElement("input");
      tag.maxLength = 80;
      tag.value = lead.tag || "";
      tag.placeholder = "Tag";
      tag.setAttribute("aria-label", "Request tag");
      const assignee = document.createElement("input");
      assignee.maxLength = 120;
      assignee.value = lead.assigned_to || "";
      assignee.placeholder = "Assign to";
      assignee.setAttribute("aria-label", "Assigned owner");
      const save = document.createElement("button");
      save.type = "button";
      save.className = "secondary";
      save.textContent = "Update";
      save.addEventListener("click", async () => {
        save.disabled = true;
        try {
          await api("/api/leads/" + encodeURIComponent(lead.id), {
            method: "PATCH", body: JSON.stringify({status: statusSelect.value, tag: tag.value.trim(), assigned_to: assignee.value.trim()}),
          });
          await loadLeads();
          toast("Request updated");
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
      throw new Error(error.detail || "Could not export requests.");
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
    $("faq-catalog-editor-title").textContent = "New FAQ";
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
    $("faq-catalog-count").textContent = faqs.length + (faqs.length === 1 ? " FAQ" : " FAQs");
    if (!faqs.length) {
      list.textContent = "Add an FAQ or import a CSV/JSON file.";
      return;
    }
    for (const faq of faqs) {
      const card = document.createElement("article");
      card.className = "faq-catalog-card";
      const heading = document.createElement("div");
      heading.className = "faq-catalog-card-heading";
      const title = document.createElement("strong");
      title.textContent = faq.question || faq.category || "FAQ";
      const status = document.createElement("span");
      status.className = "faq-catalog-status " + (faq.status || "draft");
      status.textContent = faq.status || "draft";
      heading.append(title, status);
      const details = document.createElement("p");
      details.className = "faq-catalog-meta";
      details.textContent = [faq.category, "Effective " + (faq.effective_date || "—"), Array.isArray(faq.keywords) ? faq.keywords.join(", ") : ""].filter(Boolean).join(" · ");
      const answer = document.createElement("p");
      answer.className = "faq-catalog-answer-preview";
      answer.textContent = faq.answer || "";
      const source = document.createElement("a");
      source.className = "faq-catalog-source-link";
      source.href = faq.source_url || "#";
      source.textContent = faq.source_url || "No source URL";
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      const actions = document.createElement("div");
      actions.className = "faq-catalog-card-actions";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "secondary";
      edit.textContent = "Edit";
      edit.addEventListener("click", () => {
        editingFaqId = faq.id;
        $("faq-catalog-editor-title").textContent = "Edit FAQ";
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
        publish.textContent = "Publish";
        publish.addEventListener("click", async () => {
          publish.disabled = true;
          try {
            await api("/api/faq-handoff/faqs/" + encodeURIComponent(faq.id) + "/publish", {method: "POST", body: JSON.stringify({})});
            await loadFaqCatalog();
            toast("FAQ published");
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
        archive.textContent = "Archive";
        archive.addEventListener("click", async () => {
          archive.disabled = true;
          try {
            await api("/api/faq-handoff/faqs/" + encodeURIComponent(faq.id) + "/archive", {method: "POST", body: JSON.stringify({})});
            await loadFaqCatalog();
            toast("FAQ archived");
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
      toast("FAQ saved");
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
      toast("Imported " + (result.imported ?? result.faqs?.length ?? 0) + " FAQs");
    } catch (error) {
      showError(error);
    } finally {
      event.currentTarget.value = "";
    }
  });
  resetFaqCatalogEditor();
  const handoffStatuses = [["open", "Open"], ["assigned", "Assigned"], ["resolved", "Resolved"]];
  const handoffDate = (value) => {
    if (!value) return "";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
  };
  const renderHandoffTickets = (tickets) => {
    const list = $("faq-handoff-list");
    list.replaceChildren();
    list.classList.toggle("empty", tickets.length === 0);
    $("faq-handoff-count").textContent = tickets.length + (tickets.length === 1 ? " ticket" : " tickets");
    if (!tickets.length) {
      list.textContent = "No unresolved chats need a reply.";
      return;
    }
    for (const ticket of tickets) {
      const card = document.createElement("article");
      card.className = "handoff-ticket";
      const heading = document.createElement("div");
      heading.className = "handoff-ticket-heading";
      const title = document.createElement("strong");
      title.textContent = ticket.question || "Customer question";
      const status = document.createElement("span");
      status.className = "handoff-status";
      status.textContent = ticket.status || "open";
      heading.append(title, status);
      card.append(heading);

      const metadata = document.createElement("p");
      metadata.className = "handoff-metadata";
      metadata.textContent = [
        ticket.customer_id || ticket.follower_id || "Customer",
        ticket.reason,
        handoffDate(ticket.created_at),
      ].filter(Boolean).join(" · ");
      card.append(metadata);

      const conversationMessages = Array.isArray(ticket.messages) ? ticket.messages : [];
      if (conversationMessages.length > 1) {
        const conversation = document.createElement("details");
        conversation.className = "handoff-conversation";
        const summary = document.createElement("summary");
        summary.textContent = "Conversation (" + conversationMessages.length + " messages)";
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
      assignee.placeholder = "Assign to operator";
      assignee.setAttribute("aria-label", "Assigned operator");
      const statusSelect = document.createElement("select");
      statusSelect.setAttribute("aria-label", "Ticket status");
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
      update.textContent = "Save";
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
          toast("Handoff ticket updated");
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
      notesSummary.textContent = "Internal notes (" + existingNotes.length + ")";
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
        emptyNote.textContent = "No internal notes yet.";
        noteList.append(emptyNote);
      }
      notes.append(noteList);
      const noteForm = document.createElement("form");
      noteForm.className = "handoff-note-form";
      const noteInput = document.createElement("input");
      noteInput.name = "text";
      noteInput.maxLength = 2000;
      noteInput.placeholder = "Add an internal note";
      noteInput.setAttribute("aria-label", "Internal note");
      noteInput.required = true;
      const noteButton = document.createElement("button");
      noteButton.type = "submit";
      noteButton.className = "secondary";
      noteButton.textContent = "Add note";
      noteForm.append(noteInput, noteButton);
      noteForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        noteButton.disabled = true;
        try {
          await api("/api/faq-handoff/tickets/" + encodeURIComponent(ticket.id) + "/notes", {
            method: "POST", body: JSON.stringify({text: noteInput.value.trim()}),
          });
          await loadHandoffTickets();
          toast("Internal note added");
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
      replyLabel.textContent = "Suggested reply";
      const reply = document.createElement("textarea");
      reply.className = "handoff-reply";
      reply.rows = 3;
      reply.maxLength = 2000;
      reply.value = ticket.suggested_reply || "";
      reply.setAttribute("aria-label", "Suggested customer reply");
      replyLabel.append(reply);
      card.append(replyLabel);
      const replyActions = document.createElement("div");
      replyActions.className = "handoff-reply-actions";
      const generate = document.createElement("button");
      generate.type = "button";
      generate.className = "secondary";
      generate.textContent = "Generate reply";
      generate.addEventListener("click", async () => {
        generate.disabled = true;
        try {
          const result = await api("/api/faq-handoff/tickets/" + encodeURIComponent(ticket.id) + "/response", {
            method: "POST", body: JSON.stringify({}),
          });
          reply.value = result.response || "";
          toast("Reply generated");
        } catch (error) {
          showError(error);
        } finally {
          generate.disabled = false;
        }
      });
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "secondary";
      copy.textContent = "Copy reply";
      copy.addEventListener("click", async () => {
        if (!reply.value.trim()) {
          toast("Generate a reply first");
          return;
        }
        try {
          await navigator.clipboard.writeText(reply.value);
          toast("Reply copied");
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
  submitForm("memory-form",async(form,element)=>{await api("/api/memory",{method:"POST",body:JSON.stringify(Object.fromEntries(form))});element.reset();await refresh();toast("Fact saved");});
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
      text.textContent = "Permanently erase “" + run.steps[0].args.topic + "”?";
      const approve = document.createElement("button");
      approve.className = "confirm";
      approve.textContent = "Approve permanent erasure";
      const cancel = document.createElement("button");
      cancel.textContent = "Cancel request";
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
    if (!result.hits.length) results.textContent = "No matching chunks.";
    for (const hit of result.hits) {
      const item = document.createElement("div");
      item.className = "result";
      const title = document.createElement("strong");
      title.textContent = hit.title + " · " + (hit.section || "source");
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
  submitForm("ingest-form",async(form,element)=>{const result=await api("/api/documents",{method:"POST",body:JSON.stringify(Object.fromEntries(form))});element.reset();toast("Indexed "+(result.chunk_count || result.chunks || 1)+" chunk(s)");});
  submitForm("reminder-form",async(form,element)=>{const date=new Date(form.get("due_at"));await api("/api/reminders",{method:"POST",body:JSON.stringify({content:form.get("content"),due_at:date.toISOString()})});element.reset();await refresh();toast("Reminder scheduled");});
  submitForm("research-form",async(form,element)=>{const result=await api("/api/workflows",{method:"POST",body:JSON.stringify({query:form.get("query")})});element.reset();toast("Workflow "+result.run_id+" started");await refresh();});
  const emptyAppointmentSettings = () => ({
    services: [], weekly_availability: {}, blackout_dates: [], slot_capacity: 1,
    confirmation_template: "Confirmed: {service} on {date} at {time}. Name: {name}, phone: {phone}.",
  });
  const markAppointmentDraft = () => { $("appointment-status").textContent = "Unsaved changes"; };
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
      activeLabel.append(active, document.createTextNode("Available to book"));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "menu-remove";
      remove.textContent = "Remove service";
      remove.addEventListener("click", () => {
        appointmentSettings.services = appointmentSettings.services.filter((item) => item.id !== service.id);
        markAppointmentDraft();
        renderAppointmentServices();
      });
      heading.append(activeLabel, remove);
      card.append(heading);
      card.append(appointmentField("Service name", service.name, (value) => { service.name = value; }, {maxLength: 100}));
      card.append(appointmentField("Description", service.description, (value) => { service.description = value; }, {maxLength: 500, multiline: true}));
      card.append(appointmentField("Duration (minutes)", service.duration_minutes, (value) => {
        service.duration_minutes = Number(value) || 0;
      }, {type: "number", min: 5, max: 480}));
      container.append(card);
    }
    container.classList.toggle("empty", appointmentSettings.services.length === 0);
    if (!appointmentSettings.services.length) container.textContent = "Add a service so customers can start an appointment.";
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
      add.textContent = "Add time range";
      add.disabled = intervals.length >= 12;
      add.addEventListener("click", () => {
        const next = nextWeeklyInterval(appointmentSettings.weekly_availability[day.key] || []);
        if (!next) {
          toast("No open time range is available on " + day.label + ".");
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
        start.setAttribute("aria-label", day.label + " range " + (index + 1) + " start time");
        const end = document.createElement("input");
        end.type = "time";
        end.value = range.end || "17:00";
        end.setAttribute("aria-label", day.label + " range " + (index + 1) + " end time");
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
        remove.textContent = "Remove";
        remove.setAttribute("aria-label", "Remove " + day.label + " time range " + (index + 1));
        remove.addEventListener("click", () => {
          const updated = (appointmentSettings.weekly_availability[day.key] || []).filter((_, rangeIndex) => rangeIndex !== index);
          setWeeklyHours(day.key, updated);
          renderAppointmentWeekly();
        });
        row.append(start, document.createTextNode("to"), end, remove);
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
      remove.setAttribute("aria-label", "Remove blackout date " + date);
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
    $("appointment-status").textContent = "Settings loaded";
  };
  const dateTimeLabel = (booking) => {
    const value = booking.start || booking.starts_at || booking.slot_start || booking.date_time || "";
    if (!value) return [booking.date || "", booking.time || ""].filter(Boolean).join(" · ") || "Time not set";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return String(value).replace("T", " ");
    return new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"}).format(parsed);
  };
  const updateAppointment = async (booking, action, button) => {
    button.disabled = true;
    try {
      await api("/api/appointments/" + encodeURIComponent(booking.id) + "/" + action, {method: "POST"});
      toast(action === "confirm" ? "Appointment confirmed" : "Appointment cancelled");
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
      container.textContent = "No appointments yet.";
      return;
    }
    for (const booking of appointments) {
      const item = document.createElement("article");
      item.className = "appointment-booking";
      const top = document.createElement("div");
      top.className = "appointment-booking-top";
      const service = document.createElement("strong");
      service.textContent = booking.service_name || booking.service || booking.service_id || "Appointment";
      const status = document.createElement("span");
      const bookingStatus = String(booking.status || "confirmed").toLowerCase();
      status.className = "appointment-booking-status" +
        (bookingStatus === "pending" ? " pending" : (["cancelled", "canceled"].includes(bookingStatus) ? " cancelled" : ""));
      status.textContent = bookingStatus === "pending" ? "Awaiting confirmation" : bookingStatus;
      top.append(service, status);
      const details = document.createElement("p");
      details.textContent = dateTimeLabel(booking);
      const contact = document.createElement("p");
      contact.textContent = [
        booking.code ? "Booking " + booking.code : "",
        booking.name,
        booking.phone,
        booking.follower_id,
      ].filter(Boolean).join(" · ") || "Contact not provided";
      item.append(top, details, contact);
      if (["pending", "confirmed"].includes(bookingStatus)) {
        const actions = document.createElement("div");
        actions.className = "appointment-actions";
        if (bookingStatus === "pending") {
          const confirm = document.createElement("button");
          confirm.type = "button";
          confirm.className = "primary";
          confirm.textContent = "Confirm booking";
          confirm.addEventListener("click", () => updateAppointment(booking, "confirm", confirm));
          actions.append(confirm);
        }
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "danger";
        cancel.textContent = "Cancel booking";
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
        $("appointment-status").textContent = "Saved";
        toast("Appointment settings saved");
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
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "secondary";
      edit.textContent = "编辑资料";
      edit.addEventListener("click", () => beginResourceEdit?.(resource));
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
      actions.append(edit, toggle);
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
    const deliveryChoice = document.querySelector(".resource-delivery-choice");
    const button = $("resource-create-button");
    const cancelEdit = $("resource-cancel-edit");
    const defaultFileHelp = "公众号回调会回复文件下载链接，请确保服务器可从公网访问。";
    let editingResource = null;
    const resetEditor = () => {
      editingResource = null;
      form.reset();
      button.textContent = "保存并上架";
      cancelEdit.hidden = true;
      deliveryChoice.hidden = false;
      fileHelp.textContent = defaultFileHelp;
      updateDeliveryFields();
    };
    const updateDeliveryFields = () => {
      const isFile = document.querySelector('input[name="resource-delivery-kind"]:checked').value === "file";
      deliveryChoice.hidden = Boolean(editingResource);
      linkField.hidden = isFile;
      fileField.hidden = !isFile || Boolean(editingResource);
      fileHelp.hidden = !isFile;
      if (editingResource?.delivery_type === "file") {
        fileHelp.textContent = "修改名称、说明或关键词不会替换已上传文件。";
      } else {
        fileHelp.textContent = defaultFileHelp;
      }
      $("resource-download-url").required = !isFile;
      $("resource-file").required = isFile && !editingResource;
    };
    beginResourceEdit = (resource) => {
      editingResource = resource;
      $("resource-name").value = resource.name || "";
      $("resource-description").value = resource.description || "";
      $("resource-keyword").value = resource.keyword || "";
      $("resource-download-url").value = resource.download_url || "";
      document.querySelector(`input[name="resource-delivery-kind"][value="${resource.delivery_type === "file" ? "file" : "link"}"]`).checked = true;
      button.textContent = "保存修改";
      cancelEdit.hidden = false;
      updateDeliveryFields();
      form.scrollIntoView({behavior: "smooth", block: "start"});
      $("resource-name").focus({preventScroll: true});
    };
    document.querySelectorAll('input[name="resource-delivery-kind"]').forEach((input) => {
      input.addEventListener("change", updateDeliveryFields);
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      button.disabled = true;
      setResourceStatus("正在保存…");
      try {
        const fields = {
          name: $("resource-name").value.trim(),
          description: $("resource-description").value.trim(),
          keyword: $("resource-keyword").value.trim(),
        };
        const kind = document.querySelector('input[name="resource-delivery-kind"]:checked').value;
        if (editingResource) {
          const payload = {
            ...fields,
            download_url: editingResource.delivery_type === "link" ? $("resource-download-url").value.trim() : null,
          };
          await api("/api/resources/" + encodeURIComponent(editingResource.id), {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          resetEditor();
          await loadResources();
          toast("资料已更新");
        } else if (kind === "file") {
          const file = $("resource-file").files[0];
          if (!file) throw new Error("请选择要上传的文件。");
          const query = new URLSearchParams(fields);
          await api("/api/resources/upload?" + query.toString(), {
            method: "POST",
            body: file,
            headers: {"Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(file.name)},
          });
          resetEditor();
          await loadResources();
          toast("资料已保存并上架");
        } else {
          await api("/api/resources", {
            method: "POST",
            body: JSON.stringify({...fields, download_url: $("resource-download-url").value.trim()}),
          });
          resetEditor();
          await loadResources();
          toast("资料已保存并上架");
        }
      } catch (error) {
        setResourceStatus("保存失败");
        showError(error);
      } finally {
        button.disabled = false;
      }
    });
    cancelEdit.addEventListener("click", resetEditor);
    $("resource-pickup-refresh").addEventListener("click", () => loadResources().catch(showError));
  };
  const localDateTimeValue = (value) => {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (number) => String(number).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  };
  const pollStatusLabel = (status) => ({draft: "草稿", published: "进行中", active: "进行中", closed: "已关闭", expired: "已截止"})[status] || status || "未知状态";
  const renderReaderPollResults = (container, result) => {
    const heading = document.createElement("div");
    heading.className = "reader-poll-results-heading";
    const total = Number(result.total || 0);
    heading.innerHTML = `<strong>投票结果</strong><span>${total} 人参与</span>`;
    const options = document.createElement("div");
    options.className = "reader-poll-results";
    for (const option of result.options || []) {
      const votes = Number(option.votes || 0);
      const percent = total ? Math.round(votes * 100 / total) : 0;
      const row = document.createElement("div");
      row.className = "reader-poll-result";
      row.innerHTML = `<div class="reader-poll-result-label"><span>${esc(option.text)}</span><strong>${votes} 票 · ${percent}%</strong></div><div class="reader-poll-result-track"><span style="width:${percent}%"></span></div>`;
      options.append(row);
    }
    container.replaceChildren(heading, options);
  };
  const renderReaderPolls = () => {
    const container = $("reader-poll-list");
    container.replaceChildren();
    container.classList.toggle("empty", readerPolls.length === 0);
    if (!readerPolls.length) {
      container.textContent = "暂无投票";
      return;
    }
    for (const poll of readerPolls) {
      const id = String(poll.id ?? poll.poll_id ?? "");
      const status = String(poll.status || "draft");
      const options = Array.isArray(poll.options) ? poll.options.map((option) => typeof option === "string" ? option : option.text).filter(Boolean) : [];
      const card = document.createElement("article");
      card.className = "reader-poll-card";
      card.dataset.pollId = id;
      const heading = document.createElement("div");
      heading.className = "reader-poll-card-heading";
      heading.innerHTML = `<div><strong>${esc(poll.title)}</strong><small>关键词：${esc(poll.keyword)} · 截止：${esc(poll.deadline ? new Date(poll.deadline).toLocaleString() : "未设置")}</small></div><span class="reader-poll-state ${esc(status)}">${esc(pollStatusLabel(status))}</span>`;
      const optionList = document.createElement("p");
      optionList.className = "reader-poll-option-summary";
      optionList.textContent = options.join(" / ");
      const actions = document.createElement("div");
      actions.className = "reader-poll-actions";
      if (status === "draft") actions.innerHTML = `<button class="secondary" data-action="edit" type="button">编辑</button><button class="primary" data-action="publish" type="button">发布</button>`;
      if (status === "published" || status === "active") actions.innerHTML = `<button class="secondary" data-action="results" type="button">查看汇总</button><button class="secondary" data-action="csv" type="button">下载 CSV</button><button class="danger" data-action="close" type="button">关闭投票</button>`;
      if (status === "closed" || status === "expired") actions.innerHTML = `<button class="secondary" data-action="results" type="button">查看汇总</button><button class="secondary" data-action="csv" type="button">下载 CSV</button>`;
      const results = document.createElement("div");
      results.className = "reader-poll-result-wrap";
      card.append(heading, optionList, actions, results);
      container.append(card);
    }
  };
  const loadReaderPolls = async () => {
    const data = await api("/api/reader-polls");
    readerPolls = Array.isArray(data) ? data : data.polls || [];
    renderReaderPolls();
    const status = $("reader-polls-status");
    status.textContent = `${readerPolls.length} 个投票`;
    status.classList.toggle("menu-published", readerPolls.length > 0);
  };
  const resetReaderPollForm = () => {
    $("reader-poll-form").reset();
    $("reader-poll-id").value = "";
    $("reader-poll-editor-title").textContent = "创建投票";
    $("reader-poll-save").textContent = "保存投票";
    $("reader-poll-cancel").hidden = true;
  };
  $("reader-poll-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const id = $("reader-poll-id").value;
    const options = $("reader-poll-options").value.split(/\r?\n/).map((option) => option.trim()).filter(Boolean);
    const deadline = new Date($("reader-poll-deadline").value);
    if (options.length < 2) {
      showError(new Error("请至少填写两个选项"));
      return;
    }
    if (Number.isNaN(deadline.getTime())) {
      showError(new Error("请设置有效的截止时间"));
      return;
    }
    try {
      await api(id ? `/api/reader-polls/${encodeURIComponent(id)}` : "/api/reader-polls", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify({
          title: $("reader-poll-title").value.trim(),
          keyword: $("reader-poll-keyword").value.trim(),
          options,
          deadline: deadline.toISOString(),
        }),
      });
      resetReaderPollForm();
      await loadReaderPolls();
      toast(id ? "投票已更新" : "投票已创建");
    } catch (error) { showError(error); }
  });
  $("reader-poll-cancel").addEventListener("click", resetReaderPollForm);
  $("reader-polls-refresh").addEventListener("click", () => loadReaderPolls().catch(showError));
  $("reader-poll-list").addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const card = button.closest(".reader-poll-card");
    const id = card?.dataset.pollId;
    const poll = readerPolls.find((item) => String(item.id ?? item.poll_id) === id);
    if (!poll || !id) return;
    const action = button.dataset.action;
    if (action === "edit") {
      $("reader-poll-id").value = id;
      $("reader-poll-title").value = poll.title || "";
      $("reader-poll-keyword").value = poll.keyword || "";
      $("reader-poll-options").value = (poll.options || []).map((option) => typeof option === "string" ? option : option.text).join("\n");
      $("reader-poll-deadline").value = localDateTimeValue(poll.deadline);
      $("reader-poll-editor-title").textContent = "编辑投票";
      $("reader-poll-save").textContent = "保存修改";
      $("reader-poll-cancel").hidden = false;
      $("reader-poll-title").focus();
      return;
    }
    try {
      if (action === "publish" || action === "close") {
        const label = action === "publish" ? "发布" : "关闭";
        if (!window.confirm(`确定${label}「${poll.title}」？`)) return;
        await api(`/api/reader-polls/${encodeURIComponent(id)}/${action}`, {method: "POST"});
        await loadReaderPolls();
        toast(action === "publish" ? "投票已发布" : "投票已关闭");
      } else if (action === "results") {
        const result = await api(`/api/reader-polls/${encodeURIComponent(id)}/results`);
        renderReaderPollResults(card.querySelector(".reader-poll-result-wrap"), result);
      } else if (action === "csv") {
        const response = await fetch(`/api/reader-polls/${encodeURIComponent(id)}/export.csv`, {headers: authHeaders()});
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          throw new Error(data.detail || "下载汇总失败");
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `投票汇总-${id}.csv`;
        link.click();
        URL.revokeObjectURL(url);
      }
    } catch (error) { showError(error); }
  });
  const setConnection = (label, online = false) => {
    $("connection").textContent = label;
    document.querySelector(".pulse").classList.toggle("online", online);
  };
  const showLogin = () => {
    setConnection("Authentication required");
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
        if (!response.ok || !response.body) throw new Error("Event stream unavailable");
        setConnection("Connected", true);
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
        setConnection("Reconnecting…");
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    }
  };
  const connect = async () => {
    stream?.abort();
    stream = new AbortController();
    try {
      const info = await api("/api/info");
      $("mode").textContent = info.mode === "model" ? "MODEL ENABLED" : "LOCAL MODE";
      if (info.token_required && !sessionStorage.getItem(tokenKey)) {
        showLogin();
        return;
      }
      await refresh();
      await loadLeadForms();
      await loadFaqGroups();
      await loadServiceMenu();
      await loadResources();
      await loadAppointmentSettings();
      await loadAppointments();
      await loadLeads();
      await loadFaqCatalog();
      await loadHandoffTickets();
      await loadOrderLookupStatus();
      await loadServiceOrders();
      await loadReaderPolls();
      await loadCustomerFeedbackPanel();
      $("auth-form").hidden = true;
      setConnection("Connected", true);
      void followEvents(stream.signal);
    } catch (error) {
      if (error.status === 401) {
        sessionStorage.removeItem(tokenKey);
        showLogin();
      } else {
        setConnection("Offline");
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
  bindAppointments();
  // Workflows can make progress between chat and reminder events.
  setInterval(() => {
    if ($("connection").textContent === "Connected" && !document.hidden) {
      refresh().catch(showError);
      loadAppointments().catch(showError);
      loadHandoffTickets().catch(showError);
    }
  }, 2000);
  void connect();
})();
