/* =========================================================================
   公共工具：请求、提示、格式化、模型配置（存在浏览器本地）
   ========================================================================= */
window.YF = (function () {
  "use strict";

  /* 模型配置按账号隔离：同一个浏览器里切换账号，Key 不跟着串。
     旧版本用全局键 yf.apiKey，第一次登录某账号时迁移到该账号名下，然后删掉旧键，
     这样之后再新建的账号就是干干净净的默认状态。 */
  const LS = { apiKey: "apiKey", provider: "provider", model: "model", baseUrl: "baseUrl" };
  const LEGACY_LS = { apiKey: "yf.apiKey", provider: "yf.provider", model: "yf.model", baseUrl: "yf.baseUrl" };
  let currentUser = null;

  function storageKey(name) {
    return currentUser ? "yf.u" + currentUser + "." + LS[name] : "yf." + LS[name];
  }

  function readLS(name) {
    return localStorage.getItem(storageKey(name));
  }

  function writeLS(name, value) {
    localStorage.setItem(storageKey(name), value || "");
  }

  function migrateLegacyConfig(userId) {
    let moved = 0;
    Object.keys(LS).forEach(function (name) {
      const legacy = localStorage.getItem(LEGACY_LS[name]);
      if (legacy === null) return;
      const target = "yf.u" + userId + "." + LS[name];
      if (!localStorage.getItem(target)) {
        localStorage.setItem(target, legacy);
        moved += 1;
      }
      localStorage.removeItem(LEGACY_LS[name]);
    });
    if (moved) console.info("已把旧的模型配置迁移到当前账号");
  }

  function setUser(id, legacyOwner) {
    const numeric = parseInt(id, 10);
    if (!numeric || numeric === currentUser) return;
    currentUser = numeric;
    // 旧配置只迁给"接管了旧数据"的那个账号（第一个注册的），
    // 否则谁先打开谁抢走，反而会串账。
    const owner = parseInt(legacyOwner, 10);
    if (!owner || numeric === owner) migrateLegacyConfig(numeric);
  }

  /* ---------------------------------------------------------- 请求 */
  async function api(path, options) {
    const opts = options || {};
    const init = {
      method: opts.method || "GET",
      headers: { "Content-Type": "application/json" }
    };
    if (/^\/api\/(generate|explain|analyze|test-llm)$/.test(path)) {
      init.headers["Idempotency-Key"] = opts.idempotencyKey || crypto.randomUUID();
    }
    if (opts.body !== undefined) {
      let payload = opts.body;
      if (document.body.dataset.platformAi === "1" && payload && typeof payload === "object") {
        payload = Object.assign({}, payload);
        ["api_key", "provider", "model", "base_url"].forEach(function (key) { delete payload[key]; });
      }
      init.body = JSON.stringify(payload);
    }
    let resp;
    try {
      resp = await fetch(path, init);
    } catch (err) {
      throw new Error("连不上服务器，请确认程序还在运行");
    }
    let data = null;
    try {
      data = await resp.json();
    } catch (err) {
      throw new Error("服务器返回了无法解析的内容");
    }
    if (!resp.ok || data.success === false) {
      if (resp.status === 401) {
        window.location.assign("/login");
      }
      throw new Error(data && data.error ? data.error : "请求失败（" + resp.status + "）");
    }
    return data;
  }

  /* ---------------------------------------------------------- 提示 */
  let toastTimer = null;
  function toast(message, bad) {
    const node = document.getElementById("toast");
    if (!node) return;
    node.textContent = message;
    node.className = "toast show" + (bad ? " bad" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      node.className = "toast";
    }, bad ? 3600 : 2000);
  }

  /* ---------------------------------------------------------- DOM */
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === "class") node.className = attrs[k];
        else if (k === "text") node.textContent = attrs[k];
        else if (k === "html") node.innerHTML = attrs[k];
        else if (k.startsWith("on") && typeof attrs[k] === "function") {
          node.addEventListener(k.slice(2), attrs[k]);
        } else if (attrs[k] !== null && attrs[k] !== undefined) {
          node.setAttribute(k, attrs[k]);
        }
      });
    }
    (children || []).forEach(function (c) {
      if (c === null || c === undefined) return;
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  /* ---------------------------------------------------------- 格式化 */
  function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    const now = new Date();
    const sameDay = d.toDateString() === now.toDateString();
    const pad = function (n) { return n < 10 ? "0" + n : "" + n; };
    if (sameDay) return pad(d.getHours()) + ":" + pad(d.getMinutes());
    return (d.getMonth() + 1) + "月" + d.getDate() + "日";
  }

  function fmtDuration(seconds) {
    if (!seconds) return "";
    const m = Math.round(seconds / 60);
    if (m < 1) return "不到 1 分钟";
    if (m < 60) return m + " 分钟";
    return Math.floor(m / 60) + " 小时 " + (m % 60) + " 分";
  }

  /* ---------------------------------------------------------- 句子截取
     和后端 tokenizer.sentence_at 保持一致：以 . ! ? 换行为界，
     太长时围绕目标词截一个窗口。 */
  function sentenceAt(text, start, end) {
    if (!text) return "";
    start = Math.max(0, Math.min(start, text.length));
    end = Math.max(start, Math.min(end, text.length));
    const ends = ".!?\n";
    let left = start;
    while (left > 0) {
      const ch = text[left - 1];
      if (ends.indexOf(ch) >= 0) {
        while (left - 1 > 0 && "\"'”’)）】」".indexOf(text[left - 1]) >= 0) left--;
        break;
      }
      left--;
    }
    let right = end;
    while (right < text.length) {
      const ch = text[right];
      right++;
      if (ends.indexOf(ch) >= 0) {
        while (right < text.length && "\"'”’)）】」".indexOf(text[right]) >= 0) right++;
        break;
      }
    }
    let s = text.slice(left, right).trim();
    if (s.length > 400) {
      const mid = start - left;
      const lo = Math.max(0, mid - 160);
      const hi = Math.min(s.length, mid + 160);
      s = (lo > 0 ? "…" : "") + s.slice(lo, hi) + (hi < s.length ? "…" : "");
    }
    return s;
  }

  /* ---------------------------------------------------------- 模型配置 */
  function llmConfig() {
    if (document.body.dataset.platformAi === "1") return {};
    return {
      provider: readLS("provider") || "",
      model: readLS("model") || "",
      base_url: readLS("baseUrl") || "",
      api_key: readLS("apiKey") || ""
    };
  }

  function saveLlmConfig(cfg) {
    if (cfg.provider !== undefined) writeLS("provider", cfg.provider);
    if (cfg.model !== undefined) writeLS("model", cfg.model);
    if (cfg.base_url !== undefined) writeLS("baseUrl", cfg.base_url);
    if (cfg.api_key !== undefined) writeLS("apiKey", cfg.api_key);
  }

  function hasKey() {
    if (document.body.dataset.platformAi === "1") return true;
    return readLS("provider") === "mock" || !!(readLS("apiKey") || "").trim();
  }

  /* ---------------------------------------------------------- 状态 */
  function statusLabel(status) {
    return ({ unseen: "未开始", unknown: "待复习", learning: "巩固中",
              known: "软掌握", mastered: "当前掌握（可复查）" })[status] || status;
  }

  function statusChip(status) {
    const cls = status === "unknown" ? "warn" : (status === "known" || status === "mastered" ? "" : "plain");
    return '<span class="chip ' + cls + '">' + statusLabel(status) + "</span>";
  }

  /* ---------------------------------------------------------- 主题
     外观偏好是全局的（不按账号隔离）：<head> 里的引导脚本在知道账号之前
     就要把配色定下来，否则刷新会闪一下白屏。
     - 顶部按钮 [data-theme-toggle]：点一下在浅色 / 深色之间切换；
     - 设置页 [data-theme-value]：直接选某一种，当前项高亮。
     太阳 / 月亮图标由 CSS 按 html[data-theme] 显示，这里只管状态与同步。 */
  const THEME_KEY = "yf.theme";

  function themeGet() {
    try {
      return localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light";
    } catch (err) {
      return "light";
    }
  }

  function themeApply(mode) {
    const value = mode === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", value);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", value === "dark" ? "#15181a" : "#faf8f3");
    const toggleLabel = value === "dark" ? "切换到浅色模式" : "切换到深色模式";
    document.querySelectorAll("[data-theme-toggle]").forEach(function (node) {
      node.setAttribute("aria-label", toggleLabel);
      node.setAttribute("title", toggleLabel);
    });
    document.querySelectorAll("[data-theme-value]").forEach(function (node) {
      const on = node.getAttribute("data-theme-value") === value;
      node.classList.toggle("on", on);
      node.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  function themeSet(mode) {
    const value = mode === "dark" ? "dark" : "light";
    try { localStorage.setItem(THEME_KEY, value); } catch (err) { /* 隐私模式下忽略 */ }
    themeApply(value);
  }

  function themeToggle() {
    themeSet(themeGet() === "dark" ? "light" : "dark");
  }

  function initTheme() {
    themeApply(themeGet());
    document.querySelectorAll("[data-theme-toggle]").forEach(function (node) {
      node.addEventListener("click", themeToggle);
    });
    document.querySelectorAll("[data-theme-value]").forEach(function (node) {
      node.addEventListener("click", function () {
        themeSet(node.getAttribute("data-theme-value"));
      });
    });
    // 另一个标签页改了配色，这里跟着变。
    window.addEventListener("storage", function (e) {
      if (e.key === THEME_KEY) themeApply(themeGet());
    });
  }

  initTheme();

  /* 顶栏高度写进 --topbar-h：阅读页的悬浮工具条要贴在它下面，
     左栏吸顶也让同样的距离，免得两处各写一个魔法数字。 */
  function syncTopbar() {
    const bar = document.querySelector(".topbar");
    if (!bar) return;
    const h = Math.round(bar.getBoundingClientRect().height);
    if (h > 0) document.documentElement.style.setProperty("--topbar-h", h + "px");
  }
  syncTopbar();
  window.addEventListener("resize", syncTopbar);

  return {
    api: api,
    toast: toast,
    el: el,
    clear: clear,
    fmtDate: fmtDate,
    fmtDuration: fmtDuration,
    sentenceAt: sentenceAt,
    setUser: setUser,
    llmConfig: llmConfig,
    saveLlmConfig: saveLlmConfig,
    hasKey: hasKey,
    themeGet: themeGet,
    themeSet: themeSet,
    themeToggle: themeToggle,
    statusLabel: statusLabel,
    statusChip: statusChip
  };
})();
