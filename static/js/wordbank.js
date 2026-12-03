/* =========================================================================
   单词库：范围多选、搜索、已掌握 / 未掌握 / 全部单词、标记进生词队列
   ========================================================================= */
(function () {
  "use strict";

  const YF = window.YF;
  const $ = function (id) { return document.getElementById(id); };
  const PAGE_SIZE = 60;
  const VIEWS = [
    { key: "mastered", label: "已掌握" },
    { key: "unmastered", label: "未掌握" },
    { key: "all", label: "全部单词" }
  ];

  const state = {
    view: "mastered",
    q: "",
    page: 1,
    items: [],
    total: 0,
    counts: {},
    lists: [],
    selected: [],
    loading: false
  };
  let searchTimer = null;

  async function load(reset) {
    if (state.loading) return;
    if (reset) { state.page = 1; state.items = []; }
    state.loading = true;
    try {
      const url = "/api/wordbank?view=" + encodeURIComponent(state.view)
        + "&q=" + encodeURIComponent(state.q)
        + "&page=" + state.page + "&size=" + PAGE_SIZE;
      const data = await YF.api(url);
      state.lists = data.lists || [];
      state.selected = data.selected || [];
      state.counts = data.counts || {};
      state.total = data.total || 0;
      const fresh = data.items || [];
      state.items = reset ? fresh : state.items.concat(fresh);
      renderScope();
      renderTabs();
      renderGrid();
    } catch (err) {
      YF.toast(err.message, true);
    } finally {
      state.loading = false;
    }
  }

  function renderScope() {
    const box = $("wbScope");
    YF.clear(box);
    if (!state.lists.length) {
      box.appendChild(YF.el("div", {
        class: "muted", text: "还没有词表数据，请先运行 scripts/build_wordlists.py"
      }));
      $("wbScopeHint").textContent = "";
      return;
    }
    state.lists.forEach(function (item) {
      const on = state.selected.indexOf(item.key) >= 0;
      const label = YF.el("label", { class: "check" + (on ? " on" : "") });
      const cb = YF.el("input", { type: "checkbox" });
      cb.checked = on;
      cb.addEventListener("change", function () {
        let next = state.selected.slice();
        if (cb.checked) {
          if (next.indexOf(item.key) < 0) next.push(item.key);
        } else {
          next = next.filter(function (k) { return k !== item.key; });
        }
        label.classList.toggle("on", cb.checked);
        state.selected = next;
        saveScope(next);
      });
      label.appendChild(cb);
      label.appendChild(document.createTextNode(item.label));
      label.appendChild(YF.el("span", { class: "muted", text: " " + item.count }));
      box.appendChild(label);
    });
    $("wbScopeHint").textContent = state.selected.length
      ? "当前范围内共 " + (state.counts.all || 0) + " 个词"
      : "未选范围，显示全部词表的合并结果";
  }

  async function saveScope(keys) {
    try {
      await YF.api("/api/settings", { method: "POST", body: { lists: keys } });
      YF.toast("范围已更新");
    } catch (err) {
      YF.toast(err.message, true);
    }
    await load(true);   // 无论成功失败都按服务器实际值重画
  }

  function renderTabs() {
    const tabs = $("wbTabs");
    YF.clear(tabs);
    VIEWS.forEach(function (v) {
      const tab = YF.el("button", { class: "tab" + (state.view === v.key ? " on" : "") });
      tab.appendChild(document.createTextNode(v.label));
      tab.appendChild(YF.el("span", { class: "n", text: String(state.counts[v.key] || 0) }));
      tab.addEventListener("click", function () {
        if (state.view === v.key) return;
        state.view = v.key;
        load(true);
      });
      tabs.appendChild(tab);
    });
    $("wbSummary").textContent = state.counts.all
      ? "范围内 " + state.counts.all + " 词 · 已掌握 " + (state.counts.mastered || 0)
      : "";
  }

  function renderGrid() {
    const grid = $("wbGrid");
    YF.clear(grid);
    state.items.forEach(function (w) { grid.appendChild(card(w)); });
    $("wbEmpty").hidden = state.items.length > 0;
    const more = $("wbMore");
    more.hidden = state.items.length >= state.total;
    more.disabled = false;
    more.textContent = "加载更多（还有 " + Math.max(0, state.total - state.items.length) + " 个）";
    $("wbSearchHint").textContent = state.q
      ? "找到 " + state.total + " 个词"
      : (state.total ? "共 " + state.total + " 个词" : "");
  }

  function card(w) {
    const node = YF.el("div", { class: "word-card wb-card" });
    const head = YF.el("div", { class: "head" }, [
      YF.el("div", { class: "w", text: w.lemma })
    ]);
    if (w.mastered) head.appendChild(YF.el("span", { class: "chip", text: "已掌握" }));
    if (w.queued) head.appendChild(YF.el("span", { class: "chip warn", text: "队列中" }));
    if (!w.in_range) head.appendChild(YF.el("span", { class: "chip plain", text: "范围外" }));
    node.appendChild(head);

    if (w.zh) node.appendChild(YF.el("div", { class: "zh", text: w.zh }));
    if (w.mastered) {
      const from = w.source === "article" ? "读完文章"
        : (w.source === "queue" ? "队列已掌握" : "手动");
      node.appendChild(YF.el("div", {
        class: "meta",
        text: "来源：" + from + (w.mastered_at ? " · " + YF.fmtDate(w.mastered_at) : "")
      }));
    }

    const foot = YF.el("div", { class: "foot" });
    foot.appendChild(YF.el("span", { text: w.queued ? "已在生词队列" : "" }));
    const btn = YF.el("button", { class: "good", text: "标记" });
    btn.addEventListener("click", function () { mark(w, btn); });
    foot.appendChild(btn);
    node.appendChild(foot);
    return node;
  }

  async function mark(w, button) {
    button.disabled = true;
    try {
      await YF.api("/api/wordbank/mark", { method: "POST", body: { lemma: w.lemma } });
      YF.toast(w.mastered ? "已从已掌握移出，加入生词队列" : "已加入生词队列");
      await load(true);
    } catch (err) {
      button.disabled = false;
      YF.toast(err.message, true);
    }
  }

  $("wbSearch").addEventListener("input", function (e) {
    const value = (e.target.value || "").trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      state.q = value;
      load(true);
    }, 250);
  });

  $("wbMore").addEventListener("click", function () {
    if (state.loading || state.items.length >= state.total) return;
    state.page += 1;
    $("wbMore").disabled = true;
    load(false);
  });

  load(true);
})();
