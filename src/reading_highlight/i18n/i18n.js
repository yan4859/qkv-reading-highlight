// 介面文字（規則和 i18n/__init__.py 的 fill() 一樣）。window.RHL_I18N = {ui: 指定的語言或 null, t: {語言: {鍵: 文字}}}
const I18N = (function () {
  "use strict";
  const KEY = "rhl-lang", T = window.RHL_I18N.t, LANGS = Object.keys(T);
  const norm = s => { s = String(s || "").toLowerCase(); return s.startsWith("zh") ? "zh-Hant" : s.startsWith("en") ? "en" : null; };
  function pick() {
    let saved = null;
    try { saved = localStorage.getItem(KEY); } catch (e) { /* 有些瀏覽器直接開檔案時不給存 */ }
    if (LANGS.includes(saved)) return saved;
    if (norm(window.RHL_I18N.ui)) return norm(window.RHL_I18N.ui);
    for (const l of navigator.languages || [navigator.language]) if (norm(l)) return norm(l);
    return "en";
  }
  let lang = pick();
  const num = v => v.toLocaleString(lang === "en" ? "en-US" : "zh-TW");
  function t(key, p) {
    const s = T[lang][key];
    if (s === undefined) return key;
    return s.replace(/\{(\w+)(?:\|([^|{}]*)\|([^|{}]*))?\}/g, (_, k, one, other) => {
      const v = p ? p[k] : undefined;
      if (one !== undefined) return v === 1 ? one : other;
      return v === undefined || v === null ? "" : typeof v === "number" ? num(v) : String(v);
    });
  }
  return { t, num, has: k => k in T[lang], get lang() { return lang; }, langs: LANGS,
           set(l) { if (LANGS.includes(l)) { lang = l; try { localStorage.setItem(KEY, l); } catch (e) { /* 同上 */ } } } };
})();
