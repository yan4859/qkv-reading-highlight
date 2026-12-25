// 書庫頁：丟檔案 → 選章節 → 看進度 → 打開閱讀頁。介面文字在 i18n/strings.json。
(function () {
  "use strict";
  const t = I18N.t, app = document.getElementById("app"), $ = (s, r) => (r || document).querySelector(s);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const unitTitle = x => x === "" ? t("unit.whole") : x === "（開頭）" ? t("unit.front") : x;
  const ACTIVE = j => j.state === "queued" || j.state === "running";
  let st = null, offline = false, uploads = [], notes = [], view = { name: "" }, form = null;

  class ApiError extends Error { constructor(e) { super(e.code); this.e = e; } }
  const errText = e => I18N.has("err." + e.code) ? t("err." + e.code, e.params) : e.message || t("err.internal", { detail: e.code });
  async function call(url, body, method) {
    const o = { method: method || (body === undefined ? "GET" : "POST"), headers: { "X-RHL-Lang": I18N.lang } };
    if (body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(body); }
    let r;
    try { r = await fetch(url, o); } catch (e) { throw new ApiError({ code: "offline" }); }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new ApiError(d.error || { code: "internal", params: { detail: String(r.status) } });
    return d;
  }
  const note = e => { notes.push(e.e || { code: "internal", params: { detail: String(e) } }); drawNotes(); };
  const size = n => n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(n / 1e6)) + " MB";
  const eta = s => s >= 90 ? t("app.eta_min", { n: Math.round(s / 60) }) : t("app.eta_soon");
  const day = s => new Date(s).toLocaleDateString(I18N.lang === "en" ? "en-US" : "zh-TW", { month: "short", day: "numeric" });

  // ---------------------------------------------------------------- 狀態：有變化伺服器才回，所以幾乎是即時的
  async function follow() {
    for (;;) {
      try {
        const q = st ? `?rev=${st.rev}&boot=${encodeURIComponent(st.boot)}&wait=20` : "";
        const next = await call("/api/state" + q);
        const was = offline; offline = false;
        if (!st || next.rev !== st.rev || next.boot !== st.boot || was) { st = next; update(); }
        else st = next;
      } catch (e) {
        if (!offline) { offline = true; update(); }
        await new Promise(r => setTimeout(r, 2500));
      }
      await new Promise(r => setTimeout(r, 120));
    }
  }
  async function refresh() { try { st = await call("/api/state"); offline = false; } catch (e) { offline = true; } update(); }

  // ---------------------------------------------------------------- 外框
  function frame(body) {
    document.documentElement.lang = I18N.lang;
    document.title = t("app.name");
    app.innerHTML = `<header><h1><a href="#/">${t("app.name")}</a></h1>
      <a class="nav" href="#/setup">${t("app.model")}</a>
      <button class="lang" id="lang" lang="${I18N.lang === "en" ? "zh-Hant" : "en"}">${I18N.lang === "en" ? "繁體中文" : "English"}</button></header>
      <div id="alerts"></div><div id="notes" aria-live="polite"></div><div id="body">${body}</div>`;
    $("#lang").onclick = () => { I18N.set(I18N.lang === "en" ? "zh-Hant" : "en"); route(true); };
    drawAlerts(); drawNotes();
  }
  function drawAlerts() {
    const out = [];
    if (offline) out.push(`<div class="banner" role="alert">${t("err.offline")}</div>`);
    else if (st && !st.storage.ok) out.push(`<div class="banner" role="alert">${esc(t("err.storage_missing", { path: st.storage.path }))}</div>`);
    else if (st && !st.setup.ready && view.name !== "setup") {
      const k = st.setup.task;
      out.push(`<div class="banner info">${k && k.state === "running" ? t("app.setup_running", { p: Math.floor(100 * k.done / k.total) }) : t("app.setup_needed")}
        <div class="row"><a class="btn" href="#/setup">${t("app.setup_open")}</a></div></div>`);
    }
    set($("#alerts"), out.join(""));
  }
  function drawNotes() {
    const box = $("#notes"); if (!box) return;
    set(box, uploads.map(u => `<div class="job"><div class="line"><span>${esc(t(u.p < 1 ? "app.uploading" : "app.checking", { name: u.name }))}</span></div>
        <div class="bar"><i style="width:${Math.round(u.p * 100)}%"></i></div></div>`).join("") +
      notes.map((e, i) => `<div class="banner" role="alert">${e.file ? `<b>${esc(e.file)}</b><br>` : ""}${esc(errText(e))}
        <div class="row"><button class="btn quiet" data-note="${i}">${t("app.dismiss")}</button></div></div>`).join(""));
  }
  function set(el, html) { if (el && el.dataset.html !== html) { el.dataset.html = html; el.innerHTML = html; } }

  // ---------------------------------------------------------------- 首頁
  function home() {
    frame(`<div class="drop" id="drop"><p class="big">${t("app.drop")}</p><p class="muted">${t("app.formats")}</p>
      <div class="row"><button class="btn main" id="pick">${t("app.choose")}</button><button class="btn" id="paste">${t("app.paste")}</button></div>
      <input type="file" id="file" multiple hidden accept=".epub,.docx,.txt,.md,.markdown"></div>
      <div id="list"></div>`);
    $("#pick").onclick = () => $("#file").click();
    $("#file").onchange = e => { upload([...e.target.files]); e.target.value = ""; };
    $("#paste").onclick = pasteDialog;
    drawList();
  }
  function jobsOf(id) { return st.jobs.filter(j => j.doc === id && j.state !== "done" && j.state !== "canceled"); }
  function drawList() {
    if (!st) { set($("#list"), `<p class="muted">${t("app.loading")}</p>`); return; }
    if (!st.docs.length) { set($("#list"), `<h2>${t("app.empty_title")}</h2><p class="muted">${t("app.empty")}</p>`); return; }
    set($("#list"), `<h2>${t("app.library")}</h2><ul class="docs">${st.docs.map(d => {
      const done = Math.max(0, ...d.variants.map(v => v.done)), jobs = jobsOf(d.id);
      const facts = [d.format === "epub" || d.format === "docx" ? d.format : d.format.toUpperCase(), t("app.n_chapters", { n: d.units }), day(d.added)];
      if (done) facts.splice(2, 0, done === d.units ? t("app.all_done") : t("app.some_done", { n: done }));
      return `<li><div><a class="t" href="${done ? `/read/${d.id}` : `#/doc/${d.id}`}">${esc(d.title)}</a><div class="muted">${facts.map(esc).join("・")}</div></div>
        <div class="acts">${done ? `<a class="btn main" href="/read/${d.id}">${t("app.read")}</a>` : ""}
          <a class="btn ${done || jobs.some(ACTIVE) ? "" : "main"}" href="#/doc/${d.id}">${t(done === d.units ? "app.options" : done ? "app.manage" : "app.set_up")}</a>
          <button class="btn quiet" data-del="${d.id}" aria-label="${esc(t("app.delete_named", { title: d.title }))}">${t("app.delete")}</button></div>
        ${jobs.map(jobHtml).join("")}</li>`;
    }).join("")}</ul>`);
  }
  function jobHtml(j) {
    if (j.state === "failed") return `<div class="job failed"><div class="line"><span role="alert">${esc(errText(j.error))}</span>
      <button class="btn" data-job="${j.id}" data-act="retry">${t("app.retry")}</button>
      <button class="btn quiet" data-job="${j.id}" data-act="dismiss">${t("app.dismiss")}</button></div></div>`;
    if (j.state === "queued") {
      const ahead = st.jobs.filter(x => ACTIVE(x) && x.id !== j.id && (x.state === "running" || x.seq < j.seq)).length;
      return `<div class="job"><div class="line"><span>${ahead ? t("app.queued", { n: ahead }) : t("app.starting")}</span>
        <button class="btn quiet" data-job="${j.id}" data-act="cancel">${t("app.cancel")}</button></div></div>`;
    }
    const p = j.progress || { phase: "start", done: 0, total: j.units.length };
    // 斷詞算兩成、讀文章算八成（實測大約是這個比例）
    const f = p.total ? p.done / p.total : 0, w = p.phase === "nlp" ? f * 0.2 : p.phase === "start" || p.phase === "waiting" ? 0.01 : p.phase === "model" ? 0.2 + f * 0.8 : 1;
    const text = j.canceling ? t("app.canceling") : t("phase." + p.phase, { done: p.done, total: p.total, item: unitTitle(p.item || "") }) +
      (p.eta && !j.canceling ? "・" + eta(p.eta) : "");
    return `<div class="job"><div class="line"><span>${esc(text)}</span>
      ${j.canceling ? "" : `<button class="btn quiet" data-job="${j.id}" data-act="cancel">${t("app.cancel")}</button>`}</div>
      <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(w * 100)}"><i style="width:${(w * 100).toFixed(1)}%"></i></div></div>`;
  }

  // ---------------------------------------------------------------- 加入文件
  function send(file) {
    return new Promise((ok, no) => {
      const x = new XMLHttpRequest(), u = { name: file.name, p: 0 };
      uploads.push(u); drawNotes();
      const end = f => { uploads = uploads.filter(y => y !== u); drawNotes(); f(); };
      x.open("POST", "/api/docs?name=" + encodeURIComponent(file.name));
      x.setRequestHeader("Content-Type", "application/octet-stream"); x.setRequestHeader("X-RHL-Lang", I18N.lang);
      x.upload.onprogress = e => { if (e.lengthComputable) { u.p = e.loaded / e.total; drawNotes(); } };
      x.onload = () => end(() => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { /* 下面處理 */ }
        d.doc ? ok(d) : no(new ApiError(d.error || { code: "internal", params: { detail: String(x.status) } })); });
      x.onerror = () => end(() => no(new ApiError({ code: "upload_cut" })));
      x.send(file);
    });
  }
  async function upload(files) {
    let last = null; notes = [];
    for (const f of files) {
      if (st && f.size > st.features.max_mb * 2 ** 20) { note(new ApiError({ code: "too_big", params: { mb: st.features.max_mb }, file: f.name })); continue; }
      try { last = (await send(f)).doc; } catch (e) { e.e = Object.assign({}, e.e, { file: f.name }); note(e); }
    }
    await refresh();
    if (last && files.length === 1) location.hash = "#/doc/" + last.id;
  }
  function pasteDialog() {
    const d = dialog(`<h2>${t("app.paste_title")}</h2>
      <label class="f" for="p-title">${t("app.title_label")}</label><input id="p-title" maxlength="200" autocomplete="off">
      <p class="muted" style="margin:4px 0 0">${t("app.title_why")}</p>
      <label class="f" for="p-text">${t("app.text_label")}</label><textarea id="p-text"></textarea>
      <p class="bad" id="p-err" role="alert"></p>
      <div class="row"><button class="btn quiet" data-close>${t("app.cancel")}</button><button class="btn main" id="p-ok">${t("app.add")}</button></div>`);
    $("#p-ok", d).onclick = async () => {
      const b = $("#p-ok", d); b.disabled = true;
      try {
        const r = await call("/api/text", { title: $("#p-title", d).value, text: $("#p-text", d).value });
        d.close(); await refresh(); location.hash = "#/doc/" + r.doc.id;
      } catch (e) { $("#p-err", d).textContent = errText(e.e); b.disabled = false; if (e.e.code === "need_title") $("#p-title", d).focus(); }
    };
  }
  function dialog(html) {
    const d = document.createElement("dialog");
    d.innerHTML = html; document.body.appendChild(d);
    d.addEventListener("close", () => d.remove());
    d.addEventListener("click", e => { if (e.target.closest("[data-close]")) d.close(); });
    d.showModal();
    return d;
  }
  function confirmDelete(id) {
    const doc = st.docs.find(x => x.id === id); if (!doc) return;
    const d = dialog(`<h2>${esc(t("app.delete_q", { title: doc.title }))}</h2><p>${t("app.delete_what")}</p><p class="bad" role="alert"></p>
      <div class="row"><button class="btn quiet" data-close>${t("app.cancel")}</button><button class="btn danger" id="d-ok">${t("app.delete")}</button></div>`);
    $("#d-ok", d).onclick = async () => {
      $("#d-ok", d).disabled = true;
      try { await call("/api/docs/" + id, undefined, "DELETE"); } catch (e) {
        if (e.e.code !== "no_doc") { $(".bad", d).textContent = errText(e.e); $("#d-ok", d).disabled = false; return; }
      }
      d.close(); await refresh();
      if (view.name === "doc") location.hash = "#/";
    };
  }

  // ---------------------------------------------------------------- 一份文件：選章節和標示方式
  async function docView(id) {
    frame(`<p class="muted">${t("app.loading")}</p>`);
    let doc;
    try { doc = (await call("/api/docs/" + id)).doc; } catch (e) {
      $("#body").innerHTML = `<a class="back" href="#/">${t("app.back")}</a><p>${esc(errText(e.e))}</p>`; return;
    }
    if (view.id !== id) return;
    const doneIn = new Set(Object.values(doc.variants).flatMap(v => Object.keys(v.units).map(Number)));
    const keep = form && form.id === id ? form : null;     // 切換語言時，勾選和填到一半的字留著
    form = keep || { id, picked: new Set(doc.units.filter(u => !doneIn.has(u.i)).map(u => u.i)), look: null, goal: "", refs: false, extra: [], open: false };
    form.doc = doc;
    const f = st ? st.features : { extra: [], presets: [], langs: [] };
    $("#body").innerHTML = `<a class="back" href="#/">${t("app.back")}</a>
      <div class="titlebox"><h1 id="title">${esc(doc.title)}</h1><button class="btn quiet" id="rename">${t("app.rename")}</button></div>
      <p class="muted">${[doc.name, t("app.n_chapters", { n: doc.units.length }), t("app.n_chars", { n: doc.units.reduce((n, u) => n + u.chars, 0) }), t("app.lang_" + doc.lang)].map(esc).join("・")}</p>
      ${doc.has_headings ? "" : `<div class="banner info">${esc(t("app.no_headings", { title: doc.title }))}</div>`}
      ${doc.lang === "en" ? `<div class="banner info">${t("app.english_note")}</div>` : ""}
      <div id="status"></div>
      <h2>${t("app.pick_chapters")}</h2>
      ${doc.units.length > 1 ? `<div class="row"><button class="btn quiet" id="all">${t("app.select_all")}</button><button class="btn quiet" id="none">${t("app.select_none")}</button></div>` : ""}
      <ul class="units">${doc.units.map(u => `<li><label><input type="checkbox" value="${u.i}" ${form.picked.has(u.i) ? "checked" : ""}>
        <span>${esc(unitTitle(u.title))}${u.anc.length ? `<br><small>${esc(u.anc.join("／"))}</small>` : ""}</span>
        <span class="n ${doneIn.has(u.i) ? "done" : ""}" data-n="${u.i}"></span></label></li>`).join("")}</ul>
      <h2>${t("app.pick_look")}</h2><p class="muted" style="margin-top:0">${t("app.look_hint")}</p>
      <div class="looks">${f.presets.map((p, i) => `<label><input type="radio" name="look" value="${p}" ${form.look === p || (!form.look && !i && !Object.keys(doc.settings).length) ? "checked" : ""}> ${t("preset." + p)}</label>`).join("")}
        ${Object.keys(doc.settings).length ? `<label><input type="radio" name="look" value="" ${form.look ? "" : "checked"}> ${t("app.look_mine")}</label>` : ""}</div>
      <details class="adv" ${form.open ? "open" : ""}><summary>${t("app.advanced")}</summary>
        <label class="f" for="goal">${t("app.goal")}</label>
        <input id="goal" maxlength="200" placeholder="${esc(t("app.goal_template"))}" value="${esc(form.goal)}">
        <p class="muted" style="margin:4px 0">${t("app.goal_hint")} <button class="btn quiet" id="use-template" style="min-height:0;padding:0 4px;color:var(--accent)">${t("app.goal_use")}</button></p>
        <label class="check"><input type="checkbox" id="refs" ${form.refs ? "checked" : ""}> <span>${t("app.refs")}</span></label>
        ${f.extra.map(x => `<label class="check"><input type="checkbox" data-extra="${x}" ${form.extra.includes(x) ? "checked" : ""}> <span>${t("app.extra", { name: t("method." + x + ".name") })}<br><small class="muted">${t("method." + x + ".desc")}</small></span></label>`).join("")}
        <label class="f" for="doclang">${t("app.doc_lang")}</label>
        <select id="doclang">${f.langs.map(l => `<option value="${l}" ${l === doc.lang ? "selected" : ""}>${t("app.lang_" + l)}</option>`).join("")}</select>
      </details>
      <div class="start row"><button class="btn main" id="go"></button><span class="muted" id="go-note" role="status"></span></div>`;
    $("#body").querySelectorAll(".units input").forEach(x => x.onchange = () => { x.checked ? form.picked.add(+x.value) : form.picked.delete(+x.value); drawGo(); });
    const all = on => { form.picked = new Set(on ? doc.units.map(u => u.i) : []); $("#body").querySelectorAll(".units input").forEach(x => { x.checked = on; }); drawGo(); };
    if ($("#all")) { $("#all").onclick = () => all(true); $("#none").onclick = () => all(false); }
    $("#body").querySelectorAll("[name=look]").forEach(x => x.onchange = () => { form.look = x.value || null; });
    $("details.adv").ontoggle = e => { form.open = e.target.open; };
    $("#goal").oninput = e => { form.goal = e.target.value; drawGo(); };
    $("#use-template").onclick = () => { const g = $("#goal"); if (!g.value) g.value = t("app.goal_template"); form.goal = g.value; g.focus(); const i = g.value.indexOf("＿＿"); if (i >= 0) g.setSelectionRange(i, i + 2); drawGo(); };
    $("#refs").onchange = e => { form.refs = e.target.checked; drawGo(); };
    $("#body").querySelectorAll("[data-extra]").forEach(x => x.onchange = () => { form.extra = [...$("#body").querySelectorAll("[data-extra]:checked")].map(y => y.dataset.extra); drawGo(); });
    $("#doclang").onchange = async e => { try { form.doc = (await call("/api/docs/" + id, { lang: e.target.value })).doc; drawGo(); } catch (x) { note(x); } };
    $("#rename").onclick = () => renameDialog(id, form.doc.title);
    $("#go").onclick = start;
    drawStatus();
  }
  function renameDialog(id, old) {
    const d = dialog(`<h2>${t("app.rename")}</h2><label class="f" for="r-t">${t("app.title_label")}</label><input id="r-t" maxlength="200" value="${esc(old)}">
      <p class="muted">${t("app.rename_note")}</p><p class="bad" role="alert"></p>
      <div class="row"><button class="btn quiet" data-close>${t("app.cancel")}</button><button class="btn main" id="r-ok">${t("app.save")}</button></div>`);
    $("#r-ok", d).onclick = async () => {
      try { await call("/api/docs/" + id, { title: $("#r-t", d).value }); d.close(); await refresh(); docView(id); }
      catch (e) { $(".bad", d).textContent = errText(e.e); }
    };
  }
  // 目前勾的處理方式對應到哪一組結果（有的話），才知道哪幾章已經算過
  function currentVariant() {
    const d = form.doc, goal = form.goal.trim().replace(/\s+/g, " ");
    const hit = Object.entries(d.variants).find(([, v]) => v.opts.goal === goal && v.opts.refs === form.refs && v.opts.title === d.title &&
      v.opts.lang === d.lang && (!st || v.opts.model === st.features.model) && v.opts.with.join() === [...form.extra].sort().join());
    return hit ? { id: hit[0], units: new Set(Object.keys(hit[1].units).map(Number)) } : { id: null, units: new Set() };
  }
  function drawGo() {
    if (view.name !== "doc" || !form || !form.doc || !$("#go")) return;
    const v = currentVariant(), todo = [...form.picked].filter(i => !v.units.has(i));
    const chars = form.doc.units.filter(u => todo.includes(u.i)).reduce((n, u) => n + u.chars, 0);
    const go = $("#go"), ready = st && st.setup.ready && st.storage.ok && !offline;
    form.doc.units.forEach(u => { const el = $(`[data-n="${u.i}"]`); if (el) { const d = v.units.has(u.i); el.textContent = d ? t("app.done") : t("app.n_chars", { n: u.chars }); el.classList.toggle("done", d); } });
    go.disabled = !form.picked.size || !ready;
    go.textContent = form.picked.size && !todo.length ? t("app.open_reading") : t("app.start");
    $("#go-note").textContent = !form.picked.size ? t("app.pick_one") : !ready ? "" : !todo.length ? t("app.already") : t("app.will_do", { n: todo.length, chars });
  }
  async function start() {
    const go = $("#go"), id = form.id; go.disabled = true;
    if (form.goal.includes("＿＿") || form.goal.includes("___")) { $("#go-note").textContent = t("app.goal_blank"); $("#goal").focus(); go.disabled = false; return; }
    try {
      if (form.look !== null) await call("/api/docs/" + id, { settings: PRESETS[form.look] });
      else if (!Object.keys(form.doc.settings).length) await call("/api/docs/" + id, { settings: {} });
      const r = await call(`/api/docs/${id}/run`, { units: [...form.picked], goal: form.goal, refs: form.refs, with: form.extra });
      if (!r.job) { location.href = `/read/${id}/${r.variant}`; return; }
      await refresh();
      scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) { note(e); scrollTo(0, 0); drawGo(); }
  }
  const PRESETS = { standard: {}, vphrase: { level: "vphrase" }, sentence: { level: "sentence" }, bold: { fade: 0 },
                    fade: { bold: 0, fade: 25 }, title: { method: "icr_sel" }, merged: { merge: 10 } };   // 和 exports.py 的 PRESETS 一樣
  function drawStatus() {
    if (view.name !== "doc" || !st || !form || !$("#status")) return;
    const d = st.docs.find(x => x.id === view.id);
    if (!d) { if (form.doc) $("#body").innerHTML = `<a class="back" href="#/">${t("app.back")}</a><p>${t("err.no_doc")}</p>`; return; }
    const name = v => [v.goal ? t("app.variant_goal", { goal: v.goal }) : t("app.variant_std"), v.refs ? t("app.variant_refs") : "", ...v.with.map(m => t("method." + m + ".name")),
      v.title !== d.title ? v.title : "", v.model !== st.features.model ? v.model.split("/").pop() : ""].filter(Boolean).join("・");
    const ready = d.variants.filter(v => v.done);
    set($("#status"), jobsOf(d.id).map(jobHtml).join("") + (ready.length ? `<h2>${t("app.results")}</h2><ul class="docs">${ready.map(v =>
      `<li><div>${esc(name(v))}<div class="muted">${v.done === d.units ? t("app.all_done") : t("app.some_done", { n: v.done })}</div></div>
       <div class="acts"><a class="btn main" href="/read/${d.id}/${v.id}">${t("app.read")}</a></div></li>`).join("")}</ul>` : ""));
    drawGo();
  }

  // ---------------------------------------------------------------- 模型設定（第一次使用）
  let setupTimer = null;
  async function setupView() {
    clearTimeout(setupTimer);
    if (!$("#setup")) frame(`<a class="back" href="#/">${t("app.back")}</a><div id="setup"><p class="muted">${t("app.loading")}</p></div>`);
    let s;
    try { s = await call("/api/setup"); } catch (e) { set($("#setup"), `<p class="bad">${esc(errText(e.e))}</p>`); return; }
    if (view.name !== "setup") return;
    if (s.backend === "ssh") { set($("#setup"), `<h2>${t("app.setup_title")}</h2><p>${esc(t("app.setup_ssh", { host: s.host, model: st ? st.features.model : "" }))}</p>`); return; }
    const k = s.task, busy = k && k.state === "running";
    set($("#setup"), `<h2>${t("app.setup_title")}</h2><p>${t("app.setup_why")}</p>
      ${busy ? `<div class="job"><div class="line"><span>${esc(t("app.downloading", { model: k.model, done: size(k.done), total: size(k.total) }))}</span>
        <button class="btn quiet" id="dl-stop">${t("app.cancel")}</button></div><div class="bar"><i style="width:${(100 * k.done / k.total).toFixed(1)}%"></i></div></div>` : ""}
      ${k && k.state === "failed" ? `<div class="banner" role="alert">${esc(errText(k.error))}</div>` : ""}
      ${s.ready ? `<div class="banner info">${t("app.setup_ready")} <a href="#/">${t("app.setup_begin")}</a></div>` : ""}
      <ul class="models">${s.models.map(m => `<li class="${m.current && s.ready ? "cur" : ""}"><b>${esc(m.id.split("/")[1])}</b>
        <div>${t("app.model_facts", { mem: m.memory_gb, hit: m.hit, faded: m.faded })}</div>
        <div class="muted">${t(m.commercial ? "app.license_ok" : "app.license_nc", { license: m.license })}${m.fits ? "" : "・" + t("app.model_tight")}</div>
        <div class="row"><span class="muted">${m.need ? t("app.will_download", { size: size(m.need) }) : t("app.downloaded")}</span>
        ${m.current && s.ready ? `<span>${t("app.in_use")}</span>` : `<button class="btn ${m.need ? "" : "main"}" data-model="${m.id}" ${busy ? "disabled" : ""}>${t(m.need ? "app.download_use" : "app.use")}</button>`}</div></li>`).join("")}</ul>
      ${s.ready ? `<h2>${t("app.english_title")}</h2><p>${t("app.english_why")}</p><div class="row">${s.english.installed ? `<span class="muted">${t("app.downloaded")}</span>` :
        `<button class="btn" id="get-en" ${busy ? "disabled" : ""}>${t("app.english_get", { size: size(s.english.bytes) })}</button>`}</div>` : ""}
      <p class="muted">${t("app.setup_source")}</p>`);
    if (busy) setupTimer = setTimeout(() => view.name === "setup" && setupView(), 1000);
  }

  // ---------------------------------------------------------------- 路由與事件
  function route(keep) {
    const m = location.hash.match(/^#\/doc\/(\w+)/);
    clearTimeout(setupTimer);
    if (!keep) notes = [];
    if (m) { view = { name: "doc", id: m[1] }; docView(m[1]); }
    else if (location.hash === "#/setup") { view = { name: "setup" }; app.innerHTML = ""; setupView(); }
    else { view = { name: "home" }; home(); }
    if (!keep) scrollTo(0, 0);
  }
  let seen = "";
  function update() {
    drawAlerts();
    if (view.name === "home") drawList();
    if (view.name === "setup") setupView();
    if (view.name === "doc") {
      // 這份文件的結果有變（算好新的一章）才重抓，勾選不動
      const d = st && st.docs.find(x => x.id === view.id), sig = d ? view.id + JSON.stringify(d.variants) + d.title + d.lang : "";
      if (form && form.doc && form.id === view.id && sig && sig !== seen) {
        seen = sig;
        call("/api/docs/" + view.id).then(r => { if (form && form.id === r.doc.id) { form.doc = r.doc; drawStatus(); } }).catch(() => {});
      }
      if (!$("#go") && d) docView(view.id); else drawStatus();
    }
  }
  document.addEventListener("click", async e => {
    const j = e.target.closest("[data-job]"), n = e.target.closest("[data-note]"), del = e.target.closest("[data-del]"), m = e.target.closest("[data-model]");
    if (n) { notes.splice(+n.dataset.note, 1); drawNotes(); }
    if (del) confirmDelete(del.dataset.del);
    if (j) { j.disabled = true; try { await call(`/api/jobs/${j.dataset.job}/${j.dataset.act}`, {}); } catch (x) { if (x.e.code !== "no_job") note(x); } refresh(); }
    if (m) { m.disabled = true; try { await call("/api/setup", { model: m.dataset.model }); } catch (x) { note(x); } await refresh(); setupView(); }
    if (e.target.id === "get-en") { e.target.disabled = true; try { await call("/api/setup", { model: st.features.model, lang: "en" }); } catch (x) { note(x); } setupView(); }
    if (e.target.id === "dl-stop") { await call("/api/setup", { cancel: true }).catch(() => {}); setupView(); }
  });
  let depth = 0;
  const files = e => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  addEventListener("dragenter", e => { if (files(e)) { depth++; const d = $("#drop"); if (d) d.classList.add("over"); } });
  addEventListener("dragleave", e => { if (files(e) && --depth <= 0) { depth = 0; const d = $("#drop"); if (d) d.classList.remove("over"); } });
  addEventListener("dragover", e => { if (files(e)) e.preventDefault(); });
  addEventListener("drop", e => { if (!files(e)) return; e.preventDefault(); depth = 0; const d = $("#drop"); if (d) d.classList.remove("over"); upload([...e.dataTransfer.files]); });
  addEventListener("hashchange", () => route());

  if (RHL_BOOT.view === "error") {
    frame(`<p>${esc(errText(RHL_BOOT.error))}</p><p><a class="btn" href="/">${t("app.back")}</a></p>`);
    view = { name: "error" };
  } else { route(); follow(); }
})();
