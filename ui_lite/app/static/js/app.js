/* RAG chat for employees – the browser interface.
   Calls only the frontend server's /ui-api/*; the frontend calls the RadLab backend (map in the README). */
(() => {
  "use strict";

  const DATA = JSON.parse(document.getElementById("app-data").textContent);
  const CFG = DATA.config;
  const T = DATA.t;
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const t = (key, vars = {}) => Object.entries(vars).reduce((s, [k, v]) => s.split(`{${k}}`).join(v), T[key] ?? key);
  const icon = (id, cls = "icon") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${id}"/></svg>`;
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private window */ } },
  };
  const docsWord = (n) => {
    if (n === 1) return t("word.document.one");
    const d = n % 10, h = n % 100;
    return d >= 2 && d <= 4 && (h < 10 || h >= 20) ? t("word.document.few") : t("word.document.many");
  };
  const fmtById = (id) => CFG.formats.find((f) => f.id === id) || CFG.formats[0];
  const seconds = (v) => (typeof v === "number" ? `${v.toFixed(1)} s` : "");

  const state = {
    collections: [],
    baseNames: [],             // empty for a resumed chat without scope metadata
    mode: "global_limit",
    baseDraft: null,
    docs: new Map(),           // collection name -> document rows
    selected: new Map(),       // collection name -> Set of row keys
    docLoads: new Map(),
    docErrors: new Set(),
    restoredDocs: new Map(),
    chatId: null,
    openingChat: false,
    messages: [],
    chats: [],
    showAllChats: false,
    panel: store.get("rag-panel", "docs") === "closed" ? null : "docs",
    docFilter: "",
    editedDocs: new Set(),
    doc: null,
    popover: false,
    format: store.get("rag-format", CFG.defaultFormat),
    waiting: null,
    offline: false,
    noAccess: false,
    loading: true,
  };
  if (!CFG.formats.some((f) => f.id === state.format)) state.format = CFG.defaultFormat;

  const modeOf = (mode) => mode === "per_collection" ? mode : "global_limit";
  const collectionByName = (name) => state.collections.find((c) => c.name === name);
  const bases = () => state.baseNames.map(collectionByName).filter(Boolean);
  const baseTitle = () => bases().map((c) => c.display_name).join(", ");
  const docsFor = (name) => state.docs.get(name) || [];
  const docs = () => state.baseNames.flatMap(docsFor);
  const docKey = (d, i) => d.id != null ? `id:${d.id}` : `idx:${i}:${d.name}`;
  const sel = (name) => state.selected.get(name) || new Set();
  const selectedCount = () => state.baseNames.reduce((n, name) => n + sel(name).size, 0);
  const allSelected = () => selectedCount() === docs().length;
  const docsReady = () => state.baseNames.every((name) => state.docs.has(name));
  const docsFailed = () => state.baseNames.some((name) => state.docErrors.has(name));
  const noDocumentsSelected = () => docsReady() && docs().length > 0 && selectedCount() === 0;
  const sourceCollectionLabel = (source) => source.collection_display_name || collectionByName(source.collection_name)?.display_name || source.collection_name;
  const previewCollection = (source) => source.collection_name || (state.baseNames.length === 1 ? state.baseNames[0] : null);
  let chatRevision = 0;

  function savedScope() {
    let saved;
    try { saved = JSON.parse(store.get("rag-scope", "null")); } catch { /* old or invalid browser data */ }
    const raw = Array.isArray(saved?.names) ? saved.names : [store.get("rag-base", "")];
    const names = [...new Set(raw.filter(collectionByName))];
    return { names: names.length ? names : state.collections.slice(0, 1).map((c) => c.name), mode: modeOf(saved?.mode) };
  }

  /* ---------- Communication with the frontend server ---------- */
  async function api(path, opts = {}) {
    let res;
    try {
      res = await fetch(path, {
        method: opts.method || "GET",
        headers: opts.body ? { "Content-Type": "application/json" } : {},
        body: opts.body ? JSON.stringify(opts.body) : undefined,
        signal: opts.signal,
        credentials: "same-origin",
      });
    } catch (err) {
      if (err.name === "AbortError") return { ok: false, error: "aborted" };
      return { ok: false, error: "unavailable" };
    }
    let data = null;
    try { data = await res.json(); } catch { /* empty response */ }
    if (res.status === 401) { sessionExpired(); return { ok: false, error: "auth" }; }
    if (!res.ok) return { ok: false, status: res.status, error: (data && data.error) || "backend", message: data && data.message };
    return { ok: true, data };
  }

  /* ---------- Render ---------- */
  function render(scrollFeed = false) {
    const root = $("#root");
    root.removeAttribute("aria-busy");
    const cls = ["app"];
    if (!state.panel || state.noAccess) cls.push("panel-closed");
    if (state.panel === "doc") cls.push("reading");
    const keep = $("#q") ? { value: $("#q").value, focus: document.activeElement === $("#q") } : null;
    const prevFeed = $(".feed");
    const prevHistory = $(".history");
    const prevPanel = $(".panel-body");
    const prevPopover = $(".popover-list");
    const active = document.activeElement;
    const focusId = active?.closest(".popover--base, .doc-group, .doc-select-all, #docfilter") ? active.id : "";
    const caret = ["base-filter", "docfilter"].includes(focusId) ? active.selectionStart : null;
    const feedTop = prevFeed ? prevFeed.scrollTop : null;
    const historyTop = prevHistory ? prevHistory.scrollTop : null;
    const panelTop = prevPanel ? prevPanel.scrollTop : null;
    const popoverTop = prevPopover ? prevPopover.scrollTop : null;
    root.innerHTML = `<div class="${cls.join(" ")}">${sidebarView()}${mainView()}${panelView()}</div>`;
    bind();
    const q = $("#q");
    if (q && keep) { q.value = keep.value; autosize(q); if (keep.focus) q.focus(); }
    const feed = $(".feed");
    const shouldScrollEnd = scrollFeed || state.scrollToEnd === true;
    state.scrollToEnd = false;
    if (feed) {
      if (shouldScrollEnd) {
        if (feedTop !== null) feed.scrollTop = feedTop;
        feed.scrollTo({ top: feed.scrollHeight, behavior: "smooth" });
      } else if (feedTop !== null) {
        feed.scrollTop = feedTop;
      }
    }
    const history = $(".history");
    if (history && historyTop !== null) history.scrollTop = historyTop;
    const panel = $(".panel-body");
    if (panel && panelTop !== null && !state.resetPanelScroll) panel.scrollTop = panelTop;
    state.resetPanelScroll = false;
    const popover = $(".popover-list");
    if (popover && popoverTop !== null) popover.scrollTop = popoverTop;
    if (focusId) {
      const field = document.getElementById(focusId);
      field?.focus({ preventScroll: true });
      if (field && caret !== null) field.setSelectionRange(caret, caret);
    }
  }

  function sidebarView() {
    const limit = CFG.historyLimit;
    const list = state.showAllChats ? state.chats : state.chats.slice(0, limit);
    const groups = {};
    for (const c of list) (groups[dateGroup(c.updated)] ||= []).push(c);
    const order = ["history.today", "history.yesterday", "history.week", "history.older"];
    return `<nav class="sidebar" aria-label="${esc(t("history.label"))}">
      <div class="sidebar-head">
        <span class="brand" aria-label="RadLab — ${esc(DATA.brand)}">
          <img class="brand-logo brand-logo-light" src="/static/img/logo.png" width="300" height="88" alt="${esc(DATA.brand)}" fetchpriority="high">
          <img class="brand-logo brand-logo-dark" src="/static/img/logo-inverted.png" width="300" height="88" alt="${esc(DATA.brand)}">
        </span>
      </div>
      <button class="btn btn-new" data-act="new">${icon("plus")} ${esc(t("chat.new"))}</button>
      <div class="history">
        ${state.chats.length === 0 ? `<p class="section-empty">${esc(t("history.empty"))}</p>` : ""}
        ${order.filter((g) => groups[g]).map((g) => `<div class="history-label">${esc(t(g))}</div>${groups[g].map((c) =>
          `<button class="history-item" data-chat="${c.chat_id}" ${state.chatId === c.chat_id ? 'aria-current="true"' : ""} title="${esc(c.title)}">${esc(c.title)}</button>`).join("")}`).join("")}
        ${state.chats.length > limit && !state.showAllChats ? `<button class="btn btn-sm btn-ghost add-section" data-act="more-chats">${esc(t("history.more"))}</button>` : ""}
      </div>
      <div class="sidebar-foot">
        <span style="display:flex;align-items:center;gap:8px;min-width:0"><span class="avatar">${esc(initials(DATA.user))}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(DATA.user)}</span></span>
        <span style="display:flex">
          ${CFG.languages.length > 1 ? `<a class="icon-btn" style="font-size:12px;font-weight:700;text-decoration:none" href="/lang/${CFG.lang === "pl" ? "en" : "pl"}?next=/" aria-label="${esc(t("ui.language"))}">${CFG.lang === "pl" ? "EN" : "PL"}</a>` : ""}
          <button class="icon-btn theme-toggle" data-act="theme" aria-label="${esc(t("ui.theme"))}">${icon("sun", "icon icon-sun")}${icon("moon", "icon icon-moon")}</button>
          <button class="icon-btn" data-act="logout" aria-label="${esc(t("ui.logout"))}">${icon("out")}</button>
        </span>
      </div>
      <div class="sidebar-rail">
        <img class="brand-mark" src="/static/img/small-ico.png" width="24" height="24" alt="${esc(DATA.brand)}">
        <button class="icon-btn" data-act="new" aria-label="${esc(t("chat.new"))}">${icon("plus")}</button>
        <button class="icon-btn" data-act="back" aria-label="${esc(t("history.show"))}">${icon("panel")}</button>
      </div>
    </nav>`;
  }

  function scopeChip() {
    if (!state.baseNames.length) return `<span class="scope-chip" aria-disabled="true">📚 <b>${esc(t("scope.unknown"))}</b></span>`;
    const n = selectedCount(), total = docs().length;
    const title = baseTitle();
    const name = state.baseNames.length === 1 ? title : t("base.count", { n: state.baseNames.length });
    const part = docsReady()
      ? n === total ? t("scope.all", { n: total, word: docsWord(total) }) : t("scope.some", { n, total, word: t("word.document.many") })
      : t(docsFailed() ? "docs.load_error" : "ui.loading");
    return `<span class="popover-anchor">
      <button class="scope-chip ${n !== total ? "is-partial" : ""}" id="scope-picker" data-act="popover-base" title="${esc(title)}" aria-label="${esc(t("base.choose") + ": " + title)}" aria-haspopup="dialog" aria-expanded="${state.popover === "base"}">
        📚 <b>${esc(name)}</b><span class="part">· ${esc(part)}</span>${icon("down")}</button>
      ${state.popover === "base" ? basePopover() : ""}
    </span>`;
  }

  function mainView() {
    if (state.loading) return `<main class="main"><div class="topbar"></div><div class="welcome-wrap"><div class="welcome"><span class="spinner" role="status" aria-label="${esc(t("ui.loading"))}"></span></div></div></main>`;
    if (state.noAccess) return `<main class="main"><div class="topbar"></div><div class="welcome-wrap"><div class="welcome">
      <div class="notice notice-error" style="max-width:440px;text-align:left">${icon("warn")}<div><b>${esc(t("error.no_access.title"))}</b><br>${esc(t("error.no_access.text"))}</div></div></div></div></main>`;
    const empty = state.messages.length === 0;
    const busy = !!state.waiting || state.openingChat;
    const none = noDocumentsSelected();
    const hint = !docsReady() ? t(docsFailed() ? "docs.load_error" : "docs.loading") : none ? t("scope.none") : t("chat.disclaimer");
    const title = (state.chats.find((c) => c.chat_id === state.chatId) || {}).title || (state.messages.find((m) => m.role === "user") || {}).text || "";
    return `<main class="main">
      <header class="topbar">
        <span class="topbar-title">${empty ? "" : esc(title)}</span>
        <span class="topbar-actions">
          ${empty ? "" : `<button class="btn btn-sm" data-act="copy-all">${icon("copy")} ${esc(t("chat.copy_with_sources"))}</button>`}
          ${state.panel ? "" : `<button class="btn btn-sm btn-ghost" data-act="open-docs">${icon("docs")} ${esc(t("docs.title"))}</button>`}
        </span>
      </header>
      ${state.offline ? `<div class="notice notice-warn" role="status" style="margin:12px 24px 0">${icon("warn")}<div><b>${esc(t("error.unavailable.title"))}</b> ${esc(t("error.unavailable.text"))} <button class="page-link" data-act="recheck">${esc(t("ui.refresh"))}</button></div></div>` : ""}
      ${empty ? `<div class="welcome-wrap"><div class="welcome">
          <h1 class="display display-xl">${esc(t("chat.welcome.title"))}</h1>
          <p>${esc(t("chat.welcome.text"))}</p></div></div>`
        : `<div class="feed" aria-live="polite"><div class="feed-inner">${state.messages.map(messageView).join("")}</div></div>`}
      <div class="composer">
        <div class="composer-box ${busy ? "is-disabled" : ""}">
          <label class="sr-only" for="q">${esc(t("chat.question"))}</label>
          <textarea id="q" rows="1" maxlength="8000" placeholder="${esc(busy ? t("chat.placeholder.wait") : empty ? t("chat.placeholder.first") : t("chat.placeholder.follow"))}" ${busy ? "disabled" : ""}></textarea>
          <div class="composer-row"><span class="composer-chips">${scopeChip()}
            <span class="popover-anchor">
              <button class="scope-chip" data-act="popover-format" aria-haspopup="dialog" aria-expanded="${state.popover === "format"}">${icon("list")}<b>${esc(fmtById(state.format).label)}</b>${icon("down")}</button>
              ${state.popover === "format" ? formatPopover() : ""}
            </span></span>
            <button class="send" data-act="send" aria-label="${esc(t("chat.send"))}" ${busy || none || !docsReady() ? "disabled" : ""}>${icon("send")}</button></div>
        </div>
        <p class="composer-hint">${esc(hint)}${docsFailed() ? ` <button class="page-link" data-act="retry-docs">${esc(t("ui.retry"))}</button>` : ""}</p>
      </div>
    </main>`;
  }

  const baseMatches = (c) => {
    const words = state.baseDraft.filter.toLowerCase().split(/\s+/).filter(Boolean);
    const label = `${c.display_name} ${c.name} ${c.description}`.toLowerCase();
    return words.every((word) => label.includes(word));
  };

  function basePopover() {
    const draft = state.baseDraft;
    const rows = state.collections.map((c, i) => !baseMatches(c) ? "" : `<label class="base-card base-card--check" data-checked="${draft.names.has(c.name)}">
      <input type="checkbox" id="base-choice-${i}" class="check" data-base-check="${esc(c.name)}" ${draft.names.has(c.name) ? "checked" : ""}>
      <span class="base-card__label"><b>${esc(c.display_name)}</b>${c.description ? `<span>${esc(c.description)}</span>` : ""}<span>${esc(c.active_document_count ?? "–")} ${esc(docsWord(c.active_document_count || 0))}</span></span>
    </label>`).join("");
    return `<div class="popover popover--base" role="dialog" aria-label="${esc(t("base.choose"))}">
      <p class="eyebrow" id="scope-label">${esc(t("base.choose"))}</p>
      <input type="search" class="input input-sm" id="base-filter" aria-label="${esc(t("base.search"))}" placeholder="${esc(t("base.search"))}" value="${esc(draft.filter)}">
      <div class="base-picker-actions">
        <button id="base-all" class="btn btn-sm btn-ghost" data-act="base-all" ${!rows ? "disabled" : ""}>${esc(t("base.select_all"))}</button>
        <button id="base-clear" class="btn btn-sm btn-ghost" data-act="base-clear" ${!draft.names.size ? "disabled" : ""}>${esc(t("base.clear"))}</button>
      </div>
      <div class="popover-list" role="group" aria-labelledby="scope-label">
        ${rows || `<p class="small muted">${esc(t("base.no_match"))}</p>`}
      </div>
      ${draft.names.size > 1 ? `<label class="base-picker-mode" for="base-mode">${esc(t("base.mode"))}
        <select class="input input-sm" id="base-mode">
          ${["global_limit", "per_collection"].map((mode) => `<option value="${mode}" ${draft.mode === mode ? "selected" : ""}>${esc(t(`base.mode.${mode}`))}</option>`).join("")}
        </select></label>` : ""}
      <div class="base-picker-footer">
        <span class="small muted" role="status">${esc(t("base.selected", { n: draft.names.size }))}</span>
        <button id="base-apply" class="btn btn-sm btn-primary" data-act="base-apply" ${!draft.names.size ? "disabled" : ""}>${esc(t("base.apply"))}</button>
      </div>
    </div>`;
  }

  function formatPopover() {
    return `<div class="popover popover--format" role="dialog" aria-label="${esc(t("format.label"))}">
      <p class="eyebrow" style="margin:4px 8px 8px">${esc(t("format.question"))}</p>
      <div class="popover-list">
        ${CFG.formats.map((f) => `<button class="base-card" role="menuitemradio" aria-checked="${f.id === state.format}" data-format="${esc(f.id)}"><b>${esc(f.label)}</b><span>${esc(f.description)}</span></button>`).join("")}
      </div>
      <p class="small muted" style="margin:8px 8px 2px">${esc(t("format.remember"))}</p></div>`;
  }

  /* ---------- Messages ---------- */
  function messageView(m, i) {
    if (m.role === "user") return `<div class="msg-user">${esc(m.text)}${m.format ? `<span class="fmt-tag">${esc(fmtById(m.format).label)}</span>` : ""}</div>`;
    if (m.role === "scope") return `<div class="scope-line">${esc(m.text)}</div>`;
    if (m.role === "notice") return `<div class="notice">${icon("info")}<div>${esc(m.text)}</div></div>`;
    if (m.role === "thinking") return `<div class="thinking" role="status">
        <div class="thinking-row"><span class="spinner" aria-hidden="true"></span><b>${esc(m.label)}</b><span class="timer">${m.seconds} s</span></div>
        ${m.seconds >= 30 ? `<div class="small muted">${esc(t("wait.long"))}</div>` : ""}
        <div><button class="btn btn-sm" data-act="stop">${esc(t("wait.stop"))}</button></div></div>`;
    if (m.role === "error") return `<div class="notice notice-error" role="alert">${icon("warn")}<div><b>${esc(t(`error.${m.kind}.title`))}</b><br>${esc(m.message || t(`error.${m.kind}.text`))}
        <div class="actions"><button class="btn btn-sm" data-act="retry" data-i="${i}">${icon("retry")} ${esc(t("ui.retry"))}</button><button class="btn btn-sm btn-ghost" data-act="edit" data-i="${i}">${esc(t("chat.edit_question"))}</button></div></div></div>`;
    if (m.legacy) return `<div class="msg-assistant"><div class="answer">${m.html}</div>
        <div class="notice">${icon("info")}<div>${esc(t("history.no_sources"))}
        <div class="actions"><button class="btn btn-sm" data-act="retry" data-i="${i}">${icon("retry")} ${esc(t("history.ask_again"))}</button></div></div></div></div>`;
    const a = m.answer;
    const approx = a.approx ?? a.cited;
    if (a.no_sources) return `<div class="msg-assistant">
        <div class="notice notice-warn">${icon("warn")}<div><b>${esc(a.scope_count != null ? t("answer.no_sources.selected") : t("answer.no_sources.base"))}</b> ${esc(t("answer.no_sources.text"))}
          <div class="actions"><button class="btn btn-sm" data-act="edit" data-i="${i}">${esc(t("chat.edit_question"))}</button>
          ${a.scope_count != null ? `<button class="btn btn-sm" data-act="select-all">${esc(t("answer.search_all"))}</button>` : state.baseNames.length ? `<button class="btn btn-sm" data-act="popover-base">${esc(t("answer.other_base"))}</button>` : ""}</div></div></div>
        <div class="answer is-muted">${a.html}</div>${actionsView(m, i, false)}</div>`;
    const scopeCount = a.scope_count ?? m.baseCount;
    return `<div class="msg-assistant" data-i="${i}">
      <div class="answer">${a.html}</div>
      <div class="coverage">${esc(t(a.scope_count != null ? "answer.coverage.selected" : "answer.coverage", { used: a.documents_used, total: scopeCount ?? "?", fragments: a.fragments }))}</div>
      <div class="sources">${a.groups.map((g, gi) => sourceView(g, i, gi, m)).join("")}</div>
      ${approx ? `<div class="approx-note"><span class="fn approx" aria-hidden="true">1</span>${esc(t("answer.approx_note"))}</div>` : a.cited ? "" : `<div class="approx-note">${esc(t("answer.no_citations"))}</div>`}
      ${actionsView(m, i, true)}</div>`;
  }

  function sourceView(g, mi, gi, m) {
    const open = m.open === gi;
    return `<div class="source" open-state="${open}">
      <button class="source-head" data-act="toggle-src" data-i="${mi}" data-g="${gi}" aria-expanded="${open}">
        <span class="n">${esc((g.numbers || [g.n]).map((n) => `[${n}]`).join(" "))}</span>${g.filetype ? `<span class="filetype">${esc(g.filetype)}</span>` : ""}<span class="name" title="${esc(g.name)}">${esc(g.stem)}${g.collection_name ? `<small class="source-collection">${esc(sourceCollectionLabel(g))}</small>` : ""}</span>
        <span class="pages">${g.pages.length ? esc(t("answer.pages", { pages: g.pages.join(", ") })) : ""}</span>${icon("chev", "icon chev")}</button>
      ${open ? `<div class="source-body">${g.fragments.map((f, fi) => `<div><div class="quote">${f.left ? "…" + esc(f.left) + " " : ""}<b>${esc(f.text)}</b>${f.right ? " " + esc(f.right) + "…" : ""}</div>
        ${previewCollection(g) ? `<button class="page-link" data-act="open-fragment" data-i="${mi}" data-g="${gi}" data-f="${fi}">${esc(f.page ? t("answer.open_page", { page: f.page }) : t("answer.open_doc"))} →</button>` : ""}</div>`).join("")}</div>` : ""}
    </div>`;
  }

  function actionsView(m, i, reformat) {
    const a = m.answer;
    const canRate = a.answer_id != null;
    return `<div class="msg-actions">
      <button class="icon-btn" data-act="copy" data-i="${i}" aria-label="${esc(t("answer.copy"))}">${icon("copy")}</button>
      ${canRate ? `<button class="icon-btn" data-act="rate-up" data-i="${i}" aria-label="${esc(t("answer.useful"))}" aria-pressed="${m.rating === 1}">${icon("up")}</button>
      <button class="icon-btn" data-act="rate-down" data-i="${i}" aria-label="${esc(t("answer.not_useful"))}" aria-pressed="${m.rating === 0}">${icon("dn")}</button>` : ""}
      <span class="meta">${esc(fmtById(a.format).label)}${a.generation_time != null ? " · " + esc(t("answer.time", { time: seconds(a.generation_time) })) : ""}</span></div>
      ${m.feedback ? `<form class="feedback" data-i="${i}"><label class="sr-only" for="fb${i}">${esc(t("answer.feedback.label"))}</label><input class="input input-sm" id="fb${i}" maxlength="2000" placeholder="${esc(t("answer.feedback.placeholder"))}"><button class="btn btn-sm" type="submit">${esc(t("ui.send"))}</button></form>` : ""}
      ${reformat && a.question ? `<div class="reformat"><span>${esc(t("format.other"))}</span>${CFG.formats.filter((f) => f.id !== a.format).map((f) =>
        `<button class="chip-link" data-act="reformat" data-i="${i}" data-f="${esc(f.id)}">${esc(f.label)}</button>`).join("")}</div>` : ""}`;
  }

  /* ---------- Panel: documents and preview ---------- */
  function panelView() {
    if (!state.panel || state.noAccess || state.loading) return `<aside class="panel" aria-hidden="true"></aside>`;
    if (state.panel === "doc") return docView();
    const head = `<div class="panel-head"><h2>${esc(t("docs.title"))}</h2><button class="icon-btn" data-act="close-panel" aria-label="${esc(t("docs.collapse"))}">${icon("x")}</button></div>`;
    if (!state.baseNames.length) return `<aside class="panel">${head}<div class="panel-body"><p class="small muted">${esc(t("docs.unknown_base"))}</p></div></aside>`;
    if (docsFailed()) return `<aside class="panel">${head}<div class="panel-body"><p role="status">${esc(t("docs.load_error"))}</p><button class="btn btn-sm" data-act="retry-docs">${esc(t("ui.retry"))}</button></div></aside>`;
    if (!docsReady()) return `<aside class="panel">${head}<div class="panel-body"><span class="spinner" role="status" aria-label="${esc(t("ui.loading"))}"></span></div></aside>`;
    const length = docs().length;
    const n = selectedCount();
    const groups = bases();
    const multi = groups.length > 1;
    const q = state.docFilter.trim().toLowerCase();
    const sections = groups.map((c, i) => {
      const list = docsFor(c.name).filter((d) =>
        [d.name, d.relative_path, d.category].some((value) => value?.toLowerCase().includes(q))
      );
      if (q && !list.length) return "";
      return `<section class="doc-group" data-doc-group="${esc(c.name)}">
        <div class="panel-sub">
          <div><b>${esc(c.display_name)}</b>${!multi && c.description ? " · " + esc(c.description) : ""}</div>
          ${multi && docsFor(c.name).length ? `<input type="checkbox" class="check" id="doc-group-${i}" data-doc-select-group="${esc(c.name)}" aria-label="${esc(t("docs.select_group", { base: c.display_name }))}" ${sel(c.name).size === docsFor(c.name).length ? "checked" : ""}>` : ""}
        </div>
        ${list.length ? list.map((d) => {
          const hint = d.relative_path || d.category || "";
          const title = hint ? `${d.name} (${hint})` : d.name;
          return `<div class="doc-row">
            <button class="doc-open" data-act="open-doc" data-collection="${esc(c.name)}" data-doc="${esc(d.name)}" ${d.id != null ? `data-doc-id="${esc(d.id)}"` : ""} title="${esc(title)}">${d.filetype ? `<span class="filetype">${esc(d.filetype)}</span>` : ""}<span>${esc(d.stem)}${hint ? ` <small class="muted">(${esc(hint)})</small>` : ""}</span></button>
            <input type="checkbox" class="check" id="doc-${i}-${d.index}" data-collection="${esc(c.name)}" data-doc-check="${esc(d.key)}" aria-label="${esc(t("docs.include", { name: multi ? `${c.display_name} — ${d.stem}` : d.stem }))}" ${sel(c.name).has(d.key) ? "checked" : ""}></div>`;
        }).join("") : `<p class="small muted">${esc(t("docs.empty"))}</p>`}
      </section>`;
    }).join("");
    return `<aside class="panel" aria-label="${esc(t("docs.title"))}">${head}
      <div class="panel-body">
        ${length > 10 || (multi && length > 0) ? `<div style="position:relative;margin-bottom:8px"><svg class="icon" aria-hidden="true" style="position:absolute;left:12px;top:9px;color:var(--text-muted)"><use href="#i-search"/></svg><input class="input input-sm" id="docfilter" placeholder="${esc(t("docs.search"))}" value="${esc(state.docFilter)}" aria-label="${esc(t("docs.search"))}" style="width:100%;padding-left:36px"></div>` : ""}
        ${length ? `<label class="doc-select-all"><span>${esc(t("docs.select_all"))} <span class="muted" style="font-weight:400">(${n} / ${length})</span></span>
          <input type="checkbox" class="check" id="selall" ${n === length ? "checked" : ""}></label>` : ""}
        ${sections || `<p class="small muted">${esc(t("docs.no_match"))}</p>`}
      </div>
      <div class="panel-foot">${esc(t("docs.footer"))}</div></aside>`;
  }

  function docView() {
    const d = state.doc;
    const head = `<div class="panel-head"><button class="btn btn-sm btn-ghost" data-act="back">${icon("back")} ${esc(t("docs.title"))}</button>
      <button class="icon-btn" data-act="close-panel" aria-label="${esc(t("doc.close"))}">${icon("x")}</button></div>`;
    if (d.loading) return `<aside class="panel">${head}<div class="panel-body"><span class="spinner" role="status" aria-label="${esc(t("ui.loading"))}"></span></div></aside>`;
    if (d.error) return `<aside class="panel">${head}<div class="panel-body"><div class="notice notice-error">${icon("warn")}<div><b>${esc(t(d.error === "not_found" || d.error === "backend" ? "error.document.title" : `error.${d.error}.title`))}</b><br>${esc(d.message || t("error.document.text"))}</div></div></div></aside>`;
    let quoteShown = false;
    const pages = d.pages.map((p) => {
      let body = esc(p.content);
      if (d.highlight && !quoteShown && p.page === d.from) {
        const hit = findQuote(p.content, d.highlight);
        if (hit) { body = esc(p.content.slice(0, hit[0])) + `<mark class="hl" id="hl">${esc(p.content.slice(hit[0], hit[1]))}</mark>` + esc(p.content.slice(hit[1])); quoteShown = true; }
      }
      return `<article class="doc-page"><h4>${esc(t("doc.page", { page: p.page }))}</h4><div style="white-space:pre-wrap">${body}</div></article>`;
    }).join("");
    const quoteBox = d.highlight && !quoteShown ? `<div class="notice" style="margin-bottom:12px">${icon("info")}<div><b>${esc(t("doc.quote"))}</b><br><mark class="hl" id="hl">${esc(d.highlight)}</mark></div></div>` : "";
    return `<aside class="panel" aria-label="${esc(t("doc.preview"))}">${head}
      <div class="panel-body">
        <h2 class="display" style="font-size:21px;margin:0 4px 8px">${esc(stemOf(d.name))}</h2>
        <div class="doc-meta">${esc(collectionByName(d.collection)?.display_name || d.collection)} · ${typeOf(d.name) ? `<span class="filetype">${esc(typeOf(d.name))}</span>` : ""}${esc(t("doc.page_of", { page: d.from, total: d.total ?? "?" }))}${d.approx ? " · " + esc(t("doc.approx")) : ""}</div>
        ${quoteBox}${pages || `<p class="small muted">${esc(t("doc.empty"))}</p>`}
        ${d.next ? `<div style="text-align:center"><button class="btn btn-sm" data-act="more-pages">${esc(t("doc.more"))}</button></div>` : ""}
      </div>
      <div class="panel-foot">${esc(t("doc.extracted"))}</div></aside>`;
  }

  /* ---------- Actions ---------- */
  function applySavedDocs(name) {
    const wanted = state.restoredDocs.get(name);
    const keys = wanted == null ? null : new Set(wanted);
    state.selected.set(name, new Set(docsFor(name).filter((d) => !keys || keys.has(d.name) || keys.has(d.key)).map((d) => d.key)));
  }

  function loadDocs(name) {
    if (state.docs.has(name)) return;
    if (state.docLoads.has(name)) return state.docLoads.get(name);
    state.docErrors.delete(name);
    const pending = (async () => {
      const r = await api(`/ui-api/documents?collection=${encodeURIComponent(name)}`);
      if (r.ok && Array.isArray(r.data?.documents)) {
        state.docs.set(name, r.data.documents.map((d, i) => ({ ...d, index: i, key: docKey(d, i) })));
        if (!state.selected.has(name)) applySavedDocs(name);
      } else {
        state.docErrors.add(name);
      }
      state.docLoads.delete(name);
      if (state.baseNames.includes(name)) render();
    })();
    state.docLoads.set(name, pending);
    return pending;
  }

  function loadScopeDocs() { state.baseNames.forEach(loadDocs); }

  function selectDocs(names, checked) {
    if (!names.length || !docsReady()) return;
    for (const name of names) {
      state.selected.set(name, new Set(checked ? docsFor(name).map((d) => d.key) : []));
    }
    scopeChanged(names); render();
  }

  async function loadChats() {
    const r = await api("/ui-api/chats");
    if (r.ok) { state.chats = r.data.chats; render(); }
  }

  async function send(question, format = state.format) {
    question = question.trim();
    if (!question || state.waiting || state.openingChat || !docsReady() || noDocumentsSelected() || (!state.baseNames.length && state.chatId === null)) return;
    state.popover = false;
    const names = state.baseNames;
    const baseLabel = baseTitle();
    const chosen = selectedCount();
    const scope = names.length > 1
      ? { collection_names: names, multi_collection_mode: state.mode }
      : names.length === 1 ? { collection: names[0] } : {};
    // For each collection, omit unchanged defaults; null clears a checkbox
    // restriction. A list (possibly empty) is an explicit selection.
    const filters = [];
    for (const name of names) {
      const rows = docsFor(name), keys = sel(name);
      if (keys.size < rows.length) {
        filters.push([name, [...new Set(rows.filter((d) => keys.has(d.key)).map((d) => d.name))]]);
      } else if (state.editedDocs.has(name)) {
        filters.push([name, null]);
      }
    }
    if (filters.length) {
      if (names.length > 1) scope.documents_by_collection = Object.fromEntries(filters);
      else scope.documents = filters[0][1];
    }
    const label = names.length
      ? t("wait.searching", { n: chosen, word: t("word.document.loc"), base: baseLabel })
      : t("wait.searching_chat");
    state.messages.push({ role: "user", text: question, format });
    const thinking = { role: "thinking", seconds: 0, label };
    state.messages.push(thinking);
    const controller = new AbortController();
    const started = Date.now();
    const timer = setInterval(() => {
      thinking.seconds = Math.floor((Date.now() - started) / 1000);
      const el = $(".thinking .timer");
      if (el) el.textContent = `${thinking.seconds} s`;
      if (thinking.seconds === 30) { state.scrollToEnd = false; render(); }
    }, 500);
    const hardTimeout = setTimeout(() => controller.abort("timeout"), (CFG.answerTimeoutS + 5) * 1000);
    const waiting = { controller, thinking };
    state.waiting = waiting;
    if ($("#q")) $("#q").value = "";
    render(true);

    const r = await api("/ui-api/ask", {
      method: "POST", signal: controller.signal,
      body: { question, ...scope, chat_id: state.chatId, format },
    });
    clearInterval(timer); clearTimeout(hardTimeout);
    if (state.waiting !== waiting) return;
    state.waiting = null;
    state.messages = state.messages.filter((m) => m !== thinking);
    if (r.ok) {
      const isNew = state.chatId === null;
      state.chatId = r.data.chat_id;
      state.messages.push({ role: "assistant", answer: r.data.answer, baseCount: names.length ? chosen : null });
      if (isNew) loadChats();
    } else if (r.error === "aborted" && controller.signal.reason !== "timeout") {
      toast(t("wait.stopped"));
    } else {
      const kind = r.error === "aborted" ? "timeout" : ["timeout", "unavailable", "forbidden", "no_documents", "no_collection"].includes(r.error) ? r.error : "backend";
      if (kind === "unavailable") state.offline = true;
      state.messages.push({ role: "error", kind, message: kind === "backend" ? r.message : "", question, format });
    }
    render(true);
  }

  function stop() {
    if (state.waiting) state.waiting.controller.abort("user");
  }

  function newChat(scope) {
    ++chatRevision;
    stop();
    state.waiting = null;
    state.openingChat = false;
    if (scope) store.set("rag-scope", JSON.stringify(scope));
    const chosen = scope || (state.baseNames.length ? { names: state.baseNames, mode: state.mode } : savedScope());
    state.baseNames = chosen.names;
    state.mode = chosen.mode;
    state.restoredDocs = new Map();
    state.docFilter = "";
    state.editedDocs.clear();
    state.resetPanelScroll = true;
    state.chatId = null; state.messages = []; state.popover = false;
    if (state.panel === "doc") state.panel = "docs";
    loadScopeDocs(); render(); $("#q")?.focus();
  }

  function applyBaseDraft() {
    const draft = state.baseDraft;
    if (!draft.names.size) return;
    // Keep the existing primary if it is still selected; append newly
    // selected collections in the same order as the picker.
    const names = [...new Set([...state.baseNames, ...state.collections.map((c) => c.name)])].filter((name) => draft.names.has(name));
    const mode = draft.mode;
    state.popover = false;
    render();
    if (names.length === state.baseNames.length && names.every((name, i) => name === state.baseNames[i]) && (names.length === 1 || mode === state.mode)) {
      $("#scope-picker")?.focus();
      return;
    }
    if (state.messages.length || state.chatId !== null) {
      confirmDialog(t("base.switch.title"), t("base.switch.text"), t("base.switch.ok"), () => newChat({ names, mode }));
    } else newChat({ names, mode });
  }

  async function openChat(id) {
    const revision = ++chatRevision;
    stop();
    state.openingChat = true; render();
    const r = await api(`/ui-api/chats/${id}`);
    if (revision !== chatRevision) return;
    state.openingChat = false;
    if (!r.ok) { render(); toast(t("error.backend.title")); return; }
    stop();
    state.waiting = null;
    const d = r.data;
    const names = d.collection_names?.length ? d.collection_names : d.collection ? [d.collection] : [];
    const known = names.length && names.every(collectionByName);
    state.chatId = id;
    state.popover = false;
    state.docFilter = "";
    state.editedDocs.clear();
    if (state.panel === "doc") state.panel = "docs";
    state.baseNames = known ? names : [];
    state.mode = modeOf(d.multi_collection_mode);
    const savedDocs = new Map(Object.entries(d.documents_by_collection || {}));
    state.restoredDocs = new Map(state.baseNames.map((name) => [
      name, savedDocs.has(name) ? savedDocs.get(name) : d.documents,
    ]));
    for (const name of state.baseNames) {
      if (state.docs.has(name)) applySavedDocs(name);
      else state.selected.delete(name);
    }
    state.messages = d.messages.map((m) => m.role === "user" ? { role: "user", text: m.text }
      : m.legacy ? { role: "assistant", legacy: true, html: m.html, plain: m.plain, question: m.question }
      : { role: "assistant", answer: m.answer });
    if (!known) state.messages.push({ role: "notice", text: t("history.unknown_base") });
    state.resetPanelScroll = true;
    loadScopeDocs(); render(true);
  }

  function documentUrl(d, page) {
    const params = new URLSearchParams({ collection: d.collection, name: d.name, from_page: String(page) });
    if (d.id != null) params.set("document_id", d.id);
    return `/ui-api/document?${params}`;
  }

  async function openDoc(collection, name, page = 1, highlight = null, approx = false, docId = null) {
    if (!collection) return;
    state.panel = "doc";
    const doc = { collection, name, id: docId, from: page, pages: [], highlight, approx, loading: true };
    state.doc = doc;
    state.resetPanelScroll = true;
    render();
    const r = await api(documentUrl(doc, page));
    if (state.doc !== doc || state.panel !== "doc") return;
    if (!r.ok) { Object.assign(doc, { loading: false, error: r.error, message: r.error === "backend" ? r.message : "" }); render(); return; }
    Object.assign(doc, { loading: false, pages: r.data.pages, total: r.data.total_pages, next: r.data.next_page });
    state.resetPanelScroll = true;
    render();
    $("#hl")?.scrollIntoView({ block: "center" });
  }

  async function morePages() {
    const d = state.doc, next = d.next;
    const r = await api(documentUrl(d, next));
    if (r.ok && state.doc === d && state.panel === "doc" && d.next === next) {
      d.pages.push(...r.data.pages); d.next = r.data.next_page; state.scrollToEnd = false; render();
    }
  }

  function scopeChanged(names) {
    names.forEach((name) => state.editedDocs.add(name));
    if (!state.messages.length) return;
    const n = selectedCount(), total = docs().length;
    const text = n === total ? t("scope.line.all", { n: total, word: docsWord(total) }) : t("scope.line.some", { n, total, word: t("word.document.many") });
    const last = state.messages[state.messages.length - 1];
    if (last.role === "scope") last.text = text; else state.messages.push({ role: "scope", text });
  }

  async function rate(i, value, comment) {
    const m = state.messages[i];
    const r = await api("/ui-api/rate", { method: "POST", body: { answer_id: m.answer.answer_id, value, comment } });
    if (r.ok) toast(comment ? t("answer.feedback.sent") : t("answer.rated"));
    else toast(t("error.backend.title"));
  }

  function plainOf(m) {
    if (m.legacy) return m.plain;
    return m.answer.plain;
  }

  function copyAll() {
    const lines = [];
    for (const m of state.messages) {
      if (m.role === "user") lines.push(`${t("copy.question")}: ${m.text}`);
      if (m.role === "assistant") {
        lines.push(`${t("copy.answer")}: ${plainOf(m)}`);
        if (m.answer && m.answer.groups.length) lines.push(`${t("copy.sources")}:\n` + m.answer.groups.map((g) => `${(g.numbers || [g.n]).map((n) => `[${n}]`).join(" ")} ${g.collection_name ? (sourceCollectionLabel(g)) + " · " : ""}${g.stem}${g.pages.length ? ", " + t("answer.pages", { pages: g.pages.join(", ") }) : ""}`).join("\n"));
      }
    }
    if (state.baseNames.length) lines.push(`${t("base.label")}: ${baseTitle()}`);
    copyText(lines.join("\n\n"), t("chat.copied_with_sources"));
  }

  function copyText(text, message) {
    const done = () => toast(message);
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text, done));
    else fallbackCopy(text, done);
  }

  function fallbackCopy(text, done) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch { toast(t("error.copy")); }
    ta.remove();
  }

  let toastTimer;
  function toast(text) {
    const o = $("#overlay");
    o.querySelector(".toast")?.remove();
    o.insertAdjacentHTML("beforeend", `<div class="toast" role="status">${esc(text)}</div>`);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => o.querySelector(".toast")?.remove(), 3500);
  }

  function confirmDialog(title, text, ok, onOk, cancel = true) {
    const o = $("#overlay");
    o.querySelector(".dialog-backdrop")?.remove();
    o.insertAdjacentHTML("beforeend", `<div class="dialog-backdrop"><div class="dialog" role="alertdialog" aria-modal="true" aria-labelledby="dlg-t">
      <h3 id="dlg-t">${esc(title)}</h3><p>${esc(text)}</p>
      <div class="actions">${cancel ? `<button class="btn" data-d="cancel">${esc(t("ui.cancel"))}</button>` : ""}<button class="btn btn-primary" data-d="ok">${esc(ok)}</button></div></div></div>`);
    const bd = o.querySelector(".dialog-backdrop");
    bd.querySelector(cancel ? '[data-d="cancel"]' : '[data-d="ok"]').focus();
    bd.addEventListener("click", (e) => {
      const d = e.target.closest("[data-d]")?.dataset.d;
      if (d || (e.target === bd && cancel)) {
        bd.remove();
        if (d === "ok") onOk();
        else $("#scope-picker")?.focus();
      }
    });
  }

  let expiredShown = false;
  function sessionExpired() {
    if (expiredShown) return;
    expiredShown = true;
    confirmDialog(t("error.session.title"), t("error.session.text"), t("login.submit"), () => { location.href = "/login"; }, false);
  }

  /* ---------- Events ---------- */
  function bind() {
    const q = $("#q");
    if (q) {
      q.addEventListener("input", () => autosize(q));
      q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(q.value); } });
    }
    $("#docfilter")?.addEventListener("input", (e) => { state.docFilter = e.target.value; render(); });
    $("#base-filter")?.addEventListener("input", (e) => { state.baseDraft.filter = e.target.value; render(); });
    $("#base-mode")?.addEventListener("change", (e) => { state.baseDraft.mode = modeOf(e.target.value); });
    document.querySelectorAll("[data-base-check]").forEach((c) => c.addEventListener("change", () => {
      const selected = state.baseDraft.names;
      c.checked ? selected.add(c.dataset.baseCheck) : selected.delete(c.dataset.baseCheck);
      render();
    }));
    const all = $("#selall");
    if (all) {
      all.indeterminate = selectedCount() > 0 && !allSelected();
      all.addEventListener("change", () => selectDocs(state.baseNames, all.checked));
    }
    document.querySelectorAll("[data-doc-select-group]").forEach((c) => {
      const name = c.dataset.docSelectGroup, selected = sel(name).size;
      c.indeterminate = selected > 0 && selected < docsFor(name).length;
      c.addEventListener("change", () => selectDocs([name], c.checked));
    });
    document.querySelectorAll("[data-doc-check]").forEach((c) => c.addEventListener("change", () => {
      const s = sel(c.dataset.collection);
      c.checked ? s.add(c.dataset.docCheck) : s.delete(c.dataset.docCheck);
      scopeChanged([c.dataset.collection]); render();
    }));
    document.querySelectorAll("form.feedback").forEach((f) => f.addEventListener("submit", (e) => {
      e.preventDefault();
      const i = +f.dataset.i;
      const comment = f.querySelector("input").value;
      state.messages[i].feedback = false; render();
      rate(i, 0, comment);
    }));
  }

  function autosize(q) { q.style.height = "auto"; q.style.height = Math.min(q.scrollHeight, 200) + "px"; }

  document.addEventListener("click", (e) => {
    const el = e.target.closest("[data-act],[data-chat],[data-format],.fn[data-fn]");
    if (state.popover && !e.target.closest(".popover,[data-act^='popover']")) { state.popover = false; if (!el) { render(); return; } }
    if (!el) return;
    if (el.matches(".fn[data-fn]")) {
      const mi = +el.closest(".msg-assistant").dataset.i;
      const answer = state.messages[mi].answer;
      const source = answer.citations?.[el.dataset.fn] || answer.groups.find((x) => x.n === +el.dataset.fn);
      const collection = source && previewCollection(source);
      if (collection) openDoc(collection, source.name, source.page || 1, source.quote, answer.approx ?? true, source.document_id);
      else toast(t("docs.unknown_base"));
      return;
    }
    if (el.dataset.format) { state.format = el.dataset.format; store.set("rag-format", state.format); state.popover = false; render(); $("#q")?.focus(); return; }
    if (el.dataset.chat) { openChat(+el.dataset.chat); return; }
    const a = el.dataset.act, i = el.dataset.i !== undefined ? +el.dataset.i : null, m = i !== null ? state.messages[i] : null;
    switch (a) {
      case "send": send($("#q").value); break;
      case "stop": stop(); break;
      case "new": newChat(); break;
      case "popover-base": {
        if (!state.baseNames.length) break;
        const open = state.popover !== "base";
        state.popover = open ? "base" : false;
        if (open) state.baseDraft = { names: new Set(state.baseNames), mode: state.mode, filter: "" };
        if (!state.panel) state.panel = "docs";
        render(); (open ? $("#base-filter") : $("#scope-picker"))?.focus(); break;
      }
      case "base-all": state.collections.filter(baseMatches).forEach((c) => state.baseDraft.names.add(c.name)); render(); break;
      case "base-clear": state.baseDraft.names.clear(); render(); $("#base-filter")?.focus(); break;
      case "base-apply": applyBaseDraft(); break;
      case "retry-docs": loadScopeDocs(); render(); break;
      case "popover-format": state.popover = state.popover === "format" ? false : "format"; render(); break;
      case "open-docs": state.panel = "docs"; store.set("rag-panel", "open"); render(); break;
      case "close-panel": state.panel = null; store.set("rag-panel", "closed"); render(); break;
      case "back": state.panel = "docs"; render(); break;
      case "open-doc": openDoc(el.dataset.collection, el.dataset.doc, 1, null, false, el.dataset.docId ? +el.dataset.docId : null); break;
      case "open-fragment": { const g = m.answer.groups[+el.dataset.g], f = g.fragments[+el.dataset.f]; openDoc(previewCollection(g), g.name, f.page || 1, f.text, false, g.document_id); break; }
      case "more-pages": morePages(); break;
      case "toggle-src": m.open = m.open === +el.dataset.g ? null : +el.dataset.g; state.scrollToEnd = false; render(); break;
      case "copy": copyText(plainOf(m), t("answer.copied")); break;
      case "copy-all": copyAll(); break;
      case "rate-up": m.rating = 1; m.feedback = false; state.scrollToEnd = false; render(); rate(i, 1, null); break;
      case "rate-down": m.rating = 0; m.feedback = true; state.scrollToEnd = false; render(); $(`#fb${i}`)?.focus(); break;
      case "reformat": send(m.answer.question, el.dataset.f); break;
      case "retry": {
        const q = m.question || m.answer?.question; const f = m.format;
        state.messages = state.messages.filter((x) => x.role !== "error");
        send(q, f || state.format); break;
      }
      case "edit": {
        const q = m.question || m.answer?.question || "";
        state.messages = state.messages.filter((x) => x.role !== "error"); render();
        const ta = $("#q"); ta.value = q; autosize(ta); ta.focus(); break;
      }
      case "select-all": selectDocs(state.baseNames, true); break;
      case "more-chats": state.showAllChats = true; render(); break;
      case "theme": {
        const r = document.documentElement;
        const dark = r.dataset.theme ? r.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
        r.dataset.theme = dark ? "light" : "dark";
        store.set("rag-theme", r.dataset.theme);
        store.set("radlab-theme", r.dataset.theme);
        break;
      }
      case "logout": $("#logout-form").submit(); break;
      case "recheck": checkHealth(true); break;
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const dlg = $(".dialog-backdrop");
    if (dlg && dlg.querySelector('[data-d="cancel"]')) { dlg.remove(); $("#scope-picker")?.focus(); return; }
    if (state.popover) {
      const wasBase = state.popover === "base";
      state.popover = false; render();
      if (wasBase) $("#scope-picker")?.focus();
      return;
    }
    if (state.panel === "doc") { state.panel = "docs"; render(); }
  });

  /* ---------- Helpers ---------- */
  function stemOf(name) { return name.replace(/\.[A-Za-z0-9]{1,5}$/, ""); }
  function typeOf(name) { const m = name.match(/\.([A-Za-z0-9]{1,5})$/); return m ? m[1].toUpperCase() : ""; }
  function initials(name) { return (name || "?").split(/[\s._@-]+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("") || "?"; }

  function dateGroup(iso) {
    if (!iso) return "history.older";
    const d = new Date(iso), now = new Date();
    const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((day(now) - day(d)) / 86400000);
    if (diff <= 0) return "history.today";
    if (diff === 1) return "history.yesterday";
    if (diff < 7) return "history.week";
    return "history.older";
  }

  /* Quote in the page text: matching resilient to spacing and line-break differences (until CR-02). */
  function findQuote(content, quote) {
    const norm = (s) => s.toLowerCase().replace(/\s+/g, " ");
    const hay = norm(content), needle = norm(quote).trim();
    if (!needle) return null;
    for (const len of [needle.length, 160, 80]) {
      const part = needle.slice(0, Math.min(len, needle.length));
      const at = hay.indexOf(part);
      if (at >= 0) return mapRange(content, at, at + (len === needle.length ? needle.length : part.length));
    }
    return null;
  }

  function mapRange(content, start, end) {
    // Positions in the normalized text -> positions in the original.
    let ni = 0, s = -1, inSpace = false;
    for (let i = 0; i < content.length; i++) {
      const space = /\s/.test(content[i]);
      if (space && inSpace) continue;
      inSpace = space;
      if (ni === start && s < 0) s = i;
      ni++;
      if (ni === end) return [s < 0 ? i : s, i + 1];
    }
    return s >= 0 ? [s, content.length] : null;
  }

  async function checkHealth(manual) {
    const r = await fetch("/ui-api/health", { credentials: "same-origin" }).then((x) => x.ok, () => false);
    state.offline = !r;
    if (manual || !r) render();
  }

  /* ---------- Start ---------- */
  async function init() {
    render();
    const [cols] = await Promise.all([api("/ui-api/collections"), checkHealth(false)]);
    state.loading = false;
    if (!cols.ok) {
      if (cols.error === "forbidden") state.noAccess = true;
      else if (cols.error === "unavailable" || cols.error === "timeout") state.offline = true;
      render(); return;
    }
    state.collections = cols.data.collections;
    if (!state.collections.length) { state.noAccess = true; render(); return; }
    const saved = savedScope();
    state.baseNames = saved.names;
    state.mode = saved.mode;
    loadScopeDocs(); render();
    loadChats();
  }

  init();
})();
