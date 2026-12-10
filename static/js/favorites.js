/* =========================================================================
   收藏：单词 / 短语 / 句子
   ========================================================================= */
(function () {
  "use strict";

  const YF = window.YF;
  const $ = function (id) { return document.getElementById(id); };
  const KIND_LABELS = { word: "单词", phrase: "短语", sentence: "句子" };
  let items = [];

  async function init() {
    try {
      const data = await YF.api("/api/favorites");
      items = data.favorites || [];
    } catch (err) {
      YF.toast(err.message, true);
      items = [];
    }
    render();
  }

  function render() {
    const box = $("favList");
    YF.clear(box);
    $("favEmpty").hidden = items.length > 0;
    $("favSummary").textContent = items.length ? items.length + " 条" : "";

    items.forEach(function (item) {
      const kind = item.kind || "word";
      const node = YF.el("div", { class: "fav-item" });

      const head = YF.el("div", { class: "head" }, [
        YF.el("div", { class: kind === "word" ? "w" : "w quote",
                       text: item.surface || item.lemma }),
        YF.el("button", { class: "btn sm ghost", text: "删除" })
      ]);
      head.lastChild.addEventListener("click", function () { remove(item); });
      node.appendChild(head);

      if (kind !== "word") {
        node.appendChild(YF.el("div", { class: "kind-line" }, [
          YF.el("span", { class: "kind-tag", text: KIND_LABELS[kind] || "片段" })
        ]));
      }

      // 单词显示词典释义；短语/句子显示收藏时附带的含义或译文
      if (item.zh) node.appendChild(YF.el("div", { class: "src", text: item.zh }));

      // 句子本身就是出处，不再重复一遍
      if (item.sentence && kind !== "sentence") {
        node.appendChild(YF.el("div", { class: "sent", text: item.sentence }));
      }

      const src = [];
      if (item.article_title) src.push("出自《" + item.article_title + "》");
      if (item.created_at) src.push(YF.fmtDate(item.created_at));
      if (src.length) node.appendChild(YF.el("div", { class: "src", text: src.join(" · ") }));

      box.appendChild(node);
    });
  }

  async function remove(item) {
    if (!window.confirm("删除这条收藏？")) return;
    try {
      await YF.api("/api/favorites/remove", {
        method: "POST",
        body: { id: item.id }
      });
      YF.toast("已删除");
      await init();
    } catch (err) {
      YF.toast(err.message, true);
    }
  }

  init();
})();
