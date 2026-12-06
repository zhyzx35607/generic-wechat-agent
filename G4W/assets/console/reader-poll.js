"use strict";
(() => {
  const pollId = location.pathname.split("/").filter(Boolean).at(-1);
  const ticket = new URLSearchParams(location.search).get("ticket") || "";
  const $ = (id) => document.getElementById(id);
  const formatDeadline = (value) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
    }).format(date);
  };

  const load = async () => {
    if (!pollId) throw new Error("投票链接无效。");
    const query = new URLSearchParams({ticket});
    const response = await fetch(`/api/reader-polls/${encodeURIComponent(pollId)}/public?${query}`);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "投票暂时无法打开。");
    render(data);
  };

  const render = (data) => {
    const {poll, options, total, my_option_id: myOptionId} = data;
    $("poll-title").textContent = poll.title;
    $("poll-deadline").textContent = `截止时间：${formatDeadline(poll.deadline)}`;
    const closed = poll.status !== "published";
    $("poll-status").textContent = poll.status === "closed" ? "投票已关闭" : poll.status === "expired" ? "投票已截止" : "投票进行中";
    $("poll-form").hidden = !ticket;
    $("vote-button").disabled = closed;
    $("vote-button").textContent = myOptionId ? "修改选择" : "提交选择";
    const fieldset = $("poll-options");
    fieldset.replaceChildren(Object.assign(document.createElement("legend"), {textContent: "请选择一项"}));
    for (const option of options) {
      const label = document.createElement("label");
      label.className = "choice";
      const input = document.createElement("input");
      input.type = "radio";
      input.name = "option_id";
      input.value = option.id;
      input.checked = option.id === myOptionId;
      input.disabled = closed;
      const text = document.createElement("span");
      text.textContent = option.text;
      label.append(input, text);
      fieldset.append(label);
    }
    $("poll-message").textContent = ticket ? (myOptionId ? "已记录您的选择，截止前可以修改。" : "选择一项后提交，截止前可以修改。") : "请在微信发送投票关键词，获取专属参与入口。";
    $("poll-total").textContent = `${total} 人参与`;
    const list = $("result-list");
    list.replaceChildren();
    if (total === 0) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "还没有人参与。";
      list.append(empty);
    }
    for (const option of options) {
      const row = document.createElement("div");
      row.className = "result";
      const heading = document.createElement("div");
      heading.className = "result-heading";
      const label = document.createElement("span");
      label.textContent = option.text;
      const count = document.createElement("span");
      const percent = total ? Math.round(option.votes * 100 / total) : 0;
      count.textContent = `${option.votes} 票 · ${percent}%`;
      heading.append(label, count);
      const bar = document.createElement("div");
      bar.className = "bar";
      const fill = document.createElement("span");
      fill.style.width = `${percent}%`;
      bar.append(fill);
      row.append(heading, bar);
      list.append(row);
    }
  };

  $("poll-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const selected = new FormData(event.currentTarget).get("option_id");
    if (!selected) {
      $("poll-message").textContent = "请先选择一个选项。";
      return;
    }
    $("vote-button").disabled = true;
    try {
      const response = await fetch(`/api/reader-polls/${encodeURIComponent(pollId)}/vote`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ticket, option_id: selected}),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "提交失败，请重试。");
      render(data);
    } catch (error) {
      $("poll-message").textContent = error.message || "提交失败，请重试。";
      $("poll-form").hidden = false;
    } finally {
      $("vote-button").disabled = false;
    }
  });

  load().catch((error) => {
    $("poll-title").textContent = "无法打开投票";
    $("poll-message").textContent = error.message || "请稍后重试。";
    $("poll-form").hidden = true;
  });
})();
