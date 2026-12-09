"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  const apiBase = "/api/scheduled-posts";
  let users = [];
  let jobs = [];
  let editingId = "";
  let previewFresh = false;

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
      throw new Error(typeof data.detail === "string" ? data.detail : "请求失败，请检查网络或控制台访问令牌。");
    }
    return data;
  };
  const notice = (message = "", error = false) => {
    $("notice").textContent = message;
    $("notice").classList.toggle("error", error);
  };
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
  const setDefaultTime = () => {
    const minimum = Math.ceil(Date.now() / 60000) * 60 + 60;
    $("send-at").min = shanghaiInputDate(minimum);
    $("send-at").value = shanghaiInputDate(minimum + 3600);
  };
  const selectedIds = () => new Set(Array.from(document.querySelectorAll("#recipient-list input:checked"), (input) => input.value));
  const setPreviewStale = () => {
    previewFresh = false;
    if (!$("preview").classList.contains("empty")) {
      $("preview").classList.add("empty");
      $("preview").textContent = "消息已修改，请重新预览。";
    }
  };
  const renderUsers = (selected = selectedIds()) => {
    const list = $("recipient-list");
    list.replaceChildren();
    if (!users.length) {
      list.classList.add("empty");
      list.textContent = "暂无可选微信用户。用户先向公众号发送消息后，会出现在这里。";
      updateRecipientCount();
      return;
    }
    list.classList.remove("empty");
    for (const user of users) {
      const row = document.createElement("label");
      row.className = "recipient" + (user.can_send ? "" : " unavailable");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = user.id;
      checkbox.checked = selected.has(user.id);
      checkbox.disabled = !user.can_send && !checkbox.checked;
      checkbox.addEventListener("change", () => { updateRecipientCount(); setPreviewStale(); });
      const identity = document.createElement("span");
      identity.className = "recipient-identity";
      const name = document.createElement("strong");
      name.textContent = user.name || user.id;
      const detail = document.createElement("small");
      detail.textContent = user.can_send
        ? `最近联系：${shanghaiDate(Date.parse(user.last_customer_message_at) / 1000)}`
        : (user.reason || "当前不在可发送时间窗口内");
      identity.append(name, detail);
      row.append(checkbox, identity);
      list.append(row);
    }
    updateRecipientCount();
  };
  const updateRecipientCount = () => {
    const selected = selectedIds().size;
    const sendable = users.filter((user) => user.can_send).length;
    $("recipient-count").textContent = `${users.length} 位联系人 · ${sendable} 位当前可发送 · 已选 ${selected} 位`;
  };
  const payload = () => {
    const selected = selectedIds();
    return {
      title: $("post-title").value.trim(),
      content: $("post-content").value.trim(),
      send_at: $("send-at").value,
      recipients: users.filter((user) => selected.has(user.id)).map((user) => ({id: user.id, name: user.name || user.id})),
    };
  };
  const statusLabel = (status) => ({
    scheduled: "待发送", sending: "发送中", sent: "已发送", partial: "部分成功", failed: "发送失败", cancelled: "已取消",
  }[status] || status || "未知状态");
  const clearEditor = () => {
    editingId = "";
    previewFresh = false;
    $("post-form").reset();
    $("editor-heading").textContent = "新建消息";
    $("editor-status").textContent = "新建";
    $("editor-status").className = "status-tag";
    $("save-button").textContent = "创建定时消息";
    $("exit-edit").hidden = true;
    $("preview").classList.add("empty");
    $("preview").textContent = "填写消息并点击“预览消息”。";
    renderUsers(new Set());
    setDefaultTime();
  };
  const renderJobs = () => {
    const list = $("post-list");
    list.replaceChildren();
    const pending = jobs.filter((job) => job.status === "scheduled").length;
    $("list-status").textContent = `${pending} 条待发送 · 共 ${jobs.length} 条记录`;
    if (!jobs.length) {
      list.classList.add("empty");
      list.textContent = "暂无定时消息。编写一条消息后，可在此查看发送状态。";
      return;
    }
    list.classList.remove("empty");
    for (const job of [...jobs].reverse()) {
      const card = document.createElement("article");
      card.className = "post-card";
      const heading = document.createElement("div");
      heading.className = "post-card-heading";
      const title = document.createElement("strong");
      title.textContent = job.title || "未命名消息";
      const state = document.createElement("span");
      state.className = "post-state " + (job.status || "");
      state.textContent = statusLabel(job.status);
      heading.append(title, state);
      const meta = document.createElement("div");
      meta.className = "post-card-meta";
      const recipients = job.recipients || [];
      const names = recipients.map((recipient) => recipient.name || recipient.id).join("、");
      const resultSummary = job.status === "scheduled" || job.status === "sending"
        ? `接收用户 ${recipients.length} 位`
        : `发送成功 ${job.sent_count || 0} 位 · 失败 ${job.failed_count || 0} 位`;
      meta.textContent = `发送时间：${shanghaiDate(job.send_at)}（北京时间） · ${resultSummary} · ${names}`;
      const content = document.createElement("p");
      content.className = "post-card-content";
      content.textContent = job.content || "";
      card.append(heading, meta, content);
      if (job.results?.length) {
        const details = document.createElement("details");
        details.className = "post-results";
        const summary = document.createElement("summary");
        summary.textContent = `查看发送结果（${job.results.length}）`;
        const resultList = document.createElement("ul");
        for (const result of job.results) {
          const item = document.createElement("li");
          item.textContent = `${result.name || result.user_id}：${result.status === "sent" ? "已发送" : "发送失败"}${result.error ? `，${result.error}` : ""}`;
          resultList.append(item);
        }
        details.append(summary, resultList);
        card.append(details);
      }
      if (job.status === "scheduled") {
        const actions = document.createElement("div");
        actions.className = "post-card-actions";
        const edit = document.createElement("button");
        edit.type = "button";
        edit.className = "button secondary";
        edit.textContent = "编辑";
        edit.addEventListener("click", () => editJob(job));
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "button secondary";
        cancel.textContent = "取消消息";
        cancel.addEventListener("click", () => cancelJob(job).catch((error) => notice(error.message, true)));
        actions.append(edit, cancel);
        card.append(actions);
      }
      list.append(card);
    }
  };
  const load = async () => {
    try {
      const [userData, jobData] = await Promise.all([api("/api/broadcast-users"), api(apiBase)]);
      users = Array.isArray(userData.users) ? userData.users : [];
      jobs = Array.isArray(jobData.schedules) ? jobData.schedules : Array.isArray(jobData.jobs) ? jobData.jobs : [];
      renderUsers();
      renderJobs();
      notice("");
    } catch (error) {
      $("list-status").textContent = "加载失败";
      notice(error.message, true);
      throw error;
    }
  };
  const editJob = (job) => {
    editingId = job.id;
    previewFresh = false;
    $("post-title").value = job.title || "";
    $("post-content").value = job.content || "";
    $("send-at").value = shanghaiInputDate(job.send_at);
    $("send-at").min = shanghaiInputDate(Math.ceil(Date.now() / 60000) * 60 + 60);
    $("editor-heading").textContent = "编辑定时消息";
    $("editor-status").textContent = "待发送";
    $("editor-status").className = "status-tag editing";
    $("save-button").textContent = "保存修改";
    $("exit-edit").hidden = false;
    $("preview").classList.add("empty");
    $("preview").textContent = "编辑后请重新预览，再保存修改。";
    renderUsers(new Set((job.recipients || []).map((recipient) => recipient.id)));
    $("post-title").focus();
    window.scrollTo({top: 0, behavior: "smooth"});
  };
  const cancelJob = async (job) => {
    if (!window.confirm(`确认取消“${job.title}”这条定时消息？`)) return;
    await api(`${apiBase}/${encodeURIComponent(job.id)}/cancel`, {method: "POST", body: JSON.stringify({})});
    await load();
    notice("定时消息已取消。");
  };

  for (const id of ["post-title", "post-content", "send-at"]) $(id).addEventListener("input", setPreviewStale);
  $("new-post").addEventListener("click", clearEditor);
  $("exit-edit").addEventListener("click", clearEditor);
  $("select-sendable").addEventListener("click", () => {
    renderUsers(new Set(users.filter((user) => user.can_send).map((user) => user.id)));
    setPreviewStale();
  });
  $("refresh").addEventListener("click", () => load().catch(() => {}));
  $("preview-button").addEventListener("click", async () => {
    if (!$("post-form").reportValidity()) return;
    try {
      const result = await api(`${apiBase}/preview`, {method: "POST", body: JSON.stringify(payload())});
      const preview = result.preview || result;
      const container = $("preview");
      container.classList.remove("empty");
      const meta = document.createElement("span");
      meta.className = "preview-meta";
      meta.textContent = `${Number(result.recipient_count ?? preview.recipient_count) || 0} 位接收用户 · ${shanghaiDate(preview.send_at || result.send_at)}（北京时间）`;
      const title = document.createElement("strong");
      title.textContent = preview.title || payload().title;
      const content = document.createElement("div");
      content.textContent = preview.content || payload().content;
      container.replaceChildren(meta, title, content);
      previewFresh = true;
      notice("预览已更新。", false);
    } catch (error) { notice(error.message, true); }
  });
  $("post-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!previewFresh) {
      notice("请先预览当前消息，再保存。", true);
      $("preview-button").focus();
      return;
    }
    const button = $("save-button");
    button.disabled = true;
    try {
      await api(editingId ? `${apiBase}/${encodeURIComponent(editingId)}` : apiBase, {
        method: editingId ? "PUT" : "POST", body: JSON.stringify(payload()),
      });
      clearEditor();
      await load();
      notice("定时消息已保存。将按设定时间自动发送。", false);
    } catch (error) { notice(error.message, true); }
    finally { button.disabled = false; }
  });
  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    try {
      await load();
      $("auth-form").hidden = true;
      notice("控制台已解锁。", false);
    } catch (error) {
      sessionStorage.removeItem(tokenKey);
      notice(error.message, true);
    }
  });

  setDefaultTime();
  load().catch(() => { $("auth-form").hidden = false; });
})();
