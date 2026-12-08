/* =========================================================================
   设置：词表多选、模型配置、数据导入导出
   ========================================================================= */
(function () {
  "use strict";

  const YF = window.YF;
  const $ = function (id) { return document.getElementById(id); };

  const PROVIDER_DEFAULTS = {
    deepseek: { model: "deepseek-chat", base_url: "https://api.deepseek.com" },
    openai: { model: "gpt-4o-mini", base_url: "https://api.openai.com/v1" },
    moonshot: { model: "moonshot-v1-8k", base_url: "https://api.moonshot.cn/v1" },
    siliconflow: { model: "deepseek-ai/DeepSeek-V3", base_url: "https://api.siliconflow.cn/v1" },
    dashscope: { model: "qwen-plus", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1" },
    mock: { model: "mock-editor", base_url: "" }
  };

  const PROVIDER_LABELS = {
    deepseek: "DeepSeek（推荐）",
    openai: "OpenAI",
    moonshot: "Kimi / Moonshot",
    siliconflow: "硅基流动",
    dashscope: "阿里通义百炼",
    mock: "mock（本地模拟，不联网）"
  };

  let boot = null;
  let selected = [];

  async function init() {
    initNav();
    try {
      boot = await YF.api("/api/bootstrap");
    } catch (err) {
      YF.toast(err.message, true);
      return;
    }
    // 先认账号，再读模型配置：Key 是按账号存在浏览器里的
    YF.setUser(boot.user_id, boot.legacy_owner_id);
    selected = (boot.selected_lists || []).slice();
    renderLists();
    if (!boot.platform_ai) {
      renderProviders();
      fillLlm();
    } else {
      const result = await YF.api('/api/usage');
      const calls = (result.usage.attempts || []).reduce(function (n, item) { return n + item.calls; }, 0);
      $('aiUsage').textContent = '今日模型调用 ' + calls + ' / ' + result.usage.daily_call_limit + ' 次（含失败与重试，按 UTC 日期统计）';
    }
    renderStats();
    bind();
  }

  /* ---------------------------------------------------------- 侧栏导航
     点左侧菜单只切换右侧面板，不做页面跳转；用 URL hash 记住当前页，
     刷新或从别处带 #model 进来时能直接停在那一页。 */
  function initNav() {
    const items = Array.prototype.slice.call(document.querySelectorAll(".settings-item"));
    const panes = Array.prototype.slice.call(document.querySelectorAll(".settings-pane"));
    if (!items.length || !panes.length) return;
    const hasPane = function (key) {
      return items.some(function (it) { return it.dataset.pane === key; });
    };
    const activate = function (key, writeHash) {
      items.forEach(function (it) { it.classList.toggle("on", it.dataset.pane === key); });
      panes.forEach(function (p) { p.hidden = p.dataset.pane !== key; });
      if (writeHash) {
        try { history.replaceState(null, "", "#" + key); } catch (err) { /* 忽略 */ }
      }
    };
    items.forEach(function (it) {
      it.addEventListener("click", function () { activate(it.dataset.pane, true); });
    });
    window.addEventListener("hashchange", function () {
      const key = (location.hash || "").replace("#", "");
      if (hasPane(key)) activate(key, false);
    });
    const wanted = (location.hash || "").replace("#", "");
    activate(hasPane(wanted) ? wanted : items[0].dataset.pane, false);
  }

  /* ---------------------------------------------------------- 词表 */
  function renderLists() {
    const box = $("listBox");
    YF.clear(box);
    if (!boot.lists || !boot.lists.length) {
      box.appendChild(YF.el("div", { class: "muted", text: "还没有词表数据。先运行：python scripts/build_wordlists.py" }));
      return;
    }
    boot.lists.forEach(function (item) {
      const on = selected.indexOf(item.key) >= 0;
      const label = YF.el("label", { class: "check" + (on ? " on" : "") });
      const cb = YF.el("input", { type: "checkbox" });
      cb.checked = on;
      cb.addEventListener("change", function () {
        if (cb.checked) {
          if (selected.indexOf(item.key) < 0) selected.push(item.key);
        } else {
          selected = selected.filter(function (k) { return k !== item.key; });
        }
        label.classList.toggle("on", cb.checked);
        saveLists();
      });
      label.appendChild(cb);
      label.appendChild(document.createTextNode(item.label));
      label.appendChild(YF.el("span", { class: "muted", text: " " + item.count }));
      box.appendChild(label);
    });
    updateListHint();
  }

  function updateListHint() {
    const n = boot.pool_size || 0;
    $("listHint").textContent = selected.length
      ? "合并去重、且落在抽词区间内的候选词：" + n + " 个"
      : "没有选词表时，会把全部词库当作候选（不推荐）";
  }

  async function saveLists() {
    try {
      await YF.api("/api/settings", { method: "POST", body: { lists: selected } });
      boot = await YF.api("/api/bootstrap");
      boot.selected_lists = selected;
      updateListHint();
      YF.toast("已保存词表");
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  /* ---------------------------------------------------------- 模型 */
  function renderProviders() {
    const sel = $("provider");
    YF.clear(sel);
    (boot.providers || Object.keys(PROVIDER_DEFAULTS)).forEach(function (key) {
      sel.appendChild(YF.el("option", { value: key, text: PROVIDER_LABELS[key] || key }));
    });
    sel.addEventListener("change", function () {
      const d = PROVIDER_DEFAULTS[sel.value];
      if (d) {
        if (!d.base_url) $("baseUrl").value = "";
        else if (!$("baseUrl").value.trim() || isDefaultOfOther(sel.value)) $("baseUrl").value = d.base_url;
        if (!d.model) $("model").value = "";
        else $("model").value = d.model;
      }
    });
  }

  function isDefaultOfOther(provider) {
    const cur = $("baseUrl").value.trim();
    return Object.keys(PROVIDER_DEFAULTS).some(function (k) {
      return k !== provider && PROVIDER_DEFAULTS[k].base_url === cur;
    });
  }

  function fillLlm() {
    const cfg = YF.llmConfig();
    const provider = cfg.provider || (boot && boot.settings && boot.settings.llm_provider) || "deepseek";
    $("provider").value = provider;
    const d = PROVIDER_DEFAULTS[provider] || {};
    $("model").value = cfg.model || (boot.settings && boot.settings.llm_model) || d.model || "";
    $("baseUrl").value = cfg.base_url || (boot.settings && boot.settings.llm_base_url) || d.base_url || "";
    $("apiKey").value = cfg.api_key || "";
  }

  async function saveLlm() {
    const cfg = {
      provider: $("provider").value,
      model: $("model").value.trim(),
      base_url: $("baseUrl").value.trim(),
      api_key: $("apiKey").value.trim()
    };
    YF.saveLlmConfig(cfg);
    try {
      await YF.api("/api/settings", {
        method: "POST",
        body: { llm_provider: cfg.provider, llm_model: cfg.model, llm_base_url: cfg.base_url }
      });
      $("llmStatus").textContent = "已保存（Key 只在本机浏览器）";
      YF.toast("已保存");
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function testLlm() {
    const status = $("llmStatus");
    status.textContent = "测试中…";
    const cfg = YF.llmConfig();
    try {
      const data = await YF.api("/api/test-llm", {
        method: "POST",
        body: {
          provider: $("provider").value,
          model: $("model").value.trim(),
          base_url: $("baseUrl").value.trim(),
          api_key: $("apiKey").value.trim()
        }
      });
      status.textContent = data.message + "（" + data.model + "）";
      YF.toast("连接成功");
    } catch (err) {
      status.textContent = err.message;
      YF.toast(err.message, true);
    }
    void cfg;
  }

  /* ---------------------------------------------------------- 数据 */
  function renderStats() {
    const s = (boot && boot.stats) || {};
    $("dataStats").textContent =
      "文章 " + (s.articles || 0) + " 篇（已读 " + (s.finished || 0) + "） · " +
      "标注 " + (s.annotations || 0) + " · 事件 " + (s.mark_events || 0) + " · " +
      "词条 " + (s.word_state || 0) + " · 收藏 " + (s.favorites || 0);
  }

  async function doImport(file) {
    const text = await file.text();
    let payload;
    try {
      payload = JSON.parse(text);
    } catch (err) {
      YF.toast("文件不是合法的 JSON", true);
      return;
    }
    try {
      const data = await YF.api("/api/import", { method: "POST", body: { data: payload, merge: true } });
      YF.toast("导入完成");
      boot = await YF.api("/api/bootstrap");
      renderStats();
      void data;
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function deleteAccount() {
    if (!window.confirm("确定永久删除当前账号及全部学习数据吗？此操作无法撤销。")) return;
    try {
      const csrfResponse = await YF.api("/api/auth/csrf");
      const password = $("deleteAccountPassword").value;
      await YF.api("/api/auth/delete", { method: "POST", body: { csrf: csrfResponse.csrf, password: password } });
      window.location.assign("/login");
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  /* ---------------------------------------------------------- 绑定 */
  function bind() {
    if ($('saveLlm')) $("saveLlm").addEventListener("click", saveLlm);
    if ($('testLlm')) $("testLlm").addEventListener("click", testLlm);
    $("btnImport").addEventListener("click", function () { $("importFile").click(); });
    $("importFile").addEventListener("change", function (e) {
      const file = e.target.files && e.target.files[0];
      if (file) doImport(file);
      e.target.value = "";
    });
    const deleteButton = $("deleteAccount");
    if (deleteButton) deleteButton.addEventListener("click", deleteAccount);
  }

  init();
})();
