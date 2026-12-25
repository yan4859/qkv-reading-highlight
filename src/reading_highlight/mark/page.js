// 閱讀重點標示：閱讀頁。資料在 #rhl-data（每個單位的章內百分位，0～1000，-1＝沒有分數）。
// 同一份程式用在兩個地方：匯出的單一網頁檔，和服務開的閱讀頁（資料裡多一個 app，才有書庫、匯出、切換結果）。
// 方法＝哪幾種訊號、各多少權重，寫在資料的 methods（來源是 strategies.py），這裡不寫死公式。
// 介面文字在 i18n/strings.json，這裡只寫鍵。
// 標示級別在這裡即時算：每段最高 N% 加粗、最低兩級淡化（定義 2-6），滑桿改了就重算。
(function () {
  "use strict";
  const D = JSON.parse(document.getElementById("rhl-data").textContent);
  const DEFAULTS = { method: "attn", level: "phrase", bold: 10, fade: 15, strength: 100, weight: 700,
                     wIcr: 50, cap: 0, merge: 0, size: 19 };
  const SKEY = "rhl-mark-settings-v1";
  const APP = D.app || null, t = I18N.t;
  const PKEY = "rhl-mark-pos-" + (APP ? APP.doc : D.key);
  const LEVELS = ["word", "phrase", "vphrase", "sentence"];
  const LABEL_CLASS = ["u", "u b", "u f1", "u f2"];
  const METHOD = id => D.methods.find(m => m.id === id);
  const levelName = k => t("level." + k), methodName = id => t("method." + id + ".name");
  const unitTitle = x => x === "" ? t("unit.whole") : x === "（開頭）" ? t("unit.front") : x;
  const store = {   // 有些瀏覽器直接打開檔案時不給用 localStorage：記不住設定，但照樣能讀
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* 見上 */ } },
    del(k) { try { localStorage.removeItem(k); } catch (e) { /* 見上 */ } },
  };

  // 位置是以「字」為單位算的（Python）；JavaScript 把罕用字、表情符號算成兩格，要換算
  for (const U of D.units) {
    const full = U.blocks.map(b => b[2]).join("\n");
    if (!/[\ud800-\udbff]/.test(full)) continue;
    const at = [0];
    for (const ch of full) at.push(at[at.length - 1] + ch.length);
    for (const L of Object.values(U.lv)) { L.s = L.s.map(x => at[x]); L.e = L.e.map(x => at[x]); }
  }

  // 設定：服務開的頁面記在文件裡（換裝置也一樣），字級只記在這個瀏覽器；單獨的網頁檔全部記在瀏覽器
  const mine = readJSON(SKEY);
  let S = Object.assign({}, DEFAULTS, APP ? D.settings : Object.assign({}, D.settings, mine));
  S.size = mine.size || DEFAULTS.size;
  // 舊的結果沒有向量片語（10-3）：只列這份資料有的層
  const HAS_LEVEL = k => D.units.length && k in D.units[0].lv;
  if (!HAS_LEVEL(S.level)) S.level = DEFAULTS.level;
  // 9-1：標示開關和閱讀計時。開關不放進 S（「回到預設」不會動到它，epub 指令也不受影響）
  const ONKEY = "rhl-mark-on-v1", TKEY = "rhl-mark-times-v1", CKEY = "rhl-mark-timing-" + D.key;
  let markOn = store.get(ONKEY) !== "0";
  let T = readJSON(CKEY); if (!T.unit && T.unit !== 0) T = null;   // 進行中的計時（重新整理也不會丟）
  if (T) T.startedAt = null;                                         // 重新整理後先暫停，下面再看要不要繼續
  if (!METHOD(S.method)) S.method = "attn";
  const pos = readJSON(PKEY);
  let cur = Math.max(0, D.units.findIndex((u, i) => (u.i || i + 1) === pos.unit));
  if (T && !D.units[T.unit]) T = null;
  let spans = [];       // 目前畫面上的單位：index → span
  let lastLab = null;
  let selected = null;

  function readJSON(k) { try { return JSON.parse(store.get(k) || "{}") || {}; } catch (e) { return {}; } }
  let saving = null;
  function save() {
    store.set(SKEY, JSON.stringify(APP ? { size: S.size } : S)); savePos(0); showCmd();
    if (T && settingsKey() !== T.key) { T.mixed = true; saveT(); }
    if (APP) { clearTimeout(saving); saving = setTimeout(sendSettings, 400); }
  }
  function sendSettings() {
    clearTimeout(saving); saving = null;
    const body = {}; for (const k in DEFAULTS) if (k !== "size") body[k] = S[k];
    return fetch("/api/docs/" + APP.doc, { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ settings: body }) }).catch(() => {});
  }
  addEventListener("pagehide", () => { if (saving) sendSettings(); });
  function savePos(block) { store.set(PKEY, JSON.stringify({ unit: D.units[cur].i || cur + 1, block })); }
  function settingsKey() { return [S.method, S.level, S.bold, S.fade, S.cap, S.wIcr, S.weight, S.strength, S.merge].join("|"); }
  function saveT() { if (T) store.set(CKEY, JSON.stringify(T)); else store.del(CKEY); }
  function esc(s) { return s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  // ---------------------------------------------------------------- 顏色：淡化不低於 WCAG 4.5:1（定義 19）
  const BG = [251, 250, 246], FG = [29, 28, 26];
  function lin(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
  function lum(c) { return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]); }
  function contrast(a, b) { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }
  function mix(a, b, t) { return a.map((v, i) => Math.round(v + (b[i] - v) * t)); }
  function hex(c) { return "#" + c.map(v => v.toString(16).padStart(2, "0")).join(""); }
  // 從字色往背景色走，最淡、仍有 4.5:1 的位置
  const T_LIMIT = (function () {
    let lo = 0, hi = 1;
    for (let k = 0; k < 40; k++) { const m = (lo + hi) / 2; if (contrast(mix(FG, BG, m), BG) >= 4.5) lo = m; else hi = m; }
    while (lo > 0 && contrast(mix(FG, BG, lo), BG) < 4.5) lo -= 0.001;
    return lo;
  })();
  function fadeColors() {
    const t = T_LIMIT * S.strength / 100;
    return { f1: mix(FG, BG, t / 2), f2: mix(FG, BG, t) };
  }

  // ---------------------------------------------------------------- 分數與標示級別
  function roundHalfEven(x) {   // 和 Python 的 round 一樣
    const r = Math.round(x);
    return Math.abs(x % 1) === 0.5 ? (r % 2 === 0 ? r : r - 1) : r;
  }
  function tiebreak(i) { return ((Math.imul(i + 1, 2654435761) >>> 0) / 4294967296); }

  // 方法的權重；有 mix 的（注意力法）由滑桿決定兩種訊號的比例。和 labels.py 的 scores() 一樣
  function weights() {
    const m = METHOD(S.method);
    if (m.mix) { const w = S[m.mix] / 100; return [[m.w[0][0], w], [m.w[1][0], 1 - w]]; }
    return m.w.map(([k, v]) => [k, v / 100]);
  }
  function scores(L) {
    const n = L.s.length, out = new Float64Array(n), ws = weights().map(([k, w]) => [L.p[k], w]);
    for (let i = 0; i < n; i++) {
      let num = 0, den = 0;
      for (const [p, w] of ws) if (p[i] >= 0) { den += w; num += p[i] * w; }
      out[i] = den > 0 ? num / den : -1;
    }
    return out;
  }

  // 短段合併（13-6）：連續的短段湊到至少 size 個單位才算一組。和 labels.py 的 merge_short() 一樣
  function mergeShort(L, sc, size) {
    const count = new Map();
    for (let i = 0; i < L.s.length; i++) if (L.c[i] && sc[i] >= 0) count.set(L.b[i], (count.get(L.b[i]) || 0) + 1);
    const out = new Map();
    let g = 0, got = 0;
    for (const b of [...count.keys()].sort((x, y) => x - y)) {
      out.set(b, g); got += count.get(b);
      if (got >= size) { g++; got = 0; }
    }
    if (got && g) for (const [b, x] of out) out.set(b, Math.min(x, g - 1));
    return out;
  }

  // 2-6：每段最高 bold% 加粗（至少 1 個；上限是 20% 或加粗比例的兩倍，取大的）、
  // 最低 fade% 淡 2、再上去 fade% 淡 1。每句粗體上限（5-2）只用在詞和片語。
  function labels(L, sc) {
    const n = L.s.length, lab = new Int8Array(n);
    const groups = new Map(), merged = S.merge ? mergeShort(L, sc, S.merge) : null;
    for (let i = 0; i < n; i++) {
      if (!L.c[i] || sc[i] < 0) continue;
      const key = merged ? merged.get(L.b[i]) : L.b[i];
      let g = groups.get(key);
      if (!g) { g = []; groups.set(key, g); }
      g.push(i);
    }
    const br = S.bold / 100, fr = S.fade / 100, capRatio = Math.max(0.2, 2 * br);
    const cap = S.level === "sentence" ? 0 : S.cap;
    for (const idx of groups.values()) {
      // 同分：注意力法照位置先後（和 labels.py 一樣）；詞頻、標題字比對同分很多，
      // 用固定的隨機順序，避免粗體都擠在段首（和 DRCD 篩選的做法相同）
      idx.sort(METHOD(S.method).tie === "pos" ? (a, b) => (sc[b] - sc[a]) || (a - b)
                                   : (a, b) => (sc[b] - sc[a]) || (tiebreak(a) - tiebreak(b)));
      const m = idx.length;
      const nb = br <= 0 ? 0 : Math.max(1, Math.min(roundHalfEven(br * m), Math.max(1, Math.floor(capRatio * m))));
      let nf2 = roundHalfEven(fr * m), nf1 = roundHalfEven(fr * m);
      if (nb + nf1 + nf2 > m) {
        nf1 = Math.max(0, Math.min(nf1, m - nb - nf2));
        nf2 = Math.max(0, Math.min(nf2, m - nb - nf1));
      }
      const perSent = new Map();
      let got = 0;
      for (const i of idx) {
        if (got >= nb) break;
        if (cap > 0) {
          const c = perSent.get(L.n[i]) || 0;
          if (c >= cap) continue;
          perSent.set(L.n[i], c + 1);
        }
        lab[i] = 1; got++;
      }
      let k = m - 1, f = 0;
      while (k >= 0 && f < nf2) { const i = idx[k--]; if (lab[i]) continue; lab[i] = 3; f++; }
      f = 0;
      while (k >= 0 && f < nf1) { const i = idx[k--]; if (lab[i]) continue; lab[i] = 2; f++; }
    }
    return lab;
  }

  // ---------------------------------------------------------------- 畫面
  const app = document.getElementById("app");
  document.title = D.book + t("page.title_suffix");
  app.innerHTML = `
    <div class="layout">
      <aside class="side" id="side">
        ${APP ? `<a class="home" id="home" href="/">${t("page.library")}</a>` : ""}
        <div class="book">${esc(D.book)}</div>
        <div class="meta" id="meta"></div>
        <ul class="toc" id="toc"></ul>
      </aside>
      <main>
        <div class="notice" id="notice" role="status" hidden></div>
        <article class="reader" id="reader"></article>
        <div class="nav"><button id="prev"></button><button id="next"></button></div>
      </main>
      <aside class="panel" id="panel"></aside>
    </div>
    <button class="mark-toggle" id="mark-toggle"></button>
    <button class="toggle l" id="tgl-side"></button>
    <button class="toggle r" id="tgl-panel"></button>`;
  const reader = document.getElementById("reader");
  const panel = document.getElementById("panel");

  function renderChrome() {
    document.getElementById("meta").textContent = [D.source, t("page.n_units", { n: D.units.length }), D.generated].join("・");
    document.getElementById("prev").textContent = t("page.prev");
    document.getElementById("next").textContent = t("page.next");
    document.getElementById("mark-toggle").title = t("page.key_h");
    document.getElementById("tgl-side").textContent = t("page.contents");
    document.getElementById("tgl-panel").textContent = t("page.settings");
    const home = document.getElementById("home"); if (home) home.textContent = t("page.library");
  }

  // 一種結果叫什麼：讀者目標、多算的方法；都沒有就是「標準」
  function variantName(v) {
    const p = [];
    if (v.goal) p.push(t("page.goal_name", { goal: v.goal.length > 24 ? v.goal.slice(0, 24) + "…" : v.goal }));
    if (v.refs) p.push(t("page.with_refs"));
    for (const m of v.with) p.push("＋" + methodName(m));
    if (APP && APP.variants.some(o => o.title !== v.title)) p.push(v.title.slice(0, 16));
    if (APP && APP.variants.some(o => o.model !== v.model)) p.push(v.model.split("/").pop());
    return p.length ? p.join("・") : t("page.variant_std");
  }

  function renderPanel() {
    const open = panel.querySelector("details.more"), wasOpen = open && open.open;
    panel.innerHTML = `
      ${APP && APP.variants.length > 1 ? `<h3>${t("page.variant")}</h3>
      <div class="ctl"><select id="variant" aria-label="${t("page.variant")}">${APP.variants.map(v =>
        `<option value="${v.id}" ${v.id === APP.variant ? "selected" : ""}>${esc(variantName(v))}</option>`).join("")}</select></div>` : ""}
      <h3>${t("page.marks")}</h3>
      <div class="seg" data-k="markOn"><button data-v="1" class="${markOn ? "on" : ""}">${t("page.on")}</button><button data-v="0" class="${markOn ? "" : "on"}">${t("page.off")}</button></div>
      <p class="hint">${t("page.marks_hint")}</p>
      <h3>${t("page.method")}</h3>
      <div class="seg" data-k="method">${D.methods.map(x =>
        `<button data-v="${x.id}" class="${x.id === S.method ? "on" : ""}">${methodName(x.id)}</button>`).join("")}</div>
      <p class="hint">${t("method." + S.method + ".desc")}</p>
      <button class="reset" id="compare">${t("cmp.open")}</button>
      <p class="hint">${t("cmp.hint")}</p>
      <h3>${t("page.level")}</h3>
      <div class="seg" data-k="level">${LEVELS.filter(HAS_LEVEL).map(k =>
        `<button data-v="${k}" class="${k === S.level ? "on" : ""}">${levelName(k)}</button>`).join("")}</div>
      ${METHOD(S.method).mix ? slider("wIcr", t("page.weight_icr"), 0, 100, 5, v => t("page.weight_icr_value", { a: v, b: 100 - v })) : ""}
      <h3>${t("page.ratio")}</h3>
      ${slider("bold", t("page.bold"), 0, 30, 1, v => v + "%")}
      ${slider("fade", t("page.fade"), 0, 30, 1, v => v + "%")}
      <div class="ctl"><label for="cap">${t("page.cap")}</label>
        <select id="cap" ${S.level === "sentence" ? "disabled" : ""}>
          ${[0, 1, 2, 3, 4].map(v => `<option value="${v}" ${v === S.cap ? "selected" : ""}>${v ? t("page.cap_n", { n: v }) : t("page.no_limit")}</option>`).join("")}
        </select></div>
      ${slider("merge", t("page.merge"), 0, 30, 5, v => v ? t("page.merge_n", { n: v }) : t("page.merge_off"))}
      <p class="hint">${t("page.merge_hint")}</p>
      <h3>${t("page.style")}</h3>
      ${slider("weight", t("page.weight"), 500, 900, 100, v => String(v))}
      ${slider("strength", t("page.strength"), 0, 100, 5, v => v + "%")}
      <p class="hint" id="contrast">${contrastHint()}</p>
      ${slider("size", t("page.size"), 15, 24, 1, v => v + "px")}
      <button class="reset" id="reset">${t("page.reset")}</button>
      ${APP ? exportHtml() : ""}
      ${D.cmd ? `<h3>${t("page.make_epub")}</h3>
      <button class="reset" id="copy-epub">${t("page.copy_cmd")}</button>
      <code class="cmd" id="epub-cmd"></code>
      <p class="hint">${t("page.cmd_hint")}</p>` : ""}
      <h3>${t("page.speed")}</h3>
      <div id="speed"></div>
      <h3>${t("page.this_unit")}</h3>
      <div class="stats" id="stats"></div>
      <p class="hint">${t("page.click_hint", { level: levelName(S.level) })}</p>
      <h3>${t("page.language")}</h3>
      <div class="seg" data-k="lang">${I18N.langs.map(l =>
        `<button data-v="${l}" lang="${l}" class="${l === I18N.lang ? "on" : ""}">${l === "en" ? "English" : "繁體中文"}</button>`).join("")}</div>`;
    if (wasOpen) panel.querySelector("details.more").open = true;
    panel.querySelectorAll(".seg").forEach(seg => seg.addEventListener("click", e => {
      const b = e.target.closest("button"); if (!b) return;
      const k = seg.dataset.k;
      if (k === "markOn") { setMark(b.dataset.v === "1"); return; }
      if (k === "lang") { I18N.set(b.dataset.v); renderAll(); return; }
      S[k] = b.dataset.v; save();
      if (k === "level") renderUnit(); else apply();
      renderPanel();
    }));
    panel.querySelectorAll("input[type=range]").forEach(r => r.addEventListener("input", () => {
      S[r.dataset.k] = +r.value; save();
      r.closest(".ctl").querySelector("b").textContent = fmt[r.dataset.k](+r.value);
      if (r.dataset.k === "strength") { applyStyle(); document.getElementById("contrast").innerHTML = contrastHint(); }
      else apply();
    }));
    document.getElementById("cap").addEventListener("change", e => { S.cap = +e.target.value; save(); apply(); });
    document.getElementById("reset").addEventListener("click", () => {
      S = Object.assign({}, DEFAULTS); save(); renderUnit(); renderPanel();
    });
    const vs = document.getElementById("variant");
    if (vs) vs.addEventListener("change", () => { location.href = `/read/${APP.doc}/${vs.value}`; });
    const cb = document.getElementById("copy-epub");
    if (cb) cb.addEventListener("click", () => {
      const cmd = epubCmd();
      const done = () => { cb.textContent = t("page.copied"); setTimeout(() => { cb.textContent = t("page.copy_cmd"); }, 1500); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(cmd).then(done, () => fallbackCopy(cmd, done));
      else fallbackCopy(cmd, done);
    });
    document.getElementById("compare").addEventListener("click", () => COMPARE.open(cur));
    if (APP) wireExport();
    applyStyle();
    updateStats();
    showCmd();
    renderSpeed();
  }

  // ---------------------------------------------------------------- 匯出（只有服務開的頁面有）
  function exportHtml() {
    const main = (fmt, to, key) => `<button class="reset" data-fmt="${fmt}" ${to ? `data-to="${to}"` : ""}>${t(key)}</button>`;
    return `<h3>${t("page.export")}</h3>
      ${APP.epub ? main("epub", "", "page.export_epub") : `<p class="hint">${t("page.epub_only")}</p>`}
      ${main("html", "", "page.export_html")}
      ${APP.epub && APP.shelf ? main("epub", "shelf", "page.shelf") : ""}
      ${APP.epub ? `<details class="more"><summary>${t("page.versions")}</summary>
        <div class="checks">${APP.presets.map((p, i) => `<label><input type="checkbox" value="${p}" ${i === 0 ? "checked" : ""}> ${t("preset." + p)}</label>`).join("")}
        <label><input type="checkbox" value="@now"> ${t("page.version_now")}</label></div>
        <button class="reset" data-fmt="epub" data-many="1">${t("page.export_versions")}</button>
        ${APP.shelf ? `<button class="reset" data-fmt="epub" data-many="1" data-to="shelf">${t("page.shelf_versions")}</button>` : ""}
      </details>` : ""}
      <p class="hint" id="export-msg" role="status">${D.units.length < APP.total ? t("page.export_partial", { n: D.units.length, total: APP.total }) : t("page.export_hint")}</p>`;
  }
  function wireExport() {
    panel.querySelectorAll("[data-fmt]").forEach(b => b.addEventListener("click", async () => {
      const msg = document.getElementById("export-msg"), body = { format: b.dataset.fmt, variant: APP.variant };
      const now = { name: t("page.version_now"), settings: currentSettings() };
      if (b.dataset.many) {
        body.versions = [...panel.querySelectorAll(".checks input:checked")].map(x => x.value === "@now" ? now : x.value);
        if (!body.versions.length) { msg.textContent = t("page.pick_version"); return; }
      } else body.versions = [b.dataset.to ? now : { settings: now.settings }];
      if (b.dataset.to) body.shelf = true;
      const btns = [...panel.querySelectorAll("[data-fmt]")];
      btns.forEach(x => { x.disabled = true; }); msg.className = "hint"; msg.textContent = t("page.working");
      try {
        const r = await call(`/api/docs/${APP.doc}/export`, body);
        if (r.url) { const a = document.createElement("a"); a.href = r.url; a.download = r.name; document.body.appendChild(a); a.click(); a.remove(); }
        const missed = r.stats.reduce((n, x) => Math.max(n, x.blocks_unaligned || 0), 0);
        msg.textContent = (r.names ? t("page.on_shelf", { n: r.names.length }) : t("page.exported", { name: r.name })) +
          (missed ? " " + t("page.unaligned", { n: missed }) : "");
      } catch (e) { msg.className = "hint bad"; msg.textContent = e.message; }
      btns.forEach(x => { x.disabled = false; });
    }));
  }
  function currentSettings() { const o = {}; for (const k in DEFAULTS) if (k !== "size") o[k] = S[k]; return o; }
  async function call(url, body) {
    let r;
    try {
      r = await fetch(url, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-RHL-Lang": I18N.lang }, body: JSON.stringify(body) });
    } catch (e) { throw new Error(t("err.offline")); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error ? t("err." + d.error.code, d.error.params) : t("err.internal", { detail: r.status }));
    return d;
  }
  // 還有章節在算：算好就提醒，可以先讀前面的
  async function follow() {
    let rev = 0, boot = "";
    for (;;) {
      try {
        const st = await call(`/api/state?rev=${rev}&boot=${encodeURIComponent(boot)}&wait=${document.hidden ? 25 : 20}`);
        rev = st.rev; boot = st.boot;
        const doc = st.docs.find(d => d.id === APP.doc), box = document.getElementById("notice");
        const v = doc && doc.variants.find(x => x.id === APP.variant);
        const running = st.jobs.find(j => j.doc === APP.doc && j.variant === APP.variant && (j.state === "running" || j.state === "queued"));
        const fresh = v ? v.done - D.units.length : 0;
        box.hidden = !(!doc || fresh > 0 || running);
        const text = !doc ? t("page.deleted") : fresh > 0 ? t("page.new_units", { n: fresh }) : running ? t("page.still_running") : "";
        const html = esc(text) + (doc && fresh > 0 ? ` <button id="reload">${t("page.reload")}</button>` : "");
        if (box.dataset.html !== html) {
          box.dataset.html = html; box.innerHTML = html;
          const b = document.getElementById("reload"); if (b) b.addEventListener("click", () => location.reload());
        }
        if (!doc) return;
      } catch (e) { await new Promise(r => setTimeout(r, 4000)); }
      await new Promise(r => setTimeout(r, 300));
    }
  }

  // 8-2：目前設定 → rhl epub 指令（只寫和預設不同的；labels.py 的 DEFAULTS 要和這裡一樣）
  function epubCmd() {
    const flags = [];
    const opt = (k, flag) => { if (S[k] !== DEFAULTS[k]) flags.push(flag, String(S[k])); };
    opt("method", "--method"); opt("level", "--level");
    if (METHOD(S.method).mix) opt("wIcr", "--w-icr");
    opt("bold", "--bold"); opt("fade", "--fade");
    if (S.level !== "sentence") opt("cap", "--cap");
    opt("weight", "--weight"); opt("strength", "--strength"); opt("merge", "--merge");
    return D.cmd + (flags.length ? " " + flags.join(" ") : "");
  }
  function showCmd() { const el = document.getElementById("epub-cmd"); if (el) el.textContent = epubCmd(); }
  function fallbackCopy(text, done) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { /* 複製不了就讓使用者自己選取下面那行 */ }
    ta.remove();
  }
  function contrastHint() {
    const fc = fadeColors(), sw = c => `<span class="swatch" style="background:${hex(c)}"></span>`;
    return t("page.contrast", { a: contrast(fc.f1, BG).toFixed(1), b: contrast(fc.f2, BG).toFixed(1) })
      .replace("①", sw(fc.f1)).replace("②", sw(fc.f2));
  }
  const fmt = {};
  function slider(k, label, min, max, step, f) {
    fmt[k] = f;
    return `<div class="ctl"><label for="s-${k}">${label} <b>${f(S[k])}</b></label>
      <input type="range" id="s-${k}" data-k="${k}" min="${min}" max="${max}" step="${step}" value="${S[k]}"></div>`;
  }

  function applyStyle() {
    const fc = fadeColors(), st = document.documentElement.style;
    st.setProperty("--f1", hex(fc.f1));
    st.setProperty("--f2", hex(fc.f2));
    st.setProperty("--bw", String(S.weight));
    st.setProperty("--read-size", S.size + "px");
  }

  // ---------------------------------------------------------------- 9-1 標示開關
  function setMark(on) {
    if (on === markOn) return;
    markOn = on; store.set(ONKEY, on ? "1" : "0");
    if (T) { T.mixed = true; saveT(); }
    if (!on) closePop();
    showMark(); renderPanel();
  }
  function showMark() {
    document.body.classList.toggle("rhl-off", !markOn);
    const b = document.getElementById("mark-toggle");
    b.textContent = t(markOn ? "page.marks_on" : "page.marks_off"); b.setAttribute("aria-pressed", String(markOn)); b.classList.toggle("off", !markOn);
  }

  // ---------------------------------------------------------------- 9-1 閱讀計時
  // 只算真正在讀這一章的時間：換到別章、切到別的視窗就暫停。中途切過開關或改過設定的那筆不算進平均。
  const now = () => Date.now();
  function elapsed() { return T ? T.ms + (T.startedAt ? now() - T.startedAt : 0) : 0; }
  // 中文算字數；英文算單字數
  function unitChars(i) {
    const size = s => D.lang === "en" ? (s.match(/[A-Za-z0-9’'-]+/g) || []).length : s.length;
    return D.units[i].blocks.reduce((n, b) => n + (b[3] === "para" ? size(b[2]) : 0), 0);
  }
  function records() { try { return JSON.parse(store.get(TKEY) || "[]"); } catch (e) { return []; } }
  function localTime() {
    const d = new Date(), z = v => String(v).padStart(2, "0");
    return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}`;
  }
  function clock(ms) { const t = Math.round(ms / 1000); return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0"); }
  function syncTimer() {
    if (T) {
      const should = T.unit === cur && !document.hidden;
      if (should && !T.startedAt) T.startedAt = now();
      if (!should && T.startedAt) { T.ms += now() - T.startedAt; T.startedAt = null; }
      saveT();
    }
    drawTimer();
  }
  function timerAction(a) {
    if (a === "start") {
      T = { unit: cur, on: markOn, key: settingsKey(), mixed: false, ms: 0, startedAt: now(), began: localTime() };
    } else if (a === "done" && T) {
      syncTimer();
      if (elapsed() < 30000 && !confirm(t("page.too_short", { time: clock(elapsed()) }))) return;
      const ms = Math.max(elapsed(), 1000), U = D.units[T.unit], chars = unitChars(T.unit);
      const R = records();
      R.push({ t: T.began, book: D.book, unit: unitTitle(U.title), on: T.on, method: S.method, level: S.level, bold: S.bold,
               fade: S.fade, chars, sec: Math.round(ms / 1000), cpm: Math.round(chars / (ms / 60000)), mixed: T.mixed });
      store.set(TKEY, JSON.stringify(R));
      T = null;
    } else if (a === "cancel" || a === "cancel-other") {
      T = null;
    } else if (a === "back" && T) {
      go(T.unit); return;
    }
    saveT(); syncTimer(); renderSpeed();
  }
  function drawTimer() {
    let html;
    if (!T) {
      const R = records().filter(r => !r.mixed), last = R[R.length - 1];
      const tip = t(!last ? "page.tip_first" : last.on ? "page.tip_off" : "page.tip_on");
      html = `<button data-t="start">${t("page.start")}</button><span>${tip}</span>`;
    } else if (T.unit !== cur) {
      html = `<span>${esc(t("page.other_timing", { title: unitTitle(D.units[T.unit].title), time: clock(elapsed()) }))}</span>
        <button data-t="back">${t("page.go_back")}</button><button data-t="cancel-other" class="quiet">${t("page.drop_timing")}</button>`;
    } else {
      html = `<b class="clock">${t(T.startedAt ? "page.timing" : "page.paused")} ${clock(elapsed())}</b>
        <span>${t(T.on ? "page.marks_on" : "page.marks_off")}${T.mixed ? t("page.mixed") : ""}</span>
        <button data-t="done">${t("page.done")}</button><button data-t="cancel" class="quiet">${t("page.cancel")}</button>`;
    }
    const top = document.getElementById("timer-top"), end = document.getElementById("timer-end");
    if (top) top.innerHTML = html;
    if (end) end.innerHTML = T && T.unit === cur ? `<button data-t="done">${t("page.done")}</button><span>${clock(elapsed())}</span>` : "";
  }
  setInterval(() => { if (T && T.startedAt) drawTimer(); }, 1000);

  function renderSpeed() {
    const box = document.getElementById("speed"); if (!box) return;
    const R = records(), ok = R.filter(r => !r.mixed);
    const avg = on => { const a = ok.filter(r => r.on === on); return a.length ? Math.round(a.reduce((n, r) => n + r.cpm, 0) / a.length) : null; };
    const a1 = avg(true), a0 = avg(false);
    const n1 = ok.filter(r => r.on).length, n0 = ok.filter(r => !r.on).length;
    const diff = a1 && a0 ? t(a1 >= a0 ? "page.faster" : "page.slower", { p: Math.abs(Math.round((a1 / a0 - 1) * 100)) }) : "";
    const per = D.lang === "en" ? "page.wpm" : "page.cpm", rate = v => v ? I18N.num(v) : "—";
    const rows = R.map((r, i) => [r, i]).reverse().slice(0, 12).map(([r, i]) =>
      `<tr class="${r.mixed ? "mixed" : ""}"><td>${esc(r.unit.slice(0, 10))}</td><td>${t(r.on ? "page.on" : "page.off")}</td>
        <td>${clock(r.sec * 1000)}</td><td>${I18N.num(r.cpm)}</td><td><button data-del="${i}" title="${t("page.delete_row")}" aria-label="${t("page.delete_row")}">×</button></td></tr>`).join("");
    box.innerHTML = `<div class="stats">${t("page.avg_on", { n: n1, v: rate(a1) })} ${t(per)}<br>
        ${t("page.avg_off", { n: n0, v: rate(a0) })} ${t(per)}${diff}</div>
      <p class="hint">${t("page.speed_hint")}</p>
      ${R.length ? `<table class="times"><tr><th>${t("page.unit")}</th><th>${t("page.marks")}</th><th>${t("page.time")}</th><th>${t(per)}</th><th></th></tr>${rows}</table>
      <div class="speed-btns"><button id="speed-csv">${t("page.csv")}</button><button id="speed-clear" class="quiet">${t("page.clear")}</button></div>` : ""}`;
  }
  function exportCsv() {
    const R = records();
    const head = t("page.csv_head").split("|");
    const q = v => `"${String(v).replace(/"/g, '""')}"`;
    const lines = [head.join(",")].concat(R.map(r => [r.t, r.book, r.unit, t(r.on ? "page.on" : "page.off"), r.method, r.level, r.bold, r.fade,
      r.chars, r.sec, r.cpm, r.mixed ? "✓" : ""].map(q).join(",")));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv" }));
    a.download = t("page.csv_name"); a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  function renderToc() {
    const toc = document.getElementById("toc");
    const item = (u, i) => {
      let sub = "";
      if (i === cur) {
        const hs = u.blocks.map((b, j) => [b, j]).filter(([b]) => b[3] === "heading");
        if (hs.length > 1) sub = `<ul class="sub">${hs.slice(1).map(([b, j]) =>
          `<li><a href="#h-${j}" data-h="${j}">${esc(b[2])}</a></li>`).join("")}</ul>`;
      }
      return `<li><a href="#" data-u="${i}" class="${i === cur ? "on" : ""}" ${i === cur ? 'aria-current="true"' : ""}>${esc(unitTitle(u.title))}</a>${sub}</li>`;
    };
    if (!APP) { toc.innerHTML = D.units.map(item).join(""); return; }
    const at = new Map(D.units.map((u, i) => [u.i, i]));       // 還沒處理的章也列出來，灰色，點了回文件頁加選
    toc.innerHTML = APP.toc.map(x => at.has(x.i) ? item(D.units[at.get(x.i)], at.get(x.i))
      : `<li><a class="todo" href="/#/doc/${APP.doc}" title="${t("page.not_done")}">${esc(unitTitle(x.title))}</a></li>`).join("");
  }
  document.getElementById("toc").addEventListener("click", e => {
    const a = e.target.closest("a"); if (!a) return;
    if (a.classList.contains("todo")) return;
    if (a.dataset.u !== undefined) { e.preventDefault(); go(+a.dataset.u); }
    else if (a.dataset.h !== undefined) {
      e.preventDefault();
      const h = document.getElementById("h-" + a.dataset.h);
      if (h) h.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    if (window.innerWidth <= 1100) document.getElementById("side").classList.remove("open");
  });

  function go(i) {
    cur = Math.max(0, Math.min(i, D.units.length - 1)); save();
    renderUnit(); renderToc(); window.scrollTo(0, 0);
  }

  // 一段文字包上單位的 span；attr(i) 給每個 span 的屬性
  function paraHtml(text, L, idx, base, attr) {
    let last = 0, html = "";
    for (const i of (idx || []).slice().sort((x, y) => L.s[x] - L.s[y])) {
      const a = L.s[i] - base, e = L.e[i] - base;
      if (a < last) continue;
      html += esc(text.slice(last, a)) + `<span ${attr(i)}>${esc(text.slice(a, e))}</span>`;
      last = e;
    }
    return html + esc(text.slice(last));
  }

  // 盲比（compare.js）：用預設值加上指定的方法或單位算標示，不動讀者目前的設定
  const COMPARE = rhlCompare({ D, t, esc, store, methodName, levelName, hasLevel: HAS_LEVEL,
    labelsWith(u, o) {
      const keep = S; S = Object.assign({}, DEFAULTS, o);
      try { const L = D.units[u].lv[S.level]; return labels(L, scores(L)); } finally { S = keep; }
    },
    spansHtml(U, L, j, base, lab) {
      const idx = []; for (let i = 0; i < L.s.length; i++) if (L.b[i] === j) idx.push(i);
      return paraHtml(U.blocks[j][2], L, idx, base, i => `class="${LABEL_CLASS[lab(i)]}"`);
    } });

  function renderUnit() {
    closePop();
    const U = D.units[cur], L = U.lv[S.level];
    const off = []; let pos = 0;
    U.blocks.forEach(b => { off.push(pos); pos += b[2].length + 1; });
    const per = new Map();
    for (let i = 0; i < L.s.length; i++) {
      let a = per.get(L.b[i]); if (!a) { a = []; per.set(L.b[i], a); }
      a.push(i);
    }
    const parts = [`<h1>${esc(unitTitle(U.title))}</h1>`, `<div class="anc">${esc([D.book, ...U.anc].join(" › "))}</div>`,
                   D.goal ? `<div class="goal">${esc(t("page.goal", { goal: D.goal }))}</div>` : "",
                   `<div class="timer" id="timer-top"></div>`];
    U.blocks.forEach((b, j) => {
      const [kind, level, text, skind] = b;
      if (skind === "heading") {
        if (j === 0 && text === U.title) return;   // 章名已經在最上面
        const h = Math.min(2 + Math.max(0, level - 1), 5);
        parts.push(`<h${h} id="h-${j}">${esc(text)}</h${h}>`);
      } else if (skind === "para") {
        const html = paraHtml(text, L, per.get(j), off[j], i => `class="u" data-i="${i}"`);
        const tag = kind !== skind ? ` <small class="was">${t(kind === "reference" ? "page.was_reference" : "page.was_note")}</small>` : "";
        parts.push(`<p id="p-${j}">${html}${tag}</p>`);
      } else if (kind === "code") {
        parts.push(`<pre class="code">${esc(text)}</pre>`);
      } else {
        parts.push(`<p class="note" data-kind="${t(kind === "reference" ? "page.reference" : "page.note")}">${esc(text)}</p>`);
      }
    });
    parts.push(`<div class="timer end" id="timer-end"></div>`);
    reader.innerHTML = parts.join("");
    spans = [];
    reader.querySelectorAll(".u").forEach(s => { spans[+s.dataset.i] = s; });
    document.getElementById("prev").disabled = cur === 0;
    document.getElementById("next").disabled = cur === D.units.length - 1;
    apply();
    syncTimer();
  }

  function apply() {
    const L = D.units[cur].lv[S.level];
    const sc = scores(L);
    const lab = labels(L, sc);
    lastLab = { lab, sc };
    for (let i = 0; i < spans.length; i++) {
      const s = spans[i];
      if (s) s.className = LABEL_CLASS[lab[i]] + (selected === i ? " sel" : "");
    }
    applyStyle();
    updateStats();
  }

  function updateStats() {
    const box = document.getElementById("stats");
    if (!box || !lastLab) return;
    const L = D.units[cur].lv[S.level], U = D.units[cur];
    const cnt = [0, 0, 0, 0]; let content = 0;
    for (let i = 0; i < L.s.length; i++) { if (L.c[i]) { content++; cnt[lastLab.lab[i]]++; } }
    const pct = v => content ? (100 * v / content).toFixed(1) + "%" : "—";
    box.innerHTML = `${t("page.stats_n", { n: content, level: levelName(S.level) })}<br>
      ${t("page.stats_marks", { b: cnt[1], bp: pct(cnt[1]), f: cnt[2], fp: pct(cnt[2]), g: cnt[3], gp: pct(cnt[3]) })}<br>
      <span style="color:var(--muted)">${t("page.stats_tokens", { n: U.tokens || 0 })}${U.groups > 1 ? t("page.stats_groups", { n: U.groups }) : ""}</span>`;
  }

  // ---------------------------------------------------------------- 點一個單位看分數
  let pop = null;
  function closePop() {
    if (pop) { pop.remove(); pop = null; }
    if (selected !== null && spans[selected]) spans[selected].classList.remove("sel");
    selected = null;
  }
  reader.addEventListener("click", e => {
    const tb = e.target.closest("[data-t]");
    if (tb) { timerAction(tb.dataset.t); return; }
    const s = e.target.closest(".u"); if (!s || !markOn) { closePop(); return; }
    e.stopPropagation();
    const i = +s.dataset.i;
    closePop();
    selected = i; s.classList.add("sel");
    const L = D.units[cur].lv[S.level];
    const top = p => p < 0 ? "—" : t("page.top", { p: Math.max(1, Math.round(100 - p / 10)) });
    const rows = D.signals.map(k => {
      const p = L.p[k][i];
      return `<tr><td>${t("signal." + k)}<div class="bar"><i style="width:${p < 0 ? 0 : p / 10}%"></i></div></td><td>${top(p)}</td></tr>`;
    }).join("");
    const sc = lastLab.sc[i], lab = lastLab.lab[i];
    const state = t(!L.c[i] ? "page.st_none" : sc < 0 ? "page.st_noscore" : ["page.st_plain", "page.st_bold", "page.st_fade1", "page.st_fade2"][lab]);
    pop = document.createElement("div");
    pop.className = "pop";
    pop.innerHTML = `<div class="t">${esc(s.textContent)}</div>
      <div><span class="lab">${state}</span>　${methodName(S.method)}：${sc < 0 ? "—" : top(sc)}</div>
      <table>${rows}</table>
      <p class="hint">${t("page.top_hint", { level: levelName(S.level) })}</p>`;
    document.body.appendChild(pop);
    const r = s.getBoundingClientRect();
    const x = Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - 300);
    pop.style.left = Math.max(8, x) + "px";
    pop.style.top = (window.scrollY + r.bottom + 8) + "px";
  });
  document.addEventListener("click", e => { if (pop && !pop.contains(e.target)) closePop(); });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") closePop();
    const tag = (e.target.tagName || "").toLowerCase();
    if ((e.key === "h" || e.key === "H") && !e.metaKey && !e.ctrlKey && !e.altKey && tag !== "input" && tag !== "select" && tag !== "textarea") setMark(!markOn);
  });
  document.getElementById("mark-toggle").addEventListener("click", () => setMark(!markOn));
  document.addEventListener("visibilitychange", syncTimer);
  panel.addEventListener("click", e => {
    const d = e.target.closest("[data-del]");
    if (d) { const R = records(); R.splice(+d.dataset.del, 1); store.set(TKEY, JSON.stringify(R)); renderSpeed(); return; }
    if (e.target.id === "speed-csv") exportCsv();
    if (e.target.id === "speed-clear" && confirm(t("page.clear_confirm"))) { store.del(TKEY); renderSpeed(); }
  });

  document.getElementById("prev").addEventListener("click", () => go(cur - 1));
  document.getElementById("next").addEventListener("click", () => go(cur + 1));
  document.getElementById("tgl-side").addEventListener("click", () => document.getElementById("side").classList.toggle("open"));
  document.getElementById("tgl-panel").addEventListener("click", () => panel.classList.toggle("open"));

  // 捲到哪裡：記最上面那一段，下次打開回到同一段
  let scrolling = null;
  addEventListener("scroll", () => {
    clearTimeout(scrolling);
    scrolling = setTimeout(() => {
      const p = [...reader.querySelectorAll("p[id]")].find(x => x.getBoundingClientRect().bottom > 80);
      savePos(p && window.scrollY > 200 ? +p.id.slice(2) : 0);
    }, 300);
  }, { passive: true });

  function renderAll() { renderChrome(); showMark(); renderToc(); renderPanel(); renderUnit(); }
  renderAll();
  if (pos.block) { const p = document.getElementById("p-" + pos.block); if (p) p.scrollIntoView({ block: "start" }); }
  if (APP) follow();
  window.RHL = { settings: () => Object.assign({}, S), setForTest: s => { S = Object.assign({}, S, s); }, labels: i => { const L = D.units[i].lv[S.level]; return Array.from(labels(L, scores(L))); }, data: D, compare: COMPARE };   // 測試用
})();
