"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  let stream = null;
  let cursor = 0;
  let refreshSequence = 0;
  let displayedConversation = "";
  let latestErasure = null;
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
  // Workflows can make progress between chat and reminder events.
  setInterval(() => {
    if ($("connection").textContent === "Connected" && !document.hidden) {
      refresh().catch(showError);
    }
  }, 2000);
  void connect();
})();
