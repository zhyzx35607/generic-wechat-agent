"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  let events = [];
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
      throw new Error(typeof data.detail === "string" ? data.detail : "请求失败，请检查网络或控制台访问令牌。");
    }
    return data;
  };
  const showNotice = (message) => { $("notice").textContent = message || ""; };
  const eventFrom = (data) => data.event || data;
  const eventListFrom = (data) => Array.isArray(data) ? data : data.events || [];
  const statusText = (status) => ({draft: "草稿", published: "报名中", stopped: "已停止"}[status] || status || "草稿");
  const registrationStatus = (status) => ({registered: "已报名", attended: "已签到", cancelled: "已取消"}[status] || status || "未知");
  const formatTime = (value) => {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", {dateStyle: "short", timeStyle: "short"});
  };

  const selectedEvent = () => events.find((event) => event.id === selectedId);
  const setStatus = (event) => {
    const status = event?.status || "draft";
    $("editor-status").textContent = statusText(status);
    $("editor-status").className = "status-tag" + (status === "published" ? " live" : status === "stopped" ? " stopped" : "");
    $("publish-event").textContent = status === "published" ? "更新并发布" : "发布报名";
    $("stop-event").hidden = status !== "published";
  };
  const renderEvents = () => {
    const container = $("event-list");
    container.replaceChildren();
    if (!events.length) {
      const empty = document.createElement("p");
      empty.className = "empty-state";
      empty.textContent = "还没有活动，请新建一项。";
      container.append(empty);
      return;
    }
    for (const event of events) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "event-item" + (event.id === selectedId ? " selected" : "");
      const title = document.createElement("h3");
      title.textContent = event.name;
      const status = document.createElement("p");
      status.textContent = `${statusText(event.status)} · ${formatTime(event.event_time)}`;
      const stats = document.createElement("p");
      stats.className = "event-stats";
      stats.textContent = `${event.registered_count || 0}/${event.capacity} 人报名 · 剩余 ${event.remaining ?? event.capacity} 名`;
      button.append(title, status, stats);
      button.addEventListener("click", () => selectEvent(event.id));
      container.append(button);
    }
  };
  const renderRegistrations = (rows) => {
    const body = $("registration-list");
    body.replaceChildren();
    if (!rows.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 4;
      cell.className = "empty-state";
      cell.textContent = "暂无报名记录。";
      row.append(cell);
      body.append(row);
      return;
    }
    for (const registration of [...rows].reverse()) {
      const row = document.createElement("tr");
      const stateCell = document.createElement("td");
      const state = document.createElement("span");
      state.className = "state " + (registration.status || "");
      state.textContent = registrationStatus(registration.status);
      stateCell.append(state);
      for (const value of [registration.code || "—", formatTime(registration.registered_at), formatTime(registration.checked_in_at)]) {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      }
      row.prepend(stateCell);
      body.append(row);
    }
  };
  const loadRegistrations = async (eventId) => {
    const data = await api(`/api/event-signup/${encodeURIComponent(eventId)}/registrations`);
    const rows = Array.isArray(data) ? data : data.registrations || [];
    renderRegistrations(rows);
    const event = selectedEvent();
    $("registration-count").textContent = `${rows.filter((item) => item.status !== "cancelled").length} 人有效报名`;
    $("registrations-heading").textContent = event?.name || "报名名单";
  };
  const loadEvents = async () => {
    const data = await api("/api/event-signup");
    events = eventListFrom(data);
    renderEvents();
    if (selectedId && events.some((event) => event.id === selectedId)) {
      const event = selectedEvent();
      if (event) setStatus(event);
    } else if (events.length) {
      await selectEvent(events[0].id);
    }
    return events;
  };
  const selectEvent = async (eventId) => {
    selectedId = eventId;
    const event = events.find((item) => item.id === eventId);
    if (!event) return;
    $("event-id").value = event.id;
    $("event-name").value = event.name || "";
    const date = new Date(event.event_time);
    $("event-time").value = Number.isNaN(date.getTime()) ? "" : new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    $("event-location").value = event.location || "";
    $("event-capacity").value = event.capacity;
    $("event-keyword").value = event.keyword || "";
    $("editor-heading").textContent = event.name;
    $("check-in-button").disabled = false;
    $("export-csv").disabled = false;
    $("check-in-result").textContent = "";
    $("check-in-result").className = "check-in-result";
    setStatus(event);
    renderEvents();
    await loadRegistrations(eventId);
  };
  const clearEditor = () => {
    selectedId = "";
    $("event-form").reset();
    $("event-id").value = "";
    $("event-capacity").value = "2";
    $("editor-heading").textContent = "新建活动";
    $("registrations-heading").textContent = "选择一项活动";
    $("registration-count").textContent = "0 人";
    $("registration-list").innerHTML = '<tr><td colspan="4" class="empty-state">请先从右侧选择活动。</td></tr>';
    $("check-in-button").disabled = true;
    $("export-csv").disabled = true;
    setStatus(null);
    renderEvents();
  };
  const payloadFromForm = () => ({
    name: $("event-name").value.trim(),
    event_time: new Date($("event-time").value).toISOString(),
    location: $("event-location").value.trim(),
    capacity: Number($("event-capacity").value),
    keyword: $("event-keyword").value.trim(),
  });
  const saveEvent = async () => {
    const id = $("event-id").value;
    const result = await api(id ? `/api/event-signup/${encodeURIComponent(id)}` : "/api/event-signup", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payloadFromForm()),
    });
    const event = eventFrom(result);
    selectedId = event.id;
    await loadEvents();
    await selectEvent(event.id);
    return event;
  };

  $("event-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("save-event").disabled = true;
    try {
      await saveEvent();
      showNotice("活动设置已保存。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      $("save-event").disabled = false;
    }
  });
  $("publish-event").addEventListener("click", async () => {
    $("publish-event").disabled = true;
    try {
      const event = await saveEvent();
      const result = await api(`/api/event-signup/${encodeURIComponent(event.id)}/publish`, {method: "POST"});
      Object.assign(event, eventFrom(result));
      await loadEvents();
      await selectEvent(event.id);
      showNotice("活动已发布，微信用户现在可以发送报名关键词。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      $("publish-event").disabled = false;
    }
  });
  $("stop-event").addEventListener("click", async () => {
    const event = selectedEvent();
    if (!event) return;
    $("stop-event").disabled = true;
    try {
      await api(`/api/event-signup/${encodeURIComponent(event.id)}/stop`, {method: "POST"});
      await loadEvents();
      await selectEvent(event.id);
      showNotice("已停止报名，现有报名记录仍可查看和签到。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      $("stop-event").disabled = false;
    }
  });
  $("check-in-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!selectedId) return;
    $("check-in-button").disabled = true;
    try {
      const result = await api(`/api/event-signup/${encodeURIComponent(selectedId)}/check-in`, {
        method: "POST",
        body: JSON.stringify({code: $("check-in-code").value.trim()}),
      });
      const registration = result.registration || result;
      $("check-in-result").className = "check-in-result";
      $("check-in-result").textContent = `签到成功：${registration.event_name || selectedEvent()?.name || "活动"} · ${registration.code || $("check-in-code").value.trim()}`;
      $("check-in-code").value = "";
      await loadEvents();
      await selectEvent(selectedId);
    } catch (error) {
      $("check-in-result").className = "check-in-result error";
      $("check-in-result").textContent = error.message;
    } finally {
      $("check-in-button").disabled = !selectedId;
    }
  });
  $("export-csv").addEventListener("click", async () => {
    if (!selectedId) return;
    try {
      const response = await fetch(`/api/event-signup/${encodeURIComponent(selectedId)}/export.csv`, {headers: authHeaders()});
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        if (response.status === 401) $("auth-form").hidden = false;
        throw new Error(error.detail || "名单下载失败，请重试。");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "活动名单-" + selectedId + ".csv";
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      showNotice(error.message);
    }
  });
  $("new-event").addEventListener("click", () => { clearEditor(); showNotice(""); });
  $("refresh-events").addEventListener("click", () => loadEvents().catch((error) => showNotice(error.message)));
  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    try {
      await loadEvents();
      $("auth-form").hidden = true;
      showNotice("控制台已解锁。");
    } catch (error) {
      sessionStorage.removeItem(tokenKey);
      showNotice(error.message);
    }
  });

  loadEvents().then((items) => { if (!items.length) clearEditor(); }).catch((error) => {
    showNotice(error.message);
    $("auth-form").hidden = false;
  });
})();
