"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  let categories = [];
  let snippets = [];
  let selectedSnippetId = "";
  let selectedCategoryId = "";
  let reorderingSnippets = false;
  let placeholderValues = Object.create(null);
  let placeholderNames = [];
  let previewTimer = 0;
  let previewRequest = 0;
  const contentInput = $("snippet-content");
  const previewBox = $("placeholder-preview");
  const previewFields = $("placeholder-fields");
  const previewState = $("placeholder-state");
  const previewContent = $("placeholder-content");
  const validateContentLength = () => {
    const byteLength = new TextEncoder().encode(contentInput.value).length;
    contentInput.setCustomValidity(byteLength > 2048
      ? "回复内容不能超过 2048 个 UTF-8 字节，请缩短后重试。"
      : "");
  };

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
  const categoryName = (categoryId) => categories.find((category) => category.id === categoryId)?.name || "未分类";

  const syncPlaceholderFields = (names) => {
    const sameNames = names.length === placeholderNames.length
      && names.every((name, index) => name === placeholderNames[index]);
    if (sameNames) {
      for (const input of previewFields.querySelectorAll("input")) {
        input.value = placeholderValues[input.getAttribute("aria-label")] || "";
      }
      return;
    }
    placeholderNames = names;
    placeholderValues = Object.fromEntries(names.map((name) => [name, placeholderValues[name] || ""]));
    previewFields.replaceChildren();
    for (const name of names) {
      const label = document.createElement("label");
      label.className = "field";
      label.textContent = name;
      const input = document.createElement("input");
      input.type = "text";
      input.maxLength = 200;
      input.setAttribute("aria-label", name);
      input.value = placeholderValues[name] || "";
      input.autocomplete = "off";
      input.addEventListener("input", () => {
        placeholderValues[name] = input.value;
        schedulePlaceholderPreview();
      });
      label.append(input);
      previewFields.append(label);
    }
  };

  const updatePlaceholderPreview = async () => {
    const requestId = ++previewRequest;
    const content = contentInput.value;
    if (!content.includes("{{")) {
      previewBox.hidden = true;
      previewFields.replaceChildren();
      previewContent.textContent = "";
      previewState.textContent = "";
      placeholderNames = [];
      return;
    }
    previewBox.hidden = false;
    previewState.textContent = "正在生成预览…";
    try {
      const result = await api("/api/reply-snippets/preview", {
        method: "POST",
        body: JSON.stringify({content, values: placeholderValues}),
      });
      if (requestId !== previewRequest) return;
      const names = Array.isArray(result.placeholders) ? result.placeholders : [];
      syncPlaceholderFields(names);
      previewContent.textContent = result.content || "";
      previewState.textContent = result.missing?.length
        ? "还需填写：" + result.missing.join("、")
        : names.length
          ? "变量已填写完整；在会话中核对后再发送。"
          : "未识别到变量，请使用 {{称呼}} 格式。";
    } catch (error) {
      if (requestId === previewRequest) previewState.textContent = "预览生成失败：" + error.message;
    }
  };

  function schedulePlaceholderPreview() {
    previewRequest += 1;
    window.clearTimeout(previewTimer);
    previewTimer = window.setTimeout(updatePlaceholderPreview, 180);
  }

  const renderCategoryOptions = () => {
    const selectedFilter = $("filter-category").value;
    const selectedEditorCategory = $("snippet-category").value;
    const filter = $("filter-category");
    const editor = $("snippet-category");
    filter.replaceChildren(new Option("全部分类", ""));
    editor.replaceChildren(new Option("未分类", ""));
    for (const category of categories) {
      filter.add(new Option(category.name, category.id));
      editor.add(new Option(category.name, category.id));
    }
    filter.value = categories.some((category) => category.id === selectedFilter) ? selectedFilter : "";
    editor.value = categories.some((category) => category.id === selectedEditorCategory)
      ? selectedEditorCategory : "";
  };

  const renderCategories = () => {
    const list = $("category-list");
    list.replaceChildren();
    list.classList.toggle("empty", categories.length === 0);
    if (!categories.length) {
      list.textContent = "暂无分类，回复也可以先保存为未分类。";
      return;
    }
    for (const category of categories) {
      const row = document.createElement("div");
      row.className = "category-row" + (category.id === selectedCategoryId ? " selected" : "");
      const select = document.createElement("button");
      select.type = "button";
      select.className = "category-select";
      select.textContent = category.name;
      select.addEventListener("click", () => selectCategory(category));
      const count = document.createElement("span");
      count.className = "category-count";
      const total = snippets.filter((snippet) => snippet.category_id === category.id).length;
      count.textContent = total + " 条回复";
      row.append(select, count);
      list.append(row);
    }
  };

  const renderSnippets = () => {
    const list = $("snippet-list");
    const query = $("filter-query").value.trim().toLocaleLowerCase();
    const categoryId = $("filter-category").value;
    const hasActiveFilter = Boolean(query || categoryId);
    $("snippet-order-help").textContent = hasActiveFilter
      ? "清除分类和搜索筛选后即可调整顺序。"
      : "使用回复右侧的箭头调整显示顺序。";
    const visible = snippets.filter((snippet) => {
      const matchesCategory = !categoryId || snippet.category_id === categoryId;
      const searchableText = [snippet.title, snippet.content, categoryName(snippet.category_id)].join("\n");
      const matchesQuery = !query || searchableText.toLocaleLowerCase().includes(query);
      return matchesCategory && matchesQuery;
    });
    list.replaceChildren();
    list.classList.toggle("empty", visible.length === 0);
    if (!visible.length) {
      list.textContent = snippets.length ? "没有符合条件的回复。" : "暂无常用回复，点击“新增回复”开始保存。";
      return;
    }
    for (const [visibleIndex, snippet] of visible.entries()) {
      const row = document.createElement("div");
      row.className = "snippet-row";
      const item = document.createElement("button");
      item.type = "button";
      item.className = "snippet-item" + (snippet.id === selectedSnippetId ? " selected" : "");
      const title = document.createElement("strong");
      title.textContent = snippet.title;
      const category = document.createElement("small");
      category.textContent = categoryName(snippet.category_id);
      const preview = document.createElement("span");
      preview.className = "snippet-preview";
      preview.textContent = snippet.content;
      item.append(title, category, preview);
      item.addEventListener("click", () => selectSnippet(snippet));
      const order = document.createElement("div");
      order.className = "snippet-order";
      for (const [direction, label, disabled] of [
        [-1, "上移", visibleIndex === 0],
        [1, "下移", visibleIndex === visible.length - 1],
      ]) {
        const move = document.createElement("button");
        move.type = "button";
        move.className = "order-button";
        move.textContent = direction < 0 ? "↑" : "↓";
        move.setAttribute("aria-label", label + "常用回复：" + snippet.title);
        move.title = label;
        move.disabled = disabled || hasActiveFilter || reorderingSnippets;
        if (hasActiveFilter) move.title = "请先清除筛选再排序";
        move.addEventListener("click", () => reorderSnippet(snippet.id, visible, visibleIndex + direction));
        order.append(move);
      }
      row.append(item, order);
      list.append(row);
    }
  };

  const reorderSnippet = async (snippetId, visible, targetVisibleIndex) => {
    if (reorderingSnippets || targetVisibleIndex < 0 || targetVisibleIndex >= visible.length) return;
    const ordered = snippets.slice();
    const from = ordered.findIndex((snippet) => snippet.id === snippetId);
    const targetId = visible[targetVisibleIndex]?.id;
    const to = ordered.findIndex((snippet) => snippet.id === targetId);
    if (from < 0 || to < 0) return;
    [ordered[from], ordered[to]] = [ordered[to], ordered[from]];
    reorderingSnippets = true;
    renderSnippets();
    try {
      await api("/api/reply-snippets/order", {
        method: "POST",
        body: JSON.stringify({snippet_ids: ordered.map((snippet) => snippet.id)}),
      });
      snippets = ordered;
      renderSnippets();
      showNotice("常用回复顺序已更新。");
    } catch (error) {
      showNotice(error.message);
    } finally {
      reorderingSnippets = false;
      renderSnippets();
    }
  };

  const render = () => {
    renderCategoryOptions();
    renderCategories();
    renderSnippets();
  };

  const clearSnippet = () => {
    selectedSnippetId = "";
    placeholderValues = Object.create(null);
    $("snippet-title").value = "";
    $("snippet-category").value = "";
    contentInput.value = "";
    validateContentLength();
    schedulePlaceholderPreview();
    $("editor-heading").textContent = "新增回复";
    $("editor-state").textContent = "新回复";
    $("editor-state").className = "state-tag";
    $("delete-snippet").hidden = true;
    renderSnippets();
  };

  const selectSnippet = (snippet) => {
    selectedSnippetId = snippet.id;
    placeholderValues = Object.create(null);
    $("snippet-title").value = snippet.title || "";
    $("snippet-category").value = snippet.category_id || "";
    contentInput.value = snippet.content || "";
    validateContentLength();
    schedulePlaceholderPreview();
    $("editor-heading").textContent = snippet.title || "编辑回复";
    $("editor-state").textContent = "已保存";
    $("editor-state").className = "state-tag active";
    $("delete-snippet").hidden = false;
    renderSnippets();
  };

  const clearCategory = () => {
    selectedCategoryId = "";
    $("category-name").value = "";
    $("save-category").textContent = "保存分类";
    $("delete-category").hidden = true;
    renderCategories();
  };

  const selectCategory = (category) => {
    selectedCategoryId = category.id;
    $("category-name").value = category.name;
    $("save-category").textContent = "更新分类";
    $("delete-category").hidden = false;
    renderCategories();
  };

  const loadData = async () => {
    const data = await api("/api/reply-snippets");
    categories = Array.isArray(data.categories) ? data.categories : [];
    snippets = Array.isArray(data.snippets) ? data.snippets : [];
    if (!categories.some((category) => category.id === selectedCategoryId)) clearCategory();
    const selectedSnippet = snippets.find((snippet) => snippet.id === selectedSnippetId);
    if (selectedSnippet) selectSnippet(selectedSnippet);
    else if (selectedSnippetId) clearSnippet();
    render();
  };

  $("new-snippet").addEventListener("click", clearSnippet);
  contentInput.addEventListener("input", () => {
    validateContentLength();
    schedulePlaceholderPreview();
  });
  $("refresh-snippets").addEventListener("click", () => loadData().catch((error) => showNotice(error.message)));
  $("filter-category").addEventListener("change", renderSnippets);
  $("filter-query").addEventListener("input", renderSnippets);
  $("new-category").addEventListener("click", clearCategory);

  $("snippet-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    validateContentLength();
    if (!contentInput.reportValidity()) return;
    const button = $("save-snippet");
    button.disabled = true;
    const id = selectedSnippetId;
    const body = JSON.stringify({
      title: $("snippet-title").value.trim(),
      category_id: $("snippet-category").value || null,
      content: $("snippet-content").value.trim(),
    });
    try {
      const result = await api("/api/reply-snippets" + (id ? "/" + encodeURIComponent(id) : ""), {
        method: id ? "PUT" : "POST",
        body,
      });
      if (!id) selectedSnippetId = result.snippet.id;
      await loadData();
      showNotice(id ? "常用回复已更新。" : "常用回复已保存。" );
    } catch (error) {
      showNotice(error.message);
    } finally {
      button.disabled = false;
    }
  });

  $("delete-snippet").addEventListener("click", async () => {
    if (!selectedSnippetId) return;
    const id = selectedSnippetId;
    $("delete-snippet").disabled = true;
    try {
      await api("/api/reply-snippets/" + encodeURIComponent(id), {method: "DELETE"});
      clearSnippet();
      await loadData();
      showNotice("常用回复已删除。" );
    } catch (error) {
      showNotice(error.message);
    } finally {
      $("delete-snippet").disabled = false;
    }
  });

  $("category-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("save-category");
    button.disabled = true;
    const id = selectedCategoryId;
    try {
      await api("/api/reply-snippets/categories" + (id ? "/" + encodeURIComponent(id) : ""), {
        method: id ? "PUT" : "POST",
        body: JSON.stringify({name: $("category-name").value.trim()}),
      });
      await loadData();
      showNotice(id ? "回复分类已更新。" : "回复分类已创建。" );
    } catch (error) {
      showNotice(error.message);
    } finally {
      button.disabled = false;
    }
  });

  $("delete-category").addEventListener("click", async () => {
    if (!selectedCategoryId) return;
    const id = selectedCategoryId;
    $("delete-category").disabled = true;
    try {
      await api("/api/reply-snippets/categories/" + encodeURIComponent(id), {method: "DELETE"});
      clearCategory();
      await loadData();
      showNotice("分类已删除，所属回复已设为未分类。" );
    } catch (error) {
      showNotice(error.message);
    } finally {
      $("delete-category").disabled = false;
    }
  });

  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    try {
      await loadData();
      $("auth-form").hidden = true;
      showNotice("控制台已解锁。" );
    } catch (error) {
      showNotice(error.message);
    }
  });

  loadData().catch((error) => showNotice(error.message));
})();
