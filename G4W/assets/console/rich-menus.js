"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const tokenKey = "g4w-console-token";
  let buttons = [];
  let publishedAt = null;
  let wechatSynced = false;

  const headers = () => {
    const token = sessionStorage.getItem(tokenKey);
    return token ? {Authorization: "Bearer " + token} : {};
  };
  const api = async (path, options = {}) => {
    const response = await fetch(path, {
      ...options,
      headers: {"Content-Type": "application/json", ...headers(), ...(options.headers || {})},
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) $("auth-form").hidden = false;
      throw new Error(typeof data.detail === "string" ? data.detail : "请求失败，请检查网络或控制台访问令牌。");
    }
    return data;
  };
  const notice = (message, error = false) => {
    $("notice").textContent = message || "";
    $("notice").classList.toggle("error", error);
  };
  const newId = () => "m_" + crypto.randomUUID().replaceAll("-", "").slice(0, 20);
  const move = (items, index, delta) => {
    const target = index + delta;
    if (target < 0 || target >= items.length) return;
    [items[index], items[target]] = [items[target], items[index]];
  };
  const button = (label, className, onClick, disabled = false) => {
    const element = document.createElement("button");
    element.type = "button";
    element.className = className;
    element.textContent = label;
    element.disabled = disabled;
    element.addEventListener("click", onClick);
    return element;
  };
  const field = (label, value, max, onInput, multiline = false, placeholder = "") => {
    const wrapper = document.createElement("label");
    wrapper.className = "field";
    const caption = document.createElement("span");
    caption.textContent = label;
    const input = document.createElement(multiline ? "textarea" : "input");
    if (multiline) input.rows = 3;
    input.maxLength = max;
    input.value = value || "";
    input.placeholder = placeholder;
    input.addEventListener("input", () => onInput(input.value));
    wrapper.append(caption, input);
    return wrapper;
  };
  const select = (value, onChange, child = false) => {
    const input = document.createElement("select");
    const modes = child ? [["text", "文字回复"], ["url", "网页链接"]] : [["text", "文字回复"], ["url", "网页链接"], ["branch", "子菜单"]];
    for (const [mode, title] of modes) {
      const option = document.createElement("option");
      option.value = mode;
      option.textContent = title;
      input.append(option);
    }
    input.value = value;
    input.addEventListener("change", () => onChange(input.value));
    return input;
  };
  const actionType = (item) => item.action?.type || "text";
  const moveActions = (items, index, repaint) => {
    const controls = document.createElement("div");
    controls.className = "item-actions";
    controls.append(
      button("上移", "button subtle", () => { move(items, index, -1); repaint(); }, index === 0),
      button("下移", "button subtle", () => { move(items, index, 1); repaint(); }, index === items.length - 1),
    );
    return controls;
  };
  const renderAction = (item, onUpdate, isChild = false) => {
    const action = item.action || {type: "text", value: ""};
    const controls = document.createElement("div");
    controls.className = "action-fields";
    const mode = document.createElement("label");
    mode.className = "field mode-field";
    const caption = document.createElement("span");
    caption.textContent = "点击动作";
    mode.append(caption, select(action.type, (type) => {
      if (type === "branch") {
        item.children = [{id: newId(), name: "子菜单", action: {type: "text", value: ""}}];
        delete item.action;
      } else {
        delete item.children;
        item.action = {type, value: ""};
      }
      render();
    }, isChild));
    controls.append(mode);
    controls.append(field(action.type === "text" ? "文字回复" : "网页链接", action.value, action.type === "text" ? 2000 : 1000,
      (value) => { item.action.value = value; onUpdate(); }, action.type === "text",
      action.type === "text" ? "用户点击后收到的回复" : "https://example.com/"));
    return controls;
  };
  const renderItem = (item, items, index, isChild = false) => {
    const card = document.createElement("article");
    card.className = isChild ? "menu-item child-item" : "menu-item";
    const heading = document.createElement("div");
    heading.className = "item-heading";
    const title = document.createElement("strong");
    title.textContent = isChild ? "子菜单" : "一级菜单";
    heading.append(title, moveActions(items, index, render));
    const body = document.createElement("div");
    body.className = "item-fields";
    body.append(field("菜单名称", item.name, isChild ? 60 : 16,
      (value) => { item.name = value; renderPreview(); }, false,
      isChild ? "例如：营业时间" : "例如：关于我们"));

    if (isChild || !item.children) {
      body.append(renderAction(item, renderPreview, isChild));
    } else {
      const childHeading = document.createElement("div");
      childHeading.className = "child-heading";
      const childCount = document.createElement("span");
      childCount.textContent = `子菜单 ${item.children.length} / 5`;
      childHeading.append(childCount, button("添加子菜单", "button subtle", () => {
        if (item.children.length < 5) item.children.push({id: newId(), name: "新子菜单", action: {type: "text", value: ""}});
        render();
      }, item.children.length >= 5));
      body.append(childHeading);
      const children = document.createElement("div");
      children.className = "children-list";
      item.children.forEach((child, childIndex) => {
        const childCard = renderItem(child, item.children, childIndex, true);
        const removeChild = button("删除子菜单", "button danger", () => {
          item.children.splice(childIndex, 1);
          if (!item.children.length) {
            delete item.children;
            item.action = {type: "text", value: ""};
          }
          render();
        });
        childCard.querySelector(".item-heading").append(removeChild);
        children.append(childCard);
      });
      body.append(children);
    }
    const remove = button("删除菜单", "button danger", () => { items.splice(index, 1); render(); });
    heading.append(remove);
    card.append(heading, body);
    return card;
  };
  const renderPreview = () => {
    const host = $("preview-bar");
    host.replaceChildren();
    const content = $("preview-content");
    if (!buttons.length) {
      content.innerHTML = "";
      const empty = document.createElement("p");
      empty.className = "preview-empty";
      empty.textContent = "添加菜单后，这里会展示用户看到的结构。";
      content.append(empty);
      return;
    }
    content.replaceChildren();
    const hint = document.createElement("p");
    hint.className = "preview-empty";
    hint.textContent = "点击下方菜单，查看用户收到的回复或打开的网页。";
    content.append(hint);
    for (const item of buttons) {
      const buttonElement = button(item.name || "未命名", "preview-menu-button", () => {
        const action = item.children ? null : item.action;
        showAction(action, item.name, item.children || []);
      });
      host.append(buttonElement);
    }
    if ($("preview-action").classList.contains("empty")) showAction(null, "", []);
  };
  const showAction = (action, name, children) => {
    const host = $("preview-action");
    host.replaceChildren();
    host.classList.remove("empty");
    if (children.length) {
      const title = document.createElement("strong");
      title.textContent = name + " · 子菜单";
      const list = document.createElement("div");
      list.className = "preview-children";
      for (const child of children) {
        const entry = button(child.name, "preview-child-button", () => showAction(child.action, child.name, []));
        list.append(entry);
      }
      host.append(title, list);
    } else if (action?.type === "text") {
      const title = document.createElement("strong");
      title.textContent = name + " · 用户收到的回复";
      const text = document.createElement("p");
      text.textContent = action.value || "尚未填写回复内容。";
      host.append(title, text);
    } else if (action?.type === "url") {
      const title = document.createElement("strong");
      title.textContent = name + " · 网页链接";
      const link = document.createElement("a");
      link.textContent = action.value || "尚未填写链接";
      if (action.value) { link.href = action.value; link.target = "_blank"; link.rel = "noopener noreferrer"; }
      host.append(title, link);
    } else {
      host.classList.add("empty");
      host.textContent = "选择一个菜单项，查看用户会收到的内容。";
    }
  };
  const render = () => {
    const host = $("menu-list");
    host.replaceChildren();
    buttons.forEach((item, index) => host.append(renderItem(item, buttons, index)));
    $("menu-count").textContent = `${buttons.length} / 3`;
    $("add-action").disabled = buttons.length >= 3;
    $("add-branch").disabled = buttons.length >= 3;
    renderPreview();
  };
  const updateStatus = (isPublished = false) => {
    const state = $("publish-state");
    state.className = "state-tag" + (isPublished ? " active" : "");
    state.textContent = isPublished ? (wechatSynced ? "已发布到微信" : "本地已发布") : "草稿已保存";
    $("published-at").textContent = publishedAt ? "最近发布：" + new Date(publishedAt).toLocaleString("zh-CN") : "尚未发布";
  };
  const load = async () => {
    const state = await api("/api/rich-menus");
    buttons = Array.isArray(state.menu?.buttons) ? state.menu.buttons : [];
    publishedAt = state.published_at || null;
    wechatSynced = Boolean(state.wechat_synced);
    render();
    updateStatus(Boolean(state.published_menu));
  };
  const payload = () => ({buttons: buttons.map((item) => ({...item}))});
  const save = async (publish = false) => {
    if (!buttons.length) throw new Error("请先添加至少一个一级菜单。");
    const data = await api("/api/rich-menus", {method: "PUT", body: JSON.stringify(payload())});
    buttons = data.menu?.buttons || data.draft?.buttons || buttons;
    if (publish) {
      const published = await api("/api/rich-menus/publish", {method: "POST", body: JSON.stringify(payload())});
      buttons = published.menu?.buttons || published.draft?.buttons || buttons;
      publishedAt = published.published_at || new Date().toISOString();
      wechatSynced = Boolean(published.wechat_synced);
      updateStatus(true);
      notice(wechatSynced ? "菜单已发布到微信公众号。" : "菜单已在本地发布；配置公众号凭据后可同步到微信。", !wechatSynced);
    } else {
      updateStatus(false);
      notice("菜单草稿已保存。");
    }
    render();
  };

  $("add-action").addEventListener("click", () => {
    if (buttons.length < 3) buttons.push({id: newId(), name: "新菜单", action: {type: "text", value: ""}});
    render();
  });
  $("add-branch").addEventListener("click", () => {
    if (buttons.length < 3) buttons.push({id: newId(), name: "新菜单", children: [{id: newId(), name: "新子菜单", action: {type: "text", value: ""}}]});
    render();
  });
  $("save-menu").addEventListener("click", async () => {
    const saveButton = $("save-menu");
    saveButton.disabled = true;
    try { await save(false); } catch (error) { notice(error.message, true); }
    finally { saveButton.disabled = false; }
  });
  $("publish-menu").addEventListener("click", async () => {
    const publishButton = $("publish-menu");
    publishButton.disabled = true;
    try { await save(true); } catch (error) { notice(error.message, true); }
    finally { publishButton.disabled = false; }
  });
  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    sessionStorage.setItem(tokenKey, $("auth-token").value);
    $("auth-form").hidden = true;
    try { await load(); notice("已解锁控制台。"); } catch (error) { notice(error.message, true); }
  });
  load().catch((error) => { notice(error.message, true); if (error.message.includes("令牌")) $("auth-form").hidden = false; });
})();
