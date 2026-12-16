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
    favs: new Set(),     // 已收藏的键：单词是 lemma，短语/句子是归一化原文
    phrases: new Set(),  // 在「待学」里的短语/句子键
    targets: new Set(),  // 本文目标词
    reviewed: {},
    editingArticleId: null,
    generatedArticleId: null,
    queueWords: [],      // 生成弹窗里可挑的生词
    queuePhrases: [],    // 生成弹窗里可挑的待学短语/句子
    pickedSenses: {},    // 用户点选的目标义项：lemma -> Set(义项文本)
    openedAt: 0,         // 打开时间，用来算阅读时长
    selection: [],       // 当前选中的 span 列表
    tapSpan: null,       // 手机点按单词时直接选中的那个 span
    analysis: null,      // 当前分析面板：句子/短语 + 视图切换与结果缓存
    clickMode: "single", // single | multi：单击选一个 / 单击累加
    picked: [],          // 多词模式下选中的 span（按文章顺序）
    ellipsis: new Set()  // 被「用 … 占位」的 span 的 data-a
  };

  const articleBody = $("articleBody");
  const selBar = $("selBar");
  const wordMenu = $("wordMenu");
  const panel = $("lookupPanel");
  const proseWrap = $("proseWrap");
  const inkCanvas = $("inkCanvas");
  const inkTools = $("inkTools");
  const inkRail = $("inkRail");
  const toolGroup = $("readerToolGroup");
  const inkCtx = inkCanvas && inkCanvas.getContext ? inkCanvas.getContext("2d") : null;

  /* localStorage：上次文章、阅读位置、点选模式都只记在这台浏览器。
     线上是免登录共用一个库，写进服务端会串到别人那里。 */
  const LS_ARTICLE = "yf.lastArticleId";
  const LS_POS = "yf.readPos.";
  const LS_MODE = "yf.clickMode";
  const LS_INK_WEIGHT = "yf.ink.weight";
  const LS_INK_COLOR = "yf.ink.color";
  const LS_INK_VIS = "yf.ink.vis";
  const LS_INK_ESIZE = "yf.ink.esize";
  const LS_INK_PEN = "yf.pen";            // 这台设备有笔，用过一次就记住（不放进 yf.ink. 的命名空间，免得被当成笔迹数据）

  /* 手写状态。笔迹只存在这台浏览器里（线上是免登录共用一个库，
     写进服务端会串到别人那里），键按「文章 + 版本」分开，
     文章改版后旧笔迹不会盖到新文本上。 */
  const INK_MAX_CHARS = 260000;
  const INK_COLORS = ["ink", "rose", "blue", "gold", "violet"];
  const ink = {
    on: false,
    articleId: 0,
    rev: 1,
    strokes: [],      // { a: 字符偏移, i: span 序号, c: 颜色名, w: 粗细, pts: [[x,y,宽度?],…] }
    weight: 3.5,     // 2 小点 / 3.5 中点 / 5 大点（CSS 像素，笔画的基础宽度）
    color: "ink",     // 见 INK_COLORS
    vis: "dim",       // 阅读时笔迹怎么显示：dim 淡显 / show 常显 / hide 藏起来
    eraser: false,
    eraserSize: "m",  // s 小点 / m 中点 / l 大点
    eraserR: 10,      // 橡皮圈半径（CSS 像素），按输入方式和大小现算
    erasing: null,    // 正在擦的这次手势：{ pid, before, last }
    tempErase: false, // 笔按住不放临时切成的橡皮，抬笔就退出
    tempEraseHinted: false,
    longPress: null,  // 正在计时的那次长按：{ pid, x, y, timer }
    palm: false,      // 这一串触摸是掌托，交给浏览器滚也挡掉
    penSeen: false,   // 见过笔之后，手指只负责滚动
    drawing: null,    // 正在写的这一笔
    scroll: null,     // 手指手动滚动
    actions: [],      // 撤销栈：add / restore 都算一步
    dpr: 1,           // 画布的像素比，局部重绘按它换算
    dirty: null,      // 待重画的矩形（脏区重绘，长文里省掉整张重绘）
    drawQueued: false,
    pointers: new Map()
  };
  function lsGet(key, fallback) {
    try { const v = localStorage.getItem(key); return v === null ? fallback : v; }
    catch (err) { return fallback; }
  }
  function lsSet(key, value) {
    try { localStorage.setItem(key, String(value)); } catch (err) { /* 隐私模式忽略 */ }
  }
  function lsDel(key) {
    try { localStorage.removeItem(key); } catch (err) { /* 忽略 */ }
  }

  /* ------------------------------------------------------------ 启动 */
  async function init() {
    bindEvents();
    watchStickyHead();
    placeInkTools();
    state.clickMode = lsGet(LS_MODE, "single") === "multi" ? "multi" : "single";
    const savedW = parseFloat(lsGet(LS_INK_WEIGHT, "3.5"));
    ink.weight = [2, 3.5, 5].indexOf(savedW) >= 0 ? savedW : 3.5;
    const savedColor = lsGet(LS_INK_COLOR, "ink");
    ink.color = INK_COLORS.indexOf(savedColor) >= 0 ? savedColor : "ink";
    const savedVis = lsGet(LS_INK_VIS, "dim");
    ink.vis = savedVis === "show" || savedVis === "hide" ? savedVis : "dim";
    const savedES = lsGet(LS_INK_ESIZE, "m");
    ink.eraserSize = ["s", "m", "l"].indexOf(savedES) >= 0 ? savedES : "m";
    ink.eraserR = inkEraserRadius("mouse");
    ink.penSeen = lsGet(LS_INK_PEN, "") === "1";
    inkSyncPen();
    inkRenderTools();
    renderClickMode();
    setGenMode("specified");
    await Promise.all([loadArticles(), loadFavorites(), loadPhrases()]);
    await refreshFoot();
    await restoreLastArticle();
    openGenerateFromLink();
  }

  /* 操作按钮和模式条滚到顶栏下面后加分隔线，和正文分开；
     位置由 CSS 的 position: sticky 负责，这里只切换样式。 */
  function watchStickyHead() {
    const bar = $("readerSticky");
    if (!bar) return;
    const mark = function () {
      const raw = getComputedStyle(document.documentElement).getPropertyValue("--topbar-h");
      const top = parseFloat(raw) || 56;
      bar.classList.toggle("is-stuck", bar.getBoundingClientRect().top <= top + 1);
    };
    window.addEventListener("scroll", mark, { passive: true });
    window.addEventListener("resize", mark);
    mark();
  }

  /* 宽屏（≥1280px）把手写工具条搬进右侧第三栏的卡片；其余宽度留在顶部
     整组里跟着一起吸顶。DOM 节点和 ID 都不动，只换父节点。 */
  const WIDE_INK_RAIL = "(min-width: 1280px)";
  function placeInkTools() {
    if (!inkTools) return;
    const wide = !!(window.matchMedia && window.matchMedia(WIDE_INK_RAIL).matches);
    if (wide && inkRail) {
      inkRail.appendChild(inkTools);
      inkRail.hidden = inkTools.hidden;
    } else {
      if (toolGroup) toolGroup.appendChild(inkTools);
      if (inkRail) inkRail.hidden = true;
    }
  }

  /* 切回阅读页时自动回到上次那篇、上次的位置。
     上次那篇已读完或已被删 → 打开列表里第一篇未读；都没有就留空状态。
     列表按 id 倒序，所以「第一篇未读」就是最近一篇没读完的。 */
  async function restoreLastArticle() {
    const id = parseInt(lsGet(LS_ARTICLE, "0"), 10);
    if (id) {
      const art = state.articles.find(function (a) { return a.id === id; });
      if (art && !art.finished_at) {
        try { await openArticle(id); return; } catch (err) { /* 打不开就继续找 */ }
      }
      lsDel(LS_ARTICLE);
    }
    const firstUnread = state.articles.find(function (a) { return !a.finished_at; });
    if (firstUnread) {
      try { await openArticle(firstUnread.id); } catch (err) { /* 读不到就留在空状态 */ }
    }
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
    $("genTargets").value = words.split(/[\n,，;；]+/)
      .map(function (w) { return phraseKey(w); })
      .filter(Boolean).join("\n");
    setGenMode("specified");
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

  async function loadPhrases() {
    try {
      const data = await YF.api("/api/phrases");
      state.phrases = new Set((data.phrases || []).map(function (p) { return p.norm; }));
    } catch (err) { /* 待学短语读不到不影响阅读 */ }
  }

  async function refreshFoot() {
    try {
      const boot = await YF.api("/api/bootstrap");
      YF.setUser(boot.user_id, boot.legacy_owner_id);
      const stats = boot.stats || {};
      const foot = $("railFoot");
      if (foot) foot.innerHTML =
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
      setInkMode(false);
      if (state.data) saveReadProgress(state.data.article.id, Math.round(window.scrollY));
      const data = await YF.api("/api/articles/" + id);
      state.data = data;
      state.marked = new Set((data.annotations || []).map(function (a) { return a.lemma; }));
      state.targets = new Set(((data.article && data.article.targets) || []));
      state.reviewed = data.reviews || {};
      state.openedAt = Date.now();
      hideBar();
      renderArticle();
      renderList();
      lsSet(LS_ARTICLE, id);
      const pos = parseInt(lsGet(LS_POS + id, "0"), 10) || 0;
      window.scrollTo({ top: pos, behavior: "auto" });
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
    inkAttach(art);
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
      const isPhrase = word.indexOf(" ") >= 0;
      const lemma = isPhrase ? phraseKey(word) : word.toLowerCase();
      const row = YF.el("div", { class: "target-review" });
      row.appendChild(YF.el("strong", { text: word }));
      if (isPhrase) row.appendChild(YF.el("span", { class: "muted", text: " · 短语" }));
      if (senses && senses[lemma]) row.appendChild(YF.el("span", { class: "muted", text: " · " + senses[lemma] }));
      const check = state.data.article.meta && state.data.article.meta.check;
      const match = check && (check.matches || []).find(function (item) { return item.target === lemma; });
      const previous = state.reviewed[lemma];
      if (match) {
        const status = match.mode === "phrase" ? "短语已原样出现"
          : (match.mode === "phrase_wild" ? "框架已匹配（… 处可填任意词）"
            : (match.mode === "exact" || match.mode === "inflection"
              ? "出现形式：" + match.surfaces.join(", ")
              : (match.mode === "family" ? "只出现词族派生词，目标词未覆盖" : "目标词缺失")));
        row.appendChild(YF.el("span", { class: "muted", text: " · " + status }));
      }
      const covered = !match || match.mode === "exact" ||
        match.mode === "inflection" || match.mode === "phrase" || match.mode === "phrase_wild";
      if (isPhrase) {
        // 短语不做逐词自检：是否学会自己判断，在「待学」里学完移出即可
        row.appendChild(YF.el("span", { class: "muted", text: " · 短语目标，读完在正文里核对即可" }));
      } else if (!finished) {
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

  function byDomOrder(x, y) {
    return (parseInt(x.getAttribute("data-a"), 10) || 0) -
           (parseInt(y.getAttribute("data-a"), 10) || 0);
  }

  function spanKey(span) { return span.getAttribute("data-a"); }

  function clearPickedClasses() {
    ["picked", "ellipsis", "ellipsis-tail"].forEach(function (cls) {
      articleBody.querySelectorAll("span.w." + cls).forEach(function (s) {
        s.classList.remove(cls);
      });
    });
  }

  /* 连续占位只显示一个 …，其余在视觉上收起来。 */
  function updateEllipsisTails() {
    let prev = false;
    state.picked.forEach(function (s) {
      const isEll = state.ellipsis.has(spanKey(s));
      s.classList.toggle("ellipsis-tail", isEll && prev);
      prev = isEll;
    });
  }

  /* 把一段 spans 设为多词模式的当前选择（拖选、逐词点选共用）。 */
  function setPicked(spans) {
    clearPickedClasses();
    state.picked = spans.slice().sort(byDomOrder);
    state.ellipsis = new Set();
    state.picked.forEach(function (s) { s.classList.add("picked"); });
    renderSelection();
  }

  function renderSelection() {
    if (!state.picked.length) { hideBar(); return; }
    state.selection = state.picked.slice();
    showBar(state.picked, { composed: true });
  }

  function onSelectionChange() {
    const spans = selectionWords();
    if (!spans.length) {
      // 清掉原生选区也会触发 selectionchange，别把已点选的集合冲掉
      if (state.clickMode === "multi" && state.picked.length) return;
      hideBar();
      return;
    }
    if (state.clickMode === "multi") {
      setPicked(spans);
      window.getSelection().removeAllRanges();
      return;
    }
    state.selection = spans;
    showBar(spans);
  }

  function openWordMenu(span) {
    YF.clear(wordMenu);
    wordMenu.appendChild(btn("略去这个词", function () {
      state.picked = state.picked.filter(function (s) { return s !== span; });
      state.ellipsis.delete(spanKey(span));
      span.classList.remove("picked", "ellipsis", "ellipsis-tail");
      updateEllipsisTails();
      wordMenu.classList.remove("show");
      renderSelection();
    }));
    wordMenu.appendChild(btn("用 … 占位", function () {
      state.ellipsis.add(spanKey(span));
      span.classList.remove("picked");
      span.classList.add("ellipsis");
      updateEllipsisTails();
      wordMenu.classList.remove("show");
      renderSelection();
    }));
    const r = span.getBoundingClientRect();
    wordMenu.classList.add("show");
    const w = wordMenu.offsetWidth || 200;
    wordMenu.style.left = Math.max(10, Math.min(r.left + r.width / 2 - w / 2,
                                                window.innerWidth - w - 10)) + "px";
    wordMenu.style.top = Math.max(10, r.top - 46) + "px";
  }

  function showBar(spans, opts) {
    opts = opts || {};
    const composed = !!opts.composed;
    const ctx = selectionContext(spans, { composed: composed });
    YF.clear(selBar);
    wordMenu.classList.remove("show");
    if (composed) {
      selBar.appendChild(YF.el("div", { class: "sel-preview", text: ctx.selected || "…" }));
    }
    const single = spans.length === 1 && !composed;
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
      const key = phraseKey(ctx.selected);
      const favOn = state.favs.has(key);
      const queueOn = state.phrases.has(key);
      selBar.appendChild(btn("查这 " + spans.length + " 个词", function () { doLookup(spans); }));
      selBar.appendChild(btn(ctx.isSentence ? "翻译 / 结构" : "含义 / 结构", function () {
        openAnalysisPanel(spans, ctx);
      }));
      selBar.appendChild(btn(favOn ? "取消收藏" : "收藏", function () {
        toggleTextFavorite(ctx, key, favOn);
      }));
      selBar.appendChild(btn(queueOn ? "移出待学" : "加入待学", function () {
        togglePhraseQueue(ctx, key, queueOn);
      }));
    }

    const first = spans[0].getBoundingClientRect();
    const last = spans[spans.length - 1].getBoundingClientRect();
    const cx = (first.left + last.right) / 2;
    selBar.classList.add("show");
    const w = selBar.offsetWidth || 200;
    const left = Math.max(10, Math.min(cx - w / 2, window.innerWidth - w - 10));
    const top = Math.max(10, Math.min(first.top, last.top) - (composed ? 84 : 48));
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
    wordMenu.classList.remove("show");
    clearPickedClasses();
    state.selection = [];
    state.picked = [];
    state.ellipsis = new Set();
    state.tapSpan = null;
  }

  function renderClickMode() {
    const multi = !ink.on && state.clickMode === "multi";
    const single = !ink.on && state.clickMode === "single";
    $("cmSingle").classList.toggle("on", single);
    $("cmMulti").classList.toggle("on", multi);
    $("cmInk").classList.toggle("on", ink.on);
    $("cmSingle").setAttribute("aria-pressed", String(single));
    $("cmMulti").setAttribute("aria-pressed", String(multi));
    $("cmInk").setAttribute("aria-pressed", String(ink.on));
    $("cmInk").textContent = ink.on ? "书写中" : "手写";
    $("cmInkExit").hidden = !ink.on;
    if (ink.on) {
      $("clickModeHint").textContent = ink.eraser
        ? "橡皮圈跟着笔尖/鼠标/手指走，只擦它盖住的那一小段。点「橡皮」再一下回到写字。"
        : (ink.penSeen
          ? "用笔写；手指上下滑动看下文，滚轮和触控板也照常滚。笔按住不放会临时变橡皮，抬笔回到写字。"
          : "手指或鼠标按住拖动就是写字；有笔的设备会自动认笔，那时手指只负责滚动。想翻看下文先「退出书写」。");
      return;
    }
    $("clickModeHint").textContent = multi
      ? "点词可累加；点已选中的词可「略去这个词」或「用 … 占位」；长按拖选仍可用。最终只拼点中的词，… 会在预览里合并。"
      : "点一个词只选这一个；长按拖选可选连续的一段。";
  }

  function setClickMode(mode) {
    if (ink.on) setInkMode(false);
    if (state.clickMode === mode) return;
    state.clickMode = mode;
    lsSet(LS_MODE, mode);
    hideBar();
    window.getSelection().removeAllRanges();
    renderClickMode();
  }

  /* ------------------------------------------------------------ 手写批注
     笔迹层是 #proseWrap 里的一张 canvas，高度等于整篇文章，跟着文档一起
     滚动，所以滚动不重画。每条笔画锚在落笔处最近的那个词上（data-a 字符
     偏移 + 相对该词包围盒的像素偏移），换行、旋屏、改窗口宽度后按词的新
     位置平移，笔画仍贴在原来的字旁边。
     存储：localStorage 的 yf.ink.<文章 id>.<版本号>，不进服务器——线上是
     免登录共用一个库，写进去会串到别人那里。 */

  function inkKey() { return "yf.ink." + ink.articleId + "." + ink.rev; }

  function inkRound(v) { return Math.round(v * 10) / 10; }

  function inkAttach(article) {
    if (!inkCanvas || !inkCtx) return;
    ink.articleId = article ? article.id : 0;
    ink.rev = article ? (article.revision_no || 1) : 1;
    ink.erasing = null;
    ink.dirty = null;
    inkCursorHide();
    inkLoad();
    inkDrawAll();
    inkApplyVis();
    inkLegacyHint();
  }

  function inkLoad() {
    ink.strokes = [];
    ink.actions = [];
    if (!ink.articleId) return;
    let raw = null;
    try { raw = localStorage.getItem(inkKey()); } catch (err) { return; }
    if (!raw) return;
    let data = null;
    try { data = JSON.parse(raw); } catch (err) { return; }
    if (!data || !Array.isArray(data.strokes)) return;
    ink.strokes = data.strokes.filter(function (s) {
      return s && Array.isArray(s.pts) && s.pts.length;
    }).map(function (s) {
      return {
        a: parseInt(s.a, 10) || 0,
        i: parseInt(s.i, 10) || 0,
        c: INK_COLORS.indexOf(s.c) >= 0 ? s.c : "ink",   // 老笔迹没有 c，按墨色
        w: parseInt(s.w, 10) === 4 ? 4 : 2,
        pts: s.pts
      };
    });
  }

  function inkSave() {
    if (!ink.articleId) return;
    let trimmed = false;
    try {
      const width = proseWrap ? proseWrap.clientWidth : 0;
      let raw = JSON.stringify({ v: 1, w: width, strokes: ink.strokes });
      while (raw.length > INK_MAX_CHARS && ink.strokes.length) {
        ink.strokes.shift();
        trimmed = true;
        raw = JSON.stringify({ v: 1, w: width, strokes: ink.strokes });
      }
      if (ink.strokes.length) localStorage.setItem(inkKey(), raw);
      else localStorage.removeItem(inkKey());
    } catch (err) {
      YF.toast("这台浏览器存不下更多笔迹了", true);
      return;
    }
    if (trimmed) YF.toast("笔迹太多，最早的几笔已不再保存", true);
  }

  function inkColorOf(name) {
    const key = INK_COLORS.indexOf(name) >= 0 ? name : "ink";
    const value = getComputedStyle(document.documentElement)
      .getPropertyValue("--pen-" + key).trim();
    return value || (key === "ink" ? "#2f3e35" : "#a8503f");
  }

  function inkSpans() { return articleBody.querySelectorAll("span.w"); }

  function inkSpanMap() {
    const map = new Map();
    const spans = inkSpans();
    for (let i = 0; i < spans.length; i++) map.set(spans[i].getAttribute("data-a"), spans[i]);
    return map;
  }

  /* 落笔点最近的词。整篇没有可锚定的词时返回 null（纯文本文章）。 */
  function inkAnchorAt(x, y) {
    const spans = inkSpans();
    let best = null;
    let bestDist = Infinity;
    for (let i = 0; i < spans.length; i++) {
      const r = spans[i].getBoundingClientRect();
      if (!r.width && !r.height) continue;
      const dx = x < r.left ? r.left - x : (x > r.right ? x - r.right : 0);
      const dy = y < r.top ? r.top - y : (y > r.bottom ? y - r.bottom : 0);
      const d = dx * dx + dy * dy;
      if (d < bestDist) { bestDist = d; best = { span: spans[i], index: i }; }
    }
    return best;
  }

  function inkResize() {
    if (!inkCanvas || !inkCtx || !proseWrap) return;
    const w = proseWrap.clientWidth;
    const h = proseWrap.clientHeight;
    if (!w || !h) return;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    // 长文别把 canvas 撑爆：Safari 对单张画布的面积和单边长度都有上限
    if (w * h * dpr * dpr > 8e6) dpr = Math.max(1, Math.sqrt(8e6 / (w * h)));
    if (h * dpr > 16000) dpr = Math.max(0.5, 16000 / h);
    const pw = Math.round(w * dpr);
    const ph = Math.round(h * dpr);
    if (inkCanvas.width !== pw || inkCanvas.height !== ph) {
      inkCanvas.width = pw;
      inkCanvas.height = ph;
    }
    inkCanvas.style.width = w + "px";
    inkCanvas.style.height = h + "px";
    ink.dpr = dpr;
    inkCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function inkToCanvas(span, dx, dy) {
    const r = span.getBoundingClientRect();
    const c = inkCanvas.getBoundingClientRect();
    return { x: r.left + dx - c.left, y: r.top + dy - c.top };
  }

  /* -------------------------------------------------- 笔锋：每个采样点带自己的宽度
     写汉字时速度变化很明显，把宽度写进点里，笔画就有起收笔的粗细变化。
     宽度按 0.25px 归一档再连成一段一段画，比逐点描边省很多。
     旧笔迹的点只有 [x,y]，直接退回笔画的基础宽度。 */
  function inkPointW(pt, stroke) {
    const w = pt && pt.length > 2 ? pt[2] : 0;
    return w > 0 ? w : (stroke ? stroke.w : 2);
  }

  function inkPaintStroke(stroke, span, color) {
    const pts = stroke.pts;
    const first = inkToCanvas(span, pts[0][0], pts[0][1]);
    inkCtx.strokeStyle = color;
    inkCtx.fillStyle = color;
    if (pts.length === 1) {
      const w = inkPointW(pts[0], stroke);
      inkCtx.lineWidth = w;
      inkCtx.beginPath();
      inkCtx.arc(first.x, first.y, w / 2, 0, Math.PI * 2);
      inkCtx.fill();
      return;
    }
    let prev = first;
    let runW = 0;
    let open = false;
    for (let i = 1; i < pts.length; i++) {
      const p = inkToCanvas(span, pts[i][0], pts[i][1]);
      const w = Math.max(0.6, Math.round(inkPointW(pts[i], stroke) * 4) / 4);
      if (!open || w !== runW) {
        if (open) inkCtx.stroke();
        inkCtx.lineWidth = w;
        inkCtx.beginPath();
        inkCtx.moveTo(prev.x, prev.y);
        runW = w;
        open = true;
      }
      inkCtx.lineTo(p.x, p.y);
      prev = p;
    }
    if (open) inkCtx.stroke();
  }

  /* 一条笔画在画布坐标里的包围盒（脏区重绘用它判断要不要重画） */
  function inkStrokeBox(stroke, span, out) {
    const r = span.getBoundingClientRect();
    const c = inkCanvas.getBoundingClientRect();
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0; i < stroke.pts.length; i++) {
      const px = r.left + stroke.pts[i][0] - c.left;
      const py = r.top + stroke.pts[i][1] - c.top;
      if (px < x0) x0 = px;
      if (px > x1) x1 = px;
      if (py < y0) y0 = py;
      if (py > y1) y1 = py;
    }
    const pad = Math.max(4, (stroke.w || 2) * 1.6);
    out[0] = x0 - pad; out[1] = y0 - pad; out[2] = x1 + pad; out[3] = y1 + pad;
    return out;
  }

  function inkDrawAll() {
    if (!inkCanvas || !inkCtx) return;
    ink.dirty = null;
    inkResize();
    inkCtx.clearRect(0, 0, inkCanvas.clientWidth, inkCanvas.clientHeight);
    if (!ink.strokes.length) return;
    const palette = {};   // 每画一遍只读一次 CSS 变量
    inkCtx.save();
    inkCtx.lineCap = "round";
    inkCtx.lineJoin = "round";
    const map = inkSpanMap();
    const spans = inkSpans();
    ink.strokes.forEach(function (s) {
      const span = map.get(String(s.a)) || spans[s.i];
      if (!span) return;   // 词在改版后不存在了，这一笔先不画
      const name = INK_COLORS.indexOf(s.c) >= 0 ? s.c : "ink";
      if (!palette[name]) palette[name] = inkColorOf(name);
      inkPaintStroke(s, span, palette[name]);
    });
    inkCtx.restore();
  }

  /* 只重画一块区域：擦除时用，长文里上千条笔迹也不用整张重画 */
  function inkDrawRegion(rect) {
    if (!inkCanvas || !inkCtx) return;
    const pw = inkCanvas.width, ph = inkCanvas.height;
    inkResize();
    if (inkCanvas.width !== pw || inkCanvas.height !== ph) { inkDrawAll(); return; }
    const x0 = Math.max(0, rect[0]);
    const y0 = Math.max(0, rect[1]);
    const x1 = Math.min(inkCanvas.clientWidth, rect[2]);
    const y1 = Math.min(inkCanvas.clientHeight, rect[3]);
    if (x1 <= x0 || y1 <= y0) return;
    const ctx = inkCtx;
    ctx.save();
    ctx.clearRect(x0, y0, x1 - x0, y1 - y0);
    ctx.beginPath();
    ctx.rect(x0, y0, x1 - x0, y1 - y0);
    ctx.clip();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const map = inkSpanMap();
    const spans = inkSpans();
    const box = [0, 0, 0, 0];
    const palette = {};
    for (let i = 0; i < ink.strokes.length; i++) {
      const s = ink.strokes[i];
      const span = map.get(String(s.a)) || spans[s.i];
      if (!span) continue;
      inkStrokeBox(s, span, box);
      if (box[2] < x0 || box[0] > x1 || box[3] < y0 || box[1] > y1) continue;
      const name = INK_COLORS.indexOf(s.c) >= 0 ? s.c : "ink";
      if (!palette[name]) palette[name] = inkColorOf(name);
      inkPaintStroke(s, span, palette[name]);
    }
    ctx.restore();
  }

  function inkDirtyAdd(x0, y0, x1, y1) {
    const d = ink.dirty;
    if (!d) { ink.dirty = [x0, y0, x1, y1]; return; }
    if (x0 < d[0]) d[0] = x0;
    if (y0 < d[1]) d[1] = y0;
    if (x1 > d[2]) d[2] = x1;
    if (y1 > d[3]) d[3] = y1;
  }

  /* 屏幕上的一块圆区域 → 画布坐标的矩形，记进脏区 */
  function inkDirtyCircle(clientX, clientY, r) {
    if (!inkCanvas) return;
    const c = inkCanvas.getBoundingClientRect();
    inkDirtyAdd(clientX - c.left - r, clientY - c.top - r,
                clientX - c.left + r, clientY - c.top + r);
    inkQueueDraw();
  }

  function inkQueueDraw() {
    if (ink.drawQueued) return;
    ink.drawQueued = true;
    window.requestAnimationFrame(function () {
      ink.drawQueued = false;
      const d = ink.dirty;
      ink.dirty = null;
      if (!d) return;
      inkDrawRegion(d);
    });
  }

  function inkStartScroll(e) {
    ink.scroll = { pid: e.pointerId, y: e.clientY, top: window.scrollY };
    try { inkCanvas.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }
  }

function inkCancelStroke() {
    if (!ink.drawing) return;
    ink.drawing = null;
    inkDrawAll();   // 撤掉画了一半的那条
  }

  /* 橡皮的圆圈：只是一个跟着走的 DOM 小圈，不画进 canvas，
     所以撤销、重画、换主题都不会把它留在纸上。 */
  let inkCursorEl = null;
  function inkCursorNode() {
    if (!inkCursorEl) {
      inkCursorEl = document.createElement("div");
      inkCursorEl.className = "ink-cursor";
      document.body.appendChild(inkCursorEl);
    }
    return inkCursorEl;
  }
  function inkCursorShow(x, y) {
    const node = inkCursorNode();
    const size = ink.eraserR * 2;
    node.style.width = size + "px";
    node.style.height = size + "px";
    node.style.left = x + "px";
    node.style.top = y + "px";
    node.style.display = "block";
  }
  function inkCursorHide() {
    if (inkCursorEl) inkCursorEl.style.display = "none";
  }

  /* ------------------------------------------------ 有笔：笔写字、手指滚动
     一支笔的「存在」记在本机，用过一次之后下次进来不用先用笔点一下；
     认出笔以后手指交给浏览器自己滚（有惯性），我们只挡掌托。 */
  function inkSyncPen() {
    if (inkCanvas) inkCanvas.classList.toggle("pen", !!ink.penSeen);
  }

  function inkRememberPen() {
    if (ink.penSeen) return;
    ink.penSeen = true;
    lsSet(LS_INK_PEN, 1);
    inkSyncPen();
    renderClickMode();
    YF.toast("已认出笔：笔写字，手指负责滚动");
  }

  /* 掌托：Touch 的 radiusX / radiusY 是接触面积，压手掌明显大于指腹 */
  function inkPalmTouch(t) {
    if (!t) return false;
    return Math.max(t.radiusX || 0, t.radiusY || 0) > 24;
  }

  /* ------------------------------------------------ 笔按住不放 = 临时橡皮
     按住约 0.42 秒、手指/笔几乎没动，就把这次手势改成橡皮：撤掉刚画出的
     那一小段、亮出橡皮圈，接下来的移动都是擦；抬笔回到原来的笔或橡皮。 */
  const LONG_PRESS_MS = 420;

  function inkLongPressCancel() {
    if (ink.longPress && ink.longPress.timer) window.clearTimeout(ink.longPress.timer);
    ink.longPress = null;
  }

  function inkLongPressStart(e) {
    inkLongPressCancel();
    if (ink.eraser || e.pointerType !== "pen") return;   // 本来就是橡皮，不用切
    ink.longPress = {
      pid: e.pointerId, x: e.clientX, y: e.clientY,
      timer: window.setTimeout(inkLongPressFire, LONG_PRESS_MS)
    };
  }

  function inkLongPressFire() {
    const lp = ink.longPress;
    if (!lp) return;
    lp.timer = 0;
    ink.longPress = null;
    inkCancelStroke();                     // 按住那段已经画出去了，撤掉
    const radius = inkEraserRadius("pen");
    ink.eraserR = radius;
    ink.tempErase = true;
    ink.erasing = { pid: lp.pid, before: ink.strokes.slice(), last: { x: lp.x, y: lp.y }, temp: true };
    if (inkCanvas) inkCanvas.classList.add("eraser");    // 藏起系统光标，只看圈
    inkCursorShow(lp.x, lp.y);
    inkEraseAt(lp.x, lp.y, radius);
    if (!ink.tempEraseHinted) {
      ink.tempEraseHinted = true;
      YF.toast("按住不放就是橡皮，抬笔回到写字");
    }
  }

  function inkTempEraseEnd() {
    if (!ink.tempErase) return;
    ink.tempErase = false;
    if (inkCanvas) inkCanvas.classList.toggle("eraser", ink.eraser);
    inkCursorHide();
  }

  function inkDown(e) {
    if (!ink.on || !inkCtx || !state.data) return;
    ink.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (e.pointerType === "pen") inkRememberPen();

    // 掌托：什么都不做，也别让浏览器把它当成滚动的起点
    if (e.pointerType === "touch" && (e.width > 24 || e.height > 24)) { inkLongPressCancel(); return; }
    // 有笔：手指整串交给浏览器原生滚动（有惯性），不写字也不用脚本挡
    if (ink.penSeen && e.pointerType === "touch") { inkLongPressCancel(); return; }
    // 没笔：两指滚，一根手指写字
    if (!ink.penSeen && e.pointerType === "touch" && ink.pointers.size > 1) {
      inkLongPressCancel();
      inkCancelStroke();
      inkCursorHide();
      inkStartScroll(e);
      return;
    }
    if (e.pointerType === "mouse" && e.button !== 0) return;

    e.preventDefault();
    try { inkCanvas.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }

    if (ink.eraser) {
      const radius = inkEraserRadius(e.pointerType);
      ink.eraserR = radius;
      // 记下这次拖动前的样子，撤销就是把整笔/整段放回去
      ink.erasing = { pid: e.pointerId, before: ink.strokes.slice(), last: { x: e.clientX, y: e.clientY } };
      inkCursorShow(e.clientX, e.clientY);
      inkEraseAt(e.clientX, e.clientY, radius);
      return;
    }

    const anchor = inkAnchorAt(e.clientX, e.clientY);
    if (!anchor) { YF.toast("这篇文章没有可锚定的词，写不了", true); return; }
    const r = anchor.span.getBoundingClientRect();
    const c = inkCanvas.getBoundingClientRect();
    const px = e.clientX - c.left;
    const py = e.clientY - c.top;
    // 起笔比基础宽度细一点，落笔才有笔尖感
    const w0 = inkRound(ink.weight * (e.pointerType === "pen" && e.pressure > 0 && e.pressure !== 0.5
      ? 0.35 + 0.9 * e.pressure : 0.72));
    const stroke = {
      a: parseInt(anchor.span.getAttribute("data-a"), 10) || 0,
      i: anchor.index,
      c: ink.color,
      w: ink.weight,
      pts: [[inkRound(e.clientX - r.left), inkRound(e.clientY - r.top), w0]]
    };
    ink.drawing = {
      stroke: stroke, span: anchor.span, pid: e.pointerId,
      last: { x: px, y: py, t: e.timeStamp }, lastW: w0
    };
    inkLongPressStart(e);      // 笔按着不动一会儿会临时变橡皮

    inkCtx.save();
    inkCtx.fillStyle = inkColorOf(ink.color);
    inkCtx.beginPath();
    inkCtx.arc(px, py, w0 / 2, 0, Math.PI * 2);
    inkCtx.fill();
    inkCtx.restore();
  }

  /* 这一点的宽度：有压感用压感，没有就按速度——写得快细、写得慢粗 */
  function inkWidthAt(e, dist, dt) {
    const base = ink.weight;
    if (e.pointerType === "pen" && e.pressure > 0 && Math.abs(e.pressure - 0.5) > 0.02) {
      return inkRound(Math.max(0.8, base * (0.35 + 0.95 * e.pressure)));
    }
    const speed = dt > 0 ? dist / dt : 0;           // px / ms
    const f = 1.12 - Math.min(0.5, speed * 0.32);
    return inkRound(Math.max(0.8, base * f));
  }

  function inkMove(e) {
    if (!ink.on) return;
    if (ink.scroll && ink.scroll.pid === e.pointerId) {
      e.preventDefault();
      window.scrollTo(0, ink.scroll.top - (e.clientY - ink.scroll.y));
      return;
    }
    // 长按的意思是不动：一动就说明是在写，不再往橡皮上切
    const lp = ink.longPress;
    if (lp && lp.pid === e.pointerId &&
        Math.abs(e.clientX - lp.x) + Math.abs(e.clientY - lp.y) > 8) {
      inkLongPressCancel();
    }
    // 橡皮圈跟着指针走：悬着的笔、鼠标、按下去的手指都算
    if (ink.eraser || ink.tempErase) inkCursorShow(e.clientX, e.clientY);

    const er = ink.erasing;
    if (er && er.pid === e.pointerId) {
      e.preventDefault();
      inkCursorShow(e.clientX, e.clientY);
      // 走得太快就沿着路径补着擦，免得圈盖过的地方反被跳过
      const last = er.last || { x: e.clientX, y: e.clientY };
      const dx = e.clientX - last.x;
      const dy = e.clientY - last.y;
      const dist = Math.sqrt(dx * dx + dy * dy);
      if (dist < 2) return;
      const step = Math.max(2, ink.eraserR * 0.7);
      const n = Math.min(60, Math.ceil(dist / step));
      for (let i = 1; i <= n; i++) {
        inkEraseAt(last.x + (dx * i) / n, last.y + (dy * i) / n, ink.eraserR);
      }
      er.last = { x: e.clientX, y: e.clientY };
      return;
    }

    const d = ink.drawing;
    if (!d || d.pid !== e.pointerId) return;
    e.preventDefault();
    const c = inkCanvas.getBoundingClientRect();
    const x = e.clientX - c.left;
    const y = e.clientY - c.top;
    if (Math.abs(x - d.last.x) + Math.abs(y - d.last.y) < 1.2) return;

    const dist = Math.sqrt(Math.pow(x - d.last.x, 2) + Math.pow(y - d.last.y, 2));
    const w = inkWidthAt(e, dist, e.timeStamp - (d.last.t || e.timeStamp));

    inkCtx.save();
    inkCtx.strokeStyle = inkColorOf(d.stroke.c);
    inkCtx.lineCap = "round";
    inkCtx.lineJoin = "round";
    inkCtx.lineWidth = w;
    inkCtx.beginPath();
    inkCtx.moveTo(d.last.x, d.last.y);
    inkCtx.lineTo(x, y);
    inkCtx.stroke();
    inkCtx.restore();

    d.last = { x: x, y: y, t: e.timeStamp };
    d.lastW = w;
    const r = d.span.getBoundingClientRect();
    d.stroke.pts.push([inkRound(e.clientX - r.left), inkRound(e.clientY - r.top), w]);
  }

  function inkUp(e) {
    ink.pointers.delete(e.pointerId);
    inkLongPressCancel();
    if (e.pointerType === "touch") inkCursorHide();   // 手指抬起来就别留一个圈在那儿
    if (ink.scroll && ink.scroll.pid === e.pointerId) { ink.scroll = null; return; }
    const er = ink.erasing;
    if (er && er.pid === e.pointerId) {
      ink.erasing = null;
      inkTempEraseEnd();                             // 临时橡皮到此结束，回到原来的笔
      if (inkSameStrokes(er.before, ink.strokes)) return;
      inkRemember({ type: "restore", strokes: er.before, count: ink.strokes.length });
      inkSave();
      inkRenderTools();
      return;
    }
    inkTempEraseEnd();
    const d = ink.drawing;
    if (!d || d.pid !== e.pointerId) return;
    ink.drawing = null;
    inkStraighten(d.stroke, e.shiftKey);
    ink.strokes.push(d.stroke);
    inkRemember({ type: "add" });
    if (ink.strokes.length > 4000) ink.strokes.splice(0, ink.strokes.length - 4000);
    inkSave();
    inkRenderTools();
  }

  function inkRemember(action) {
    ink.actions.push(action);
    if (ink.actions.length > 200) ink.actions.splice(0, ink.actions.length - 200);
  }

  /* 橡皮只擦圆圈盖住的那一小段：把一条笔画按「段」切开，
     圈外剩下的部分留成新的短笔画。返回该点在 [0,1] 上没被圆盖住的区间。 */
  function inkKeepIntervals(ax, ay, bx, by, cx, cy, r) {
    const dx = bx - ax, dy = by - ay;
    const fx = ax - cx, fy = ay - cy;
    const rr = r * r;
    const a = dx * dx + dy * dy;
    const c0 = fx * fx + fy * fy - rr;
    if (a < 1e-6) return c0 > 0 ? [[0, 1]] : [];      // 原地一个点
    const b = 2 * (fx * dx + fy * dy);
    const disc = b * b - 4 * a * c0;
    if (disc <= 0) return c0 > 0 ? [[0, 1]] : [];     // 整段在外 / 整段在内
    const sq = Math.sqrt(disc);
    let t1 = (-b - sq) / (2 * a);
    let t2 = (-b + sq) / (2 * a);
    if (t1 > t2) { const tmp = t1; t1 = t2; t2 = tmp; }
    const lo = Math.max(t1, 0);
    const hi = Math.min(t2, 1);
    if (lo >= hi) return [[0, 1]];                    // 圆没碰到这一段
    const out = [];
    if (lo > 0) out.push([0, lo]);
    if (hi < 1) out.push([hi, 1]);
    return out;
  }

  /* 把一条笔画按圆的位置切成若干段。返回点数组的列表（每段至少两个点）。 */
  function inkSplitStroke(pts, cx, cy, r) {
    if (pts.length === 1) {
      const d = Math.sqrt(Math.pow(pts[0][0] - cx, 2) + Math.pow(pts[0][1] - cy, 2));
      return d > r ? [[pts[0][0], pts[0][1]]] : [];
    }
    const runs = [];
    let cur = null;
    function push(x, y) {
      if (!cur) { cur = [[x, y]]; runs.push(cur); return; }
      const last = cur[cur.length - 1];
      if (Math.abs(last[0] - x) > 0.05 || Math.abs(last[1] - y) > 0.05) cur.push([x, y]);
    }
    function cut() { cur = null; }
    for (let i = 0; i < pts.length - 1; i++) {
      const A = pts[i], B = pts[i + 1];
      const keep = inkKeepIntervals(A[0], A[1], B[0], B[1], cx, cy, r);
      if (!keep.length) { cut(); continue; }
      for (let k = 0; k < keep.length; k++) {
        const t0 = keep[k][0], t1 = keep[k][1];
        if (t0 > 0) cut();                             // 这一段是从圈里开始的 → 断开
        push(A[0] + (B[0] - A[0]) * t0, A[1] + (B[1] - A[1]) * t0);
        push(A[0] + (B[0] - A[0]) * t1, A[1] + (B[1] - A[1]) * t1);
        if (t1 < 1) cut();                             // 圈把这一段截断了 → 断开
      }
    }
    const out = [];
    for (let i = 0; i < runs.length; i++) {
      if (runs[i].length >= 2) {
        const seg = [];
        for (let j = 0; j < runs[i].length; j++) {
          seg.push([inkRound(runs[i][j][0]), inkRound(runs[i][j][1])]);
        }
        out.push(seg);
      }
    }
    return out;
  }

  /* 擦一次：圆心 (x,y)，半径 r。返回值表示有没有擦掉东西。
     改动只发生在圆圈里，所以擦完只重画这一小块（长文里省掉整张重绘）。 */
  function inkEraseAt(x, y, r) {
    if (!ink.strokes.length) return false;
    r = r || ink.eraserR;
    const map = inkSpanMap();
    const spans = inkSpans();
    let touched = false;
    // 从后往前改，索引不会错乱
    for (let k = ink.strokes.length - 1; k >= 0; k--) {
      const s = ink.strokes[k];
      const span = map.get(String(s.a)) || spans[s.i];
      if (!span) continue;
      const rect = span.getBoundingClientRect();
      const relX = x - rect.left;
      const relY = y - rect.top;
      // 先按包围盒粗筛，离得远就不做数学
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (let j = 0; j < s.pts.length; j++) {
        if (s.pts[j][0] < minX) minX = s.pts[j][0];
        if (s.pts[j][0] > maxX) maxX = s.pts[j][0];
        if (s.pts[j][1] < minY) minY = s.pts[j][1];
        if (s.pts[j][1] > maxY) maxY = s.pts[j][1];
      }
      if (relX < minX - r || relX > maxX + r || relY < minY - r || relY > maxY + r) continue;

      const pieces = inkSplitStroke(s.pts, relX, relY, r);
      if (pieces.length === 1 && pieces[0].length === s.pts.length) continue;   // 没变
      touched = true;
      const rebuilt = pieces.map(function (p) {
        return { a: s.a, i: s.i, c: s.c || "ink", w: s.w, pts: p };
      });
      ink.strokes.splice(k, 1);
      if (rebuilt.length) ink.strokes.splice.apply(ink.strokes, [k, 0].concat(rebuilt));
    }
    if (touched) {
      inkDirtyCircle(x, y, r + 6);
      return true;
    }
    return false;
  }

  function inkSameStrokes(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  function inkUndo() {
    const last = ink.actions.pop();
    if (!last) { YF.toast("没有可撤销的笔迹"); return; }
    if (last.type === "restore") {
      // 橡皮那一步：整份数组换回擦之前的样子（含被切开的笔画）
      ink.strokes = (last.strokes || []).slice();
    } else if (last.type === "erase-one") {
      ink.strokes.splice(Math.min(last.index, ink.strokes.length), 0, last.stroke);
    } else {
      ink.strokes.pop();
    }
    inkDrawAll();
    inkSave();
    inkRenderTools();
  }

  /* -------------------------------------------------- 划线自动拉直
     歪一条下划线很常见。长、扁、还基本是直的一笔，抬手时收成两点直线；
     按住 Shift 画的一笔一律当直线。圈圈（首尾靠得近）和写字的短笔不动。 */
  function inkStraighten(stroke, force) {
    const pts = stroke.pts;
    if (pts.length < 4) return false;
    const a = pts[0], b = pts[pts.length - 1];
    const dx = b[0] - a[0], dy = b[1] - a[1];
    const d = Math.sqrt(dx * dx + dy * dy);
    if (d < (force ? 12 : 40)) return false;
    let len = 0;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    let dev = 0;
    for (let i = 0; i < pts.length; i++) {
      if (i) len += Math.sqrt(Math.pow(pts[i][0] - pts[i - 1][0], 2) + Math.pow(pts[i][1] - pts[i - 1][1], 2));
      if (pts[i][0] < minX) minX = pts[i][0];
      if (pts[i][0] > maxX) maxX = pts[i][0];
      if (pts[i][1] < minY) minY = pts[i][1];
      if (pts[i][1] > maxY) maxY = pts[i][1];
      // 到首尾连线的距离
      const cross = Math.abs((pts[i][0] - a[0]) * dy - (pts[i][1] - a[1]) * dx) / d;
      if (cross > dev) dev = cross;
    }
    if (!force) {
      const wBox = maxX - minX;
      if (wBox < 40) return false;
      if ((maxY - minY) > wBox * 0.22) return false;   // 不够扁，可能是字
      if (len / d > 1.5) return false;                  // 弯成弧了，别动
      if (dev > 10) return false;
    }
    const wA = pts[0].length > 2 ? pts[0][2] : 0;
    const wB = pts[pts.length - 1].length > 2 ? pts[pts.length - 1][2] : 0;
    stroke.pts = [
      [inkRound(a[0]), inkRound(a[1]), wA || stroke.w],
      [inkRound(b[0]), inkRound(b[1]), wB || stroke.w]
    ];
    return true;
  }

  /* 橡皮圈的半径：按输入方式和「小点 / 中点 / 大点」三档现算 */
  function inkEraserRadius(type) {
    const base = { s: 10, m: 14, l: 18 }[ink.eraserSize] || 14;
    return type === "touch" ? base + 5 : base;
  }

  /* 阅读时笔迹的显示程度：淡显 / 常显 / 隐藏。写字时永远是全不透明。 */
  function inkApplyVis() {
    if (!inkCanvas) return;
    let op = 1;
    if (!ink.on) op = ink.vis === "hide" ? 0 : (ink.vis === "show" ? 1 : 0.55);
    inkCanvas.style.opacity = String(op);
    inkCanvas.classList.toggle("ink-off", !ink.on && ink.vis === "hide");
    const btn = $("inkVis");
    if (btn) {
      btn.textContent = ink.vis === "hide" ? "笔迹：藏" : (ink.vis === "show" ? "笔迹：显" : "笔迹：淡");
      btn.classList.toggle("on", ink.vis !== "dim");
      btn.title = "阅读时笔迹显示程度：淡显 / 常显 / 隐藏（点一下切下一个）";
    }
  }

  function inkCycleVis() {
    ink.vis = ink.vis === "dim" ? "show" : (ink.vis === "show" ? "hide" : "dim");
    lsSet(LS_INK_VIS, ink.vis);
    inkApplyVis();
    YF.toast(ink.vis === "dim" ? "笔迹淡显" : (ink.vis === "show" ? "笔迹常显" : "笔迹已隐藏，但都还存着"));
  }

  /* 这一篇还有没有「改版前」写的笔迹：它们留在旧版本的键下，这里看不到 */
  function inkLegacyHint() {
    const el = $("inkLegacy");
    if (!el) return;
    let n = 0;
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (!key || key.indexOf("yf.ink.") !== 0) continue;
        const rest = key.slice(7);
        const dot = rest.lastIndexOf(".");
        if (dot <= 0) continue;
        const id = parseInt(rest.slice(0, dot), 10);
        const rev = parseInt(rest.slice(dot + 1), 10);
        if (!isFinite(id) || !isFinite(rev)) continue;
        if (id !== ink.articleId || rev === ink.rev) continue;
        const data = JSON.parse(localStorage.getItem(key) || "null");
        if (!data || !Array.isArray(data.strokes) || !data.strokes.length) continue;
        n++;
      }
    } catch (err) { n = 0; }
    if (n > 0) {
      el.textContent = "这篇还有 " + n + " 份改版前写的笔迹，留在旧文本的位置上，这里看不到（没有丢）。";
      el.hidden = false;
    } else {
      el.textContent = "";
      el.hidden = true;
    }
  }

  /* -------------------------------------------------- 存成图片
     浏览器没有把 DOM 直接转成图片的接口，这里用 SVG 的 foreignObject 把正文
     包起来画进 canvas，再把笔迹那层按同样的尺寸盖上去。
     正文的样式逐节点拷真实计算值，所以不依赖样式表能不能读、也不怕深色主题。 */
  const INK_EXPORT_PROPS = [
    "font-family", "font-size", "font-weight", "font-style", "font-variant",
    "line-height", "letter-spacing", "word-spacing", "text-align", "color",
    "margin", "padding", "text-indent", "display", "white-space", "text-decoration",
    "text-decoration-color", "text-underline-offset", "background", "border-radius"
  ];

  function inkCopyStyle(src, dst) {
    const cs = getComputedStyle(src);
    let list = "";
    for (let i = 0; i < INK_EXPORT_PROPS.length; i++) {
      const p = INK_EXPORT_PROPS[i];
      const v = cs.getPropertyValue(p);
      if (v) list += p + ":" + v + ";";
    }
    dst.setAttribute("style", list);
  }

  async function inkExportPng() {
    if (!state.data || !articleBody || !proseWrap) { YF.toast("先打开一篇文章", true); return; }
    const w = Math.round(proseWrap.clientWidth);
    const h = Math.round(Math.max(articleBody.offsetHeight, inkCanvas ? inkCanvas.clientHeight : 0));
    if (!w || !h) { YF.toast("正文还没渲染好，等一下再存", true); return; }

    try {
      const PAD = 28;      // 左右留白，免得行末的字贴着边
      const PAD_Y = 20;
      const clone = articleBody.cloneNode(true);
      clone.removeAttribute("id");
      const srcList = [articleBody].concat(Array.prototype.slice.call(articleBody.querySelectorAll("p, span.w")));
      const dstList = [clone].concat(Array.prototype.slice.call(clone.querySelectorAll("p, span.w")));
      for (let i = 0; i < srcList.length && i < dstList.length; i++) inkCopyStyle(srcList[i], dstList[i]);

      const body = new XMLSerializer().serializeToString(clone);
      const svgW = w + PAD * 2;
      const svgH = h + PAD_Y * 2;
      const svg =
        '<svg xmlns="http://www.w3.org/2000/svg" width="' + svgW + '" height="' + svgH + '">' +
        '<foreignObject x="0" y="0" width="' + svgW + '" height="' + svgH + '">' +
        '<div xmlns="http://www.w3.org/1999/xhtml" style="margin:0;padding:' + PAD_Y + 'px ' + PAD + 'px;width:' + w + 'px;box-sizing:content-box">' +
        body + "</div></foreignObject></svg>";
      const url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
      const img = new Image();
      await new Promise(function (resolve, reject) {
        img.onload = resolve;
        img.onerror = function () { reject(new Error("图片渲染失败")); };
        img.src = url;
      });

      const title = (state.data.article.title || "").trim();
      // 正文里本来就带着标题时不再画一遍，免得出现两行一样的标题
      const firstEl = articleBody.firstElementChild;
      const firstText = ((firstEl && (firstEl.innerText || firstEl.textContent)) || "").trim().slice(0, 80);
      const titleTail = title.split("·").pop().trim();
      const needTitle = title && !(titleTail && firstText.indexOf(titleTail) >= 0);
      const titleH = needTitle ? 52 : 0;
      const totalH = svgH + titleH;
      let scale = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
      if (svgW * totalH * scale * scale > 25e6) scale = Math.max(1, Math.sqrt(25e6 / (svgW * totalH)));
      const cv = document.createElement("canvas");
      cv.width = Math.round(svgW * scale);
      cv.height = Math.round(totalH * scale);
      const ctx = cv.getContext("2d");
      const root = getComputedStyle(document.documentElement);
      const pageColor = root.getPropertyValue("--page").trim() || "#faf8f3";
      const inkColor = root.getPropertyValue("--ink").trim() || "#222";
      ctx.fillStyle = pageColor;
      ctx.fillRect(0, 0, cv.width, cv.height);
      if (needTitle) {
        const serif = getComputedStyle(articleBody).fontFamily || "Georgia, serif";
        ctx.fillStyle = inkColor;
        ctx.font = "600 " + Math.round(23 * scale) + "px " + serif;
        ctx.textBaseline = "alphabetic";
        ctx.fillText(title, PAD * scale, (PAD_Y + 30) * scale);
      }
      ctx.drawImage(img, 0, (titleH) * scale, svgW * scale, svgH * scale);
      if (inkCanvas && inkCanvas.width) {
        ctx.drawImage(inkCanvas, PAD * scale, (titleH + PAD_Y) * scale, w * scale, h * scale);
      }

      const blob = await new Promise(function (resolve) { cv.toBlob(resolve, "image/png"); });
      if (!blob) throw new Error("导出失败");
      const safeTitle = (title || "文章").replace(/[\\/:*?"<>|\s]+/g, "").slice(0, 40);
      const d = new Date();
      const stamp = d.getFullYear() + String(d.getMonth() + 1).padStart(2, "0") + String(d.getDate()).padStart(2, "0");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "迎风三号-" + safeTitle + "-" + stamp + ".png";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(link.href); }, 4000);
      YF.toast("已存成图片（" + cv.width + "×" + cv.height + "）");
    } catch (err) {
      YF.toast("存图没成功：" + (err && err.message ? err.message : "浏览器不支持"), true);
    }
  }

  function inkClear() {
    if (!ink.strokes.length) { YF.toast("这一篇还没有笔迹"); return; }
    if (!window.confirm("清空本篇的全部手写笔迹？点「撤销」还能找回来。")) return;
    const before = ink.strokes.slice();
    ink.strokes = [];
    inkRemember({ type: "restore", strokes: before, count: 0 });
    inkDrawAll();
    inkSave();
    inkRenderTools();
    YF.toast("已清空，点「撤销」可以恢复");
  }

  function inkRenderTools() {
    const penBtn = $("inkPen");
    if (!penBtn) return;
    const eraserBtn = $("inkEraser");
    penBtn.classList.toggle("on", !ink.eraser);
    eraserBtn.classList.toggle("on", ink.eraser);
    penBtn.setAttribute("aria-pressed", String(!ink.eraser));
    eraserBtn.setAttribute("aria-pressed", String(ink.eraser));

    const weightGroup = $("inkWeightGroup");
    const eraserGroup = $("inkEraserGroup");
    if (weightGroup) weightGroup.hidden = ink.eraser;
    if (eraserGroup) eraserGroup.hidden = !ink.eraser;
    if (weightGroup) {
      Array.prototype.forEach.call(weightGroup.querySelectorAll(".ink-dot"), function (btn) {
        const w = parseFloat(btn.getAttribute("data-w"));
        const on = Math.abs(w - ink.weight) < 0.01;
        btn.classList.toggle("on", on);
        btn.setAttribute("aria-pressed", String(on));
      });
    }
    if (eraserGroup) {
      Array.prototype.forEach.call(eraserGroup.querySelectorAll(".ink-dot"), function (btn) {
        const on = btn.getAttribute("data-e") === ink.eraserSize;
        btn.classList.toggle("on", on);
        btn.setAttribute("aria-pressed", String(on));
      });
    }
    const sws = $("inkSwatches");
    if (sws && sws.children.length) {
      for (let i = 0; i < sws.children.length; i++) {
        const node = sws.children[i];
        const isOn = node.getAttribute("data-c") === ink.color;
        node.classList.toggle("on", isOn);
        node.setAttribute("aria-pressed", String(isOn));
      }
    }
    if (inkCanvas) inkCanvas.classList.toggle("eraser", ink.eraser);
    if (!ink.eraser) inkCursorHide();
    $("inkUndo").disabled = !ink.actions.length;
    $("inkClear").disabled = !ink.strokes.length;
    inkApplyVis();
    inkFitTools();
    renderClickMode();   // 橡皮开着时提示文案跟着换
  }

  /* 工具条在顶部整组或右栏卡片里，不占正文底部空间，不需要按高度让位。 */
  function inkFitTools() {
    if (proseWrap) proseWrap.style.paddingBottom = "";
    if (document.body) document.body.style.removeProperty("--ink-bar-h");
  }

  function setInkMode(on) {
    if (!inkCanvas || !inkCtx) return;
    on = !!on;
    if (on && !inkSpans().length) {
      YF.toast("这篇文章没有分词，笔迹没法定位", true);
      return;
    }
    if (ink.on === on) { renderClickMode(); return; }
    ink.on = on;
    inkCancelStroke();
    inkLongPressCancel();
    ink.erasing = null;
    inkTempEraseEnd();
    inkCursorHide();
    ink.scroll = null;
    ink.pointers.clear();
    hideBar();
    try { window.getSelection().removeAllRanges(); } catch (err) { /* 忽略 */ }
    inkCanvas.classList.toggle("on", on);
    inkSyncPen();
    if (proseWrap) proseWrap.classList.toggle("ink-on", on);
    if (document.body) document.body.classList.toggle("ink-mode", on);   // 手机上把提示抬高
    if (inkTools) inkTools.hidden = !on;
    placeInkTools();
    if (on) {
      inkDrawAll();
      inkRenderTools();
      YF.toast(ink.penSeen ? "书写中：用笔写，手指负责滚动；笔按住不放＝临时橡皮" : "书写中：手指或鼠标按住拖动就是写字");
    } else {
      inkSave();
      if (proseWrap) proseWrap.style.paddingBottom = "";
      if (document.body) document.body.style.removeProperty("--ink-bar-h");
      inkLegacyHint();
    }
    inkApplyVis();
    renderClickMode();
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
      if (action === "unknown") { state.marked.add(lemma); YF.toast("已加入待学"); }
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

  /* ------------------------------------------------------------ 短语 / 句子
     多选时除了查词和解读，还可以把整段内容收藏或放进「待学」。
     两者都用「小写 + 空白压缩」的原文做键，和单词的 lemma 互不冲突。 */
  function phraseKey(text) {
    return (text || "").trim().toLowerCase().replace(/\s+/g, " ");
  }

  /* 面板里已经生成过译文/含义时一并存下来，收藏页和待学卡就不会只剩一段英文。 */
  function selectionNote(selected) {
    const a = state.analysis;
    if (!a || phraseKey(a.selected) !== phraseKey(selected)) return "";
    const view = a.kind === "sentence" ? "translate" : "phrase";
    const result = a.cache && a.cache[view];
    if (!result || !result.text) return "";
    return String(result.text).slice(0, 300);
  }

  async function toggleTextFavorite(ctx, key, on) {
    hideBar();
    window.getSelection().removeAllRanges();
    try {
      if (on) {
        await YF.api("/api/favorites/remove", {
          method: "POST", body: { lemma: key, sentence: ctx.sentence || null }
        });
        state.favs.delete(key);
        YF.toast("已取消收藏");
      } else {
        await YF.api("/api/favorites/add", {
          method: "POST", body: {
            kind: ctx.isSentence ? "sentence" : "phrase",
            text: ctx.selected,
            sentence: ctx.sentence,
            note: selectionNote(ctx.selected),
            article_id: state.data.article.id,
            title: state.data.article.title
          }
        });
        state.favs.add(key);
        YF.toast(ctx.isSentence ? "已收藏这个句子" : "已收藏这个短语");
      }
      refreshFoot();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  async function togglePhraseQueue(ctx, key, on) {
    hideBar();
    window.getSelection().removeAllRanges();
    try {
      if (on) {
        await YF.api("/api/phrases", {
          method: "POST", body: { action: "remove", norm: key }
        });
        state.phrases.delete(key);
        YF.toast("已移出待学");
      } else {
        await YF.api("/api/phrases", {
          method: "POST", body: {
            action: "add",
            kind: ctx.isSentence ? "sentence" : "phrase",
            text: ctx.selected,
            sentence: ctx.sentence,
            note: selectionNote(ctx.selected),
            article_id: state.data.article.id,
            title: state.data.article.title
          }
        });
        state.phrases.add(key);
        YF.toast("已加入待学");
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
  function selectionContext(spans, opts) {
    opts = opts || {};
    const composed = !!opts.composed;
    const first = spans[0];
    const last = spans[spans.length - 1];
    const a = parseInt(first.getAttribute("data-a"), 10);
    const b = parseInt(last.getAttribute("data-b"), 10);
    const text = (state.data && state.data.text) || "";
    let selected;
    if (composed) {
      // 只拼点中的词：被「略去」的词已不在 spans 里，自然不会带进来；
      // 被「用 … 占位」的词显示成 …，连续 … 合并为一个。
      const parts = [];
      spans.forEach(function (s) {
        parts.push(state.ellipsis.has(spanKey(s)) ? "…" : (s.textContent || "").trim());
      });
      const merged = [];
      parts.forEach(function (p) {
        if (p === "…" && merged.length && merged[merged.length - 1] === "…") return;
        merged.push(p);
      });
      selected = merged.join(" ").replace(/\s+/g, " ").trim();
    } else {
      selected = text.slice(a, b).trim();
    }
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

    const isSentence = !composed && !!nSel && (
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
    if (!needle) { box.textContent = sentence; return box; }
    const lower = sentence.toLowerCase();
    const at = lower.indexOf(needle.toLowerCase());
    if (at >= 0) {
      box.appendChild(document.createTextNode(sentence.slice(0, at)));
      box.appendChild(YF.el("mark", { text: sentence.slice(at, at + needle.length) }));
      box.appendChild(document.createTextNode(sentence.slice(at + needle.length)));
      return box;
    }
    // 非连续短语 / 带 … 的框架：整串找不到，改成按词分别高亮
    const words = needle.split(/\s+/).filter(function (w) {
      return w && w !== "…" && w !== "...";
    });
    const marks = [];
    words.forEach(function (w) {
      const safe = w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const re = new RegExp("\\b" + safe + "\\b", "gi");
      let m;
      while ((m = re.exec(sentence)) !== null) marks.push([m.index, m.index + m[0].length]);
    });
    if (!marks.length) { box.textContent = sentence; return box; }
    marks.sort(function (x, y) { return x[0] - y[0]; });
    const merged = [];
    marks.forEach(function (r) {
      const last = merged[merged.length - 1];
      if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
      else merged.push(r.slice());
    });
    let cursor = 0;
    merged.forEach(function (r) {
      if (r[0] > cursor) box.appendChild(document.createTextNode(sentence.slice(cursor, r[0])));
      box.appendChild(YF.el("mark", { text: sentence.slice(r[0], r[1]) }));
      cursor = r[1];
    });
    if (cursor < sentence.length) box.appendChild(document.createTextNode(sentence.slice(cursor)));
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
      if (ink.on) return;
      if (selBar.contains(e.target) || panel.contains(e.target) ||
          wordMenu.contains(e.target)) return;
      setTimeout(function () {
        // 点按单词时 click 已经把工具条弹出来了，别被折叠选区关掉
        if (state.tapSpan) return;
        if (state.clickMode === "multi") {
          // 折叠选区（点词）交给 click 处理；有拖选才转成多词选择
          const sel = window.getSelection();
          if (sel && !sel.isCollapsed && selectionWords().length) onSelectionChange();
          return;
        }
        onSelectionChange();
      }, 0);
    });
    document.addEventListener("mousedown", function (e) {
      if (ink.on) return;
      if (selBar.contains(e.target) || wordMenu.contains(e.target)) return;
      state.tapSpan = null;
      if (!articleBody.contains(e.target)) hideBar();
    });

    /* 手机点按：点一下单词就弹出「查词 / 标记生词 / 收藏」工具条。
       原逻辑只认 mouseup + 非折叠选区，触屏点按既没有选区、部分浏览器
       也不派发 mouseup，所以点了没反应；桌面端单击同样受益。
       多词模式下单击改为累加 / 弹二选一菜单。 */
    articleBody.addEventListener("click", function (e) {
      if (ink.on) return;
      const sel = window.getSelection();
      const span = e.target && e.target.closest ? e.target.closest("span.w") : null;
      if (state.clickMode === "multi") {
        if (sel && !sel.isCollapsed && selectionWords().length) return; // 拖选交给选区逻辑
        if (!span || !articleBody.contains(span)) return;               // 点空白不清空多选
        const key = spanKey(span);
        if (state.ellipsis.has(key)) {
          // 已占位的词再点一下：还原成普通选中
          state.ellipsis.delete(key);
          span.classList.remove("ellipsis", "ellipsis-tail");
          span.classList.add("picked");
          updateEllipsisTails();
          renderSelection();
          return;
        }
        if (state.picked.indexOf(span) >= 0) {
          openWordMenu(span);
          return;
        }
        state.picked.push(span);
        state.picked.sort(byDomOrder);
        span.classList.add("picked");
        window.getSelection().removeAllRanges();
        renderSelection();
        return;
      }
      if (sel && !sel.isCollapsed && selectionWords().length) return; // 拖选交给选区逻辑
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
          if (ink.on) return;
          if (state.tapSpan) return;   // 点按已处理，别覆盖
          onSelectionChange();
        }, 180);
      };
      document.addEventListener("touchend", afterTouch, { passive: true });
      document.addEventListener("selectionchange", afterTouch);
    }

    let inkResizeTimer = null;
    window.addEventListener("resize", function () {
      hideBar();
      clearTimeout(inkResizeTimer);
      inkResizeTimer = setTimeout(function () {
        inkDrawAll();       // 重排后笔迹按词的新位置重画
        placeInkTools();    // 跨断点时把工具条在顶部整组和右栏之间搬移
        inkFitTools();      // 工具条折行数变了，正文让位跟着变
      }, 160);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      if (ink.on) { setInkMode(false); return; }
      hideBar();
      panel.classList.remove("show");
    });

    $("cmSingle").addEventListener("click", function () { setClickMode("single"); });
    $("cmMulti").addEventListener("click", function () { setClickMode("multi"); });
    if ($("inkVis")) $("inkVis").addEventListener("click", inkCycleVis);
    if ($("inkExport")) $("inkExport").addEventListener("click", inkExportPng);

    if (inkCanvas) {
      $("cmInk").addEventListener("click", function () { setInkMode(!ink.on); });
      $("cmInkExit").addEventListener("click", function () { setInkMode(false); });
      inkCanvas.addEventListener("pointerdown", inkDown);
      inkCanvas.addEventListener("pointermove", inkMove);
      inkCanvas.addEventListener("pointerup", inkUp);
      inkCanvas.addEventListener("pointercancel", inkUp);
      // 阅读模式下也能认出笔：认过一次就记在本机，下次进书写不用再点一下
      document.addEventListener("pointerdown", function (e) {
        if (e.pointerType === "pen") inkRememberPen();
      }, true);
      document.addEventListener("pointermove", function (e) {
        if (!ink.penSeen && e.pointerType === "pen") inkRememberPen();   // iPad 的笔悬停也算
      }, true);
      // 有笔时手指滚动交给浏览器（有惯性），这里只挡掌托别让页面跳
      inkCanvas.addEventListener("touchstart", function (e) {
        if (!ink.on || !ink.penSeen) { ink.palm = false; return; }
        ink.palm = inkPalmTouch(e.touches && e.touches[0]);
        if (ink.palm) e.preventDefault();
      }, { passive: false });
      inkCanvas.addEventListener("touchmove", function (e) {
        if (ink.palm) e.preventDefault();
      }, { passive: false });
      inkCanvas.addEventListener("touchend", function () { ink.palm = false; });
      inkCanvas.addEventListener("touchcancel", function () { ink.palm = false; });
      inkCanvas.addEventListener("contextmenu", function (e) {
        if (ink.on) e.preventDefault();     // 长按别弹系统菜单
      });
      $("inkPen").addEventListener("click", function () {
        ink.eraser = false;
        inkRenderTools();
      });
      $("inkEraser").addEventListener("click", function () {
        ink.eraser = !ink.eraser;
        inkRenderTools();
        YF.toast(ink.eraser ? "橡皮：跟着笔尖走的小圈，只擦它盖住的部分" : "回到写字");
      });
      const weightGroup = $("inkWeightGroup");
      if (weightGroup) {
        weightGroup.addEventListener("click", function (e) {
          const node = e.target.closest ? e.target.closest(".ink-dot") : null;
          if (!node) return;
          const w = parseFloat(node.getAttribute("data-w"));
          if ([2, 3.5, 5].indexOf(w) < 0) return;
          ink.weight = w;
          ink.eraser = false;
          lsSet(LS_INK_WEIGHT, w);
          inkRenderTools();
        });
      }
      const eraserGroup = $("inkEraserGroup");
      if (eraserGroup) {
        eraserGroup.addEventListener("click", function (e) {
          const node = e.target.closest ? e.target.closest(".ink-dot") : null;
          if (!node) return;
          const es = node.getAttribute("data-e");
          if (["s", "m", "l"].indexOf(es) < 0) return;
          ink.eraserSize = es;
          lsSet(LS_INK_ESIZE, es);
          ink.eraserR = inkEraserRadius("mouse");
          inkRenderTools();
        });
      }
      const sws = $("inkSwatches");
      if (sws) {
        sws.addEventListener("click", function (e) {
          const node = e.target.closest ? e.target.closest(".ink-sw") : null;
          if (!node) return;
          const name = node.getAttribute("data-c");
          if (INK_COLORS.indexOf(name) < 0) return;
          ink.color = name;
          ink.eraser = false;
          lsSet(LS_INK_COLOR, name);
          inkRenderTools();
        });
      }
      // 笔悬在纸面上（iPad 的 Pencil）也要能看见橡皮圈在哪
      inkCanvas.addEventListener("pointerleave", function () {
        if (!ink.erasing) inkCursorHide();
      });
      $("inkUndo").addEventListener("click", inkUndo);
      $("inkClear").addEventListener("click", inkClear);
      // 切换深浅配色后笔迹颜色要跟着换，重画一次
      if (window.MutationObserver) {
        new MutationObserver(function () {
          if (ink.strokes.length) inkDrawAll();
        }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
      }
    }
    Array.prototype.forEach.call(
      document.querySelectorAll('input[name="genMode"]'), function (radio) {
        radio.addEventListener("change", function () { setGenMode(radio.value); });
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

  function saveReadProgress(articleId, position) {
    if (!articleId) return;
    lsSet(LS_POS + articleId, position);
    if (state.data && state.data.article.id === articleId) state.data.article.read_position = position;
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
      lsDel(LS_ARTICLE);
      lsDel(LS_POS + state.data.article.id);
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
     目标有两个入口：从「待学」点选（写进 textarea），或直接在 textarea 手打。
     textarea 是唯一事实来源，所以两个入口不会打架。短语按整串当作一个目标。 */
  function openGenerate() {
    $("genMask").classList.add("show");
    loadQueueForGenerate();
    refreshSenses();
  }

  function setGenMode(mode) {
    const random = mode === "random";
    $("genSpecified").hidden = random;
    $("genRandom").hidden = !random;
    const radio = document.querySelector('input[name="genMode"][value="' +
      (random ? "random" : "specified") + '"]');
    if (radio) radio.checked = true;
  }

  /* 目标输入按「行 / 逗号」分割，不再按空格拆：短语本身带空格，
     按空格拆会把 "put the bread" 变成三个单词。 */
  function targetWords() {
    const raw = $("genTargets").value || "";
    const seen = {};
    return raw.split(/[\n,，;；]+/).map(phraseKey).filter(function (w) {
      if (!w || seen[w]) return false;
      seen[w] = true;
      return true;
    });
  }

  function setTargetWords(list) {
    const seen = {};
    const clean = list.map(phraseKey).filter(function (w) {
      if (!w || seen[w]) return false;
      seen[w] = true;
      return true;
    });
    $("genTargets").value = clean.join("\n");
    renderQueuePicks();
    refreshSenses();
  }

  function toggleTarget(text) {
    const key = phraseKey(text);
    const list = targetWords();
    const at = list.indexOf(key);
    if (at >= 0) list.splice(at, 1); else list.push(key);
    setTargetWords(list);
  }

  async function loadQueueForGenerate() {
    const box = $("genPickList");
    YF.clear(box);
    box.appendChild(YF.el("span", { class: "muted", text: "正在读待学……" }));
    try {
      const data = await YF.api("/api/queue");
      state.queueWords = (data.words || []).slice(0, 40);
      state.queuePhrases = (data.phrases || []).slice(0, 20);
    } catch (err) {
      state.queueWords = [];
      state.queuePhrases = [];
      YF.toast(err.message, true);
    }
    renderQueuePicks();
  }

  function renderQueuePicks() {
    const box = $("genPickList");
    if (!box) return;
    YF.clear(box);
    if (!state.queueWords.length && !state.queuePhrases.length) {
      box.appendChild(YF.el("span", { class: "muted",
        text: "待学还是空的：先去文章里标几个生词，或把短语加入待学。" }));
      return;
    }
    const chosen = new Set(targetWords());
    if (state.queueWords.length) {
      box.appendChild(YF.el("div", { class: "pick-group", text: "单词" }));
      state.queueWords.forEach(function (w) {
        box.appendChild(pickChip(w.lemma, w.zh, chosen.has(w.lemma)));
      });
    }
    if (state.queuePhrases.length) {
      box.appendChild(YF.el("div", { class: "pick-group", text: "短语 / 句子" }));
      state.queuePhrases.forEach(function (p) {
        box.appendChild(pickChip(p.text, p.note, chosen.has(phraseKey(p.text))));
      });
    }
  }

  function pickChip(text, hint, on) {
    const pick = YF.el("button", {
      type: "button", class: "pick" + (on ? " on" : ""), title: hint || text
    });
    pick.appendChild(document.createTextNode(text));
    if (hint) pick.appendChild(YF.el("span", { class: "zh", text: hint }));
    pick.addEventListener("click", function () { toggleTarget(text); });
    return pick;
  }

  let sensesTimer = null;
  function scheduleSenses() {
    clearTimeout(sensesTimer);
    sensesTimer = setTimeout(refreshSenses, 250);
  }

  async function refreshSenses() {
    const box = $("genSensePicker");
    if (!box) return;
    const all = targetWords();
    // 短语没有词表义项可选，只给单词列释义
    const words = all.filter(function (w) { return w.indexOf(" ") < 0; }).slice(0, 12);
    YF.clear(box);
    // 目标词被移除后，它已选的义项也一并丢掉
    Object.keys(state.pickedSenses).forEach(function (word) {
      if (words.indexOf(word) < 0) delete state.pickedSenses[word];
    });
    if (!all.length) {
      box.appendChild(YF.el("div", {
        class: "hint", text: "选了目标词后，这里会列出它在词表里的所有可能含义。"
      }));
      return;
    }
    if (!words.length) {
      box.appendChild(YF.el("div", {
        class: "hint",
        text: "短语目标不用选义项：模型会把短语按原样写进文章，具体意思由上下文决定。"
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
      const mode = (document.querySelector('input[name="genMode"]:checked') || {}).value || "specified";
      const payload = {
        mode: mode,
        length: parseInt($("genLength").value, 10) || 400,
        topic: $("genTopic").value.trim(),
        provider: cfg.provider, model: cfg.model,
        base_url: cfg.base_url, api_key: cfg.api_key
      };
      if (mode === "random") {
        payload.random_words = Math.max(0, parseInt($("genRandomWords").value, 10) || 0);
        payload.random_phrases = Math.max(0, parseInt($("genRandomPhrases").value, 10) || 0);
      } else {
        payload.targets = targetWords();
        payload.senses = Object.assign({}, pickedSenseMap(), parseSenses($("genSenses").value));
      }
      const data = await YF.api("/api/generate", { method: "POST", body: payload });
      const c = data.check || {};
      const details = (c.matches || []).map(function (m) {
        const label = m.mode === "phrase" ? "短语已原样出现"
          : (m.mode === "phrase_wild" ? "框架已匹配（… 处可填任意词）"
            : (m.mode === "exact" || m.mode === "inflection" ? m.surfaces.join(", ")
              : (m.mode === "family" ? "词族提示，未覆盖" : "缺失")));
        return m.target + ": " + label;
      }).join("\n");
      const drawn = data.random_targets || [];
      const drawnText = drawn.length ? "\n本次随机抽到：" + drawn.join("、") : "";
      box.textContent = "检查 " + Math.round((c.strict_hit_rate || 0) * 100) + "% · " +
        (c.word_count || 0) + " 词 · " + data.attempts + " 次尝试" +
        (data.ok_quality ? " · 通过程序检查" : " · 未通过程序检查") + "\n" + details +
        drawnText + "\n" + (c.reasons || []).join("；") +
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
