"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  let surveys = [];
  let selectedId = "";
  let selectedSurvey = null;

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
  const showNotice = (text) => { $("notice").textContent = text || ""; };
  const statusLabel = (status) => ({draft: "草稿", published: "已发布", closed: "已关闭", expired: "已过期"}[status] || status || "草稿");
  const responseStatusLabel = (status) => ({completed: "已完成", complete: "已完成", active: "进行中", paused: "已暂停", in_progress: "进行中", exited: "已退出"}[status] || status || "进行中");
  const addQuestion = (question = {}) => {
    const card = document.createElement("article");
    card.className = "question-card";
    const top = document.createElement("div");
    top.className = "question-card-top";
    const number = document.createElement("strong");
    const controls = document.createElement("div");
    controls.className = "question-controls";
    const type = document.createElement("select");
    type.setAttribute("aria-label", "题目类型");
    for (const [value, label] of [["choice", "单选题"], ["text", "短文本题"]]) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      type.append(option);
    }
    type.value = question.type === "text" ? "text" : "choice";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "remove-question";
    remove.textContent = "删除";
    remove.addEventListener("click", () => { card.remove(); refreshQuestionNumbers(); });
    controls.append(type, remove);
    top.append(number, controls);
    const prompt = document.createElement("input");
    prompt.className = "question-prompt";
    prompt.maxLength = 200;
    prompt.placeholder = "填写题目内容";
    prompt.value = question.prompt || "";
    prompt.required = true;
    prompt.setAttribute("aria-label", "题目内容");
    const options = document.createElement("textarea");
    options.className = "question-options";
    options.maxLength = 1200;
    options.rows = 3;
    options.placeholder = "每行一个选项，例如：\n非常满意\n满意\n一般\n不满意";
    options.value = Array.isArray(question.options)
      ? question.options.map((item) => typeof item === "string" ? item : String(item?.text || "")).join("\n")
      : "";
    options.setAttribute("aria-label", "单选题选项，每行一项");
    const hint = document.createElement("p");
    hint.className = "choice-hint";
    hint.textContent = "用户回复对应数字作答；每题可设置 2 至 10 个选项。";
    const renderType = () => {
      options.hidden = type.value !== "choice";
      hint.hidden = type.value !== "choice";
    };
    type.addEventListener("change", renderType);
    renderType();
    card.append(top, prompt, options, hint);
    $("question-list").append(card);
    refreshQuestionNumbers();
  };
  const refreshQuestionNumbers = () => {
    const cards = [...$("question-list").children];
    cards.forEach((card, index) => {
      card.querySelector(".question-card-top strong").textContent = "第 " + (index + 1) + " 题";
      card.querySelector(".remove-question").disabled = cards.length === 1;
    });
    $("question-count").textContent = cards.length + "/20";
    $("add-question").disabled = cards.length >= 20;
  };
  const clearEditor = () => {
    selectedId = "";
    selectedSurvey = null;
    $("survey-id").value = "";
    $("survey-title").value = "";
    $("survey-keyword").value = "";
    $("question-list").replaceChildren();
    $("editor-heading").textContent = "新建问卷";
    setEditorStatus(null);
    $("version-note").textContent = "发布后，已收答案会保留其对应的问题版本。";
    addQuestion();
    clearResults();
    renderSurveyList();
  };
  const setEditorStatus = (survey) => {
    const tag = $("editor-status");
    tag.textContent = survey ? statusLabel(survey.status) : "草稿";
    tag.className = "status-tag" + (survey?.status === "published" ? " live" : "");
    if (survey?.has_unpublished_changes) {
      tag.textContent = "有未发布修改";
      tag.className = "status-tag changed";
    }
  };
  const selectSurvey = async (survey) => {
    selectedId = survey.id;
    selectedSurvey = survey;
    $("survey-id").value = survey.id;
    $("survey-title").value = survey.title || "";
    $("survey-keyword").value = survey.keyword || "";
    $("editor-heading").textContent = survey.title || "编辑问卷";
    setEditorStatus(survey);
    $("question-list").replaceChildren();
    (survey.questions || []).forEach(addQuestion);
    if (!(survey.questions || []).length) addQuestion();
    const version = survey.published_version;
    $("version-note").textContent = version
      ? "当前发布版本为第 " + version + " 版。已收答案按各自作答时的问题版本保存。"
      : "尚未发布。保存草稿后可继续编辑，发布后用户可发送问卷名称或关键词进入。";
    renderSurveyList();
    await loadResults(survey.id);
  };
  const loadSurveys = async () => {
    const data = await api("/api/conversation-surveys");
    surveys = Array.isArray(data.surveys) ? data.surveys : [];
    renderSurveyList();
    if (selectedId) {
      const updated = surveys.find((item) => item.id === selectedId);
      if (updated) {
        selectedSurvey = updated;
        setEditorStatus(updated);
      }
    }
    return surveys;
  };
  const renderSurveyList = () => {
    const list = $("survey-list");
    list.replaceChildren();
    list.classList.toggle("empty", surveys.length === 0);
    if (!surveys.length) {
      const empty = document.createElement("p");
      empty.className = "empty-state";
      empty.textContent = "还没有问卷。创建问卷并发布后，用户即可在微信中作答。";
      list.append(empty);
      return;
    }
    for (const survey of surveys) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "survey-item" + (survey.id === selectedId ? " selected" : "");
      const title = document.createElement("h3");
      title.textContent = survey.title || "未命名问卷";
      const state = document.createElement("p");
      state.textContent = statusLabel(survey.status) + " · 关键词：" + (survey.keyword || "");
      const count = document.createElement("p");
      count.className = "survey-item-stats";
      count.textContent = "参与 " + (Number(survey.participants) || 0) + " 人 · 完成 " + (Number(survey.completed) || 0) + " 人";
      button.append(title, state, count);
      button.addEventListener("click", () => selectSurvey(survey).catch((error) => showNotice(error.message)));
      list.append(button);
    }
  };
  const clearResults = () => {
    $("results-heading").textContent = "选择一份问卷";
    $("results-status").textContent = "尚未选择";
    $("results-status").className = "status-tag";
    $("summary").hidden = true;
    $("question-results").innerHTML = '<p class="empty-state">从左侧选择问卷，查看选择题分布与逐份答案。</p>';
    $("answer-list").innerHTML = '<p class="empty-state">暂无答案。</p>';
    $("answer-count").textContent = "0 份";
    $("export-csv").disabled = true;
  };
  const renderQuestionResults = (questions) => {
    const host = $("question-results");
    host.replaceChildren();
    if (!questions.length) {
      const empty = document.createElement("p");
      empty.className = "empty-state";
      empty.textContent = "发布问卷后，题目统计会显示在这里。";
      host.append(empty);
      return;
    }
    const versions = new Map();
    for (const question of questions) {
      const version = question.version || 1;
      if (!versions.has(version)) versions.set(version, []);
      versions.get(version).push(question);
    }
    [...versions.entries()].sort((a, b) => Number(a[0]) - Number(b[0])).forEach(([version, items]) => {
      const section = document.createElement("section");
      section.className = "result-version";
      const heading = document.createElement("div");
      heading.className = "version-heading";
      const label = document.createElement("strong");
      label.textContent = "第 " + version + " 版题目";
      const count = document.createElement("span");
      count.textContent = items.length + " 道题";
      heading.append(label, count);
      section.append(heading);
      for (const question of items) {
        const card = document.createElement("div");
        card.className = "result-question";
        const prompt = document.createElement("strong");
        prompt.textContent = question.prompt || "题目";
        card.append(prompt);
        if (question.type === "choice") {
          const options = document.createElement("div");
          options.className = "choice-result";
          const choices = Array.isArray(question.options) ? question.options : [];
          const maximum = Math.max(1, ...choices.map((option) => Number(option.count) || 0));
          for (const option of choices) {
            const row = document.createElement("div");
            row.className = "choice-row";
            const text = document.createElement("span");
            text.className = "choice-label";
            text.textContent = option.text || "";
            const track = document.createElement("span");
            track.className = "bar-track";
            const bar = document.createElement("span");
            bar.className = "bar";
            bar.style.width = Math.min(100, (Number(option.count) || 0) / maximum * 100) + "%";
            track.append(bar);
            const number = document.createElement("span");
            number.className = "choice-count";
            number.textContent = String(Number(option.count) || 0);
            row.append(text, track, number);
            options.append(row);
          }
          card.append(options);
        } else {
          const answers = document.createElement("div");
          answers.className = "text-result-list";
          const textAnswers = Array.isArray(question.text_answers) ? question.text_answers : [];
          if (!textAnswers.length) {
            const empty = document.createElement("span");
            empty.className = "empty-state";
            empty.textContent = "暂无文字反馈。";
            answers.append(empty);
          }
          for (const answer of textAnswers) {
            const item = document.createElement("div");
            item.className = "text-result";
            item.textContent = answer.answer || "（未填写）";
            answers.append(item);
          }
          card.append(answers);
        }
        section.append(card);
      }
      host.append(section);
    });
  };
  const renderAnswers = (responses) => {
    const list = $("answer-list");
    list.replaceChildren();
    $("answer-count").textContent = responses.length + " 份";
    if (!responses.length) {
      const empty = document.createElement("p");
      empty.className = "empty-state";
      empty.textContent = "还没有人开始答题。";
      list.append(empty);
      return;
    }
    for (const response of responses) {
      const card = document.createElement("article");
      card.className = "answer-card";
      const head = document.createElement("div");
      head.className = "answer-card-heading";
      const id = document.createElement("strong");
      id.textContent = response.response_id || "匿名答卷";
      const state = document.createElement("span");
      const date = response.completed_at ? new Date(response.completed_at).toLocaleString("zh-CN") : "";
      state.textContent = "第 " + (response.version || "—") + " 版 · " + responseStatusLabel(response.status) + (date ? " · " + date : "");
      head.append(id, state);
      card.append(head);
      for (const answer of response.answers || []) {
        const row = document.createElement("div");
        row.className = "answer-entry";
        const question = document.createElement("span");
        question.textContent = answer.prompt || "题目";
        const value = document.createElement("span");
        value.textContent = answer.answer === null || answer.answer === undefined || answer.answer === "" ? "（未作答）" : String(answer.answer);
        row.append(question, value);
        card.append(row);
      }
      list.append(card);
    }
  };
  const loadResults = async (surveyId) => {
    const result = await api("/api/conversation-surveys/" + encodeURIComponent(surveyId) + "/results");
    const survey = result.survey || selectedSurvey || {};
    $("results-heading").textContent = survey.title || "问卷结果";
    const tag = $("results-status");
    tag.textContent = statusLabel(survey.status) + (survey.has_unpublished_changes ? " · 有未发布修改" : "");
    tag.className = "status-tag" + (survey.status === "published" ? " live" : "");
    $("summary").hidden = false;
    $("participants").textContent = String(Number(result.participants) || 0);
    $("completed").textContent = String(Number(result.completed) || 0);
    $("published-version").textContent = survey.published_version ? "第 " + survey.published_version + " 版" : "未发布";
    renderQuestionResults(Array.isArray(result.questions) ? result.questions : []);
    renderAnswers(Array.isArray(result.responses) ? result.responses : []);
    $("export-csv").disabled = false;
  };
  const readPayload = () => {
    const questions = [...$("question-list").children].map((card) => {
      const type = card.querySelector("select").value;
      const prompt = card.querySelector(".question-prompt").value.trim();
      if (!prompt) throw new Error("请填写每道题的题目内容。");
      const question = {type, prompt};
      if (type === "choice") {
        question.options = card.querySelector(".question-options").value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
        if (question.options.length < 2) throw new Error("每道单选题至少要有两个选项，请每行填写一个选项。");
        if (question.options.length > 10) throw new Error("每道单选题最多设置 10 个选项。");
      }
      return question;
    });
    if (!questions.length) throw new Error("请至少添加一道题。");
    if (questions.length > 20) throw new Error("每份问卷最多设置 20 道题。");
    return {title: $("survey-title").value.trim(), keyword: $("survey-keyword").value.trim(), questions};
  };
  const saveSurvey = async () => {
    const payload = readPayload();
    if (!payload.title || !payload.keyword) throw new Error("请填写问卷名称和微信触发关键词。");
    const id = $("survey-id").value;
    const saved = await api(id ? "/api/conversation-surveys/" + encodeURIComponent(id) : "/api/conversation-surveys", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    const survey = saved.survey || saved;
    selectedId = survey.id || id;
    $("survey-id").value = selectedId;
    selectedSurvey = survey;
    await loadSurveys();
    renderSurveyList();
    setEditorStatus(survey);
    $("editor-heading").textContent = survey.title || payload.title;
    showNotice(survey.published_version
      ? "修改已保存；再次发布后，微信用户将使用新版本。已收答案仍保留原版本。"
      : "问卷草稿已保存。");
    return selectedId;
  };
  $("survey-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("save-survey");
    button.disabled = true;
    try {
      const id = await saveSurvey();
      await loadResults(id);
    } catch (error) {
      showNotice(error.message);
    } finally {
      button.disabled = false;
    }
  });
  $("publish-survey").addEventListener("click", async () => {
    const button = $("publish-survey");
    button.disabled = true;
    try {
      const id = await saveSurvey();
      const published = await api("/api/conversation-surveys/" + encodeURIComponent(id) + "/publish", {method: "POST"});
      selectedSurvey = published.survey || published;
      await loadSurveys();
      const updated = surveys.find((item) => item.id === id);
      if (updated) selectedSurvey = updated;
      setEditorStatus(selectedSurvey);
      await loadResults(id);
      showNotice("问卷已发布，用户现在可以在微信中发送问卷名称或关键词开始答题。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      button.disabled = false;
    }
  });
  $("add-question").addEventListener("click", () => {
    if ($("question-list").children.length >= 20) {
      showNotice("每份问卷最多设置 20 道题。");
      return;
    }
    addQuestion();
    showNotice("");
  });
  $("new-survey").addEventListener("click", clearEditor);
  $("refresh-surveys").addEventListener("click", () => loadSurveys().catch((error) => showNotice(error.message)));
  $("export-csv").addEventListener("click", async () => {
    if (!selectedId) return;
    try {
      const response = await fetch("/api/conversation-surveys/" + encodeURIComponent(selectedId) + "/export.csv", {headers: authHeaders()});
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        if (response.status === 401) $("auth-form").hidden = false;
        throw new Error(error.detail || "下载失败，请重试。");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "问卷答案-" + selectedId + ".csv";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      showNotice(error.message);
    }
  });
  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    try {
      await loadSurveys();
      $("auth-form").hidden = true;
      showNotice("控制台已解锁。");
    } catch (error) {
      sessionStorage.removeItem(tokenKey);
      showNotice(error.message);
    }
  });

  loadSurveys().then((items) => {
    if (items.length) {
      const sample = items.find((item) => item.sample) || items[0];
      return selectSurvey(sample);
    }
    clearEditor();
  }).catch((error) => {
    showNotice(error.message);
    $("auth-form").hidden = false;
  });
})();
