// 盲比：同一段文字用兩種標法並排，不寫是哪一種，讀者選哪邊比較好讀。
// 目的是讓公開版的使用者幫忙回答「哪個方法好」。票只存在這個瀏覽器；要回報時開一張填好的 GitHub 回報單，
// 內容只有票數、語言、模型，沒有書名和內文，而且要讀者自己在 GitHub 上按送出。程式不會自己連出去。
// 兩邊除了要比的那一項，其他設定全部用預設值，粗體和淡化的比例才會一樣多。
function rhlCompare(api) {
  "use strict";
  const { D, t, esc, store, labelsWith, spansHtml, methodName, levelName, hasLevel } = api;
  const KEY = "rhl-compare-v1", REPO = "https://github.com/yan4859/qkv-reading-highlight";
  const GROUP = [D.lang || "zh-hant", D.model || "?"].join("|");          // 語言和模型不同，票分開算
  const [MIN, MAX] = D.lang === "en" ? [500, 1100] : [180, 420];          // 一次比多長的文字（字元）

  // 要比的組合：方法兩兩比（單位都用片語），單位兩兩比（方法都用預設的注意力法）
  function pairs() {
    const out = [], two = (kind, ids) => ids.forEach((a, i) => ids.slice(i + 1).forEach(b => out.push({ kind, a, b })));
    two("method", D.methods.map(m => m.id).filter(id => id !== "titlechar"));     // 標題字比對大多同分，比不出東西
    if (D.methods.some(m => m.id === "attn")) two("level", ["phrase", "vphrase", "sentence"].filter(hasLevel));
    return out;
  }
  const PAIRS = pairs(), idOf = p => `${p.kind}:${p.a}:${p.b}`;
  const nameOf = (kind, id) => kind === "method" ? methodName(id) : t("cmp.by_level", { level: levelName(id) });
  const settingsOf = (kind, id) => kind === "method" ? { method: id, level: "phrase" } : { method: "attn", level: id };

  // 票：{ 語言|模型: { "method:attn:freq": [a 贏, 差不多, b 贏] } }
  function all() { try { return JSON.parse(store.get(KEY) || "{}") || {}; } catch (e) { return {}; } }
  function votes() { return all()[GROUP] || {}; }
  function add(id, k) {
    const A = all(), V = A[GROUP] || (A[GROUP] = {}), v = V[id] || (V[id] = [0, 0, 0]);
    v[k]++; store.set(KEY, JSON.stringify(A));
  }
  const count = v => v ? v[0] + v[1] + v[2] : 0;
  const total = () => Object.values(votes()).reduce((n, v) => n + count(v), 0);

  // 找一段兩種標法看得出差別的文字：從隨機的段落開始，湊到夠長為止
  function passage(p, cur) {
    const A = settingsOf(p.kind, p.a), B = settingsOf(p.kind, p.b);
    const order = [cur, ...D.units.map((_, i) => i).filter(i => i !== cur).sort(() => Math.random() - 0.5).slice(0, 5)];
    for (const u of order) {
      const U = D.units[u], la = labelsWith(u, A), lb = labelsWith(u, B), LA = U.lv[A.level], LB = U.lv[B.level];
      const off = []; let n = 0;
      U.blocks.forEach(b => { off.push(n); n += b[2].length + 1; });
      const mark = (L, lab) => { const m = new Int8Array(n); lab.forEach((x, i) => { if (x) m.fill(x, L.s[i], L.e[i]); }); return m; };
      const ma = mark(LA, la), mb = mark(LB, lb);
      const paras = U.blocks.map((_, j) => j).filter(j => U.blocks[j][3] === "para");
      for (const at of paras.map((_, i) => i).sort(() => Math.random() - 0.5).slice(0, 40)) {
        const js = []; let len = 0;
        for (let k = at; k < paras.length && len < MIN; k++) {
          if (js.length && (paras[k] !== paras[k - 1] + 1 || len + U.blocks[paras[k]][2].length > MAX)) break;
          js.push(paras[k]); len += U.blocks[paras[k]][2].length;
        }
        let diff = 0;
        for (const j of js) for (let c = off[j]; c < off[j] + U.blocks[j][2].length; c++) if ((ma[c] === 1) !== (mb[c] === 1)) diff++;
        if (len < Math.min(MIN, 60) || diff < 4) continue;
        const html = (L, lab) => js.map(j => `<p>${spansHtml(U, L, j, off[j], i => lab[i])}</p>`).join("");
        return { a: html(LA, la), b: html(LB, lb) };
      }
    }
    return null;
  }

  // 下一題：先出票最少的組合，每一種都比得到
  function next(cur) {
    const V = votes();
    const order = PAIRS.map(p => [count(V[idOf(p)]) + Math.random() * 0.9, p]).sort((x, y) => x[0] - y[0]).map(x => x[1]);
    for (const p of order) {
      const s = passage(p, cur);
      if (s) return Object.assign({ p, flip: Math.random() < 0.5 }, s);
    }
    return null;
  }

  // 回報單的內容：人看得懂，scripts/tally_reports.py 也讀得懂
  function reportText() {
    const V = votes(), lines = [`rhl-compare v1 | lang=${D.lang || "zh-hant"} | model=${D.model || "?"}`];
    for (const p of PAIRS) { const v = V[idOf(p)]; if (count(v)) lines.push(`${p.kind} ${p.a} vs ${p.b}: ${v[0]} / ${v[1]} / ${v[2]}`); }
    return lines.join("\n");
  }
  function reportUrl() {
    return `${REPO}/issues/new?template=method.yml&title=${encodeURIComponent("[compare] " + total() + " votes")}&results=${encodeURIComponent(reportText())}`;
  }

  let dlg = null, q = null, unit = 0, showing = false;
  function draw() {
    const n = total(), head = `<div class="cmp-head"><b>${t("cmp.title")}</b><span>${t("cmp.count", { n })}</span>
      <button class="quiet" data-c="close">${t("cmp.close")}</button></div>`;
    if (showing) {
      const V = votes(), rows = PAIRS.filter(p => count(V[idOf(p)])).map(p => {
        const v = V[idOf(p)];
        return `<tr><td>${esc(nameOf(p.kind, p.a))}</td><td class="n">${v[0]}</td><td class="n">${v[1]}</td><td class="n">${v[2]}</td><td>${esc(nameOf(p.kind, p.b))}</td></tr>`;
      }).join("");
      dlg.innerHTML = head + `<table class="cmp-table"><tr><th></th><th class="n">${t("cmp.wins_left")}</th><th class="n">${t("cmp.same")}</th><th class="n">${t("cmp.wins_right")}</th><th></th></tr>${rows}</table>
        <p>${t("cmp.report_hint")}</p><pre class="cmp-report">${esc(reportText())}</pre>
        <div class="cmp-btns"><a class="go" id="cmp-send" href="${esc(reportUrl())}" target="_blank" rel="noopener noreferrer">${t("cmp.send")}</a>
        <button data-c="more">${t("cmp.more")}</button><button class="quiet" data-c="clear">${t("cmp.clear")}</button></div>`;
      return;
    }
    if (!q) { dlg.innerHTML = head + `<p>${t("cmp.none")}</p>`; return; }
    const [x, y] = q.flip ? [q.b, q.a] : [q.a, q.b];
    dlg.innerHTML = head + `<p class="cmp-ask">${t("cmp.ask")}</p>
      <div class="cmp-two"><section><h4>A</h4>${x}</section><section><h4>B</h4>${y}</section></div>
      <div class="cmp-btns"><button class="go" data-v="x">${t("cmp.a")}</button><button data-v="same">${t("cmp.same")}</button><button class="go" data-v="y">${t("cmp.b")}</button>
      <button class="quiet" data-c="skip">${t("cmp.skip")}</button>${n ? `<button class="quiet" data-c="result">${t("cmp.result")}</button>` : ""}</div>`;
    dlg.scrollTop = 0;
  }
  function open(cur) {
    unit = cur; showing = false;
    if (!dlg) {
      dlg = document.createElement("dialog"); dlg.className = "cmp";
      document.body.appendChild(dlg);
      dlg.addEventListener("click", e => {
        const b = e.target.closest("button"); if (!b) return;
        if (b.dataset.v) {
          const k = b.dataset.v === "same" ? 1 : (b.dataset.v === "x") !== q.flip ? 0 : 2;
          add(idOf(q.p), k); q = next(unit);
        } else if (b.dataset.c === "close") { dlg.close(); return; }
        else if (b.dataset.c === "skip") q = next(unit);
        else if (b.dataset.c === "result") showing = true;
        else if (b.dataset.c === "more") { showing = false; q = next(unit); }
        else if (b.dataset.c === "clear") {
          if (!confirm(t("cmp.clear_confirm"))) return;
          const A = all(); delete A[GROUP]; store.set(KEY, JSON.stringify(A)); showing = false; q = next(unit);
        }
        draw();
      });
    }
    q = next(cur); draw();
    if (!dlg.open) dlg.showModal();
  }
  return { open, pairs: PAIRS, current: () => q, report: reportText, url: reportUrl, votes };
}
