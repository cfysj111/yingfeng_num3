/* =========================================================================
   待学：单词按状态分组 + 短语 / 句子列表
   ========================================================================= */
(function () {
  "use strict";

  const YF = window.YF;
  const $ = function (id) { return document.getElementById(id); };

  const state = {
    words: [], phrases: [], labels: {}, order: [], counts: {},
    filter: "all", favorites: new Set()
  };

  async function init() {
    try {
      const [queue, favs] = await Promise.all([
        YF.api("/api/queue"),
        YF.api("/api/favorites").catch(function () { return { favorites: [] }; })
      ]);
      state.words = queue.words || [];
      state.phrases = queue.phrases || [];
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
    // 没有单词时（只有短语/句子）不显示空的状态标签
    tabs.hidden = !state.words.length;
    if (!state.words.length) {
      $("queueSummary").textContent = state.phrases.length
        ? "共 " + state.phrases.length + " 条短语" : "";
      return;
    }
    const items = [{ key: "all", label: "全部单词", n: state.words.length }];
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

    const parts = [];
    if (state.words.length) parts.push(state.words.length + " 个词");
    if (state.phrases.length) parts.push(state.phrases.length + " 条短语");
    $("queueSummary").textContent = parts.length ? "共 " + parts.join(" · ") : "";
  }

  function render() {
    const grid = $("grid");
    YF.clear(grid);
    const list = state.filter === "all"
      ? state.words
      : state.words.filter(function (w) { return w.status === state.filter; });

    list.forEach(function (w) { grid.appendChild(card(w)); });
    renderPhrases();

    $("queueEmpty").hidden = !!(state.words.length || state.phrases.length);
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
    const remove = YF.el("button", { text: "移出待学" });
    remove.addEventListener("click", function () { unmark(w, remove); });
    foot.appendChild(remove);
    node.appendChild(foot);

    return node;
  }

  /* ------------------------------------------------------------ 短语 / 句子 */
  function renderPhrases() {
    const block = $("phraseBlock");
    const grid = $("phraseGrid");
    if (!block || !grid) return;
    YF.clear(grid);
    block.hidden = !state.phrases.length;
    $("phraseCount").textContent = state.phrases.length ? "· " + state.phrases.length : "";
    state.phrases.forEach(function (p) { grid.appendChild(phraseCard(p)); });
  }

  function phraseCard(p) {
    const isSentence = p.kind === "sentence";
    const node = YF.el("div", { class: "word-card phrase-card" });

    const head = YF.el("div", { class: "head" }, [
      YF.el("div", { class: "w", text: p.text }),
      YF.el("div", { class: "chip plain", text: isSentence ? "句子" : "短语" })
    ]);
    node.appendChild(head);

    if (p.note) node.appendChild(YF.el("div", { class: "zh", text: p.note }));
    if (!isSentence && p.sentence) {
      node.appendChild(YF.el("div", { class: "sent", text: "“" + p.sentence + "”" }));
    }

    const foot = YF.el("div", { class: "foot" });
    if (p.article_title) foot.appendChild(YF.el("span", { text: "出自《" + p.article_title + "》" }));
    if (p.created_at) foot.appendChild(YF.el("span", { text: YF.fmtDate(p.created_at) }));
    const done = YF.el("button", { class: "good", text: "学完了" });
    done.addEventListener("click", function () { finishPhrase(p, done); });
    foot.appendChild(done);
    node.appendChild(foot);

    return node;
  }

  async function finishPhrase(p, button) {
    button.disabled = true;
    try {
      await YF.api("/api/phrases", {
        method: "POST", body: { action: "remove", norm: p.norm }
      });
      YF.toast("已移出待学");
      await init();
    } catch (err) {
      button.disabled = false;
      YF.toast(err.message, true);
    }
  }

  /* ------------------------------------------------------------ 单词操作 */
  async function masterWord(w, button) {
    button.disabled = true;
    try {
      await YF.api("/api/wordbank/master", {
        method: "POST",
        body: { lemma: w.lemma }
      });
      YF.toast("已记为掌握，移出待学");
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
      YF.toast("已移出待学");
      await init();
    } catch (err) {
      button.disabled = false;
      YF.toast(err.message, true);
    }
  }

  init();
})();
