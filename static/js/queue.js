/* =========================================================================
   生词队列：按状态分组查看、取消标注
   ========================================================================= */
(function () {
  "use strict";

  const YF = window.YF;
  const $ = function (id) { return document.getElementById(id); };

  const state = { words: [], labels: {}, order: [], counts: {}, filter: "all", favorites: new Set() };

  async function init() {
    try {
      const [queue, favs] = await Promise.all([
        YF.api("/api/queue"),
        YF.api("/api/favorites").catch(function () { return { favorites: [] }; })
      ]);
      state.words = queue.words || [];
      state.labels = queue.labels || {};
      state.order = queue.order || [];
      state.counts = queue.counts || {};
      state.favorites = new Set((favs.favorites || []).map(function (f) { return f.lemma; }));
      renderTabs();
      render();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  function renderTabs() {
    const tabs = $("tabs");
    YF.clear(tabs);
    const items = [{ key: "all", label: "全部", n: state.words.length }];
    state.order.forEach(function (key) {
      if (!state.counts[key]) return;
      items.push({ key: key, label: state.labels[key] || key, n: state.counts[key] });
    });

    items.forEach(function (item) {
      const tab = YF.el("button", { class: "tab" + (state.filter === item.key ? " on" : "") });
      tab.appendChild(document.createTextNode(item.label));
      tab.appendChild(YF.el("span", { class: "n", text: String(item.n) }));
      tab.addEventListener("click", function () {
        state.filter = item.key;
        renderTabs();
        render();
      });
      tabs.appendChild(tab);
    });

    $("queueSummary").textContent = state.words.length
      ? "共 " + state.words.length + " 个词"
      : "";
  }

  function render() {
    const grid = $("grid");
    YF.clear(grid);
    const list = state.filter === "all"
      ? state.words
      : state.words.filter(function (w) { return w.status === state.filter; });

    $("queueEmpty").hidden = list.length > 0;
    if (!list.length) return;

    list.forEach(function (w) { grid.appendChild(card(w)); });
  }

  function card(w) {
    const node = YF.el("div", { class: "word-card" });

    const head = YF.el("div", { class: "head" }, [
      YF.el("div", { class: "w", text: w.lemma }),
      YF.el("div", { class: "chip" + (w.status === "unknown" ? " warn" : ""),
                     text: state.labels[w.status] || w.status })
    ]);
    node.appendChild(head);

    if (w.zh) node.appendChild(YF.el("div", { class: "zh", text: w.zh }));
    else if (w.cefr) node.appendChild(YF.el("div", { class: "zh muted", text: "CEFR " + w.cefr }));

    if (w.last_sentence) {
      node.appendChild(YF.el("div", { class: "sent", text: "“" + w.last_sentence + "”" }));
    }

    const foot = YF.el("div", { class: "foot" });
    foot.appendChild(YF.el("span", { text: "标注 " + (w.marked_count || 0) + " 次" }));
    if (w.last_article_title) {
      foot.appendChild(YF.el("span", { text: "· " + w.last_article_title }));
    }
    if (w.due_at) {
      foot.appendChild(YF.el("span", { text: "下次复习 " + YF.fmtDate(w.due_at) }));
    }
    const master = YF.el("button", { class: "good", text: "已掌握" });
    master.addEventListener("click", function () { masterWord(w, master); });
    foot.appendChild(master);
    const remove = YF.el("button", { text: "移出队列" });
    remove.addEventListener("click", function () { unmark(w, remove); });
    foot.appendChild(remove);
    node.appendChild(foot);

    return node;
  }

  async function masterWord(w, button) {
    button.disabled = true;
    try {
      await YF.api("/api/wordbank/master", {
        method: "POST",
        body: { lemma: w.lemma }
      });
      YF.toast("已记为掌握，移出生词队列");
      await init();
    } catch (err) {
      button.disabled = false;
      YF.toast(err.message, true);
    }
  }

  async function unmark(w, button) {
    button.disabled = true;
    try {
      await YF.api("/api/annotate", {
        method: "POST",
        body: {
          action: "remove_from_queue",
          article_id: w.last_article_id || null,
          lemma: w.lemma,
          surface: w.last_surface || w.lemma,
          char_start: -1,
          char_end: -1,
          sentence: w.last_sentence || ""
        }
      });
      YF.toast("已移出队列");
      await init();
    } catch (err) {
      button.disabled = false;
      YF.toast(err.message, true);
    }
  }

  init();
})();
