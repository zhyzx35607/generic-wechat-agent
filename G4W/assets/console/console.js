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
  let previewPath = [];
  let previewAnswer = null;
  let previewExited = false;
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
      else normalized.answer = String(node.answer ?? "");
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
          card.append(answer);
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
        else previewAnswer = node.answer || "";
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
  const readFaqGroups = () => [...$("faq-groups").querySelectorAll(".faq-group")].map((row) => ({
    name: row.querySelector(".faq-name").value.trim(),
    keywords: row.querySelector(".faq-keywords").value.split(",").map((item) => item.trim()).filter(Boolean),
    answer: row.querySelector(".faq-answer").value.trim(),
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
      container.append(row);
    }
  };
  const loadFaqGroups = async () => {
    const config = await api("/api/keyword-faq");
    renderFaqGroups(config.groups || []);
  };
  const saveFaqGroups = async (groups, successMessage) => {
    if (groups.some((group) => !group.name || !group.keywords.length || !group.answer)) {
      throw new Error("Fill in each topic name, at least one keyword, and its reply before saving.");
    }
    const config = await api("/api/keyword-faq", {method: "PUT", body: JSON.stringify({groups})});
    renderFaqGroups(config.groups || []);
    toast(successMessage);
  };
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
    const groups = readFaqGroups().filter((group) => group.name && group.keywords.length && group.answer);
    const result = await api("/api/keyword-faq/preview", {
      method: "POST",
      body: JSON.stringify({groups, text}),
    });
    const preview = $("faq-preview");
    preview.classList.remove("empty");
    preview.textContent = "Customer: " + text + "\nG4W: " + (
      result.matched ? result.reply : "No FAQ match. The message continues to the AI reply."
    );
  });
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
      card.append(appointmentField("Description", service.description, (value) => { service.description = value; }, {maxLength: 300, multiline: true}));
      card.append(appointmentField("Duration (minutes)", service.duration_minutes, (value) => {
        service.duration_minutes = Number(value) || 0;
      }, {type: "number", min: 5, max: 480}));
      container.append(card);
    }
    container.classList.toggle("empty", appointmentSettings.services.length === 0);
    if (!appointmentSettings.services.length) container.textContent = "Add a service so customers can start an appointment.";
  };
  const setWeeklyHours = (day, enabled, start, end) => {
    appointmentSettings.weekly_availability[day] = enabled ? [{start, end}] : [];
  };
  const renderAppointmentWeekly = () => {
    const container = $("appointment-weekly");
    container.replaceChildren();
    for (const day of appointmentDays) {
      const intervals = appointmentSettings.weekly_availability[day.key] || [];
      const hours = intervals[0] || {start: "09:00", end: "17:00"};
      const row = document.createElement("div");
      row.className = "appointment-day-row";
      const label = document.createElement("label");
      label.className = "appointment-day-name";
      const enabled = document.createElement("input");
      enabled.type = "checkbox";
      enabled.checked = intervals.length > 0;
      label.append(enabled, document.createTextNode(day.label));
      const start = document.createElement("input");
      start.type = "time";
      start.value = hours.start || "09:00";
      start.setAttribute("aria-label", day.label + " start time");
      const end = document.createElement("input");
      end.type = "time";
      end.value = hours.end || "17:00";
      end.setAttribute("aria-label", day.label + " end time");
      const update = () => setWeeklyHours(day.key, enabled.checked, start.value || "09:00", end.value || "17:00");
      enabled.addEventListener("change", update);
      start.addEventListener("input", update);
      end.addEventListener("input", update);
      row.append(label, start, document.createTextNode("to"), end);
      container.append(row);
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
      status.className = "appointment-booking-status" + (["cancelled", "canceled"].includes(bookingStatus) ? " cancelled" : "");
      status.textContent = bookingStatus;
      top.append(service, status);
      const details = document.createElement("p");
      details.textContent = dateTimeLabel(booking);
      const contact = document.createElement("p");
      contact.textContent = [booking.name, booking.phone].filter(Boolean).join(" · ") || booking.follower_id || "Contact not provided";
      item.append(top, details, contact);
      if (bookingStatus === "confirmed") {
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "danger";
        cancel.textContent = "Cancel booking";
        cancel.addEventListener("click", async () => {
          cancel.disabled = true;
          try {
            await api("/api/appointments/" + encodeURIComponent(booking.id) + "/cancel", {method: "POST"});
            toast("Appointment cancelled");
            await loadAppointments();
          } catch (error) {
            showError(error);
          } finally {
            cancel.disabled = false;
          }
        });
        item.append(cancel);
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
      await loadFaqGroups();
      await loadServiceMenu();
      await loadAppointmentSettings();
      await loadAppointments();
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
  bindAppointments();
  // Workflows can make progress between chat and reminder events.
  setInterval(() => {
    if ($("connection").textContent === "Connected" && !document.hidden) {
      refresh().catch(showError);
      loadAppointments().catch(showError);
    }
  }, 2000);
  void connect();
})();
