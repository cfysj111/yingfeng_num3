/* =========================================================================
   阅读器：文章渲染、框选、标注、查词、生成
   ========================================================================= */
(function () {
  "use strict";

  const YF = window.YF;
  const $ = function (id) { return document.getElementById(id); };

  const state = {
    articles: [],
    data: null,          // 当前文章完整数据（tokens / paragraphs / annotations）
    marked: new Set(),   // 已标注的 lemma
    favs: new Set(),     // 已收藏的 lemma
    targets: new Set(),  // 本文目标词
    reviewed: {},
    editingArticleId: null,
    generatedArticleId: null,
    queueWords: [],      // 生成弹窗里可挑的生词
    pickedSenses: {},    // 用户点选的目标义项：lemma -> Set(义项文本)
    openedAt: 0,         // 打开时间，用来算阅读时长
    selection: [],       // 当前选中的 span 列表
    tapSpan: null,       // 手机点按单词时直接选中的那个 span
    analysis: null       // 当前分析面板：句子/短语 + 视图切换与结果缓存
  };

  const articleBody = $("articleBody");
  const selBar = $("selBar");
  const panel = $("lookupPanel");

  /* ------------------------------------------------------------ 启动 */
  async function init() {
    bindEvents();
    await Promise.all([loadArticles(), loadFavorites()]);
    await refreshFoot();
    openGenerateFromLink();
  }

  /* /?words=bakery,comic 可以直接打开生成弹窗并带上目标词，
     方便从别处（收藏、笔记）点链接过来。 */
  function openGenerateFromLink() {
    let words = "";
    try {
      words = (new URLSearchParams(window.location.search).get("words") || "").trim();
    } catch (err) {
      return;
    }
    if (!words) return;
    $("genTargets").value = words.split(/[\s,，;；、]+/)
      .map(function (w) { return w.trim().toLowerCase(); })
      .filter(Boolean).join("\n");
    openGenerate();
  }

  async function loadArticles() {
    try {
      const data = await YF.api("/api/articles");
      state.articles = data.articles || [];
    } catch (err) {
      state.articles = [];
      YF.toast(err.message, true);
    }
    renderList();
  }

  async function loadFavorites() {
    try {
      const data = await YF.api("/api/favorites");
      state.favs = new Set((data.favorites || []).map(function (f) { return f.lemma; }));
    } catch (err) { /* 收藏失败不影响阅读 */ }
  }

  async function refreshFoot() {
    try {
      const boot = await YF.api("/api/bootstrap");
      YF.setUser(boot.user_id, boot.legacy_owner_id);
      const stats = boot.stats || {};
      $("railFoot").innerHTML =
        "文章 " + (stats.articles || 0) + " · 已读 " + (stats.finished || 0) +
        "<br>标注 " + (stats.annotations || 0) + " · 收藏 " + (stats.favorites || 0) +
        (boot.has_wordlists ? "<br>词表 " + boot.pool_size + " 词可选" : "<br>尚未导入词表") +
        (boot.build ? "<br>版本 " + boot.build : "");
    } catch (err) { /* 忽略 */ }
  }

  /* ------------------------------------------------------------ 左侧列表 */
  function renderList() {
    const box = $("articleList");
    YF.clear(box);
    if (!state.articles.length) return;

    box.appendChild(YF.el("div", { class: "al-title", text: "文章 " + state.articles.length }));

    state.articles.forEach(function (art) {
      const item = YF.el("a", { class: "article-item", href: "javascript:void(0)" }, [
        YF.el("div", { class: "t", text: art.title }),
        YF.el("div", { class: "m", text:
          (art.source === "generated" ? "AI 生成 · " : (art.source === "sample" ? "示例 · " : "")) +
          YF.fmtDate(art.created_at) + (art.finished_at ? " · 已读" : "") })
      ]);
      item.addEventListener("click", function () { openArticle(art.id); });
      if (state.data && state.data.article.id === art.id) item.classList.add("on");
      box.appendChild(item);
    });
  }

  /* ------------------------------------------------------------ 打开文章 */
  async function openArticle(id) {
    try {
      if (state.data) await saveReadProgress(state.data.article.id, Math.round(window.scrollY));
      const data = await YF.api("/api/articles/" + id);
      state.data = data;
      state.marked = new Set((data.annotations || []).map(function (a) { return a.lemma; }));
      state.targets = new Set(((data.article && data.article.targets) || []));
      state.reviewed = data.reviews || {};
      state.openedAt = Date.now();
      hideBar();
      renderArticle();
      renderList();
      window.scrollTo({ top: data.article.read_position || 0, behavior: "auto" });
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  function renderArticle() {
    const d = state.data;
    if (!d) return;
    const art = d.article;

    $("emptyState").hidden = true;
    $("readerView").hidden = false;

    $("artTitle").textContent = art.title;

    const meta = $("artMeta");
    YF.clear(meta);
    [
      d.word_count + " 词",
      state.marked.size + " 个生词",
      art.source === "generated" ? "AI 生成" : (art.source === "sample" ? "示例文章" : "导入"),
      art.created_at ? YF.fmtDate(art.created_at) : "",
      art.read_seconds ? "读过 " + YF.fmtDuration(art.read_seconds) : ""
      , "版本 " + (art.revision_no || 1)
    ].filter(Boolean).forEach(function (t) {
      meta.appendChild(YF.el("span", { text: t }));
    });

    $("btnFinish").textContent = art.finished_at ? "已读完" : "读完了";
    $("btnReopen").hidden = !art.finished_at;

    renderProse(d.text, d.tokens, d.paragraphs);
    renderTargets(art.targets || [], art.meta && art.meta.target_senses, !!art.finished_at);
    applyClasses();
  }

  /* 把 token 序列渲染成 <p>…<span class="w">word</span>…</p> */
  function renderProse(text, tokens, paragraphs) {
    YF.clear(articleBody);
    if (!tokens || !tokens.length) {
      articleBody.appendChild(YF.el("p", { text: text || "" }));
      return;
    }
    const frag = document.createDocumentFragment();
    const ranges = (paragraphs && paragraphs.length) ? paragraphs : [[0, text.length]];

    ranges.forEach(function (range) {
      const p = document.createElement("p");
      let wrote = false;
      for (let k = 0; k < tokens.length; k++) {
        const t = tokens[k];
        if (t.b <= range[0] || t.a >= range[1]) continue;
        if (t.w) {
          const span = YF.el("span", {
            class: "w",
            "data-i": t.i,
            "data-l": t.l,
            "data-a": t.a,
            "data-b": t.b,
            text: t.s
          });
          p.appendChild(span);
        } else {
          p.appendChild(document.createTextNode(t.s));
        }
        wrote = true;
      }
      if (wrote) frag.appendChild(p);
    });
    articleBody.appendChild(frag);
  }

  function renderTargets(targets, senses, finished) {
    const box = $("targetBox");
    const words = $("targetWords");
    YF.clear(words);
    if (!targets.length) { box.hidden = true; return; }
    box.hidden = false;
    $("targetCount").textContent = targets.length;
    targets.forEach(function (w) {
      words.appendChild(YF.el("span", { text: w }));
    });
    const reviews = $("targetReviews");
    YF.clear(reviews);
    box.open = !!finished;
    targets.forEach(function (word) {
      const lemma = word.toLowerCase();
      const row = YF.el("div", { class: "target-review" });
      row.appendChild(YF.el("strong", { text: word }));
      if (senses && senses[lemma]) row.appendChild(YF.el("span", { class: "muted", text: " · " + senses[lemma] }));
      const check = state.data.article.meta && state.data.article.meta.check;
      const match = check && (check.matches || []).find(function (item) { return item.target === lemma; });
      const previous = state.reviewed[lemma];
      if (match) {
        const status = match.mode === "exact" || match.mode === "inflection"
          ? "出现形式：" + match.surfaces.join(", ")
          : (match.mode === "family" ? "只出现词族派生词，目标词未覆盖" : "目标词缺失");
        row.appendChild(YF.el("span", { class: "muted", text: " · " + status }));
      }
      const covered = !match || match.mode === "exact" || match.mode === "inflection";
      if (!finished) {
        row.appendChild(YF.el("span", { class: "muted", text: covered ? "读完后可自检" : "目标词未覆盖" }));
      } else if (!covered) {
        row.appendChild(YF.el("span", { class: "muted", text: "未覆盖，无法基于本文自检" }));
      } else if (previous) {
        row.appendChild(YF.el("span", { class: "muted", text: previous === "review_correct" ? "已记录：这次能理解" : "已记录：仍不确定" }));
      } else {
        const yes = YF.el("button", { class: "btn sm", text: "这次能理解" });
        const unsure = YF.el("button", { class: "btn sm", text: "仍不确定" });
        yes.addEventListener("click", function () { submitReview(lemma, "remembered", row); });
        unsure.addEventListener("click", function () { submitReview(lemma, "unsure", row); });
        row.appendChild(yes);
        row.appendChild(unsure);
      }
      reviews.appendChild(row);
    });
  }

  async function submitReview(lemma, result, row) {
    row.querySelectorAll("button").forEach(function (button) { button.disabled = true; });
    try {
      const data = await YF.api("/api/review", { method: "POST", body: {
        article_id: state.data.article.id, lemma: lemma, result: result
      }});
      state.reviewed[lemma] = result === "remembered" ? "review_correct" : "review_unsure";
      row.querySelectorAll("button").forEach(function (button) { button.remove(); });
      row.appendChild(YF.el("span", { class: "muted", text: result === "remembered" ? "已记录：这次能理解" : "已记录：仍不确定" }));
      YF.toast("已记录 · 下次复习 " + YF.fmtDate(data.state.due_at));
      refreshFoot();
    } catch (err) {
      row.querySelectorAll("button").forEach(function (button) { button.disabled = false; });
      YF.toast(err.message, true);
    }
  }

  function applyClasses() {
    const spans = articleBody.querySelectorAll("span.w");
    for (let i = 0; i < spans.length; i++) {
      const lemma = spans[i].getAttribute("data-l");
      spans[i].classList.toggle("marked", state.marked.has(lemma));
      spans[i].classList.toggle("fav", state.favs.has(lemma));
      spans[i].classList.toggle("target", state.targets.has(lemma));
    }
  }

  /* ------------------------------------------------------------ 选区工具条 */
  function selectionWords() {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return [];
    const range = sel.getRangeAt(0);
    if (!articleBody.contains(range.commonAncestorContainer) &&
        !articleBody.contains(range.startContainer)) return [];
    const spans = articleBody.querySelectorAll("span.w");
    const out = [];
    for (let i = 0; i < spans.length; i++) {
      if (range.intersectsNode(spans[i])) out.push(spans[i]);
    }
    return out;
  }

  function onSelectionChange() {
    const spans = selectionWords();
    if (!spans.length) { hideBar(); return; }
    state.selection = spans;
    showBar(spans);
  }

  function showBar(spans) {
    YF.clear(selBar);
    const single = spans.length === 1;
    const word = single ? spans[0].textContent : "";
    const lemma = single ? spans[0].getAttribute("data-l") : "";
    const isMarked = single && state.marked.has(lemma);
    const isFav = single && state.favs.has(lemma);

    if (single) {
      selBar.appendChild(btn("查词", function () { doLookup([spans[0]]); }));
      selBar.appendChild(btn(isMarked ? "取消标记" : "标记生词", function () {
        annotate(spans[0], isMarked ? "unmark" : "unknown");
      }));
      selBar.appendChild(btn(isFav ? "取消收藏" : "收藏", function () {
        annotate(spans[0], isFav ? "unfavorite" : "favorite");
      }));
    } else {
      selBar.appendChild(btn("查这 " + spans.length + " 个词", function () { doLookup(spans); }));
      const ctx = selectionContext(spans);
      selBar.appendChild(btn(ctx.isSentence ? "翻译 / 结构" : "含义 / 结构", function () {
        openAnalysisPanel(spans, ctx);
      }));
    }

    const first = spans[0].getBoundingClientRect();
    const last = spans[spans.length - 1].getBoundingClientRect();
    const cx = (first.left + last.right) / 2;
    selBar.classList.add("show");
    const w = selBar.offsetWidth || 200;
    const left = Math.max(10, Math.min(cx - w / 2, window.innerWidth - w - 10));
    const top = Math.max(10, Math.min(first.top, last.top) - 48);
    selBar.style.left = left + "px";
    selBar.style.top = top + "px";
  }

  function btn(label, handler) {
    const b = YF.el("button", { text: label });
    b.addEventListener("mousedown", function (e) { e.preventDefault(); });
    b.addEventListener("click", function (e) {
      e.preventDefault();
      e.stopPropagation();
      handler();
    });
    return b;
  }

  function hideBar() {
    selBar.classList.remove("show");
    state.selection = [];
    state.tapSpan = null;
  }

  /* ------------------------------------------------------------ 标注 */
  function tokenPayload(span, action) {
    const a = parseInt(span.getAttribute("data-a"), 10);
    const b = parseInt(span.getAttribute("data-b"), 10);
    return {
      action: action,
      article_id: state.data.article.id,
      lemma: span.getAttribute("data-l"),
      surface: span.textContent,
      char_start: a,
      char_end: b,
      sentence: YF.sentenceAt(state.data.text, a, b)
    };
  }

  async function annotate(span, action) {
    hideBar();
    try {
      const res = await YF.api("/api/annotate", { method: "POST", body: tokenPayload(span, action) });
      const lemma = span.getAttribute("data-l");
      if (action === "unknown") { state.marked.add(lemma); YF.toast("已加入生词队列"); }
      else if (action === "unmark") {
        state.marked.delete(lemma);
        YF.toast(res.state && res.state.status === "known" ? "已标为软掌握" : "已撤销本次标注");
      }
      else if (action === "favorite") { state.favs.add(lemma); YF.toast("已收藏"); }
      else if (action === "unfavorite") { state.favs.delete(lemma); YF.toast("已取消收藏"); }

      applyClasses();
      const meta = $("artMeta");
      if (meta && meta.children.length) meta.children[1].textContent = state.marked.size + " 个生词";
      refreshFoot();
      if (panel.classList.contains("show")) {
        markPanelButtons(res.state);
      }
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  /* ------------------------------------------------------------ 查词 */
  async function doLookup(spans) {
    hideBar();
    window.getSelection().removeAllRanges();
    // 查词面板和分析面板共用同一个 drawer：切过去时让旧请求别再覆盖内容
    state.analysis = null;
    // 兼容传入单个 span 的调用（历史上「查词」按钮曾传 spans[0]），
    // 统一成数组再走下面逻辑，避免 !spans.length 让请求被静默跳过。
    if (!spans) return;
    if (!Array.isArray(spans)) spans = [spans];
    if (!spans.length) return;

    const span = spans[0];
    const word = span.textContent;
    const lemma = span.getAttribute("data-l");
    const a = parseInt(span.getAttribute("data-a"), 10);
    const b = parseInt(span.getAttribute("data-b"), 10);
    const sentence = YF.sentenceAt(state.data.text, a, b);

    panel.classList.add("show");
    $("lookupWord").textContent = word;
    $("lookupSub").textContent = "查询中…";
    YF.clear($("lookupBody"));
    $("lookupBody").appendChild(YF.el("div", { class: "loading", text: "正在查词典……" }));

    let result = null;
    try {
      const data = await YF.api("/api/lookup?word=" + encodeURIComponent(lemma || word));
      result = data.result;
    } catch (err) {
      $("lookupBody").innerHTML = "";
      $("lookupBody").appendChild(YF.el("div", { class: "muted", text: err.message }));
      return;
    }
    renderLookup(result, span, sentence);
  }

  function renderLookup(result, span, sentence) {
    const body = $("lookupBody");
    const lemma = span.getAttribute("data-l");
    YF.clear(body);

    $("lookupWord").textContent = span.textContent;
    const bits = [];
    if (result && result.phonetic) bits.push(result.phonetic);
    if (result && result.cefr) bits.push(result.cefr);
    if (result && result.lemma && result.lemma !== (lemma || "").toLowerCase()) {
      bits.push("原形 " + result.lemma);
    }
    $("lookupSub").textContent = bits.join(" · ") || "";

    if (result && result.zh) {
      body.appendChild(YF.el("div", { class: "zh-def", text: result.zh }));
    }

    if (result && result.meanings && result.meanings.length) {
      result.meanings.forEach(function (m) {
        const wrap = YF.el("div", { class: "meaning" });
        wrap.appendChild(YF.el("div", { class: "pos", text: m.pos || "" }));
        const ol = YF.el("ol");
        (m.definitions || []).forEach(function (d) {
          const li = YF.el("li", { text: d.definition });
          if (d.example) li.appendChild(YF.el("span", { class: "eg", text: "“" + d.example + "”" }));
          ol.appendChild(li);
        });
        wrap.appendChild(ol);
        body.appendChild(wrap);
      });
    } else if (!result || !result.zh) {
      body.appendChild(YF.el("div", { class: "muted", text: (result && result.error) || "没有查到释义" }));
    }

    // 所在句子
    if (sentence) {
      body.appendChild(YF.el("div", { class: "field" }, [
        YF.el("label", { text: "它所在的句子" }),
        YF.el("div", { class: "sent", text: sentence })
      ]));
    }

    // 模型解释（要花 token，点一下才跑）
    const senseBox = YF.el("div", { class: "sense", hidden: "hidden" });
    const explainBtn = YF.el("button", { class: "btn sm", text: "在这句里是什么意思？" });
    explainBtn.addEventListener("click", async function () {
      if (!YF.hasKey()) {
        YF.toast("先去设置页填模型 API Key", true);
        return;
      }
      explainBtn.disabled = true;
      explainBtn.textContent = "思考中…";
      try {
        const cfg = YF.llmConfig();
        const data = await YF.api("/api/explain", {
          method: "POST",
          body: { word: lemma || span.textContent, sentence: sentence,
                  provider: cfg.provider, model: cfg.model,
                  base_url: cfg.base_url, api_key: cfg.api_key }
        });
        senseBox.hidden = false;
        senseBox.textContent = data.text;
      } catch (err) {
        YF.toast(err.message, true);
      } finally {
        explainBtn.disabled = false;
        explainBtn.textContent = "在这句里是什么意思？";
      }
    });

    const row = YF.el("div", { class: "panel-row" });
    row.appendChild(explainBtn);
    body.appendChild(row);
    if (sentence) body.appendChild(senseBox);

    // 标记 / 收藏
    const actions = YF.el("div", { class: "panel-row" });
    const marked = state.marked.has(lemma);
    const fav = state.favs.has(lemma);
    actions.appendChild(YF.el("button", {
      class: "btn sm" + (marked ? "" : " primary"),
      text: marked ? "取消标记" : "标记生词",
      onclick: function () { annotate(span, marked ? "unmark" : "unknown"); }
    }));
    actions.appendChild(YF.el("button", {
      class: "btn sm" + (fav ? "" : ""),
      text: fav ? "取消收藏" : "收藏这句",
      onclick: function () { annotate(span, fav ? "unfavorite" : "favorite"); }
    }));
    body.appendChild(actions);
  }

  function markPanelButtons(st) {
    if (!st || !st.status) return;
    // 面板已打开时不重绘，状态变化靠下次查词体现
  }

  /* ------------------------------------------------------------ 选区上下文
     判断拖选的是「一整句」还是「句中的一个短语」。两者进同一个面板，
     只是默认视图和两张卡不同：
       句子 → 句子翻译 ↔ 结构分析
       短语 → 短语含义 ↔ 所在句子的结构分析
     结构分析始终用同一句原文（YF.sentenceAt），短语另外带上选区原文。 */
  function selectionContext(spans) {
    const first = spans[0];
    const last = spans[spans.length - 1];
    const a = parseInt(first.getAttribute("data-a"), 10);
    const b = parseInt(last.getAttribute("data-b"), 10);
    const text = (state.data && state.data.text) || "";
    const selected = text.slice(a, b).trim();
    const sentence = YF.sentenceAt(text, a, b);
    const norm = function (s) {
      return (s || "").replace(/[^0-9a-z\u4e00-\u9fff]/gi, "").toLowerCase();
    };
    const nSel = norm(selected);
    const nSen = norm(sentence);

    // 主判据：选区两端是否正好贴着句子边界（句首 / 句末标点）。
    // 比"拿选区文本和 sentenceAt 的结果比长度"更稳：当右端已经越过句号时，
    // sentenceAt 会把下一句一起带回来，纯长度比较会误判成短语。
    const closers = "\"'”’)]）】」";
    let l = a;
    while (l > 0 && /\s/.test(text[l - 1])) l--;
    while (l > 0 && closers.indexOf(text[l - 1]) >= 0) l--;
    const leftOk = l === 0 || ".!?\n".indexOf(text[l - 1]) >= 0;
    let r = b;
    while (r < text.length && /\s/.test(text[r])) r++;
    while (r < text.length && closers.indexOf(text[r]) >= 0) r++;
    const endsInside = /[.!?]["'”’)]?\s*$/.test(selected);
    const rightOk = endsInside || r >= text.length || ".!?\n".indexOf(text[r]) >= 0;

    const isSentence = !!nSel && (
      (leftOk && rightOk) ||
      nSel === nSen ||
      (nSel.length >= nSen.length * 0.92 && nSen.indexOf(nSel) >= 0)
    );
    return {
      selected: selected,
      sentence: sentence,
      isSentence: isSentence,
      count: spans.length
    };
  }

  function openAnalysisPanel(spans, ctx) {
    hideBar();
    window.getSelection().removeAllRanges();
    const a = state.analysis = {
      kind: ctx.isSentence ? "sentence" : "phrase",
      selected: ctx.selected,
      sentence: ctx.sentence,
      count: ctx.count,
      view: ctx.isSentence ? "translate" : "phrase",
      cache: {},
      pending: {}
    };
    panel.classList.add("show");
    const title = a.kind === "sentence" ? "整句解读"
      : (a.selected.length > 28 ? a.selected.slice(0, 28) + "…" : a.selected);
    $("lookupWord").textContent = title;
    $("lookupSub").textContent = (a.kind === "sentence" ? "句子" : "短语") + " · " +
      a.count + " 个词 · 点按钮在两种解读间切换";
    renderAnalysisPanel();
    void spans;
  }

  const ROLE_LABELS = {
    subject: "主语", verb: "谓语", object: "宾语", complement: "补语",
    adverbial: "状语", clause: "从句", connector: "连接词", other: "其他"
  };
  const ROLE_ORDER = ["subject", "verb", "object", "complement",
                      "adverbial", "clause", "connector", "other"];

  /* 面板骨架：顶部两个切换按钮 + 当前视图。切走再切回不重复请求（结果缓存）。 */
  function renderAnalysisPanel() {
    const a = state.analysis;
    if (!a) return;
    const body = $("lookupBody");
    YF.clear(body);
    const firstKey = a.kind === "sentence" ? "translate" : "phrase";
    const tabs = [
      { key: firstKey, label: a.kind === "sentence" ? "句子翻译" : "短语含义" },
      { key: "parse", label: "结构分析" }
    ];
    const bar = YF.el("div", { class: "view-switch" });
    tabs.forEach(function (tab) {
      const b = YF.el("button", {
        type: "button",
        class: "view-tab" + (a.view === tab.key ? " on" : ""),
        text: tab.label
      });
      b.addEventListener("click", function () {
        if (a.view === tab.key) return;
        a.view = tab.key;
        renderAnalysisPanel();
      });
      bar.appendChild(b);
    });
    body.appendChild(bar);

    const view = YF.el("div", { class: "analysis-view" });
    body.appendChild(view);
    if (a.cache[a.view]) renderAnalysisResult(a.view, a.cache[a.view], view);
    else if (a.pending[a.view]) view.appendChild(loadingText(a.view));
    else loadAnalysisView(a.view, view);
  }

  function loadingText(viewKey) {
    const msg = viewKey === "parse" ? "正在分析句子结构……"
      : (viewKey === "translate" ? "正在翻译这句话……" : "正在查这个短语的含义……");
    return YF.el("div", { class: "loading", text: msg });
  }

  async function loadAnalysisView(viewKey, container) {
    const a = state.analysis;
    if (!a || a.pending[viewKey]) return;
    a.pending[viewKey] = true;
    YF.clear(container);
    container.appendChild(loadingText(viewKey));
    if (!YF.hasKey()) {
      YF.clear(container);
      container.appendChild(YF.el("div", { class: "muted", text:
        "请先在设置页配置模型 API Key，所选内容会发送给模型服务商处理。" }));
      a.pending[viewKey] = false;
      return;
    }
    try {
      const cfg = YF.llmConfig();
      const common = {
        provider: cfg.provider, model: cfg.model,
        base_url: cfg.base_url, api_key: cfg.api_key
      };
      if (viewKey === "parse") {
        const data = await YF.api("/api/analyze", {
          method: "POST",
          body: Object.assign({ sentence: a.sentence }, common)
        });
        a.cache[viewKey] = { analysis: data.analysis || {} };
      } else {
        const data = await YF.api("/api/explain", {
          method: "POST",
          body: Object.assign({
            mode: viewKey === "translate" ? "translate" : "phrase",
            phrase: a.selected,
            sentence: a.sentence
          }, common)
        });
        a.cache[viewKey] = { text: data.text || "", detail: data.detail || {} };
      }
    } catch (err) {
      a.cache[viewKey] = { error: err.message };
    } finally {
      a.pending[viewKey] = false;
      // 用户可能已经切到另一张卡或改去查词：只在当前视图仍是它时重绘
      if (state.analysis === a && a.view === viewKey) renderAnalysisPanel();
    }
  }

  function renderAnalysisResult(viewKey, result, container) {
    YF.clear(container);
    if (result.error) {
      container.appendChild(YF.el("div", { class: "muted", text: result.error }));
      container.appendChild(retryButton(viewKey));
      return;
    }
    if (viewKey === "parse") renderParseView(result.analysis || {}, container);
    else if (viewKey === "translate") renderTranslateView(result, container);
    else renderPhraseView(result, container);
  }

  function retryButton(viewKey) {
    const b = YF.el("button", { class: "btn sm", text: "重新生成" });
    b.addEventListener("click", function () {
      const a = state.analysis;
      if (!a) return;
      delete a.cache[viewKey];
      renderAnalysisPanel();
    });
    const row = YF.el("div", { class: "analysis-foot" });
    row.appendChild(b);
    return row;
  }

  function sourceSentence(sentence) {
    return YF.el("div", { class: "field" }, [
      YF.el("label", { text: "原句" }),
      YF.el("div", { class: "sent", text: sentence })
    ]);
  }

  function renderTranslateView(result, container) {
    const a = state.analysis;
    const d = result.detail || {};
    container.appendChild(sourceSentence(a.sentence));
    container.appendChild(YF.el("div", {
      class: "translation", text: d.translation || result.text || ""
    }));
    if (d.literal) {
      container.appendChild(YF.el("div", { class: "field" }, [
        YF.el("label", { text: "对着原文看（直译）" }),
        YF.el("div", { class: "sent", text: d.literal })
      ]));
    }
    if (d.note) container.appendChild(YF.el("div", { class: "analysis-note", text: d.note }));
    container.appendChild(retryButton("translate"));
  }

  function renderPhraseView(result, container) {
    const a = state.analysis;
    const d = result.detail || {};
    container.appendChild(YF.el("div", { class: "phrase-head", text: a.selected }));
    const tags = YF.el("div", { class: "phrase-tags" });
    if (d.type) tags.appendChild(YF.el("span", { class: "chip", text: d.type }));
    if (d.role) tags.appendChild(YF.el("span", { class: "chip plain", text: "句中作" + d.role }));
    if (tags.children.length) container.appendChild(tags);
    container.appendChild(YF.el("div", {
      class: "phrase-meaning", text: d.meaning || result.text || ""
    }));
    if (d.note) container.appendChild(YF.el("div", { class: "analysis-note", text: d.note }));
    container.appendChild(YF.el("div", { class: "field" }, [
      YF.el("label", { text: "它所在的句子" }),
      highlightedSentence(a.sentence, a.selected)
    ]));
    container.appendChild(retryButton("phrase"));
  }

  /* 把短语在整句里标出来；找不到就老老实实显示整句。 */
  function highlightedSentence(sentence, phrase) {
    const box = YF.el("div", { class: "sent" });
    const needle = String(phrase || "").trim();
    const at = needle ? sentence.toLowerCase().indexOf(needle.toLowerCase()) : -1;
    if (at < 0) {
      box.textContent = sentence;
      return box;
    }
    box.appendChild(document.createTextNode(sentence.slice(0, at)));
    box.appendChild(YF.el("mark", { text: sentence.slice(at, at + needle.length) }));
    box.appendChild(document.createTextNode(sentence.slice(at + needle.length)));
    return box;
  }

  /* 结构分析：先把整句按成分染色，再列主干 / 从句 / 提示。 */
  function renderParseView(analysis, container) {
    const a = state.analysis;
    container.appendChild(renderColoredSentence(a.sentence, analysis.segments || []));

    const main = analysis.main || {};
    const section = YF.el("div", { class: "syntax-main" });
    const fields = [["主语", main.subject], ["谓语", main.verb],
                    ["宾语", main.object], ["补语", main.complement]];
    fields.forEach(function (item) {
      if (item[1]) section.appendChild(YF.el("div", { class: "syntax-part" }, [
        YF.el("strong", { text: item[0] }), YF.el("span", { text: item[1] })
      ]));
    });
    (analysis.adverbials || []).forEach(function (text) {
      section.appendChild(YF.el("div", { class: "syntax-part" }, [
        YF.el("strong", { text: "状语" }), YF.el("span", { text: text })
      ]));
    });
    if (section.children.length) {
      container.appendChild(YF.el("div", { class: "syntax-label", text: "主干拆解" }));
      container.appendChild(section);
    }
    (analysis.clauses || []).forEach(function (clause) {
      container.appendChild(YF.el("div", { class: "field" }, [
        YF.el("label", { text: (clause.type || "从句") + (clause.role ? " · " + clause.role : "") }),
        YF.el("div", { class: "sent", text: clause.text || "" })
      ]));
    });
    if (analysis.notes) container.appendChild(YF.el("div", { class: "zh-def", text: analysis.notes }));
    container.appendChild(retryButton("parse"));
  }

  /* 用模型给的 segments 给整句上色。任何一段在原文里找不到就跳过，
     未覆盖的原文照常输出，保证「整句话先写下来」这条永远成立。 */
  function renderColoredSentence(sentence, segments) {
    const wrap = YF.el("div", { class: "syntax-sentence" });
    wrap.appendChild(YF.el("div", { class: "syntax-label", text: "整句 · 按成分着色" }));
    const line = YF.el("div", { class: "syntax-line" });
    const lower = sentence.toLowerCase();
    let cursor = 0;
    const used = [];
    (segments || []).forEach(function (seg) {
      const text = String(seg.text || "").trim();
      if (!text) return;
      const role = ROLE_LABELS[seg.role] ? seg.role : "other";
      const at = lower.indexOf(text.toLowerCase(), cursor);
      if (at < 0) return;
      if (at > cursor) line.appendChild(document.createTextNode(sentence.slice(cursor, at)));
      line.appendChild(YF.el("span", {
        class: "seg seg-" + role,
        title: ROLE_LABELS[role],
        text: sentence.slice(at, at + text.length)
      }));
      used.push(role);
      cursor = at + text.length;
    });
    if (cursor < sentence.length) line.appendChild(document.createTextNode(sentence.slice(cursor)));
    wrap.appendChild(line);

    const legend = YF.el("div", { class: "syntax-legend" });
    const present = ROLE_ORDER.filter(function (role) { return used.indexOf(role) >= 0; });
    if (!present.length) {
      legend.appendChild(YF.el("span", { class: "muted", text:
        "模型这次没给成分切分，已显示原句；点下方「重新生成」可再试。" }));
    } else {
      present.forEach(function (role) {
        legend.appendChild(YF.el("span", { class: "legend-item legend-" + role }, [
          YF.el("i", { class: "legend-dot" }),
          document.createTextNode(ROLE_LABELS[role])
        ]));
      });
    }
    wrap.appendChild(legend);
    return wrap;
  }

  /* ------------------------------------------------------------ 事件 */
  function bindEvents() {
    document.addEventListener("mouseup", function (e) {
      if (selBar.contains(e.target) || panel.contains(e.target)) return;
      setTimeout(function () {
        // 点按单词时 click 已经把工具条弹出来了，别被折叠选区关掉
        if (state.tapSpan) return;
        onSelectionChange();
      }, 0);
    });
    document.addEventListener("mousedown", function (e) {
      if (selBar.contains(e.target)) return;
      state.tapSpan = null;
      if (!articleBody.contains(e.target)) hideBar();
    });

    /* 手机点按：点一下单词就弹出「查词 / 标记生词 / 收藏」工具条。
       原逻辑只认 mouseup + 非折叠选区，触屏点按既没有选区、部分浏览器
       也不派发 mouseup，所以点了没反应；桌面端单击同样受益。 */
    articleBody.addEventListener("click", function (e) {
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed && selectionWords().length) return; // 拖选交给选区逻辑
      const span = e.target && e.target.closest ? e.target.closest("span.w") : null;
      if (!span || !articleBody.contains(span)) {
        state.tapSpan = null;
        hideBar();
        return;
      }
      state.tapSpan = span;
      state.selection = [span];
      showBar([span]);
    });

    /* 触屏长按划词不会派发 mouseup，用 touchend / selectionchange 补一次，
       让划多个词也能弹工具条；防抖避免选区变化时反复重建按钮。 */
    if (window.matchMedia && window.matchMedia("(pointer: coarse)").matches) {
      let selTimer = null;
      const afterTouch = function () {
        clearTimeout(selTimer);
        selTimer = setTimeout(function () {
          if (state.tapSpan) return;   // 点按已处理，别覆盖
          onSelectionChange();
        }, 180);
      };
      document.addEventListener("touchend", afterTouch, { passive: true });
      document.addEventListener("selectionchange", afterTouch);
    }

    window.addEventListener("resize", hideBar);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { hideBar(); panel.classList.remove("show"); }
    });

    $("lookupClose").addEventListener("click", function () { panel.classList.remove("show"); });

    $("btnFinish").addEventListener("click", finishArticle);
    $("btnReopen").addEventListener("click", reopenArticle);
    $("btnDelete").addEventListener("click", deleteArticle);
    $("btnEdit").addEventListener("click", editArticle);
    $("btnSample").addEventListener("click", loadSample);
    $("btnGenerate").addEventListener("click", openGenerate);
    $("genTargets").addEventListener("input", function () {
      renderQueuePicks();
      scheduleSenses();
    });

    $("btnPaste").addEventListener("click", function () {
      state.editingArticleId = null;
      $("pasteMask").querySelector("h3").textContent = "粘贴一篇文章";
      $("historyField").hidden = true;
      $("pasteMask").classList.add("show");
    });
    $("pasteCancel").addEventListener("click", function () {
      $("pasteMask").classList.remove("show");
      state.editingArticleId = null;
      $("pasteMask").querySelector("h3").textContent = "粘贴一篇文章";
    });
    $("pasteSave").addEventListener("click", savePaste);
    $("articleFile").addEventListener("change", importArticleFile);
    $("btnHistory").addEventListener("click", loadRevisions);

    $("genCancel").addEventListener("click", function () { $("genMask").classList.remove("show"); });
    $("genGo").addEventListener("click", runGenerate);
    $("genOpen").addEventListener("click", async function () {
      if (!state.generatedArticleId) return;
      $("genMask").classList.remove("show");
      await loadArticles();
      await openArticle(state.generatedArticleId);
      refreshFoot();
    });
    let progressTimer = null;
    window.addEventListener("scroll", function () {
      if (!state.data) return;
      clearTimeout(progressTimer);
      const articleId = state.data.article.id;
      const position = Math.max(0, Math.round(window.scrollY));
      progressTimer = setTimeout(function () { saveReadProgress(articleId, position); }, 800);
    }, { passive: true });
  }

  function editArticle() {
    if (!state.data) return;
    state.editingArticleId = state.data.article.id;
    $("pasteTitle").value = state.data.article.title;
    $("pasteText").value = state.data.text;
    $("articleFile").value = "";
    $("historyField").hidden = (state.data.article.revision_no || 1) <= 1;
    $("pasteMask").classList.add("show");
    $("pasteMask").querySelector("h3").textContent = "编辑文章 · 保存为新版本";
  }

  async function importArticleFile(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    try {
      $("pasteTitle").value = file.name.replace(/\.(txt|md|markdown)$/i, "");
      $("pasteText").value = await file.text();
      $("pasteMask").querySelector("h3").textContent = "导入文章";
    } catch (err) {
      YF.toast("文件读取失败", true);
    }
  }

  async function loadRevisions() {
    if (state.editingArticleId === null) return;
    const box = $("revisionList");
    box.hidden = false;
    YF.clear(box);
    try {
      const data = await YF.api("/api/articles/" + state.editingArticleId + "/revisions");
      (data.revisions || []).slice(1).forEach(function (revision) {
        const button = YF.el("button", { class: "btn sm", text:
          "第 " + revision.revision_no + " 版 · " + YF.fmtDate(revision.created_at) });
        button.addEventListener("click", async function () {
          try {
            const result = await YF.api("/api/articles/" + state.editingArticleId +
              "/revisions/" + revision.revision_no);
            $("pasteTitle").value = result.revision.title;
            $("pasteText").value = result.revision.content;
            YF.toast("历史版本已载入；保存会建立一个新版本");
          } catch (err) { YF.toast(err.message, true); }
        });
        box.appendChild(button);
      });
      if (!box.children.length) box.textContent = "暂无历史版本";
    } catch (err) { YF.toast(err.message, true); }
  }

  async function saveReadProgress(articleId, position) {
    if (!articleId) return;
    try {
      await YF.api("/api/articles/" + articleId + "/progress", {
        method: "POST", body: { position: position }
      });
      if (state.data && state.data.article.id === articleId) state.data.article.read_position = position;
    } catch (err) { /* 阅读位置保存失败不影响当前阅读 */ }
  }

  async function savePaste() {
    const text = $("pasteText").value.trim();
    if (!text) { YF.toast("正文不能为空", true); return; }
    try {
      const isEdit = state.editingArticleId !== null;
      const data = await YF.api(isEdit ? "/api/articles/" + state.editingArticleId : "/api/articles", {
        method: isEdit ? "PUT" : "POST",
        body: { title: $("pasteTitle").value.trim(), content: text, source: "paste" }
      });
      const articleId = isEdit ? state.editingArticleId : data.id;
      state.editingArticleId = null;
      $("pasteMask").classList.remove("show");
      $("pasteMask").querySelector("h3").textContent = "粘贴一篇文章";
      $("historyField").hidden = true;
      $("pasteText").value = "";
      $("pasteTitle").value = "";
      $("articleFile").value = "";
      YF.toast(isEdit ? "已保存为新版本" : (data.duplicate ? "这篇之前导入过，直接打开了" : "已导入"));
      await loadArticles();
      await openArticle(articleId);
      refreshFoot();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function loadSample() {
    try {
      const data = await YF.api("/api/sample", { method: "POST" });
      await loadArticles();
      await openArticle(data.id);
      refreshFoot();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function finishArticle() {
    try {
      const seconds = Math.round((Date.now() - state.openedAt) / 1000);
      await YF.api("/api/articles/" + state.data.article.id + "/finish", {
        method: "POST", body: { seconds: seconds }
      });
      YF.toast("已记为读完 · " + YF.fmtDuration(seconds));
      await loadArticles();
      await openArticle(state.data.article.id);
      refreshFoot();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function reopenArticle() {
    try {
      await YF.api("/api/articles/" + state.data.article.id + "/reopen", { method: "POST" });
      await openArticle(state.data.article.id);
      await loadArticles();
      refreshFoot();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function deleteArticle() {
    if (!window.confirm("确定删除这篇文章吗？（标注和收藏会一起删掉）")) return;
    try {
      await YF.api("/api/articles/" + state.data.article.id, { method: "DELETE" });
      state.data = null;
      $("readerView").hidden = true;
      $("emptyState").hidden = false;
      await loadArticles();
      refreshFoot();
      YF.toast("已删除");
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  /* ------------------------------------------------------------ 生成：选词与义项
     目标词有两个入口：从生词队列点选（写进 textarea），或直接在 textarea 手打。
     textarea 是唯一事实来源，所以两个入口不会打架。 */
  function openGenerate() {
    $("genMask").classList.add("show");
    loadQueueForGenerate();
    refreshSenses();
  }

  function targetWords() {
    const raw = $("genTargets").value || "";
    const seen = {};
    return raw.split(/[\s,，;；、]+/).map(function (w) {
      return w.trim().toLowerCase();
    }).filter(function (w) {
      if (!w || seen[w]) return false;
      seen[w] = true;
      return true;
    });
  }

  function setTargetWords(list) {
    const seen = {};
    const clean = list.filter(function (w) {
      if (!w || seen[w]) return false;
      seen[w] = true;
      return true;
    });
    $("genTargets").value = clean.join("\n");
    renderQueuePicks();
    refreshSenses();
  }

  function toggleTarget(word) {
    const list = targetWords();
    const at = list.indexOf(word);
    if (at >= 0) list.splice(at, 1); else list.push(word);
    setTargetWords(list);
  }

  async function loadQueueForGenerate() {
    const box = $("genPickList");
    YF.clear(box);
    box.appendChild(YF.el("span", { class: "muted", text: "正在读队列……" }));
    try {
      const data = await YF.api("/api/queue");
      state.queueWords = (data.words || []).slice(0, 40);
    } catch (err) {
      state.queueWords = [];
      YF.toast(err.message, true);
    }
    renderQueuePicks();
  }

  function renderQueuePicks() {
    const box = $("genPickList");
    if (!box) return;
    YF.clear(box);
    if (!state.queueWords.length) {
      box.appendChild(YF.el("span", { class: "muted", text: "队列还是空的：先去文章里标几个生词。" }));
      return;
    }
    const chosen = new Set(targetWords());
    state.queueWords.forEach(function (w) {
      const on = chosen.has(w.lemma);
      const pick = YF.el("button", {
        type: "button",
        class: "pick" + (on ? " on" : ""),
        title: w.zh || w.lemma
      });
      pick.appendChild(document.createTextNode(w.lemma));
      if (w.zh) pick.appendChild(YF.el("span", { class: "zh", text: w.zh }));
      pick.addEventListener("click", function () { toggleTarget(w.lemma); });
      box.appendChild(pick);
    });
  }

  let sensesTimer = null;
  function scheduleSenses() {
    clearTimeout(sensesTimer);
    sensesTimer = setTimeout(refreshSenses, 250);
  }

  async function refreshSenses() {
    const box = $("genSensePicker");
    if (!box) return;
    const words = targetWords().slice(0, 12);
    YF.clear(box);
    // 目标词被移除后，它已选的义项也一并丢掉
    Object.keys(state.pickedSenses).forEach(function (word) {
      if (words.indexOf(word) < 0) delete state.pickedSenses[word];
    });
    if (!words.length) {
      box.appendChild(YF.el("div", {
        class: "hint", text: "选了目标词后，这里会列出它在词表里的所有可能含义。"
      }));
      return;
    }
    let data = null;
    try {
      data = await YF.api("/api/senses?words=" + encodeURIComponent(words.join(",")));
    } catch (err) {
      box.appendChild(YF.el("div", { class: "hint", text: "取词义失败：" + err.message }));
      return;
    }
    (data.words || []).forEach(function (item) { box.appendChild(senseGroup(item)); });
  }

  function senseGroup(item) {
    const wrap = YF.el("div", { class: "sense-group" });
    wrap.appendChild(YF.el("div", {
      class: "w", text: item.lemma + (item.zh ? " · " + item.zh : "")
    }));
    const chips = YF.el("div", { class: "sense-chips" });
    const senses = (item.senses || []).slice(0, 14);
    if (!senses.length) {
      chips.appendChild(YF.el("span", { class: "hint", text: "词表里没有它的释义，可以手动写含义。" }));
      wrap.appendChild(chips);
      return wrap;
    }
    if (!state.pickedSenses[item.lemma]) state.pickedSenses[item.lemma] = new Set();
    const picked = state.pickedSenses[item.lemma];
    senses.forEach(function (sense) {
      const on = picked.has(sense.text);
      const chip = YF.el("button", { type: "button", class: "sense-chip" + (on ? " on" : "") });
      if (sense.pos) chip.appendChild(YF.el("span", { class: "pos", text: sense.pos }));
      chip.appendChild(document.createTextNode(sense.text));
      chip.addEventListener("click", function () {
        if (picked.has(sense.text)) picked.delete(sense.text);
        else picked.add(sense.text);
        chip.classList.toggle("on");
      });
      chips.appendChild(chip);
    });
    wrap.appendChild(chips);
    return wrap;
  }

  function pickedSenseMap() {
    const out = {};
    Object.keys(state.pickedSenses).forEach(function (word) {
      const texts = Array.from(state.pickedSenses[word]);
      if (texts.length) out[word] = texts.join("、");
    });
    return out;
  }

  async function runGenerate() {
    if (!YF.hasKey()) {
      YF.toast("先在设置页填模型 API Key", true);
      return;
    }
    const box = $("genResult");
    $("genOpen").hidden = true;
    state.generatedArticleId = null;
    box.textContent = "正在生成，可能要点时间……";
    $("genGo").disabled = true;
    try {
      const cfg = YF.llmConfig();
      const data = await YF.api("/api/generate", {
        method: "POST",
        body: {
          n: parseInt($("genCount").value, 10) || 6,
          length: parseInt($("genLength").value, 10) || 400,
          topic: $("genTopic").value.trim(),
          targets: targetWords(),
          senses: Object.assign({}, pickedSenseMap(), parseSenses($("genSenses").value)),
          provider: cfg.provider, model: cfg.model,
          base_url: cfg.base_url, api_key: cfg.api_key
        }
      });
      const c = data.check || {};
      const details = (c.matches || []).map(function (m) {
        return m.target + ": " + (m.mode === "exact" || m.mode === "inflection" ? m.surfaces.join(", ") : (m.mode === "family" ? "词族提示，未覆盖" : "缺失"));
      }).join("\n");
      box.textContent = "检查 " + Math.round((c.strict_hit_rate || 0) * 100) + "% · " +
        (c.word_count || 0) + " 词 · " + data.attempts + " 次尝试" +
        (data.ok_quality ? " · 通过程序检查" : " · 未通过程序检查") + "\n" + details +
        "\n" + (c.reasons || []).join("；") +
        "\n词形覆盖不代表目标含义、语言自然度或难度已验证，请阅读核对。";
      state.generatedArticleId = data.id;
      $("genOpen").hidden = false;
      await loadArticles();
      refreshFoot();
    } catch (err) {
      box.textContent = "";
      YF.toast(err.message, true);
    } finally {
      $("genGo").disabled = false;
    }
  }

  function parseSenses(value) {
    const out = {};
    (value || "").split(/\r?\n/).forEach(function (line) {
      const at = line.indexOf(":");
      if (at > 0) out[line.slice(0, at).trim().toLowerCase()] = line.slice(at + 1).trim();
    });
    return out;
  }

  init();
})();
