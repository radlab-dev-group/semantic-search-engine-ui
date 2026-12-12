/* Semantic Search Engine UI — client side behaviour
   Theme, navigation, tabs, sliders, conditional form fields, collection
   filters, form busy states. No framework, no build step. */

const THEME_KEY = "sse-theme";
const THEME_ORDER = ["auto", "light", "dark"];

/* ------------------------------------------------------------------- i18n */
// Texts of the current interface language, rendered by base.html from
// app/locales/<lang>.json (section "js"). Plural entries hold CLDR forms
// (one / few / many / other) selected with Intl.PluralRules.
const I18N = (() => {
  try {
    return JSON.parse(document.getElementById("i18n-data")?.textContent || "{}");
  } catch (error) {
    return {};
  }
})();
const LANG = I18N.lang || document.documentElement.lang || "en";
const TEXTS = I18N.texts || {};

function fill(template, vars) {
  return String(template).replace(/\{(\w+)\}/g, (match, name) =>
    name in vars ? String(vars[name]) : match
  );
}

function t(key, vars = {}, fallback = key) {
  const value = TEXTS[key];
  if (value === undefined || value === null) return fill(fallback, vars);
  if (typeof value === "object") {
    const n = Number(vars.n) || 0;
    let category = "other";
    try {
      category = new Intl.PluralRules(LANG).select(n);
    } catch (error) {
      category = n === 1 ? "one" : "other";
    }
    return fill(value[category] ?? value.other ?? value.many ?? fallback, vars);
  }
  return fill(value, vars);
}

/* ------------------------------------------------------------------ theme */
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch (error) {
    // The selected theme still applies when browser storage is unavailable.
  }
}

function initThemeToggle() {
  const button = document.querySelector(".theme-toggle");
  if (!button) return;
  button.addEventListener("click", () => {
    const current = document.documentElement.dataset.theme || "auto";
    const next = THEME_ORDER[(THEME_ORDER.indexOf(current) + 1) % THEME_ORDER.length];
    applyTheme(next);
    button.setAttribute("title", themeTitle(next));
  });
  button.setAttribute("title", themeTitle(document.documentElement.dataset.theme || "auto"));
}

function themeTitle(theme) {
  return t("theme_title", { theme: t(`theme_${theme}`, {}, theme) }, "Theme: {theme} (click to change)");
}

/* ------------------------------------------------------------ navigation */
function initNavToggle() {
  const toggle = document.querySelector(".nav-toggle");
  const nav = document.querySelector("#primary-nav");
  if (!toggle || !nav) return;

  toggle.addEventListener("click", () => {
    const open = nav.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(open));
  });
  nav.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      nav.classList.remove("is-open");
      toggle.setAttribute("aria-expanded", "false");
    }
  });
}

/* ------------------------------------------------------------------ tabs */
// ARIA tabs: a [data-tabs] list of [role="tab"] buttons, each controlling the
// panel referenced by aria-controls. Only one panel is visible at a time.
function initTabs() {
  document.querySelectorAll("[data-tabs]").forEach((tabList) => {
    const tabs = Array.from(tabList.querySelectorAll('[role="tab"]'));
    const panels = tabs
      .map((tab) => document.getElementById(tab.getAttribute("aria-controls")))
      .filter(Boolean);
    if (!tabs.length) return;

    const activate = (tab, moveFocus) => {
      const target = tab.getAttribute("aria-controls");
      tabs.forEach((candidate) => {
        const selected = candidate === tab;
        candidate.classList.toggle("is-active", selected);
        candidate.setAttribute("aria-selected", String(selected));
        candidate.tabIndex = selected ? 0 : -1;
      });
      panels.forEach((panel) => panel.classList.toggle("is-active", panel.id === target));
      if (moveFocus) tab.focus();
    };

    tabs.forEach((tab, position) => {
      tab.addEventListener("click", () => activate(tab, false));
      tab.addEventListener("keydown", (event) => {
        const steps = { ArrowRight: 1, ArrowLeft: -1 };
        if (event.key in steps) {
          event.preventDefault();
          activate(tabs[(position + steps[event.key] + tabs.length) % tabs.length], true);
        } else if (event.key === "Home") {
          event.preventDefault();
          activate(tabs[0], true);
        } else if (event.key === "End") {
          event.preventDefault();
          activate(tabs[tabs.length - 1], true);
        }
      });
    });
  });
}

/* --------------------------------------------------- expandable table text */
function initClamps() {
  document.querySelectorAll("[data-clamp]").forEach((element) => {
    const toggle = () => {
      const opened = element.classList.toggle("is-open");
      element.setAttribute("aria-expanded", String(opened));
    };
    element.addEventListener("click", toggle);
    element.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        toggle();
      }
    });
  });
}

/* ------------------------------------------------ score bars (0..1 values) */
// With data-score-max the bar is relative to the best hit: engine scores
// (e.g. after rank fusion) can be tiny in absolute terms.
function initScoreBars() {
  document.querySelectorAll("[data-score]").forEach((bar) => {
    const value = Number(bar.dataset.score);
    if (!Number.isFinite(value)) return;
    const max = Number(bar.dataset.scoreMax);
    const ratio = Number.isFinite(max) && max > 0
      ? value / max
      : value > 1 ? value / 100 : value;
    bar.style.setProperty("--score", `${Math.max(0, Math.min(1, ratio)) * 100}%`);
  });
}

/* ------------------------------------------------- results: view switch */
// [data-view-switch] holds [data-view] buttons and [data-view-panel] blocks;
// the chosen view is remembered for the next search.
function initViewSwitches() {
  document.querySelectorAll("[data-view-switch]").forEach((root, index) => {
    const buttons = Array.from(root.querySelectorAll("[data-view]"));
    const panels = Array.from(root.querySelectorAll("[data-view-panel]"));
    const key = `sse-view-${root.closest("[role='tabpanel']")?.id || index}`;

    const show = (view) => {
      buttons.forEach((button) => {
        const active = button.dataset.view === view;
        button.classList.toggle("is-active", active);
        button.setAttribute("aria-pressed", String(active));
      });
      panels.forEach((panel) => {
        panel.hidden = panel.dataset.viewPanel !== view;
      });
    };

    buttons.forEach((button) =>
      button.addEventListener("click", () => {
        show(button.dataset.view);
        try {
          localStorage.setItem(key, button.dataset.view);
        } catch (error) {
          /* storage unavailable */
        }
      })
    );

    let saved = null;
    try {
      saved = localStorage.getItem(key);
    } catch (error) {
      /* storage unavailable */
    }
    if (saved && buttons.some((button) => button.dataset.view === saved)) show(saved);
  });
}

/* ------------------------------------------- results: filter by document */
function initHitFilters() {
  document.querySelectorAll("[data-view-switch]").forEach((root) => {
    let activeDoc = "";
    let activeColl = "";

    const applyHitVisibility = () => {
      root.querySelectorAll("[data-hit]").forEach((hit) => {
        const matchDoc = !activeDoc || hit.dataset.doc === activeDoc;
        const matchColl = !activeColl || hit.dataset.coll === activeColl;
        hit.hidden = !(matchDoc && matchColl);
      });
    };

    root.querySelectorAll(".doc-filter [data-hit-filter]").forEach((chip, _, all) => {
      chip.addEventListener("click", () => {
        activeDoc = chip.dataset.hitFilter || "";
        all.forEach((other) => {
          const active = other === chip;
          other.classList.toggle("is-active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        applyHitVisibility();
      });
    });

    root.querySelectorAll(".coll-filter [data-hit-coll-filter]").forEach((chip, _, all) => {
      chip.addEventListener("click", () => {
        activeColl = chip.dataset.hitCollFilter || "";
        all.forEach((other) => {
          const active = other === chip;
          other.classList.toggle("is-active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        applyHitVisibility();
      });
    });
  });

  document.querySelectorAll("[data-hits]").forEach((list) => {
    list.querySelectorAll("[data-hit-doc-jump]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const currentHit = btn.closest("[data-hit]");
        if (!currentHit) return;
        const doc = currentHit.dataset.doc;
        if (!doc) return;
        const step = Number(btn.dataset.hitDocJump) || 0;
        const sameDocHits = Array.from(list.querySelectorAll("[data-hit]")).filter(
          (el) => el.dataset.doc === doc && !el.hidden
        );
        if (sameDocHits.length <= 1) return;
        const currentIdx = sameDocHits.indexOf(currentHit);
        if (currentIdx < 0) return;
        const nextIdx = ((currentIdx + step) % sameDocHits.length + sameDocHits.length) % sameDocHits.length;
        const targetHit = sameDocHits[nextIdx];
        if (targetHit) {
          targetHit.scrollIntoView({ behavior: "smooth", block: "center" });
          targetHit.classList.add("is-highlighted");
          setTimeout(() => targetHit.classList.remove("is-highlighted"), 2000);
        }
      });
    });
  });
}

/* ----------------------------------------- results: expand long passages */
function initHitExpanders() {
  document.querySelectorAll("[data-hit-expand]").forEach((button) => {
    const text = document.getElementById(button.getAttribute("aria-controls"));
    if (!text) return;
    const label = button.textContent;
    button.addEventListener("click", () => {
      const opened = text.classList.toggle("is-open");
      button.setAttribute("aria-expanded", String(opened));
      button.textContent = opened ? t("show_less", {}, "Show less") : label;
    });
  });
}

/* ------------------------- results: Markdown / context switches (toolbar) */
// [data-hits-toggle="markdown"] switches the passages between rendered
// Markdown and plain text, [data-hits-toggle="context"] shows / hides the
// left and right context. Both choices are remembered.
function initHitsToggles() {
  document.querySelectorAll("[data-hits-switches]").forEach((group) => {
    const root = group.closest("[data-view-switch]") || document;
    const list = root.querySelector("[data-hits]");
    if (!list) return;
    const classes = { markdown: "is-plain", context: "no-context" };

    group.querySelectorAll("[data-hits-toggle]").forEach((input) => {
      const name = input.dataset.hitsToggle;
      const key = `sse-hits-${name}`;
      const apply = () => list.classList.toggle(classes[name], !input.checked);
      try {
        const saved = localStorage.getItem(key);
        if (saved !== null) input.checked = saved === "on";
      } catch (error) {
        /* storage unavailable */
      }
      apply();
      input.addEventListener("change", () => {
        apply();
        try {
          localStorage.setItem(key, input.checked ? "on" : "off");
        } catch (error) {
          /* storage unavailable */
        }
      });
    });
  });
}

/* ------------------------------------ results: highlight the query words */
// Words of the question (4+ letters) are matched by their stem, so inflected
// forms ("ofertowe" / "ofertowego") are highlighted too. Works on text nodes
// only, the passage text is never parsed as HTML.
const HIGHLIGHT_STOPWORDS = new Set([
  "oraz", "jest", "jako", "które", "który", "która", "czego", "czym", "jaki", "jakie",
  "jaka", "kiedy", "gdzie", "dlaczego", "przez", "tego", "temu", "albo", "lub",
  "what", "which", "where", "when", "with", "from", "that", "this", "does", "have",
  "about", "there", "their", "sample", "question", "przykładowe", "pytanie",
  "jaką", "jakim", "jakich", "można", "należy",
]);

function initHighlights() {
  document.querySelectorAll("[data-highlight]").forEach((root) => {
    const stems = Array.from(
      new Set(
        (root.dataset.highlight.toLowerCase().match(/[\p{L}\p{N}]+/gu) || [])
          .filter((word) => word.length >= 4 && !HIGHLIGHT_STOPWORDS.has(word))
          .map((word) => word.slice(0, Math.max(4, word.length - 2)))
      )
    );
    if (!stems.length) return;

    const escaped = stems.map((stem) => stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(?:${escaped.join("|")})[\\p{L}\\p{N}]*`, "giu");

    root.querySelectorAll("[data-hit-text]").forEach((element) => {
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      const nodes = [];
      while (walker.nextNode()) nodes.push(walker.currentNode);

      nodes.forEach((node) => {
        const text = node.nodeValue;
        pattern.lastIndex = 0;
        if (!pattern.test(text)) return;
        pattern.lastIndex = 0;

        const fragment = document.createDocumentFragment();
        let last = 0;
        for (const match of text.matchAll(pattern)) {
          fragment.append(text.slice(last, match.index));
          const mark = document.createElement("mark");
          mark.className = "hit__mark";
          mark.textContent = match[0];
          fragment.append(mark);
          last = match.index + match[0].length;
        }
        fragment.append(text.slice(last));
        node.replaceWith(fragment);
      });
    });
  });
}

/* ---------------------------------------------------------- copy buttons */
function initCopyButtons(root = document) {
  root.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const target = document.getElementById(button.dataset.copy);
      if (!target) return;
      const text = target.innerText.trim();
      try {
        await navigator.clipboard.writeText(text);
      } catch (error) {
        const area = document.createElement("textarea");
        area.value = text;
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        area.remove();
      }
      const label = button.textContent;
      button.textContent = t("copied", {}, "Copied");
      button.disabled = true;
      window.setTimeout(() => {
        button.textContent = label;
        button.disabled = false;
      }, 1500);
    });
  });
}

/* --------------------------------------------------------------- sliders */
function paintRange(range) {
  const min = Number(range.min || 0);
  const max = Number(range.max || 100);
  const value = Number(range.value || 0);
  const ratio = max === min ? 0 : ((value - min) / (max - min)) * 100;
  range.style.setProperty("--range-progress", `${ratio}%`);
}

function initSliders() {
  document.querySelectorAll(".field-slider").forEach((row) => {
    const range = row.querySelector("input[type='range']");
    const output = row.querySelector("output");
    if (!range) return;

    const sync = () => {
      if (output) {
        output.textContent = `${range.value}${output.dataset.suffix || ""}`;
        // Values that differ from the default are marked (search params)
        const fallback = range.dataset.default;
        const changed = fallback !== undefined && Number(fallback) !== Number(range.value);
        output.classList.toggle("is-changed", changed);
        output.title = changed ? t("changed_title", { value: fallback }, "Default: {value}") : "";
      }
      paintRange(range);
    };
    range.addEventListener("input", sync);
    sync();
  });
}

/* ------------------------------------------------------- search params */
// Number stepper (− / +) and preset chips of "number of results".
function initSteppers(root) {
  root.querySelectorAll("[data-stepper]").forEach((stepper) => {
    const input = stepper.querySelector("input[type='number']");
    if (!input) return;
    const clamp = (value) => {
      const min = Number(input.min || 1);
      const max = Number(input.max || 100);
      return Math.min(max, Math.max(min, Math.round(value)));
    };
    stepper.querySelectorAll("[data-step]").forEach((button) => {
      button.addEventListener("click", () => {
        input.value = clamp((Number(input.value) || 0) + Number(button.dataset.step));
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
  });

  const chips = Array.from(root.querySelectorAll("[data-preset]"));
  const syncChips = () => {
    chips.forEach((chip) => {
      const input = document.getElementById(chip.dataset.presetFor);
      const active = input && Number(input.value) === Number(chip.dataset.preset);
      chip.classList.toggle("is-active", Boolean(active));
      chip.setAttribute("aria-pressed", active ? "true" : "false");
    });
  };
  chips.forEach((chip) => {
    chip.addEventListener("click", () => {
      const input = document.getElementById(chip.dataset.presetFor);
      if (!input) return;
      input.value = chip.dataset.preset;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });
  root.addEventListener("input", syncChips);
  syncChips();
}

// A <select multiple> shown as a searchable list of toggles. The native
// select stays in the form (hidden) and remains the source of truth, so
// the submitted data and the collection refresh (fillSelect) are unchanged.
function initPicker(select) {
  const picker = document.createElement("div");
  picker.className = "picker";
  picker.innerHTML = `
    <div class="picker__bar">
      <input type="search" class="picker__search" autocomplete="off">
      <button type="button" class="picker__clear" hidden></button>
    </div>
    <div class="picker__list" role="group"></div>
    <p class="picker__status"></p>`;
  const bar = picker.querySelector(".picker__bar");
  const search = picker.querySelector(".picker__search");
  const clear = picker.querySelector(".picker__clear");
  const list = picker.querySelector(".picker__list");
  const status = picker.querySelector(".picker__status");
  search.placeholder = t("picker_search", {}, "Search…");
  search.setAttribute("aria-label", t("picker_search", {}, "Search…"));
  clear.textContent = t("picker_clear", {}, "Clear");

  const label = select.id ? document.querySelector(`label[for='${select.id}']`) : null;
  if (label) {
    label.id = `${select.id}-label`;
    list.setAttribute("aria-labelledby", label.id);
    // The native select is hidden: the label focuses the picker instead
    label.addEventListener("click", (event) => {
      event.preventDefault();
      (bar.hidden ? list.querySelector(".picker__opt") : search)?.focus();
    });
  }

  const updateStatus = () => {
    const options = Array.from(select.options);
    const chosen = options.filter((option) => option.selected).length;
    const query = search.value.trim();
    const visible = list.querySelectorAll(".picker__opt:not([hidden])").length;
    clear.hidden = chosen === 0;
    picker.classList.toggle("has-selection", chosen > 0);
    if (!options.length) {
      status.textContent = t("picker_empty", {}, "No items.");
    } else if (query && !visible) {
      status.textContent = t("picker_nomatch", { query }, "Nothing matches “{query}”.");
    } else if (chosen) {
      status.textContent = t("picker_selected", { n: chosen, total: options.length }, "{n} of {total} selected");
    } else {
      status.textContent = t("picker_all", { n: options.length }, "No filter ({n})");
    }
  };

  const filter = () => {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    list.querySelectorAll(".picker__opt").forEach((button) => {
      const text = button.dataset.value.toLowerCase();
      button.hidden = !words.every((word) => text.includes(word));
    });
    updateStatus();
  };

  const render = () => {
    list.replaceChildren();
    Array.from(select.options).forEach((option) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "picker__opt";
      button.dataset.value = option.value;
      button.setAttribute("aria-pressed", option.selected ? "true" : "false");
      button.title = option.value;

      const check = document.createElement("span");
      check.className = "picker__check";
      check.setAttribute("aria-hidden", "true");
      const text = document.createElement("span");
      text.className = "picker__label";
      // "pl/01-context": the parent path is dimmed, the last part stands out
      const cut = option.value.lastIndexOf("/");
      if (cut > 0 && cut < option.value.length - 1) {
        const parent = document.createElement("span");
        parent.className = "picker__parent";
        parent.textContent = option.value.slice(0, cut + 1);
        text.append(parent, option.value.slice(cut + 1));
      } else {
        text.textContent = option.textContent;
      }
      button.append(check, text);

      button.addEventListener("click", () => {
        option.selected = !option.selected;
        button.setAttribute("aria-pressed", option.selected ? "true" : "false");
        select.dispatchEvent(new Event("change", { bubbles: true }));
        updateStatus();
      });
      list.appendChild(button);
    });
    bar.hidden = select.options.length <= 6;
    filter();
  };

  search.addEventListener("input", filter);
  // The picker is inside the search form: Enter must not run a search
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
    if (event.key === "Escape" && search.value) {
      event.preventDefault();
      search.value = "";
      filter();
    }
  });
  clear.addEventListener("click", () => {
    Array.from(select.options).forEach((option) => {
      option.selected = false;
    });
    render();
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  select.addEventListener("picker:refresh", () => {
    search.value = "";
    render();
  });

  select.classList.add("picker-native");
  select.tabIndex = -1;
  select.setAttribute("aria-hidden", "true");
  select.after(picker);
  const hint = picker.nextElementSibling;
  if (hint && hint.matches("[data-picker-hint]")) hint.hidden = true;
  render();
}

// One-line summaries in the headers of the parameter groups.
function initGroupSummaries(panel) {
  const field = (name) => panel.querySelector(`[name='${name}']`);
  const isOn = (name) => {
    const input = field(name);
    if (!input) return false;
    return input.type === "checkbox" ? input.checked : Boolean(input.value);
  };
  const chosen = (name) => {
    const select = field(name);
    return select ? Array.from(select.selectedOptions).length : 0;
  };
  // The similarity cutoff counts as a filter only when it differs from the
  // default of the engine
  const similarity = () => {
    const range = field("min_similarity");
    if (!range || range.dataset.default === undefined) return null;
    const value = Number(range.value);
    return Number.isFinite(value) && value !== Number(range.dataset.default) ? value : null;
  };

  const summaries = {
    collection: () => {
      const collection = field("collection_name");
      const parts = [];
      const label = collection && collection.value && collection.selectedOptions
        ? (collection.selectedOptions[0]?.textContent || collection.value).trim()
        : "";
      parts.push(label || t("sum_no_collection", {}, "no collection"));
      const count = Number(field("results_count")?.value) || 0;
      parts.push(t("sum_results", { n: count }, "{n} results"));
      if (isOn("hybrid_search")) {
        parts.push(t("sum_hybrid", {}, "hybrid"));
      } else {
        parts.push(t("sum_vector_only", {}, "vector only"));
      }
      if (isOn("rerank_results")) parts.push(t("sum_rerank", {}, "reranking"));
      return parts.join(" · ");
    },
    models: () => {
      const parts = [];
      if (isOn("use_qa_generative")) {
        parts.push(t("sum_generative", {}, "generative QA"));
        const model = field("qa_gen_model");
        if (model && model.value) parts.push(model.value.split("/").pop());
      }
      if (isOn("use_qa_extractive")) parts.push(t("sum_extractive", {}, "extractive QA"));
      return parts.length ? parts.join(" · ") : t("sum_search_only", {}, "search only");
    },
    filters: () => {
      const parts = [];
      const categories = chosen("categories");
      const documents = chosen("documents");
      if (categories) parts.push(t("sum_categories", { n: categories }, "{n} categories"));
      if (documents) parts.push(t("sum_documents", { n: documents }, "{n} documents"));
      const cutoff = similarity();
      if (cutoff !== null) {
        parts.push(
          cutoff > 0
            ? t("sum_min_similarity", { n: cutoff.toFixed(2) }, "similarity ≥ {n}")
            : t("sum_no_min_similarity", {}, "no similarity cutoff")
        );
      }
      return parts.length ? parts.join(" · ") : t("sum_no_filters", {}, "no filters");
    },
  };

  const tuning = panel.querySelector(".expander--tune");
  const update = () => {
    panel.querySelectorAll("[data-group]").forEach((group) => {
      const target = group.querySelector("[data-group-summary]");
      const summary = summaries[group.dataset.group];
      if (target && summary) target.textContent = summary();
    });
    const group = panel.querySelector("[data-group='filters']");
    if (group) {
      group.classList.toggle(
        "is-active",
        chosen("categories") + chosen("documents") > 0 || similarity() !== null
      );
    }

    // Number of generation options that differ from their defaults
    if (tuning) {
      const counter = tuning.querySelector("[data-changed-count]");
      const changed = Array.from(tuning.querySelectorAll("input[type='range'][data-default]"))
        .filter((range) => !range.closest(".hidden"))
        .filter((range) => Number(range.value) !== Number(range.dataset.default)).length;
      if (counter) {
        counter.hidden = changed === 0;
        counter.textContent = t("sum_changed", { n: changed }, "changed: {n}");
      }
    }
  };
  panel.addEventListener("input", update);
  panel.addEventListener("change", update);
  update();
}

// The sidebar remembers itself in the browser: the values of its fields and
// which groups are folded survive leaving the page and coming back, also
// without running a search (the server only keeps the options of the last
// one). Runs before the other initialisers so that they see the restored
// state.
const PARAMS_KEY = "sse-search-params";
// Fields whose options belong to a collection: kept only for that collection
const COLLECTION_FIELDS = ["categories", "documents"];

function readParamsMemory() {
  try {
    const data = JSON.parse(localStorage.getItem(PARAMS_KEY));
    return data && typeof data === "object" ? data : null;
  } catch (error) {
    return null;
  }
}

function writeParamsMemory(data) {
  try {
    if (data) localStorage.setItem(PARAMS_KEY, JSON.stringify(data));
    else localStorage.removeItem(PARAMS_KEY);
  } catch (error) {
    /* storage unavailable */
  }
}

function paramsFields(panel) {
  return Array.from(panel.querySelectorAll("input[name], select[name]"))
    .filter((field) => field.type !== "hidden");
}

function paramsGroups(panel) {
  return Array.from(panel.querySelectorAll("details[data-group], details[data-remember]"));
}

function groupKey(group) {
  return group.dataset.remember || group.dataset.group;
}

function snapshotParams(panel) {
  const fields = {};
  const allFields = paramsFields(panel);
  const seenGroups = new Set();
  allFields.forEach((field) => {
    if (field.type === "radio") {
      if (seenGroups.has(field.name)) return;
      seenGroups.add(field.name);
      const group = allFields.filter(
        (other) => other.type === "radio" && other.name === field.name
      );
      const checked = group.find((other) => other.checked);
      // Radio groups are remembered as the checked value, not as the value
      // of every input (which made the last option always win).
      if (checked) fields[field.name] = checked.value;
      return;
    }
    if (field.type === "checkbox") {
      // A group of checkboxes (the collection picker) remembers the list of
      // checked values, not the state of its last checkbox.
      const group = allFields.filter(
        (other) => other.type === "checkbox" && other.name === field.name
      );
      fields[field.name] =
        group.length > 1
          ? group.filter((other) => other.checked).map((other) => other.value)
          : field.checked;
    } else if (field.multiple) {
      fields[field.name] = Array.from(field.selectedOptions, (option) => option.value);
    } else {
      fields[field.name] = field.value;
    }
  });
  const open = {};
  paramsGroups(panel).forEach((group) => {
    open[groupKey(group)] = group.open;
  });
  return { fields, open };
}

function restoreParams(panel, memory, collectionFromUrl, explicit = {}) {
  const explicitCollections = Array.isArray(explicit.collections)
    ? explicit.collections.map(String).map((name) => name.trim()).filter(Boolean)
    : [];
  const explicitMode = ["per_collection", "global_limit"].includes(explicit.mode)
    ? explicit.mode
    : "";
  const hasExplicit = explicitCollections.length > 0 || Boolean(explicitMode);
  if (!memory && !hasExplicit) return null;
  const fields = (memory && memory.fields) || {};
  const open = (memory && memory.open) || {};

  paramsGroups(panel).forEach((group) => {
    const saved = open[groupKey(group)];
    if (typeof saved === "boolean") group.open = saved;
  });

  const hasOption = (select, value) =>
    Array.from(select.options).some((option) => option.value === String(value));

  // A collection named in the address (e.g. "Search" on a collection card)
  // wins over the remembered one; the same goes for an explicit multi-collection
  // selection in the address.
  const collection = panel.querySelector("select[name='collection_name']");
  if (collection && explicitCollections.length) {
    const primary = explicitCollections[0];
    if (collection.value !== primary && hasOption(collection, primary)) {
      collection.value = primary;
    }
  } else if (
    collection
    && !collectionFromUrl
    && typeof fields.collection_name === "string"
    && fields.collection_name
    && fields.collection_name !== collection.value
    && hasOption(collection, fields.collection_name)
  ) {
    collection.value = fields.collection_name;
  }

  const applyField = (field) => {
    const saved = fields[field.name];
    if (field.type === "checkbox" && field.name === "collection_names" && explicitCollections.length) {
      field.checked = explicitCollections.includes(field.value);
      return;
    }
    if (field.type === "radio" && field.name === "multi_collection_mode" && explicitMode) {
      field.checked = explicitMode === field.value;
      return;
    }
    if (saved === undefined) return;
    if (field.type === "radio") {
      field.checked = String(saved) === String(field.value);
      return;
    }
    if (field.type === "checkbox") {
      field.checked = Array.isArray(saved)
        ? saved.map(String).includes(field.value)
        : Boolean(saved);
    } else if (field.multiple) {
      const wanted = new Set(Array.isArray(saved) ? saved : []);
      Array.from(field.options).forEach((option) => {
        option.selected = wanted.has(option.value);
      });
    } else if (field.tagName === "SELECT") {
      if (hasOption(field, saved)) field.value = String(saved);
    } else if (typeof saved === "string" || typeof saved === "number") {
      field.value = String(saved);
    }
  };

  // 1. Which collections are searched: the address first, then the memory
  const SELECTION_FIELDS = ["collection_names", "multi_collection_mode"];
  paramsFields(panel).forEach((field) => {
    if (SELECTION_FIELDS.includes(field.name)) applyField(field);
  });

  // 2. The settings of a collection (initCollectionSettings) come back only
  // for the collections they were chosen for. Another selection keeps what
  // the server rendered: the settings saved in its collections.
  const settings = collectionSettingsData();
  const settingsFields = new Set(settings ? settings.fields : []);
  const sameSelection = sameCollectionNames(
    rememberedSelection(fields),
    selectedCollectionNames()
  );
  paramsFields(panel).forEach((field) => {
    if (field.name === "collection_name" || SELECTION_FIELDS.includes(field.name)) return;
    if (!sameSelection && settingsFields.has(field.name)) return;
    if (!COLLECTION_FIELDS.includes(field.name)) applyField(field);
  });

  // Restore filters only after the picker has options for this selection.
  return sameSelection ? Object.fromEntries(
    COLLECTION_FIELDS.filter((name) => Array.isArray(fields[name])).map((name) => [name, fields[name]])
  ) : null;
}

// The collections a remembered panel was chosen for.
function rememberedSelection(fields) {
  const names = Array.isArray(fields.collection_names)
    ? fields.collection_names.map(String).map((name) => name.trim()).filter(Boolean)
    : [];
  if (names.length) return names;
  const primary = typeof fields.collection_name === "string" ? fields.collection_name.trim() : "";
  return primary ? [primary] : [];
}

function sameCollectionNames(left, right) {
  const a = new Set(left);
  const b = new Set(right);
  return a.size === b.size && Array.from(a).every((name) => b.has(name));
}

function initParamsMemory() {
  const panel = document.querySelector("[data-params]");
  if (!panel) return null;
  const url = new URL(window.location.href);
  const save = () => writeParamsMemory(snapshotParams(panel));
  let rememberedFilters = null;

  if (url.searchParams.has("params_reset")) {
    // "Restore defaults": the server forgot its copy, forget ours too; the
    // marker is dropped so that a refresh does not reset the sidebar again
    writeParamsMemory(null);
    url.searchParams.delete("params_reset");
    window.history.replaceState(window.history.state, "", url);
  } else {
    const explicitCollections = url.searchParams
      .getAll("collection_names")
      .map((value) => String(value).trim())
      .filter(Boolean);
    // One collection in the address ("Search" on a collection card) is the
    // whole selection as well: the remembered checkboxes must not add others.
    const addressCollection = (url.searchParams.get("collection_name") || "").trim();
    if (!explicitCollections.length && addressCollection) {
      explicitCollections.push(addressCollection);
    }
    const explicitMode = url.searchParams.get("multi_collection_mode") || "";
    rememberedFilters = restoreParams(
      panel,
      readParamsMemory(),
      url.searchParams.has("collection_name") || explicitCollections.length > 0,
      { collections: explicitCollections, mode: explicitMode },
    );
  }

  panel.addEventListener("input", save);
  panel.addEventListener("change", () => {
    forgetAddressSelection();
    save();
  });
  paramsGroups(panel).forEach((group) => group.addEventListener("toggle", save));
  save();
  return rememberedFilters;
}

// The collection named in the address wins over the remembered selection on
// load. Once another selection is picked in the panel the address no longer
// describes the page, so it is dropped: a reload keeps what the panel shows.
function forgetAddressSelection() {
  const url = new URL(window.location.href);
  const named = url.searchParams.getAll("collection_names").map((name) => name.trim()).filter(Boolean);
  const single = (url.searchParams.get("collection_name") || "").trim();
  const address = named.length ? named : single ? [single] : [];
  if (!address.length || sameCollectionNames(address, selectedCollectionNames())) return;
  url.searchParams.delete("collection_names");
  url.searchParams.delete("collection_name");
  window.history.replaceState(window.history.state, "", url);
}

function initParamsPanel() {
  document.querySelectorAll("[data-params]").forEach((panel) => {
    initSteppers(panel);
    panel.querySelectorAll("select[data-picker]").forEach(initPicker);
    initGroupSummaries(panel);
  });
}

const PARAMS_COLLAPSED_KEY = "sse-params-collapsed";

function setParamsCollapsed(layout, collapsed, persist = true) {
  if (!layout) return;
  layout.classList.toggle("is-params-collapsed", Boolean(collapsed));
  const expanded = String(!collapsed);
  layout.querySelectorAll("[data-params-toggle]").forEach((btn) => {
    btn.setAttribute("aria-expanded", expanded);
  });
  if (persist) {
    try {
      if (collapsed) localStorage.setItem(PARAMS_COLLAPSED_KEY, "1");
      else localStorage.removeItem(PARAMS_COLLAPSED_KEY);
    } catch (error) {
      /* storage unavailable */
    }
  }
}

function initParamsCollapse() {
  const layout = document.querySelector(".search-layout");
  if (!layout) return;
  let initialCollapsed = false;
  try {
    initialCollapsed = localStorage.getItem(PARAMS_COLLAPSED_KEY) === "1";
  } catch (error) {
    initialCollapsed = false;
  }
  setParamsCollapsed(layout, initialCollapsed, false);

  layout.querySelectorAll("[data-params-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = !layout.classList.contains("is-params-collapsed");
      setParamsCollapsed(layout, next, true);
    });
  });
}

/* ----------------------------------------- settings saved on a collection */
// A collection may keep its own search / RAG settings in the engine
// (POST set_collection_options). The page carries the panel of every
// collection (#collection-settings-data, built by core/collection_settings.py):
// when another collection is chosen its settings are loaded into the panel -
// the defaults for what it did not save; for several collections their merge,
// in which the larger value wins as in the engine, while the category and
// document filters of a collection are never merged. The bar above the groups
// tells whose settings the panel shows and whether they were changed since;
// its button saves the panel in the chosen collection(s) through
// POST /collections/settings.
let collectionSettingsCache;

function collectionSettingsData() {
  if (collectionSettingsCache !== undefined) return collectionSettingsCache;
  collectionSettingsCache = null;
  const node = document.getElementById("collection-settings-data");
  if (!node) return null;
  try {
    const data = JSON.parse(node.textContent || "null");
    if (data && typeof data === "object" && data.collections && Array.isArray(data.fields)) {
      collectionSettingsCache = data;
    }
  } catch (error) {
    collectionSettingsCache = null;
  }
  return collectionSettingsCache;
}

function settingsNumber(value) {
  if (value === null || value === undefined || typeof value === "boolean") return null;
  const text = String(value).trim();
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

// What the panel shows for the chosen collections (expected_fields in
// core/collection_settings.py): one collection - its settings; several - the
// larger limit, the smaller similarity cutoff, a switch any of them turns on,
// the rest from the first collection, and no shared default filters.
function expectedCollectionSettings(data, names) {
  const known = names.map((name) => data.collections[name]).filter(Boolean);
  const source = known.length ? known[0].fields || {} : data.defaults || {};
  const fields = {};
  Object.entries(source).forEach(([key, value]) => {
    fields[key] = Array.isArray(value) ? value.slice() : value;
  });
  if (known.length < 2) return fields;
  Object.entries(data.merge || {}).forEach(([field, rule]) => {
    const values = known.map((entry) => (entry.fields || {})[field]);
    if (rule === "or") {
      fields[field] = values.some(Boolean);
      return;
    }
    const numbers = values.map(settingsNumber).filter((number) => number !== null);
    if (!numbers.length) return;
    const merged = rule === "max" ? Math.max(...numbers) : Math.min(...numbers);
    fields[field] = String(Number(merged.toFixed(4)));
  });
  (data.scoped || []).forEach((field) => {
    fields[field] = [];
  });
  return fields;
}

function panelSettingFields(panel, name) {
  return Array.from(panel.querySelectorAll(`[name="${name}"]`)).filter(
    (field) => field.type !== "hidden"
  );
}

function panelSettingValue(panel, name) {
  const field = panelSettingFields(panel, name)[0];
  if (!field) return undefined;
  if (field.type === "checkbox") return field.checked;
  if (field.multiple) return Array.from(field.selectedOptions, (option) => option.value);
  return field.value;
}

function sameSettingValue(data, field, current, expected) {
  // A field the page does not render cannot differ
  if (current === undefined || expected === undefined) return true;
  if (Array.isArray(current) || Array.isArray(expected)) {
    const left = (Array.isArray(current) ? current : []).map(String).sort();
    const right = (Array.isArray(expected) ? expected : []).map(String).sort();
    return left.length === right.length && left.every((value, index) => value === right[index]);
  }
  if (typeof current === "boolean" || typeof expected === "boolean") {
    return Boolean(current) === Boolean(expected);
  }
  if ((data.numeric || []).includes(field)) {
    const left = settingsNumber(current);
    const right = settingsNumber(expected);
    if (left === null || right === null) return left === right;
    return Math.abs(left - right) < 1e-6;
  }
  return String(current) === String(expected);
}

function selectSettingOptions(select, values) {
  const wanted = new Set((Array.isArray(values) ? values : []).map(String));
  Array.from(select.options).forEach((option) => {
    option.selected = wanted.has(option.value);
  });
}

// Puts shared settings into the panel. Category and document selections
// are applied by initCollectionFilters when the corresponding options arrive.
function applyCollectionSettings(panel, data, fields) {
  const scoped = new Set(data.scoped || []);
  const toggled = [];
  data.fields.forEach((name) => {
    if (!(name in fields) || scoped.has(name)) return;
    const value = fields[name];
    panelSettingFields(panel, name).forEach((field) => {
      if (field.type === "checkbox") {
        const next = Boolean(value);
        if (field.checked !== next) {
          field.checked = next;
          toggled.push(field);
        }
      } else if (field.multiple) {
        selectSettingOptions(field, value);
        field.dispatchEvent(new Event("picker:refresh"));
      } else if (field.tagName === "SELECT") {
        const wanted = String(value ?? "");
        if (Array.from(field.options).some((option) => option.value === wanted)) {
          field.value = wanted;
        } else if (field.options.length) {
          // e.g. a model which is no longer served: the first one, as a
          // panel without settings shows it
          field.selectedIndex = 0;
        }
      } else {
        field.value = String(value ?? "");
        if (field.type === "range") field.dispatchEvent(new Event("input", { bubbles: true }));
      }
    });
  });
  toggled.forEach((field) => field.dispatchEvent(new Event("change", { bubbles: true })));
  panel.dispatchEvent(new Event("input", { bubbles: true }));
  panel.dispatchEvent(new Event("change", { bubbles: true }));
}

const SETTINGS_NOTICE_MS = 6000;

function initCollectionSettings() {
  const data = collectionSettingsData();
  const panel = document.querySelector("[data-params]");
  const bar = panel ? panel.querySelector("[data-settings-bar]") : null;
  if (!data || !panel || !bar) return;
  const button = bar.querySelector("[data-settings-save]");
  const buttonLabel = bar.querySelector("[data-settings-save-label]");
  const status = bar.querySelector("[data-settings-status]");
  const scopeList = panel.querySelector("[data-multi-coll-scope]");
  const scoped = data.scoped || [];
  const filters = panel.querySelector("[data-filter-collections]");
  const filtersLoading = () => filters?.hasAttribute("aria-busy");
  if (!button || !status) return;
  bar.hidden = false;

  let lastKey = JSON.stringify(selectedCollectionNames());
  // The answer of the last saving, shown until the panel changes
  let notice = null;
  let noticeTimer = null;
  let saving = false;
  let scheduled = false;

  const labelOf = (name) => (data.collections[name] && data.collections[name].label) || name;
  const isSaved = (name) => Boolean(data.collections[name] && data.collections[name].saved);
  const isOwned = (name) => !data.collections[name] || data.collections[name].is_owner !== false;

  const setNotice = (value) => {
    notice = value;
    clearTimeout(noticeTimer);
    if (value && value.kind === "saved") {
      noticeTimer = setTimeout(() => {
        notice = null;
        render();
      }, SETTINGS_NOTICE_MS);
    }
  };

  const differs = (expected, multi) =>
    data.fields.some((field) => {
      if (scoped.includes(field) && (multi || filtersLoading())) return false;
      // The number of tokens matters only when it is pinned
      if (
        field === "max_new_tokens"
        && !expected.set_max_new_tokens
        && !panelSettingValue(panel, "set_max_new_tokens")
      ) {
        return false;
      }
      return !sameSettingValue(data, field, panelSettingValue(panel, field), expected[field]);
    });

  // Several collections: the filters each of them saved, which it keeps
  const renderScope = (names) => {
    if (!scopeList) return;
    const items = names.length > 1
      ? names
        .map((name) => {
          const fields = (data.collections[name] || {}).fields || {};
          const parts = [];
          const categories = (fields.categories || []).length;
          const documents = (fields.documents || []).length;
          if (categories) parts.push(t("sum_categories", { n: categories }, "{n} categories"));
          if (documents) parts.push(t("sum_documents", { n: documents }, "{n} documents"));
          return parts.length ? `${labelOf(name)}: ${parts.join(", ")}` : "";
        })
        .filter(Boolean)
      : [];
    scopeList.replaceChildren(
      ...items.map((text) => {
        const item = document.createElement("li");
        item.textContent = text;
        return item;
      })
    );
    scopeList.hidden = items.length === 0;
  };

  const render = () => {
    const names = selectedCollectionNames();
    const multi = names.length > 1;
    const hasNonOwned = names.some((name) => !isOwned(name));
    const expected = expectedCollectionSettings(data, names);
    const dirty = names.length > 0 && !saving && !notice && differs(expected, multi);

    let text;
    let kind = "";
    if (saving) {
      text = t("settings_saving", {}, "Saving…");
      kind = "busy";
    } else if (notice) {
      ({ text, kind } = notice);
    } else if (!names.length) {
      text = t("settings_none", {}, "Choose a collection to save its settings.");
    } else if (multi) {
      const saved = names.filter(isSaved).length;
      text = t(
        "settings_merged",
        { n: names.length, saved },
        "Settings of {n} collections merged ({saved} with saved settings): where they differ, the larger value wins."
      );
      if (hasNonOwned) {
        text = `${text} ${t(
          "settings_shared_multi_readonly",
          {},
          "A shared collection is selected — saving settings is available only for your own collections."
        )}`;
      }
      kind = saved ? "saved" : "";
    } else if (hasNonOwned) {
      text = t(
        "settings_shared_readonly",
        { name: labelOf(names[0]) },
        "“{name}” is shared — only its owner can save default settings."
      );
      kind = isSaved(names[0]) ? "saved" : "";
    } else if (isSaved(names[0])) {
      text = t("settings_saved_in", { name: labelOf(names[0]) }, "Settings saved in “{name}”.");
      kind = "saved";
    } else {
      text = t(
        "settings_defaults_in",
        { name: labelOf(names[0]) },
        "“{name}” has no saved settings: the defaults are shown."
      );
    }
    if (dirty && !hasNonOwned) text = `${text} ${t("settings_dirty", {}, "Unsaved changes.")}`;
    status.textContent = text;
    bar.classList.toggle("is-saved", kind === "saved" && (!dirty || hasNonOwned));
    bar.classList.toggle("is-dirty", dirty && !hasNonOwned);
    bar.classList.toggle("is-error", kind === "error");
    bar.classList.toggle("is-busy", saving);
    button.disabled = saving || names.length === 0 || hasNonOwned || (!multi && filtersLoading());
    if (buttonLabel) {
      buttonLabel.textContent = multi
        ? t("settings_save_multi", { n: names.length }, "Save in {n} collections")
        : t("settings_save", {}, "Save in collection");
    }
    // Several collections get the same settings: the dialog asks first
    if (multi) {
      button.dataset.confirm = t(
        "settings_confirm_multi",
        { n: names.length },
        "The settings of the panel will replace the saved settings of {n} collections. The category and document filters of each collection stay as they are."
      );
      button.dataset.confirmItems = names.map(labelOf).join(", ");
    } else {
      delete button.dataset.confirm;
      delete button.dataset.confirmItems;
    }
    renderScope(names);
  };

  const onSelectionChange = () => {
    scheduled = false;
    const names = selectedCollectionNames();
    const key = JSON.stringify(names);
    if (key !== lastKey) {
      lastKey = key;
      setNotice(null);
      applyCollectionSettings(panel, data, expectedCollectionSettings(data, names));
    }
    render();
  };

  panel.addEventListener("change", () => {
    if (notice && notice.kind !== "busy") setNotice(null);
    if (scheduled) return;
    // After the other listeners: the picker syncs the primary collection
    scheduled = true;
    setTimeout(onSelectionChange, 0);
  });
  panel.addEventListener("input", () => {
    if (notice) setNotice(null);
    render();
  });

  const save = async () => {
    if (saving) return;
    const names = selectedCollectionNames();
    if (!names.length) return;
    const form = button.form || panel.closest("form");
    const body = form ? new FormData(form) : new FormData();
    body.delete("collection_names");
    names.forEach((name) => body.append("collection_names", name));
    body.set("collection_name", names[0]);
    saving = true;
    setNotice(null);
    render();
    try {
      const response = await fetch("/collections/settings", {
        method: "POST",
        body,
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      if (response.status === 401) {
        window.location.href = "/login";
        return;
      }
      const payload = await response.json().catch(() => ({}));
      Object.entries(payload.collections || {}).forEach(([name, entry]) => {
        if (entry && typeof entry === "object" && entry.fields) data.collections[name] = entry;
      });
      const ok = response.ok && payload.status === true;
      setNotice({
        text:
          payload.message
          || payload.error
          || (ok ? t("settings_saved", {}, "Saved.") : t("settings_failed", {}, "Could not save the settings.")),
        kind: ok ? "saved" : "error",
      });
    } catch (error) {
      console.error("Cannot save the settings of the collection", error);
      setNotice({ text: t("settings_failed", {}, "Could not save the settings."), kind: "error" });
    } finally {
      saving = false;
      render();
    }
  };

  button.addEventListener("click", () => {
    // Several collections: the confirmation dialog answers with "confirmed"
    if (button.dataset.confirm) return;
    save();
  });
  button.addEventListener("confirmed", save);

  render();
}

/* -------------------------------------------- query console: collection */
// The banner above the question shows which collection it goes to: the name,
// the description and the date come from the data-* attributes of the chosen
// <option>, the number of documents from the "documents" filter.
function updateCollectionBanner(select, documentsCount = null) {
  const banner = document.querySelector("[data-collection-banner]");
  if (!banner) return;
  const option = select && select.value ? select.selectedOptions[0] : null;
  banner.classList.toggle("is-empty", !option);

  const manage = banner.querySelector("[data-banner-manage]");
  if (manage) {
    manage.href = option
      ? `/collections/manage?collection_name=${encodeURIComponent(option.value)}`
      : "/collections/manage";
  }
  if (!option) return;

  const label = (option.textContent || option.value).trim();
  const name = banner.querySelector("[data-banner-name]");
  if (name) {
    name.textContent = label;
    name.title = label;
  }
  const id = banner.querySelector("[data-banner-id]");
  if (id) {
    id.textContent = option.value;
    id.title = option.value;
    id.hidden = option.value === label;
  }

  const description = (option.dataset.description || "").trim();
  const desc = banner.querySelector("[data-banner-desc]");
  if (desc) {
    desc.textContent = description || t("banner_no_description", {}, "No description");
    desc.classList.toggle("is-muted", !description);
    if (description) desc.title = description;
    else desc.removeAttribute("title");
  }

  const created = (option.dataset.created || "").trim();
  const dateWrap = banner.querySelector("[data-banner-date-wrap]");
  const date = banner.querySelector("[data-banner-date]");
  if (dateWrap) dateWrap.hidden = !created;
  if (date) date.textContent = created ? t("banner_created", { date: created }, "Created {date}") : "";

  const embedder = (option.dataset.embedder || "").trim();
  const reranker = (option.dataset.reranker || "").trim();
  const modelsWrap = banner.querySelector("[data-banner-models-wrap]");
  const embedderEl = banner.querySelector("[data-banner-embedder]");
  const rerankerEl = banner.querySelector("[data-banner-reranker]");
  if (modelsWrap) {
    modelsWrap.hidden = false;
    modelsWrap.title = t("models_title", {}, "Vector models assigned to the collection: embedder and re-ranker");
  }
  if (embedderEl) {
    const model = embedder || t("model_unavailable", {}, "API does not provide the model name");
    embedderEl.textContent = t("embedder_title", { model }, `Embedder: ${model}`);
    embedderEl.hidden = false;
    embedderEl.title = embedderEl.textContent;
  }
  if (rerankerEl) {
    const model = reranker || t("model_unavailable", {}, "API does not provide the model name");
    rerankerEl.textContent = t("reranker_title", { model }, `Re-ranker: ${model}`);
    rerankerEl.hidden = false;
    rerankerEl.title = rerankerEl.textContent;
  }

  if (documentsCount !== null) {
    const docs = banner.querySelector("[data-banner-docs]");
    if (docs) docs.textContent = t("sum_documents", { n: documentsCount }, "{n} documents");
  }
}

function syncPrimaryCollection(select, value) {
  if (!select || select.value === value) return;
  select.value = value;
  // The hidden select is the no-JS fallback and feeds the collection banner;
  // dispatching "change" also keeps the sidebar memory in sync.
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

function updateMultiCollectionBanner() {
  const banner = document.querySelector("[data-collection-banner]");
  if (!banner) return;
  const select = document.querySelector("[data-params] select[name='collection_name']");
  const checkedBoxes = Array.from(document.querySelectorAll("[data-coll-list] input[name='collection_names']:checked"));
  const multiModeGroup = document.querySelector("[data-multi-coll-mode-group]");
  const isMulti = checkedBoxes.length > 1;

  if (multiModeGroup) multiModeGroup.hidden = !isMulti;
  const filtersHint = document.querySelector("[data-multi-coll-filters-hint]");
  if (filtersHint) filtersHint.hidden = !isMulti;

  const metaWrap = banner.querySelector("[data-banner-meta]");
  const manageBtn = banner.querySelector("[data-banner-manage]");
  if (metaWrap) metaWrap.hidden = isMulti;
  if (manageBtn) manageBtn.hidden = isMulti;

  if (isMulti) {
    banner.classList.remove("is-empty");
    const nameEl = banner.querySelector("[data-banner-name]");
    const names = checkedBoxes.map((cb) => cb.dataset.display || cb.value);
    if (nameEl) {
      nameEl.textContent = t(
        "multi_collections_banner",
        { count: checkedBoxes.length, names: names.join(", ") },
        `Searched collections (${checkedBoxes.length}): ${names.join(", ")}`
      );
      nameEl.removeAttribute("title");
    }
    const idEl = banner.querySelector("[data-banner-id]");
    if (idEl) idEl.hidden = true;
    const descEl = banner.querySelector("[data-banner-desc]");
    if (descEl) {
      descEl.textContent = "";
      descEl.classList.add("is-muted");
      descEl.removeAttribute("title");
    }
    syncPrimaryCollection(select, checkedBoxes[0].value);
    return;
  }

  if (checkedBoxes.length === 1) {
    syncPrimaryCollection(select, checkedBoxes[0].value);
    updateCollectionBanner(select);
    return;
  }

  syncPrimaryCollection(select, "");
  banner.classList.add("is-empty");
  const nameEl = banner.querySelector("[data-banner-name]");
  const idEl = banner.querySelector("[data-banner-id]");
  const descEl = banner.querySelector("[data-banner-desc]");
  if (nameEl) {
    nameEl.textContent = "";
    nameEl.removeAttribute("title");
  }
  if (idEl) {
    idEl.textContent = "";
    idEl.hidden = true;
  }
  if (descEl) {
    descEl.textContent = "";
    descEl.classList.add("is-muted");
    descEl.removeAttribute("title");
  }
}

function initMultiCollectionSelector() {
  const picker = document.querySelector("[data-coll-picker]");
  if (!picker) return;

  const search = picker.querySelector("[data-coll-filter]");
  const selectAllBtn = picker.querySelector("[data-coll-select-all]");
  const clearBtn = picker.querySelector("[data-coll-clear]");
  const status = picker.querySelector("[data-coll-status]");

  const updateCollStatus = () => {
    const allBoxes = Array.from(picker.querySelectorAll("input[name='collection_names']"));
    const checked = allBoxes.filter((cb) => cb.checked);
    const query = search ? search.value.trim() : "";
    const visible = picker.querySelectorAll(".coll-picker-item:not([hidden])").length;
    picker.classList.toggle("has-selection", checked.length > 0);

    if (status) {
      if (!allBoxes.length) {
        status.textContent = t("picker_empty", {}, "No items.");
      } else if (query && !visible) {
        status.textContent = t("picker_nomatch", { query }, `Nothing matches “${query}”.`);
      } else if (checked.length) {
        status.textContent = t("picker_selected", { n: checked.length, total: allBoxes.length }, `${checked.length} of ${allBoxes.length} selected`);
      } else {
        status.textContent = t("picker_all", { n: allBoxes.length }, `No filter (${allBoxes.length})`);
      }
    }
    updateMultiCollectionBanner();
  };

  const filter = () => {
    const words = (search ? search.value : "").toLowerCase().split(/\s+/).filter(Boolean);
    picker.querySelectorAll(".coll-picker-item").forEach((item) => {
      const title = (item.dataset.collTitle || "").toLowerCase();
      const name = (item.dataset.collName || "").toLowerCase();
      const combined = `${title} ${name}`;
      item.hidden = !words.every((w) => combined.includes(w));
    });
    updateCollStatus();
  };

  if (search) {
    search.addEventListener("input", filter);
    search.addEventListener("keydown", (e) => {
      if (e.key === "Enter") e.preventDefault();
      if (e.key === "Escape" && search.value) {
        e.preventDefault();
        search.value = "";
        filter();
      }
    });
  }

  if (selectAllBtn) {
    selectAllBtn.addEventListener("click", () => {
      picker.querySelectorAll(".coll-picker-item:not([hidden]) input[name='collection_names']").forEach((cb) => {
        cb.checked = true;
      });
      updateCollStatus();
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      picker.querySelectorAll("input[name='collection_names']").forEach((cb) => {
        cb.checked = false;
      });
      updateCollStatus();
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  picker.addEventListener("change", (e) => {
    if (e.target && e.target.name === "collection_names") {
      updateCollStatus();
    }
  });

  updateCollStatus();
}

function initCollectionBanner() {
  const banner = document.querySelector("[data-collection-banner]");
  if (!banner) return;
  const select = document.querySelector("[data-params] select[name='collection_name']");
  const checkedBoxes = Array.from(document.querySelectorAll("[data-coll-list] input[name='collection_names']:checked"));
  if (checkedBoxes.length > 0) {
    updateMultiCollectionBanner();
  } else {
    updateCollectionBanner(select);
  }

  const change = banner.querySelector("[data-banner-change]");
  if (change) {
    change.addEventListener("click", () => {
      const layout = document.querySelector(".search-layout");
      if (layout && layout.classList.contains("is-params-collapsed")) {
        setParamsCollapsed(layout, false, true);
      }
      const target = document.querySelector("[data-coll-picker]") || select;
      const group = target ? target.closest("details") : null;
      if (group) group.open = true;
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        (target.querySelector("input") || target).focus({ preventScroll: true });
      }
    });
  }
}

/* ------------------------------------------------------- upload dropzone */
// Supports dragging files one by one or in batches, accumulating them in a
// file queue using DataTransfer so previous files are not lost. Renders a list
// of queued files with format badge, name, size and individual remove buttons.
function initDropzone() {
  document.querySelectorAll("[data-dropzone]").forEach((zone) => {
    const input = zone.querySelector("input[type='file']");
    if (!input) return;

    const summary = input.dataset.fileSummary
      ? document.querySelector(input.dataset.fileSummary)
      : null;
    const queue = input.dataset.fileQueue
      ? document.querySelector(input.dataset.fileQueue)
      : null;
    const list = input.dataset.fileList
      ? document.querySelector(input.dataset.fileList)
      : (queue ? queue.querySelector(".file-list") : null);
    const queueSummary = queue
      ? queue.querySelector(".file-queue__summary")
      : null;
    const clearBtn = queue
      ? queue.querySelector("[data-file-clear]")
      : null;

    let selectedFiles = [];
    let isSyncing = false;

    const formatSize = (bytes) => {
      const b = Number(bytes) || 0;
      const number = new Intl.NumberFormat(LANG, { maximumFractionDigits: 1 });
      return b > 1048576
        ? `${number.format(b / 1048576)} MB`
        : `${Math.max(1, Math.round(b / 1024))} KB`;
    };

    const fileExt = (name) => {
      const dot = name.lastIndexOf(".");
      if (dot <= 0 || dot === name.length - 1) return "FILE";
      const ext = name.slice(dot + 1).toUpperCase();
      return ext.length > 5 ? ext.slice(0, 5) : ext;
    };

    const syncInput = () => {
      if (typeof DataTransfer !== "undefined") {
        isSyncing = true;
        try {
          const dt = new DataTransfer();
          selectedFiles.forEach((file) => dt.items.add(file));
          input.files = dt.files;
        } catch (error) {
          console.warn("Could not sync DataTransfer to file input:", error);
        } finally {
          isSyncing = false;
        }
      }
    };

    const render = () => {
      const count = selectedFiles.length;
      zone.classList.toggle("has-files", count > 0);

      if (!count) {
        if (summary) {
          summary.textContent = t("no_files", {}, "No files selected yet.");
          summary.hidden = false;
        }
        if (queue) {
          queue.hidden = true;
        }
        if (list) {
          list.innerHTML = "";
        }
        return;
      }

      const totalBytes = selectedFiles.reduce(
        (total, file) => total + (file.size || 0),
        0
      );
      const sizeText = formatSize(totalBytes);
      const summaryText = t(
        "files_selected",
        { n: count, size: sizeText },
        "{n} file(s) selected · {size}"
      );

      if (summary) {
        summary.textContent = summaryText;
        summary.hidden = Boolean(queue);
      }

      if (queue) {
        queue.hidden = false;
        if (queueSummary) {
          queueSummary.textContent = summaryText;
        }
      }

      if (list) {
        list.innerHTML = "";
        selectedFiles.forEach((file, index) => {
          const li = document.createElement("li");
          li.className = "file-item";

          const info = document.createElement("div");
          info.className = "file-item__info";

          const badge = document.createElement("span");
          badge.className = "file-item__badge";
          badge.textContent = fileExt(file.name);

          const name = document.createElement("span");
          name.className = "file-item__name";
          name.textContent = file.name;
          name.title = file.name;

          info.appendChild(badge);
          info.appendChild(name);

          const meta = document.createElement("div");
          meta.className = "file-item__meta";

          const size = document.createElement("span");
          size.className = "file-item__size";
          size.textContent = formatSize(file.size || 0);

          const removeBtn = document.createElement("button");
          removeBtn.type = "button";
          removeBtn.className = "file-item__remove";
          const removeTitle = t("remove_file", {}, "Usuń plik");
          removeBtn.title = removeTitle;
          removeBtn.setAttribute("aria-label", `${removeTitle}: ${file.name}`);
          removeBtn.innerHTML =
            '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

          removeBtn.addEventListener("click", (e) => {
            e.preventDefault();
            e.stopPropagation();
            removeFile(index);
          });

          meta.appendChild(size);
          meta.appendChild(removeBtn);

          li.appendChild(info);
          li.appendChild(meta);
          list.appendChild(li);
        });
      }
    };

    const addFiles = (fileList) => {
      const incoming = Array.from(fileList || []);
      if (!incoming.length) return;

      const seen = new Set(
        selectedFiles.map((f) => `${f.name}:${f.size}:${f.lastModified}`)
      );
      let added = false;
      for (const file of incoming) {
        const key = `${file.name}:${file.size}:${file.lastModified}`;
        if (!seen.has(key)) {
          seen.add(key);
          selectedFiles.push(file);
          added = true;
        }
      }

      if (added) {
        syncInput();
        render();
      }
    };

    const removeFile = (index) => {
      if (index >= 0 && index < selectedFiles.length) {
        selectedFiles.splice(index, 1);
        syncInput();
        render();
      }
    };

    const clearFiles = () => {
      selectedFiles = [];
      syncInput();
      render();
    };

    input.addEventListener("change", () => {
      if (isSyncing) return;
      if (input.files && input.files.length) {
        addFiles(input.files);
      }
    });

    const form = input.closest("form");
    if (form) {
      form.addEventListener("reset", () => {
        clearFiles();
      });
    }

    if (clearBtn) {
      clearBtn.addEventListener("click", (e) => {
        e.preventDefault();
        clearFiles();
      });
    }

    const setActive = (active) => zone.classList.toggle("is-dragover", active);

    ["dragenter", "dragover"].forEach((eventName) => {
      zone.addEventListener(eventName, (e) => {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
        setActive(true);
      });
      input.addEventListener(eventName, (e) => {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
        setActive(true);
      });
    });

    ["dragleave", "dragend"].forEach((eventName) => {
      zone.addEventListener(eventName, (e) => {
        if (!zone.contains(e.relatedTarget)) {
          setActive(false);
        }
      });
    });

    const onDrop = (e) => {
      e.preventDefault();
      setActive(false);
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        addFiles(e.dataTransfer.files);
      }
    };

    zone.addEventListener("drop", onDrop);
    input.addEventListener("drop", onDrop);

    if (input.files && input.files.length) {
      addFiles(input.files);
    } else {
      render();
    }
  });
}

function initMetadataFileInput() {
  const input = document.getElementById("file_metadata_file");
  const clear = document.querySelector("[data-metadata-clear]");
  if (!input || !clear) return;

  const sync = () => { clear.hidden = !input.files?.length; };
  input.addEventListener("change", () => {
    input.removeAttribute("aria-invalid");
    sync();
  });
  clear.addEventListener("click", () => {
    input.value = "";
    sync();
    input.focus();
  });
  window.addEventListener("pageshow", sync);
  sync();
}

/* ------------------------------------------------------ chunking preview */
// Visualises the chunk/overlap ratio chosen with the indexing sliders.
// One preview per form ("Upload files" and "Paste text" each have their own)
function initChunkPreview() {
  document.querySelectorAll("[data-chunk-preview]").forEach((preview) => {
    const form = preview.closest("form") || document;
    const chunk = form.querySelector("input[name='max_tokens_in_chunk']");
    const overlap = form.querySelector("input[name='number_of_overlap_tokens']");
    if (!chunk || !overlap) return;

    const render = () => {
      const size = Math.max(1, Number(chunk.value) || 1);
      const ratio = Math.max(0, Math.min(0.9, (Number(overlap.value) || 0) / size));
      preview.style.setProperty("--overlap", ratio.toFixed(3));
    };
    chunk.addEventListener("input", render);
    overlap.addEventListener("input", render);
    render();
  });
}

/* ------------------------------------------- new collection: chunking */
// The chunk size of a new collection is capped by max_model_length of the
// chosen embedder (data-max-length of the <option>, empty = no known limit);
// the overlap has to stay within [0, chunk). A chunk which does not fit the
// reranker is only reported (the query shares that budget), never blocked.
// Any edit of the two fields flags "chunking_edited", so that the server
// sends "chunking" to the engine only when the defaults were touched.
function modelOption(select) {
  return select && select.value ? select.selectedOptions[0] : null;
}

function modelLimit(select) {
  const option = modelOption(select);
  const limit = option ? Number(option.dataset.maxLength) : NaN;
  return option && option.dataset.maxLength !== "" && Number.isFinite(limit) && limit > 0
    ? limit
    : null;
}

function describeModel(select, target) {
  if (!target) return;
  const option = modelOption(select);
  if (!option) {
    target.textContent = "";
    return;
  }
  const parts = [];
  if (option.dataset.vectorSize) {
    parts.push(t("model_vector", { n: option.dataset.vectorSize }, "vector {n}"));
  }
  const limit = modelLimit(select);
  parts.push(
    limit
      ? t("model_max_length", { n: limit }, "max input {n} tokens")
      : t("model_no_limit", {}, "no known length limit")
  );
  if (option.dataset.device) parts.push(option.dataset.device);
  target.textContent = parts.join(" · ");
}

/* ------------------------------- the name a new collection gets in Milvus */
// cleanCollectionName / collectionFullName live in collection_name.js
// (loaded before this file), so the smoke test can run them in node and
// compare them with core/naming.py of the server.

function initCollectionNamePreview() {
  if (typeof collectionFullName !== "function") return;
  document.querySelectorAll("[data-collection-code-name]").forEach((field) => {
    const preview = document.querySelector("[data-collection-name-preview]");
    if (!preview) return;
    const render = () => {
      const typed = field.value.trim();
      const name = collectionFullName(field.dataset.username || "", field.value);
      if (!name || !typed) {
        preview.textContent = "";
        preview.hidden = true;
        return;
      }
      preview.textContent = t(
        "collection_name_preview",
        { name },
        "Collection name: {name}"
      );
      preview.hidden = false;
    };
    field.addEventListener("input", render);
    render();
  });
}

function initCollectionChunking() {
  const form = document.querySelector("[data-collection-form]");
  if (!form) return;
  const embedder = form.querySelector("[data-model-select='embedder']");
  const reranker = form.querySelector("[data-model-select='reranker']");
  const chunk = form.querySelector("[data-chunk-size]");
  const overlap = form.querySelector("[data-chunk-overlap]");
  const edited = form.querySelector("[data-chunking-edited]");
  const chunkMsg = form.querySelector("[data-chunk-msg]");
  const overlapMsg = form.querySelector("[data-overlap-msg]");
  const rerankerMsg = form.querySelector("[data-reranker-msg]");
  const limitHint = form.querySelector("[data-chunk-limit]");
  const defaultHint = limitHint ? limitHint.textContent : "";
  if (!chunk || !overlap) return;

  // The slider span used when the model sets no ceiling (data-range-max of
  // the field, stretched by the server when the shown value asks for more)
  const span = (field) => {
    const range = Number(field.dataset.rangeMax);
    return Number.isFinite(range) && range > 0 ? range : null;
  };
  // A range input clamps its value to a new max by itself; its <output> and
  // track are refreshed here (no "input" event, so nothing counts as an edit)
  const setMax = (field, max) => {
    const before = field.value;
    if (max === null) field.removeAttribute("max");
    else field.max = String(max);
    if (field.type !== "range" || field.value === before) return;
    const row = field.closest(".field-slider");
    const output = row ? row.querySelector("output") : null;
    if (output) output.textContent = field.value;
    paintRange(field);
  };

  const setInvalid = (field, message, note) => {
    field.classList.toggle("is-invalid", Boolean(message));
    const row = field.closest(".field-slider");
    if (row) row.classList.toggle("is-invalid", Boolean(message));
    if (message) field.setAttribute("aria-invalid", "true");
    else field.removeAttribute("aria-invalid");
    field.setCustomValidity(message || "");
    if (note) {
      note.textContent = message || "";
      note.hidden = !message;
    }
  };

  const validate = () => {
    const limit = modelLimit(embedder);
    const model = embedder ? (modelOption(embedder)?.textContent || "").trim() : "";
    // null = no ceiling: a slider then spans its usual range (a number input
    // drops the attribute, no magic number either way)
    setMax(chunk, limit || span(chunk));
    if (limitHint) {
      limitHint.textContent = limit
        ? t("chunk_limit_hint", { model, n: limit }, "Ceiling for the embedder {model}: {n} tokens.")
        : model
          ? t("chunk_no_limit_hint", { model }, "The embedder {model} reports no length limit — no ceiling.")
          : defaultHint;
    }

    const size = chunk.value === "" ? null : Number(chunk.value);

    let chunkError = "";
    if (size !== null && limit && size > limit) {
      chunkError = t("chunk_too_long", { n: limit, model }, "The chunk cannot exceed {n} tokens (max input of the embedder {model}).");
    } else if (size !== null && (!Number.isFinite(size) || size < 1)) {
      chunkError = t("chunk_size_error", {}, "The chunk size must be a whole number above 0.");
    }
    setInvalid(chunk, chunkError, chunkMsg);

    let overlapError = "";
    const overlapSpan = span(overlap);
    if (size !== null && size >= 1) {
      // The overlap stays below the chunk; a slider also keeps its usual span
      setMax(overlap, overlapSpan ? Math.min(size - 1, overlapSpan) : size - 1);
    } else {
      setMax(overlap, overlapSpan);
    }
    // Read after the max was set: a slider may have been clamped by it
    const over = overlap.value === "" ? null : Number(overlap.value);
    if (size !== null && size >= 1) {
      if (over !== null && !(over >= 0 && over < size)) {
        overlapError = t("chunk_overlap_error", { n: size - 1 }, "The overlap must be a number from 0 to {n}.");
      }
    } else if (over !== null && over < 0) {
      overlapError = t("chunk_overlap_error", { n: 0 }, "The overlap must be a number from 0 to {n}.");
    }
    setInvalid(overlap, overlapError, overlapMsg);

    // Soft warning only: a chunk at or above the reranker input is truncated
    // there, the engine still accepts it
    if (rerankerMsg) {
      const rerankLimit = modelLimit(reranker);
      const rerankModel = reranker ? (modelOption(reranker)?.textContent || "").trim() : "";
      const warn = size !== null && rerankLimit && size >= rerankLimit;
      rerankerMsg.hidden = !warn;
      rerankerMsg.textContent = warn
        ? t(
            "chunk_reranker_warning",
            { chunk: size, model: rerankModel, n: rerankLimit },
            "A chunk of {chunk} tokens does not fit the reranker {model} (limit {n} tokens)."
          )
        : "";
    }
  };

  const describe = () => {
    describeModel(embedder, form.querySelector("[data-model-info='embedder']"));
    describeModel(reranker, form.querySelector("[data-model-info='reranker']"));
  };

  [chunk, overlap].forEach((field) => {
    field.addEventListener("input", () => {
      if (edited) edited.value = "1";
      validate();
    });
  });
  [embedder, reranker].forEach((select) => {
    if (!select) return;
    select.addEventListener("change", () => {
      describe();
      validate();
    });
  });
  // Browser validation bubbles would hide the inline notes: keep both
  form.addEventListener("submit", (event) => {
    validate();
    if (!chunk.checkValidity() || !overlap.checkValidity()) {
      event.preventDefault();
      (chunk.checkValidity() ? overlap : chunk).focus();
    }
  });
  describe();
  validate();
}

/* ----------------------------------------------- indexing: chunking mode */
// "Collection settings" leaves the chunk keys out of indexing_options (the
// engine then uses what the collection declares); "custom" enables the
// sliders and sends both keys. On a strict collection the custom choice shows
// up front that the engine will answer with CHUNKING_MISMATCH.
function initChunkingMode() {
  document.querySelectorAll("[data-chunk-mode]").forEach((mode) => {
    const form = mode.closest("form") || document;
    const fields = form.querySelector("[data-chunk-fields]");
    const sliders = fields
      ? Array.from(fields.querySelectorAll("input[type='range']"))
      : [];
    const warning = mode.querySelector("[data-strict-warning]");
    const radios = Array.from(mode.querySelectorAll("input[name='chunking_mode']"));
    if (!radios.length) return;

    const reference = {
      max_tokens_in_chunk: mode.dataset.refChunk,
      number_of_overlap_tokens: mode.dataset.refOverlap,
    };
    // Where the sliders start when "custom" is picked (a sensible own
    // setting, not a copy of the collection one)
    const customStart = {
      max_tokens_in_chunk: mode.dataset.customChunk,
      number_of_overlap_tokens: mode.dataset.customOverlap,
    };
    const setSlider = (slider, value) => {
      if (value === undefined || value === "") return;
      const max = Number(slider.max);
      slider.value = Number.isFinite(max) && max > 0 ? Math.min(Number(value), max) : value;
      slider.dispatchEvent(new Event("input", { bubbles: true }));
    };

    // `picked` is true for a change made by the user (not the initial state,
    // which may show the values refused by the engine)
    const apply = (picked = false) => {
      const custom = radios.some((radio) => radio.checked && radio.value === "custom");
      if (fields) fields.classList.toggle("is-locked", !custom);
      sliders.forEach((slider) => {
        slider.disabled = !custom;
        if (custom && picked) {
          // Own values: start from the proposed custom setting
          setSlider(slider, customStart[slider.name]);
        } else if (!custom) {
          // Back to the collection settings: the sliders show them again
          setSlider(slider, reference[slider.name]);
        }
      });
      if (warning) warning.hidden = !custom;
      // The refused value is no longer shown once the user changes the mode
      if (fields && !custom) {
        fields.querySelectorAll(".is-invalid").forEach((row) => row.classList.remove("is-invalid"));
        fields.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
        const note = fields.querySelector("[data-too-long-note]");
        if (note) note.hidden = true;
      }
    };
    radios.forEach((radio) => radio.addEventListener("change", () => apply(true)));
    apply();
  });
}

/* ------------------------------------------------------- example queries */
function initExamples() {
  const question = document.getElementById("question");
  if (!question) return;
  document.querySelectorAll("[data-example]").forEach((button) => {
    button.addEventListener("click", () => {
      question.value = button.textContent.trim();
      question.focus();
    });
  });
}

/* ------------------------------------------- conditional form sections */
function toggleBlock(target, visible) {
  if (target) target.classList.toggle("hidden", !visible);
}

function initConditionalFields() {
  const generativeToggle = document.getElementById("use_qa_generative");
  const generativeBlock = document.getElementById("generative-qa-block");
  if (generativeToggle && generativeBlock) {
    toggleBlock(generativeBlock, generativeToggle.checked);
    generativeToggle.addEventListener("change", () =>
      toggleBlock(generativeBlock, generativeToggle.checked)
    );
  }

  const translateToggle = document.getElementById("translate_output");
  const languageRow = document.querySelector(".lang-options-row");
  if (translateToggle && languageRow) {
    toggleBlock(languageRow, translateToggle.checked);
    translateToggle.addEventListener("change", () =>
      toggleBlock(languageRow, translateToggle.checked)
    );
  }

  const maxTokensToggle = document.getElementById("set_max_new_tokens");
  const maxTokensRow = document.getElementById("max_new_tokens_row");
  if (maxTokensToggle && maxTokensRow) {
    toggleBlock(maxTokensRow, maxTokensToggle.checked);
    maxTokensToggle.addEventListener("change", () =>
      toggleBlock(maxTokensRow, maxTokensToggle.checked)
    );
  }
}

/* ------------------------------------------------------- busy form states */
function initFormBusyStates(root = document) {
  function busyButtonFor(event) {
    if (event.submitter) return event.submitter;
    const form = event.target;
    return form.querySelector("button[type='submit'], button:not([type])");
  }

  root.querySelectorAll("form:not([method='dialog']):not([data-chat-form])").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (event.defaultPrevented) return;
      // Buttons can live outside the form (linked via the form attribute),
      // so resolve the actually submitted control first.
      const button = busyButtonFor(event);
      if (!button || button.dataset.busy === "true") return;

      // A disabled submitter is left out of the submitted data, so its
      // name/value (e.g. document_name of a row) goes in a hidden field.
      if (button.name && button.form === form) {
        const carrier = document.createElement("input");
        carrier.type = "hidden";
        carrier.name = button.name;
        carrier.value = button.value;
        carrier.dataset.submitterCopy = "";
        form.append(carrier);
        window.addEventListener("pageshow", () => carrier.remove(), { once: true });
      }

      button.dataset.busy = "true";
      button.dataset.originalLabel = button.innerHTML;
      button.disabled = true;

      const label = button.dataset.loadingLabel || t("working", {}, "Working…");
      button.innerHTML = `<span class="spinner" aria-hidden="true"></span>${label}`;

      const progress = document.getElementById("upload-progress");
      if (progress) {
        progress.classList.remove("hidden");
        progress.classList.add("progress--indeterminate");
      }

      // Keep the UI responsive: re-enable the button if the browser restores
      // the page from the back/forward cache.
      window.addEventListener("pageshow", () => {
        button.disabled = false;
        if (button.dataset.originalLabel) button.innerHTML = button.dataset.originalLabel;
        button.dataset.busy = "false";
        if (progress) progress.classList.add("hidden");
      }, { once: true });
    });
  });
}

/* ------------------------------------------------ delete confirmations */
// Forms (or their submit buttons) with data-confirm open the styled dialog
// of base.html instead of submitting right away. Optional attributes, read
// from the button first and then from the form:
//   data-confirm-title, data-confirm-ok   - heading / label of the button
//   data-confirm-items                    - one name listed in the dialog
//   data-confirm-items-from="<field>"     - ids typed in a field of the form
//   data-confirm-phrase                   - text to type before confirming
function confirmAttr(name, submitter, form) {
  if (submitter && submitter.dataset[name] !== undefined) return submitter.dataset[name];
  return form.dataset[name];
}

function confirmItems(submitter, form) {
  if (submitter && submitter.matches("[data-doc-delete-selected]")) {
    return Array.from(form.querySelectorAll(".doc-checkbox:checked")).map((box) => box.value);
  }
  const single = confirmAttr("confirmItems", submitter, form);
  if (single) return [single];
  const fieldName = confirmAttr("confirmItemsFrom", submitter, form);
  const field = fieldName ? form.elements.namedItem(fieldName) : null;
  if (field && field.value) {
    return field.value.split(/[\s,]+/).filter((part) => /^\d+$/.test(part)).map((id) => `#${id}`);
  }
  return [];
}

function initConfirmDialogs() {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog) return;
  const title = dialog.querySelector(".confirm-dialog__title");
  const message = dialog.querySelector(".confirm-dialog__message");
  const list = dialog.querySelector("[data-confirm-list]");
  const phraseBox = dialog.querySelector("[data-confirm-phrase-box]");
  const phraseLabel = dialog.querySelector("[data-confirm-phrase-label]");
  const phraseInput = phraseBox.querySelector("input");
  const okButton = dialog.querySelector("[data-confirm-ok]");
  const warning = dialog.querySelector(".confirm-dialog__warning");
  const icon = dialog.querySelector(".confirm-dialog__icon");
  const defaults = {
    title: title.textContent,
    ok: okButton.textContent,
    iconHtml: icon ? icon.innerHTML : "",
  };
  const resetIconSvg = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></svg>';
  const saveIconSvg = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4"/><path d="M8 20v-6h8v6"/></svg>';
  const confirmIcons = { reset: resetIconSvg, save: saveIconSvg };
  const canShowModal = typeof dialog.showModal === "function";

  const resetDialogVisuals = () => {
    if (warning) warning.classList.remove("hidden");
    if (icon) icon.innerHTML = defaults.iconHtml;
  };

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("a[data-confirm], button[data-confirm]:not([type=submit])");
    if (!trigger) return;
    const text = trigger.dataset.confirm;
    if (!text) return;

    event.preventDefault();
    event.stopImmediatePropagation();

    const items = trigger.dataset.confirmItems ? [trigger.dataset.confirmItems] : [];
    const phrase = trigger.dataset.confirmPhrase || "";
    const showWarning = trigger.dataset.confirmWarning !== "false";
    const iconType = trigger.dataset.confirmIcon;

    const executeConfirmedAction = () => {
      if (trigger.tagName === "A" && trigger.href) {
        window.location.href = trigger.href;
      } else {
        trigger.dispatchEvent(new CustomEvent("confirmed", { bubbles: true }));
      }
    };

    if (!canShowModal) {
      if (window.confirm(text)) {
        executeConfirmedAction();
      }
      return;
    }

    title.textContent = trigger.dataset.confirmTitle || defaults.title;
    okButton.textContent = trigger.dataset.confirmOk || defaults.ok;
    message.textContent = text;
    if (warning) warning.classList.toggle("hidden", !showWarning);
    if (icon) {
      icon.innerHTML = confirmIcons[iconType] || defaults.iconHtml;
    }

    list.replaceChildren(...items.slice(0, 8).map((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      return li;
    }));
    if (items.length > 8) {
      const more = document.createElement("li");
      more.className = "confirm-dialog__more";
      more.textContent = t("confirm_more", { n: items.length - 8 }, "+{n} more");
      list.append(more);
    }
    list.classList.toggle("hidden", !items.length);

    phraseBox.classList.toggle("hidden", !phrase);
    phraseInput.value = "";
    okButton.disabled = Boolean(phrase);
    if (phrase) {
      phraseLabel.textContent = t("confirm_type", { phrase }, "Type {phrase} to confirm");
      phraseInput.oninput = () => {
        okButton.disabled = phraseInput.value.trim() !== phrase;
      };
    }

    dialog.onclose = () => {
      dialog.onclose = null;
      resetDialogVisuals();
      if (dialog.returnValue !== "ok") return;
      executeConfirmedAction();
    };
    dialog.returnValue = "";
    dialog.showModal();
    (phrase ? phraseInput : dialog.querySelector("[data-confirm-cancel]")).focus();
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.method === "dialog") return;
    const submitter = event.submitter || null;
    const text = confirmAttr("confirm", submitter, form);
    if (text === undefined) return;
    if (form.dataset.confirmed === "true") {
      delete form.dataset.confirmed;
      return;
    }

    // Not confirmed yet: keep the other submit handlers (busy state) quiet
    event.preventDefault();
    event.stopImmediatePropagation();

    const items = confirmItems(submitter, form);
    let question = text;
    if (submitter && submitter.matches("[data-doc-delete-selected]")) {
      question = t("confirm_docs_selected", { n: items.length }, text);
    }
    const phrase = confirmAttr("confirmPhrase", submitter, form) || "";
    const showWarning = confirmAttr("confirmWarning", submitter, form) !== "false";
    const iconType = confirmAttr("confirmIcon", submitter, form);

    if (!canShowModal) {
      if (window.confirm(question)) {
        form.dataset.confirmed = "true";
        form.requestSubmit(submitter);
      }
      return;
    }

    title.textContent = confirmAttr("confirmTitle", submitter, form) || defaults.title;
    okButton.textContent = confirmAttr("confirmOk", submitter, form) || defaults.ok;
    message.textContent = question;
    if (warning) warning.classList.toggle("hidden", !showWarning);
    if (icon) {
      icon.innerHTML = confirmIcons[iconType] || defaults.iconHtml;
    }

    list.replaceChildren(...items.slice(0, 8).map((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      return li;
    }));
    if (items.length > 8) {
      const more = document.createElement("li");
      more.className = "confirm-dialog__more";
      more.textContent = t("confirm_more", { n: items.length - 8 }, "+{n} more");
      list.append(more);
    }
    list.classList.toggle("hidden", !items.length);

    phraseBox.classList.toggle("hidden", !phrase);
    phraseInput.value = "";
    okButton.disabled = Boolean(phrase);
    if (phrase) {
      phraseLabel.textContent = t("confirm_type", { phrase }, "Type {phrase} to confirm");
      phraseInput.oninput = () => {
        okButton.disabled = phraseInput.value.trim() !== phrase;
      };
    }

    dialog.onclose = () => {
      dialog.onclose = null;
      resetDialogVisuals();
      if (dialog.returnValue !== "ok") return;
      form.dataset.confirmed = "true";
      form.requestSubmit(submitter);
    };
    dialog.returnValue = "";
    dialog.showModal();
    (phrase ? phraseInput : dialog.querySelector("[data-confirm-cancel]")).focus();
  }, true);

  // A click on the backdrop cancels
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close("cancel");
  });
}

/* ------------------------------------ knowledge base: collection filter */
// Filter and window of the collection cards. The typed words are matched
// against [data-search] of every card, which holds the lowercased display
// name and the technical name of the collection, and the cards which match
// are shown COLLECTIONS_PER_PAGE at a time. Both ends stay in the DOM: the
// page only hides what is outside the filter or the window, and nothing is
// fetched from the engine.
const COLLECTIONS_PER_PAGE = 6;

function initCollectionFilter() {
  document.querySelectorAll("[data-collection-grid]").forEach((grid) => {
    const card = grid.closest(".card") || document;
    const input = card.querySelector("[data-collection-filter]");
    if (!input) return;
    const items = Array.from(grid.querySelectorAll("[data-collection-card]"));
    const noMatch = card.querySelector("[data-collection-nomatch]");
    const counter = card.querySelector("[data-collection-shown]");
    const pager = card.querySelector("[data-collection-pager]");
    const previous = card.querySelector("[data-collection-page-prev]");
    const following = card.querySelector("[data-collection-page-next]");
    const label = card.querySelector("[data-collection-page-label]");
    const perPage = Number(grid.dataset.collectionPageSize) || COLLECTIONS_PER_PAGE;
    let page = 0;

    const apply = (resetPage) => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      const matches = items.filter((item) =>
        words.every((word) => (item.dataset.search || "").includes(word))
      );
      const pages = Math.max(1, Math.ceil(matches.length / perPage));
      if (resetPage) page = 0;
      if (page > pages - 1) page = pages - 1;
      const first = page * perPage;
      const shown = new Set(matches.slice(first, first + perPage));
      items.forEach((item) => item.classList.toggle("hidden", !shown.has(item)));
      if (noMatch) noMatch.classList.toggle("hidden", matches.length > 0);
      if (counter) {
        // the counter only accompanies an active filter
        counter.hidden = words.length === 0;
        counter.textContent = words.length
          ? t("collections_shown", { n: matches.length, total: items.length }, "{n} of {total}")
          : "";
      }
      if (pager) {
        // the arrows appear only when the cards do not fit on one page
        pager.hidden = matches.length <= perPage;
        if (previous) previous.disabled = page === 0;
        if (following) following.disabled = page >= pages - 1;
        if (label) label.textContent = t("collections_page", { page: page + 1, total: pages }, "Page {page} of {total}");
      }
    };

    const step = (offset) => {
      // the window moves without touching the scroll position: the arrows of
      // the pager stay exactly where the reader left them
      page += offset;
      apply(false);
    };

    if (previous) previous.addEventListener("click", () => step(-1));
    if (following) following.addEventListener("click", () => step(1));
    input.addEventListener("input", () => apply(true));
    // clearing with the ✕ of the search field does not always fire "input"
    input.addEventListener("search", () => apply(true));
    apply(true);
  });
}

/* --------------------------- knowledge base: indexing bar of a card */
// A card of a collection which is still being indexed carries a bar which
// only says that the engine is working; the details are on the documents
// page.  The bar itself is moved by CSS, so the polling is here for one
// thing only: to notice that a job has ended.  The page is reloaded once,
// and only when an answer differs from the one the cards were rendered
// with, so a list which keeps answering the same never reloads.
const COLLECTIONS_INDEXING_FAILURES = 3;

function initCollectionIndexing() {
  const bars = Array.from(document.querySelectorAll("[data-collection-indexing]"));
  if (!bars.length) return;

  const interval = Math.max(500, Number(bars[0].dataset.pollInterval) || 2000);
  // what the card was rendered with: "status:percent" of its newest job
  const seen = new Map(bars.map((bar) => [
    bar.dataset.collection,
    `${bar.dataset.status}:${bar.dataset.percent}`,
  ]));
  let failures = 0;
  let timer = null;
  let controller = null;
  let reloading = false;

  const stop = () => {
    if (timer) {
      window.clearTimeout(timer);
      timer = null;
    }
    if (controller) controller.abort();
  };

  const schedule = () => {
    if (!timer && !reloading) timer = window.setTimeout(poll, interval);
  };

  const question = async (bar, signal) => {
    const query = new URLSearchParams({ collection_name: bar.dataset.collection });
    const response = await fetch(`/collections/indexing-status?${query}`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal,
    });
    if (response.status === 401) throw new Error("login");
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !payload.status) throw new Error("indexing");
    return payload.job;
  };

  async function poll() {
    timer = null;
    // an invisible tab does not have to ask about the progress
    if (document.hidden || reloading) return;
    controller = new AbortController();
    let stillRunning = false;
    let changed = false;
    for (const bar of bars) {
      let job;
      try {
        job = await question(bar, controller.signal);
        failures = 0;
      } catch (error) {
        if (error && error.name === "AbortError") return;
        if (error && error.message === "login") {
          stop();
          window.location.href = "/login";
          return;
        }
        failures += 1;
        // an engine without the endpoint, or a network which went away:
        // the cards stay as they are and the asking stops
        if (failures >= COLLECTIONS_INDEXING_FAILURES) {
          stop();
          return;
        }
        stillRunning = true;
        continue;
      }
      const finished = !job || job.finished === true;
      if (!finished) stillRunning = true;
      const signature = finished ? "finished" : `${job.status}:${job.percent}`;
      const previous = seen.get(bar.dataset.collection);
      if (previous !== undefined && previous !== signature) changed = true;
      seen.set(bar.dataset.collection, signature);
    }
    // the counters and the bar of the page only match the engine again after
    // a reload, which is what a finished job is worth
    if (changed && !stillRunning) {
      reloading = true;
      stop();
      window.location.reload();
      return;
    }
    if (stillRunning) schedule();
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stop();
    else schedule();
  });
  schedule();
}

/* ------------------------------------------- knowledge base: documents */
function initDocList() {
  document.querySelectorAll("[data-doc-list]").forEach((form) => {
    const boxes = Array.from(form.querySelectorAll(".doc-checkbox"));
    const master = form.querySelector("[data-doc-master]");
    const filter = form.querySelector("[data-doc-filter]");
    const counter = form.querySelector("[data-doc-selected]");
    const button = form.querySelector("[data-doc-delete-selected]");
    const bulk = Array.from(form.querySelectorAll("[data-doc-bulk]"));
    const noMatch = form.querySelector("[data-doc-nomatch]");
    const visible = () => boxes.filter((box) => !box.closest(".doc-row").classList.contains("hidden"));

    const update = () => {
      const checked = boxes.filter((box) => box.checked).length;
      if (button) button.disabled = checked === 0;
      bulk.forEach((control) => { control.disabled = checked === 0; });
      if (counter) counter.textContent = checked ? t("docs_selected", { n: checked }, "{n} selected") : "";
      boxes.forEach((box) => box.closest(".doc-row").classList.toggle("is-selected", box.checked));
      if (master) {
        const shown = visible();
        const shownChecked = shown.filter((box) => box.checked).length;
        master.checked = shown.length > 0 && shownChecked === shown.length;
        master.indeterminate = shownChecked > 0 && shownChecked < shown.length;
      }
    };

    boxes.forEach((box) => box.addEventListener("change", update));
    if (master) {
      master.addEventListener("change", () => {
        visible().forEach((box) => { box.checked = master.checked; });
        update();
      });
    }
    const rows = Array.from(form.querySelectorAll(".doc-row"));
    if (filter) {
      filter.addEventListener("input", () => {
        const query = filter.value.toLowerCase().trim();
        let shown = 0;
        rows.forEach((row) => {
          const match = !query || (row.dataset.name || "").includes(query);
          row.classList.toggle("hidden", !match);
          if (match) shown += 1;
        });
        if (noMatch) noMatch.classList.toggle("hidden", shown > 0);
        update();
      });
      // Enter in the filter must not submit the delete form
      filter.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.preventDefault();
      });
    }
    update();
  });
}

// "In search" switch of a document row: flips use_in_search of the document
// in the engine without reloading the page (the switch is a submit button of
// the list form, so without JS it posts the form to the same endpoint).
function setDocRowState(row, inSearch) {
  const toggle = row.querySelector("[data-doc-toggle]");
  row.classList.toggle("is-disabled", !inSearch);
  const badge = row.querySelector("[data-doc-state]");
  if (badge) badge.classList.toggle("hidden", inSearch);
  if (!toggle) return;
  toggle.setAttribute("aria-checked", String(inSearch));
  toggle.title = inSearch ? toggle.dataset.titleOn : toggle.dataset.titleOff;
  toggle.setAttribute(
    "formaction",
    `/collections/manage/visibility?use_in_search=${inSearch ? 0 : 1}`
  );
}

function initDocVisibility() {
  document.querySelectorAll("[data-doc-list]").forEach((form) => {
    const status = form.querySelector("[data-doc-visibility-status]");
    const badge = document.querySelector("[data-doc-disabled-badge]");
    const counter = document.querySelector("[data-doc-disabled-count]");

    const refreshCount = () => {
      const disabled = form.querySelectorAll(".doc-row.is-disabled").length;
      if (counter) counter.textContent = String(disabled);
      if (badge) badge.classList.toggle("hidden", disabled === 0);
    };
    const report = (text, isError) => {
      if (!status) return;
      status.textContent = text || "";
      status.classList.toggle("is-error", Boolean(isError));
    };

    form.querySelectorAll("[data-doc-toggle]").forEach((toggle) => {
      toggle.addEventListener("click", async (event) => {
        event.preventDefault();
        if (toggle.dataset.busy === "true") return;
        const row = toggle.closest(".doc-row");
        const wasOn = toggle.getAttribute("aria-checked") === "true";

        const data = new FormData();
        data.append("collection_name", form.elements.namedItem("collection_name").value);
        data.append("toggle_document", toggle.value);
        data.append("use_in_search", wasOn ? "0" : "1");

        toggle.dataset.busy = "true";
        toggle.classList.add("is-busy");
        setDocRowState(row, !wasOn);
        try {
          const response = await fetch("/collections/manage/visibility", {
            method: "POST",
            body: data,
            headers: { Accept: "application/json" },
            credentials: "same-origin",
          });
          const payload = await response.json().catch(() => ({}));
          if (response.status === 401) {
            window.location.href = "/login";
            return;
          }
          if (!response.ok || !payload.status) throw new Error(payload.error || "");
          const changed = (payload.documents || []).includes(toggle.value);
          setDocRowState(row, changed ? Boolean(payload.use_in_search) : wasOn);
          report(payload.message, !changed);
        } catch (error) {
          setDocRowState(row, wasOn);
          report(error.message || t("visibility_failed", {}, "Could not change the document"), true);
        } finally {
          toggle.dataset.busy = "false";
          toggle.classList.remove("is-busy");
          refreshCount();
        }
      });
    });
  });
}

function initCollectionSharing() {
  document.querySelectorAll("[data-sharing-form]").forEach((form) => {
    const card = form.closest(".sharing-card");
    const badge = card ? card.querySelector("[data-sharing-badge]") : null;
    const permGroup = form.querySelector("[data-sharing-permission-group]");
    const usersGroup = form.querySelector("[data-sharing-users-group]");
    const countBadge = form.querySelector("[data-sharing-selected-count]");
    const userFilter = form.querySelector("[data-sharing-user-filter]");
    const userRows = Array.from(form.querySelectorAll("[data-sharing-user-row]"));
    const userBoxes = Array.from(form.querySelectorAll('input[name="usernames[]"]'));
    const selectAllBtn = form.querySelector("[data-sharing-select-all]");
    const clearAllBtn = form.querySelector("[data-sharing-clear-all]");
    const noMatch = form.querySelector("[data-sharing-user-nomatch]");
    const feedback = form.querySelector("[data-sharing-feedback]");
    const submitBtn = form.querySelector("[data-sharing-submit]");
    const defaultLabel = submitBtn ? submitBtn.textContent.trim() : "";

    const currentScope = () => {
      const checked = form.querySelector('input[name="scope"]:checked');
      return checked ? checked.value : "private";
    };

    const setFeedback = (message, kind) => {
      if (!feedback) return;
      feedback.textContent = message || "";
      feedback.hidden = !message;
      feedback.classList.toggle("field-msg--error", kind === "error");
      feedback.classList.toggle("field-msg--ok", kind === "ok");
    };

    const syncSelectedCount = () => {
      const count = userBoxes.filter((box) => box.checked).length;
      if (countBadge) {
        countBadge.textContent = t("sharing_selected_count", { n: count }, "Selected: {n}");
      }
      return count;
    };

    const syncVisibility = () => {
      const scope = currentScope();
      if (permGroup) permGroup.hidden = scope === "private";
      if (usersGroup) usersGroup.hidden = scope !== "users";
      syncSelectedCount();
    };

    const updateHeaderBadge = (sharing) => {
      if (!badge || !sharing) return;
      const scope = sharing.scope || "private";
      badge.classList.toggle("badge--muted", scope === "private");
      badge.classList.toggle("badge--brand", scope !== "private");
      if (scope === "organisation") {
        badge.textContent = t("sharing_badge_org", {}, "Whole organisation");
      } else if (scope === "users") {
        const count = Number(sharing.shared_users_count || (sharing.shared_users || []).length || 0);
        badge.textContent = t("sharing_badge_users", { n: count }, "Selected ({n})");
      } else {
        badge.textContent = t("sharing_badge_private", {}, "Private");
      }
    };

    form.querySelectorAll('input[name="scope"], input[name="permission"]').forEach((radio) => {
      radio.addEventListener("change", () => {
        setFeedback("", "");
        syncVisibility();
      });
    });

    userBoxes.forEach((box) => {
      box.addEventListener("change", () => {
        setFeedback("", "");
        syncSelectedCount();
      });
    });

    if (userFilter) {
      userFilter.addEventListener("input", () => {
        const query = userFilter.value.toLowerCase().trim();
        let shown = 0;
        userRows.forEach((row) => {
          const match = !query || (row.dataset.search || "").includes(query);
          row.classList.toggle("hidden", !match);
          if (match) shown += 1;
        });
        if (noMatch) noMatch.classList.toggle("hidden", shown > 0);
      });
      userFilter.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.preventDefault();
      });
    }

    if (selectAllBtn) {
      selectAllBtn.addEventListener("click", () => {
        userRows.forEach((row) => {
          if (!row.classList.contains("hidden")) {
            const box = row.querySelector('input[name="usernames[]"]');
            if (box) box.checked = true;
          }
        });
        setFeedback("", "");
        syncSelectedCount();
      });
    }

    if (clearAllBtn) {
      clearAllBtn.addEventListener("click", () => {
        userBoxes.forEach((box) => { box.checked = false; });
        setFeedback("", "");
        syncSelectedCount();
      });
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (form.dataset.busy === "true") return;

      const scope = currentScope();
      if (scope === "users" && syncSelectedCount() === 0) {
        setFeedback(
          t("sharing_error_no_users", {}, "Select at least one organisation user."),
          "error"
        );
        return;
      }

      form.dataset.busy = "true";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = submitBtn.dataset.loadingLabel || t("sharing_saving", {}, "Saving…");
      }
      setFeedback("", "");

      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { Accept: "application/json" },
          credentials: "same-origin",
        });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 401 || payload.login) {
          window.location.href = "/login";
          return;
        }
        if (!response.ok || !payload.status) {
          throw new Error(payload.error || "");
        }
        updateHeaderBadge(payload.sharing);
        setFeedback(payload.message || "", "ok");
      } catch (err) {
        setFeedback(err.message || "Error", "error");
      } finally {
        form.dataset.busy = "false";
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = defaultLabel;
        }
      }
    });

    syncVisibility();
  });
}

/* ------------------------- the name and the description of a collection */
// The details card of the manage page. The form is sent as JSON, so the
// documents of the collection stay where they are while the two texts are
// saved; the heading of the card above follows the display name afterwards.
// Without JS the very same route answers with the whole page.
function initCollectionDetails() {
  document.querySelectorAll("[data-collection-details-form]").forEach((form) => {
    const feedback = form.querySelector("[data-details-feedback]");
    const submitBtn = form.querySelector("[data-details-submit]");
    const heading = document.querySelector("[data-doc-heading]");
    const defaultLabel = submitBtn ? submitBtn.textContent.trim() : "";
    const failure = () =>
      t(
        "collection_details_error",
        {},
        "The details of the collection were not saved."
      );

    const setFeedback = (message, kind) => {
      if (!feedback) return;
      feedback.textContent = message || "";
      feedback.hidden = !message;
      feedback.classList.toggle("field-msg--error", kind === "error");
      feedback.classList.toggle("field-msg--ok", kind === "ok");
    };

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (form.dataset.busy === "true") return;

      form.dataset.busy = "true";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent =
          submitBtn.dataset.loadingLabel ||
          t("collection_details_saving", {}, "Saving…");
      }
      setFeedback("", "");

      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { Accept: "application/json" },
          credentials: "same-origin",
        });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 401 || payload.login) {
          window.location.href = "/login";
          return;
        }
        if (!response.ok || !payload.status) {
          throw new Error(payload.error || failure());
        }
        // What the engine stores is what the page shows from now on
        if (heading && payload.display_name) {
          heading.textContent = payload.display_name;
        }
        setFeedback(payload.message || "", "ok");
      } catch (err) {
        setFeedback(err.message || failure(), "error");
      } finally {
        form.dataset.busy = "false";
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = defaultLabel;
        }
      }
    });
  });
}

/* ------------------------------------------------- indexing progress */
// The engine indexes a document at a time, in a Celery queue when it runs one
// (ENV_USE_CELERY=1) or inside the upload request otherwise; both modes report
// the same numbers. While a job is running the panel asks
// /collections/indexing-status for the newest state: how many documents are
// already indexed, which one is being indexed, how many are still waiting and
// which ones failed. The badges of the document rows follow the same answer.
const INDEXING_PANEL_STATUSES = [
  "queued",
  "preparing",
  "indexing",
  "completed",
  "partial",
  "failed",
];
const INDEXING_ROW_LABELS = {
  pending: "indexing_doc_pending",
  indexing: "indexing_doc_indexing",
  indexed: "indexing_doc_indexed",
  failed: "indexing_doc_failed",
  skipped: "indexing_doc_skipped",
};
const MAX_INDEXING_FAILURES = 3;
const INDEXING_STORAGE_KEY = "sse-indexing-jobs";

function loadTrackedIndexingJobs() {
  try {
    const raw = window.localStorage.getItem(INDEXING_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const now = Date.now();
    return parsed.filter(
      (job) => job && job.id && !job.dismissed && now - (job.timestamp || now) < 86400000
    );
  } catch {
    return [];
  }
}

function saveTrackedIndexingJobs(jobs) {
  try {
    window.localStorage.setItem(INDEXING_STORAGE_KEY, JSON.stringify(jobs.slice(0, 20)));
  } catch {}
}

function recordTrackedIndexingJob(jobData) {
  if (!jobData || !jobData.id) return loadTrackedIndexingJobs();
  const jobs = loadTrackedIndexingJobs();
  const existingIdx = jobs.findIndex((j) => String(j.id) === String(jobData.id));
  const entry = {
    id: jobData.id,
    collection: jobData.collection || "",
    status: jobData.status || "queued",
    percent: Number(jobData.percent) || 0,
    total: Number(jobData.total) || 0,
    done: Number(jobData.done) || 0,
    finished: Boolean(jobData.finished),
    timestamp: jobData.timestamp || Date.now(),
    dismissed: false,
  };
  if (existingIdx >= 0) {
    jobs[existingIdx] = { ...jobs[existingIdx], ...entry };
  } else {
    jobs.unshift(entry);
  }
  saveTrackedIndexingJobs(jobs);
  return jobs;
}

const INDEXING_AUTOCLOSE_KEY = "sse-indexing-autoclose";
const INDEXING_AUTOCLOSE_DELAY_MS = 2500;

function readIndexingAutoClose() {
  try {
    return window.localStorage.getItem(INDEXING_AUTOCLOSE_KEY) === "1";
  } catch {
    return false;
  }
}

function writeIndexingAutoClose(on) {
  try {
    window.localStorage.setItem(INDEXING_AUTOCLOSE_KEY, on ? "1" : "0");
  } catch {}
}

function dismissTrackedIndexingJob(jobId) {
  const jobs = loadTrackedIndexingJobs();
  const target = jobs.find((j) => String(j.id) === String(jobId));
  if (target) {
    target.dismissed = true;
  }
  const remaining = jobs.filter((j) => !j.dismissed);
  saveTrackedIndexingJobs(remaining);
  return remaining;
}

function updateIndexingSwitcher(panel, activeJobId, onSelectJob) {
  const switcher = panel.querySelector("[data-indexing-switcher]");
  const tabs = panel.querySelector("[data-indexing-tabs]");
  if (!switcher || !tabs) return;

  const jobs = loadTrackedIndexingJobs();
  if (jobs.length <= 1) {
    switcher.hidden = true;
    tabs.innerHTML = "";
    return;
  }

  switcher.hidden = false;
  tabs.innerHTML = "";
  jobs.forEach((job) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `indexing-tab${String(job.id) === String(activeJobId) ? " is-active" : ""}`;
    btn.dataset.jobId = String(job.id);
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-selected", String(job.id) === String(activeJobId));

    const nameSpan = document.createElement("span");
    nameSpan.className = "indexing-tab__name";
    nameSpan.textContent = job.collection || "SSE";

    const idSpan = document.createElement("span");
    idSpan.className = "indexing-tab__id";
    idSpan.textContent = `#${job.id}`;

    const badgeSpan = document.createElement("span");
    badgeSpan.className = `indexing-tab__badge indexing-badge--${job.status || "queued"}`;
    if (job.finished) {
      badgeSpan.textContent = job.status === "completed"
        ? t("indexing_done_badge", {}, "Ukończono")
        : indexingStatusLabel(panel, job.status);
    } else {
      badgeSpan.textContent = `${Math.max(0, Math.min(100, Number(job.percent) || 0))}%`;
    }

    btn.appendChild(nameSpan);
    btn.appendChild(idSpan);
    btn.appendChild(badgeSpan);

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      if (typeof onSelectJob === "function") onSelectJob(job.id, job.collection);
    });

    tabs.appendChild(btn);
  });
}

function updateIndexingCollectionLink(panel, collection) {
  const collBox = panel.querySelector("[data-indexing-coll-link]");
  const collAnchor = panel.querySelector("[data-indexing-coll-anchor]");
  if (!collBox || !collAnchor) return;

  const currentColl = String(panel.dataset.collection || "").trim();
  const jobColl = String(collection || "").trim();

  if (jobColl && currentColl && jobColl !== currentColl) {
    collBox.classList.remove("hidden");
    collAnchor.textContent = jobColl;
    collAnchor.href = `/collections/manage?collection_name=${encodeURIComponent(jobColl)}`;
  } else {
    collBox.classList.add("hidden");
  }
}

// The words of the job statuses come from the panel (data-label-*), the rest
// of the texts from the "js" section of the locale file.
function indexingStatusLabel(panel, status) {
  const key = `label${String(status).replace(/^./, (letter) => letter.toUpperCase())}`;
  return panel.dataset[key] || String(status);
}

function setIndexingStat(panel, selector, key, value) {
  const node = panel.querySelector(selector);
  if (!node) return;
  const count = Number(value) || 0;
  node.textContent = t(key, { n: count });
  node.classList.toggle("hidden", count === 0);
}

function setIndexingBar(panel, percent, known) {
  const track = panel.querySelector("[data-indexing-progress]");
  const bar = panel.querySelector("[data-indexing-bar]");
  const value = Math.max(0, Math.min(100, Number(percent) || 0));
  if (track) {
    track.classList.toggle("is-indeterminate", !known);
    track.dataset.percent = String(value);
    track.setAttribute("aria-valuenow", String(value));
  }
  if (bar) bar.style.width = known ? `${value}%` : "";
}

function renderIndexingPanel(panel, payload) {
  const job = payload.job || {};
  const status = String(job.status || "queued");
  const running = job.finished === false;
  const total = Number(job.total_documents) || 0;
  const done = Number(job.documents_processed) || 0;

  if (job.id) {
    recordTrackedIndexingJob({
      id: job.id,
      collection: panel.dataset.activeCollection || panel.dataset.collection,
      status: job.status,
      percent: job.percent,
      total: job.total_documents,
      done: job.documents_processed,
      finished: job.finished,
    });
  }

  INDEXING_PANEL_STATUSES.forEach((name) => {
    panel.classList.remove(`indexing-panel--${name}`);
  });
  panel.classList.add(`indexing-panel--${status}`);
  panel.classList.toggle("is-running", running);

  const badge = panel.querySelector("[data-indexing-badge]");
  if (badge) badge.textContent = indexingStatusLabel(panel, status);

  setIndexingBar(panel, job.percent, total > 0);

  const count = panel.querySelector("[data-indexing-count]");
  if (count) {
    count.textContent = total
      ? t("indexing_done", { done, total })
      : indexingStatusLabel(panel, "preparing");
  }
  setIndexingStat(
    panel, "[data-indexing-waiting]", "indexing_waiting", job.documents_pending
  );
  setIndexingStat(
    panel, "[data-indexing-failed-count]", "indexing_failed_count", job.documents_failed
  );
  setIndexingStat(
    panel, "[data-indexing-skipped]", "indexing_skipped_count", job.documents_skipped
  );

  const percent = panel.querySelector("[data-indexing-percent]");
  if (percent) {
    percent.textContent = `${Math.max(0, Math.min(100, Number(job.percent) || 0))}%`;
    percent.classList.toggle("hidden", !total);
  }

  const current = panel.querySelector("[data-indexing-current]");
  if (current) {
    const name = String(job.current_document || "").trim();
    current.textContent = running
      ? name
        ? t("indexing_current", { name })
        : t("indexing_no_document")
      : "";
    current.classList.toggle("hidden", !running);
  }

  const failed = (payload.documents || [])
    .filter((entry) => entry.indexing_status === "failed")
    .map((entry) => entry.name);
  const failedBox = panel.querySelector("[data-indexing-failed]");
  if (failedBox) {
    const names = failedBox.querySelector("[data-indexing-failed-names]");
    if (names) names.textContent = failed.join(", ");
    failedBox.classList.toggle("hidden", failed.length === 0);
  }

  const error = panel.querySelector("[data-indexing-error]");
  if (error) {
    error.textContent = job.error_message || "";
    error.classList.toggle("hidden", !job.error_message);
  }

  const waiting = Number(job.documents_pending) || 0;
  const collectionPending = panel.querySelector("[data-indexing-collection]");
  if (collectionPending) {
    collectionPending.textContent = t("indexing_session_pending", { n: waiting });
    collectionPending.classList.toggle("hidden", waiting === 0);
  }

  // the hint of the queue stays only while the job is running (an error
  // message written by reportIndexingFailure keeps its own text)
  const hint = panel.querySelector("[data-indexing-hint]");
  if (hint && !hint.classList.contains("indexing-panel__hint--error")) {
    hint.textContent = t("indexing_queued_note");
    hint.classList.toggle("hidden", !running);
  }
}

// The badge of a document row follows the status of its document.
function refreshIndexingRows(documents) {
  const rows = new Map();
  document.querySelectorAll("tr[data-name]").forEach((row) => rows.set(row.dataset.name, row));
  (documents || []).forEach((entry) => {
    const row = rows.get(String(entry.name || "").toLowerCase());
    if (!row) return;
    const status = String(entry.indexing_status || "");
    const labelKey = INDEXING_ROW_LABELS[status];
    let badge = row.querySelector("[data-doc-index-badge]");
    if (!labelKey) {
      // No longer known: the document needs no badge
      if (badge) badge.remove();
      return;
    }
    if (!badge) {
      const name = row.querySelector(".doc-name-text");
      if (!name) return;
      badge = document.createElement("span");
      badge.className = "doc-state-badge doc-index-badge";
      name.after(badge);
    }
    badge.setAttribute("data-doc-index-badge", status);
    // the class of the previous status must go, otherwise its colours stay
    badge.className = `doc-state-badge doc-index-badge doc-index-badge--${status}`;
    badge.textContent = t(labelKey);
  });
}

function reportIndexingFailure(panel) {
  panel.classList.remove("is-running");
  const hint = panel.querySelector("[data-indexing-hint]");
  if (hint) {
    hint.textContent = t("indexing_unavailable", {}, "Could not load the indexing status.");
    hint.classList.add("indexing-panel__hint--error");
    hint.classList.remove("hidden");
  }
}

function initIndexingStatus() {
  const panel = document.querySelector("[data-indexing-status]");
  if (!panel) return;

  const interval = Math.max(500, Number(panel.dataset.pollInterval) || 2000);
  const limit = Math.max(interval, Number(panel.dataset.pollTimeout) || 1800000);

  let activeJobId = panel.dataset.jobId || "";
  let activeCollection = panel.dataset.collection || "";
  panel.dataset.activeCollection = activeCollection;

  // Record initial job if present
  if (activeJobId) {
    recordTrackedIndexingJob({
      id: activeJobId,
      collection: activeCollection,
      status: panel.dataset.jobStatus || (panel.classList.contains("is-running") ? "indexing" : "completed"),
      percent: Number(panel.dataset.jobPercent) || 0,
      total: Number(panel.dataset.jobTotal) || 0,
      done: Number(panel.dataset.jobDone) || 0,
      finished: panel.dataset.jobFinished === "true" || !panel.classList.contains("is-running"),
    });
  } else {
    const jobs = loadTrackedIndexingJobs();
    if (jobs.length > 0) {
      activeJobId = jobs[0].id;
      activeCollection = jobs[0].collection;
      panel.dataset.activeCollection = activeCollection;
    }
  }

  let failures = 0;
  let timer = null;
  let controller = null;
  const startedAt = Date.now();

  const stop = () => {
    if (timer) {
      window.clearTimeout(timer);
      timer = null;
    }
    if (controller) controller.abort();
  };

  const schedule = () => {
    if (!timer) timer = window.setTimeout(poll, interval);
  };

  const onSelectJob = (jobId, collection) => {
    // a pending auto-close belongs to the job which is being left
    cancelAutoClose();
    activeJobId = String(jobId);
    activeCollection = collection || "";
    panel.dataset.activeCollection = activeCollection;
    updateIndexingCollectionLink(panel, activeCollection);
    updateIndexingSwitcher(panel, activeJobId, onSelectJob);
    failures = 0;
    stop();
    poll(true);
  };

  const closeActiveJob = () => {
    const remaining = dismissTrackedIndexingJob(activeJobId);
    if (remaining.length > 0) {
      onSelectJob(remaining[0].id, remaining[0].collection);
    } else {
      stop();
      panel.hidden = true;
    }
  };

  // Close / Dismiss button
  const dismissBtn = panel.querySelector("[data-indexing-dismiss]");
  if (dismissBtn) {
    dismissBtn.addEventListener("click", (e) => {
      e.preventDefault();
      cancelAutoClose();
      closeActiveJob();
    });
  }

  // "Close automatically when finished": the choice is remembered in the
  // browser; a finished job is closed after a short moment (so its final
  // state can still be seen), finished background jobs leave the switcher.
  const autoCloseBox = panel.querySelector("[data-indexing-autoclose]");
  let autoCloseTimer = null;
  const autoCloseOn = () => Boolean(autoCloseBox && autoCloseBox.checked);
  function cancelAutoClose() {
    if (autoCloseTimer) {
      window.clearTimeout(autoCloseTimer);
      autoCloseTimer = null;
    }
  }
  function dropFinishedBackgroundJobs() {
    loadTrackedIndexingJobs()
      .filter((j) => j.finished && String(j.id) !== String(activeJobId))
      .forEach((j) => dismissTrackedIndexingJob(j.id));
  }
  function maybeAutoClose(currentFinished) {
    if (!autoCloseOn()) {
      cancelAutoClose();
      return;
    }
    dropFinishedBackgroundJobs();
    if (!currentFinished || autoCloseTimer || panel.hidden) return;
    autoCloseTimer = window.setTimeout(() => {
      autoCloseTimer = null;
      if (autoCloseOn()) closeActiveJob();
    }, INDEXING_AUTOCLOSE_DELAY_MS);
  }
  const isActiveFinished = () =>
    !panel.classList.contains("is-running") &&
    loadTrackedIndexingJobs().some(
      (j) => String(j.id) === String(activeJobId) && j.finished
    );
  if (autoCloseBox) {
    autoCloseBox.checked = readIndexingAutoClose();
    autoCloseBox.addEventListener("change", () => {
      writeIndexingAutoClose(autoCloseBox.checked);
      maybeAutoClose(isActiveFinished());
      updateIndexingSwitcher(panel, activeJobId, onSelectJob);
    });
  }

  updateIndexingCollectionLink(panel, activeCollection);
  updateIndexingSwitcher(panel, activeJobId, onSelectJob);

  async function pollBackgroundJobs() {
    const jobs = loadTrackedIndexingJobs().filter(
      (j) => !j.finished && String(j.id) !== String(activeJobId)
    );
    for (const otherJob of jobs) {
      try {
        const query = new URLSearchParams();
        if (otherJob.collection) query.set("collection_name", otherJob.collection);
        if (otherJob.id) query.set("job_id", String(otherJob.id));
        const res = await fetch(`/collections/indexing-status?${query}`, {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        const data = await res.json().catch(() => ({}));
        if (data && data.status && data.job) {
          recordTrackedIndexingJob({
            id: data.job.id,
            collection: otherJob.collection,
            status: data.job.status,
            percent: data.job.percent,
            total: data.job.total_documents,
            done: data.job.documents_processed,
            finished: data.job.finished,
          });
        }
      } catch {}
    }
    updateIndexingSwitcher(panel, activeJobId, onSelectJob);
  }

  async function poll(force) {
    timer = null;
    controller = new AbortController();
    let isCurrentFinished = false;

    if (activeJobId || activeCollection) {
      try {
        const query = new URLSearchParams();
        if (activeCollection) query.set("collection_name", activeCollection);
        if (activeJobId) query.set("job_id", String(activeJobId));
        const response = await fetch(`/collections/indexing-status?${query}`, {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
          signal: controller.signal,
        });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 401) {
          window.location.href = "/login";
          return;
        }
        if (!response.ok || !payload.status || !payload.job) throw new Error("indexing");
        failures = 0;
        renderIndexingPanel(panel, payload);
        if (activeCollection === String(panel.dataset.collection || "")) {
          refreshIndexingRows(payload.documents);
        }
        isCurrentFinished = payload.job.finished === true;
        maybeAutoClose(isCurrentFinished);
        updateIndexingSwitcher(panel, activeJobId, onSelectJob);
      } catch (error) {
        if (error && error.name === "AbortError") return;
        failures += 1;
        if (failures >= MAX_INDEXING_FAILURES) {
          reportIndexingFailure(panel);
          stop();
          return;
        }
      }
    }

    await pollBackgroundJobs();

    const anyRunning = loadTrackedIndexingJobs().some((j) => !j.finished);
    if (!anyRunning && isCurrentFinished) {
      stop();
      return;
    }

    if (Date.now() - startedAt > limit) {
      stop();
      return;
    }

    schedule();
  }

  // A job is followed only while the page is really looked at.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (timer) {
        window.clearTimeout(timer);
        timer = null;
      }
      return;
    }
    const anyRunning = loadTrackedIndexingJobs().some((j) => !j.finished) || panel.classList.contains("is-running");
    if (anyRunning) schedule();
  });
  window.addEventListener("pagehide", stop);

  // If panel is running or there are active jobs in local storage, start polling
  const hasRunningJobs = loadTrackedIndexingJobs().some((j) => !j.finished) || panel.classList.contains("is-running");
  if (hasRunningJobs) {
    schedule();
  }
  // a page rendered with an already finished job (e.g. right after a submit)
  maybeAutoClose(isActiveFinished());
  if (autoCloseOn()) updateIndexingSwitcher(panel, activeJobId, onSelectJob);
}

/* ----------------------------------------------- small page behaviours */
function initAutosubmit() {
  document.querySelectorAll("form[data-autosubmit]").forEach((form) => {
    form.querySelectorAll("select").forEach((select) => {
      select.addEventListener("change", () => form.requestSubmit());
    });
  });
}

function initDismiss() {
  document.querySelectorAll("[data-dismiss]").forEach((button) => {
    button.addEventListener("click", () => {
      const alert = button.closest(".alert");
      if (alert) alert.remove();
    });
  });
}

/* ------------------------------------------------ preview of a document */
// "Podgląd" opens the whole document in a window of its own; its close button
// asks the browser to close it. A window the user opened by hand (typed URL,
// bookmark) cannot be closed by a script, so the documents tab is shown there.
function initCloseWindow() {
  document.querySelectorAll("[data-close-window]").forEach((button) => {
    button.addEventListener("click", () => {
      window.close();
      window.setTimeout(() => {
        if (!window.closed) {
          window.location.assign(button.dataset.closeFallback || "/collections/manage");
        }
      }, 200);
    });
  });
}

/* -------------------------------------------- generative answer (async) */
// The search page is rendered as soon as the results are known; the answer
// card ([data-generate]) then asks /search/generate for the model answer and
// is replaced with it, the rating form goes to [data-feedback-slot].
function fragmentFrom(html) {
  const template = document.createElement("template");
  template.innerHTML = html || "";
  return template.content;
}

function initGenerativeAnswer() {
  const card = document.querySelector("[data-generate]");
  if (!card) return;

  const timer = card.querySelector("[data-gen-timer]");
  const started = Date.now();
  const tick = () => {
    if (timer) timer.textContent = t("seconds", { n: Math.floor((Date.now() - started) / 1000) }, "{n} s");
  };
  tick();
  const interval = window.setInterval(tick, 1000);

  const showFailure = () => {
    card.classList.remove("answer-card--pending");
    card.classList.add("answer-card--error");
    card.setAttribute("aria-busy", "false");
    card.querySelectorAll(".answer-skeleton, .answer-card__hint, .badge--live").forEach((node) => node.remove());
    const alert = document.createElement("div");
    alert.className = "alert alert-error";
    alert.setAttribute("role", "alert");
    alert.textContent = t("answer_failed", {}, "Could not load the generated answer.");
    card.append(alert);
  };

  const body = new FormData();
  body.append("generation_id", card.dataset.generate);

  fetch("/search/generate", { method: "POST", body, credentials: "same-origin" })
    .then((response) => response.json().catch(() => ({})))
    .then((payload) => {
      window.clearInterval(interval);
      if (!payload.answer_html) {
        showFailure();
        return;
      }
      const answer = fragmentFrom(payload.answer_html).firstElementChild;
      if (!answer) {
        showFailure();
        return;
      }
      answer.classList.add("is-arrived");
      card.replaceWith(answer);
      initCopyButtons(answer);

      const slot = document.querySelector("[data-feedback-slot]");
      if (slot && payload.feedback_html) {
        slot.replaceChildren(fragmentFrom(payload.feedback_html));
        initFormBusyStates(slot);
      }
    })
    .catch(() => {
      window.clearInterval(interval);
      showFailure();
    });
}

/* The answer card can arrive after /search/generate, so use event delegation
   instead of binding the footnote badges directly.  Anchors still work when
   JavaScript is unavailable; the handler only adds smooth scrolling and a
   short highlight of the target source. */
function initAnswerFootnotes() {
  document.addEventListener("click", (event) => {
    const badge = event.target.closest?.("#generative-answer .answer-fn-badge");
    if (!badge) return;
    const card = badge.closest("#generative-answer");
    const number = badge.dataset.fn;
    const source = card?.querySelector(
      `.citation-item[data-source-group="${number}"]`
    );
    if (!source) return;
    event.preventDefault();
    source.scrollIntoView({ behavior: "smooth", block: "center" });
    source.classList.add("is-highlighted");
    window.setTimeout(
      () => source.classList.remove("is-highlighted"),
      2000
    );
    if (window.history?.replaceState) {
      window.history.replaceState(null, "", `#citation-${number}`);
    }
  });
}

/* ------------------------------------------------------ search history */
// Client-side filter of the history panel (the list is short, max. 50).
function initHistory(root = document) {
  root.querySelectorAll("[data-history]").forEach((panel) => {
    const input = panel.querySelector("[data-history-filter]");
    if (!input) return;
    const items = Array.from(panel.querySelectorAll("[data-history-item]"));
    const nomatch = panel.querySelector("[data-history-nomatch]");

    input.addEventListener("input", () => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      let visible = 0;
      items.forEach((item) => {
        const show = words.every((word) => item.dataset.query.includes(word));
        item.hidden = !show;
        if (show) visible += 1;
      });
      if (nomatch) nomatch.hidden = visible > 0;
    });
    // The panel is inside the search form: Enter must not run a search
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") event.preventDefault();
    });
  });
}

// Another collection chosen in the sidebar: show its history.
async function refreshHistory(collectionName, collectionLabel = "") {
  const panel = document.querySelector("[data-history]");
  if (!panel) return;
  const query = new URLSearchParams({ collection_name: collectionName, collection_label: collectionLabel });
  try {
    const response = await fetch(`/search/history?${query}`, {
      credentials: "same-origin",
    });
    if (!response.ok) return;
    const payload = await response.json();
    const fresh = fragmentFrom(payload.html).firstElementChild;
    if (!fresh) return;
    const box = panel.querySelector("[data-history-box]");
    const freshBox = fresh.querySelector("[data-history-box]");
    if (box && freshBox) freshBox.open = box.open;
    panel.replaceWith(fresh);
    initHistory(fresh.parentElement);
  } catch (error) {
    console.error("Cannot refresh the search history", error);
  }
}

/* -------------------------------------------------------- chat & conversational */
function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  const div = document.createElement("div");
  div.textContent = String(str);
  return div.innerHTML;
}

function initChatHistory(root = document) {
  root.querySelectorAll("[data-chat-history]").forEach((panel) => {
    const input = panel.querySelector("[data-chat-history-filter]");
    if (input) {
      const items = Array.from(panel.querySelectorAll("[data-chat-item]"));
      const nomatch = panel.querySelector("[data-chat-history-nomatch]");
      input.addEventListener("input", () => {
        const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
        let visible = 0;
        items.forEach((item) => {
          const show = words.every((word) => item.dataset.query.includes(word));
          item.hidden = !show;
          if (show) visible += 1;
        });
        if (nomatch) nomatch.hidden = visible > 0;
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.preventDefault();
      });
    }

    panel.querySelectorAll("[data-delete-chat]").forEach((btn) => {
      btn.addEventListener("confirmed", async () => {
        const chatId = btn.dataset.deleteChat;
        if (!chatId) return;

        try {
          const res = await fetch("/chat/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ chat_id: chatId }),
          });
          const payload = await res.json();
          if (payload.status) {
            const item = btn.closest("[data-chat-item]");
            if (item) item.remove();
            const countBadge = panel.querySelector("[data-chat-history-count]");
            const remaining = panel.querySelectorAll("[data-chat-item]").length;
            if (countBadge) {
              if (remaining > 0) countBadge.textContent = String(remaining);
              else countBadge.remove();
            }
            const activeInput = document.getElementById("active_chat_id");
            if (activeInput && activeInput.value === String(chatId)) {
              resetChatToNew();
            }
            if (remaining === 0) {
              const select = document.querySelector("select[name='collection_name']");
              const names = selectedCollectionNames();
              const collLabel = select && select.selectedOptions[0]
                ? (select.selectedOptions[0].dataset.displayName || select.value)
                : "";
              if (names.length) refreshChatHistory(names, collLabel);
            }
          }
        } catch (err) {
          console.error("Failed to delete chat", err);
        }
      });
    });

    panel.querySelectorAll("[data-load-chat]").forEach((link) => {
      link.addEventListener("click", (e) => {
        e.preventDefault();
        const chatId = link.dataset.loadChat;
        if (chatId) loadChat(chatId);
      });
    });

    panel.querySelectorAll("[data-chat-new]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        resetChatToNew();
        const textarea = document.querySelector("[data-chat-input]");
        if (textarea) textarea.focus();
      });
    });
  });
}

function selectedCollectionNames() {
  const checkedBoxes = Array.from(
    document.querySelectorAll("[data-coll-list] input[name='collection_names']:checked")
  );
  if (checkedBoxes.length) return checkedBoxes.map((cb) => cb.value);
  const select = document.querySelector("select[name='collection_name']");
  const value = (select?.value || "").trim();
  return value ? [value] : [];
}

async function refreshChatHistory(collectionNames, collectionLabel = "") {
  const panel = document.querySelector("[data-chat-history]");
  if (!panel) return;
  const names = Array.isArray(collectionNames)
    ? collectionNames.filter(Boolean)
    : String(collectionNames || "").trim() ? [String(collectionNames).trim()] : [];
  const activeChatId = document.getElementById("active_chat_id")?.value || "";
  const query = new URLSearchParams();
  names.forEach((name) => query.append("collection_names", name));
  if (names.length === 1) query.set("collection_name", names[0]);
  if (collectionLabel) query.set("collection_label", collectionLabel);
  if (activeChatId) query.set("active_chat_id", activeChatId);
  try {
    const response = await fetch(`/chat/history?${query}`, {
      credentials: "same-origin",
    });
    if (!response.ok) return;
    const htmlText = await response.text();
    const fresh = fragmentFrom(htmlText).firstElementChild;
    if (!fresh) return;
    const box = panel.querySelector("[data-chat-history-box]");
    const freshBox = fresh.querySelector("[data-chat-history-box]");
    if (box && freshBox) freshBox.open = box.open;
    panel.replaceWith(fresh);
    initChatHistory(fresh.parentElement);
  } catch (error) {
    console.error("Cannot refresh the chat history", error);
  }
}

function resetChatToNew() {
  const stopBtn = document.querySelector("[data-chat-stop]");
  const waiting = document.querySelector("[data-chat-waiting]");
  if (waiting && !waiting.classList.contains("is-hidden") && stopBtn) {
    stopBtn.click();
  }
  const activeInput = document.getElementById("active_chat_id");
  if (activeInput) activeInput.value = "";
  const headerTitle = document.querySelector("[data-chat-header-title]");
  if (headerTitle) headerTitle.textContent = t("chat_new_title", {}, "Nowa rozmowa");
  const msgCount = document.querySelector("[data-chat-msg-count]");
  if (msgCount) {
    msgCount.textContent = "0";
    msgCount.classList.add("is-hidden");
  }
  const feed = document.querySelector("[data-chat-feed]");
  if (feed) {
    feed.querySelectorAll(".chat-msg:not([data-chat-waiting])").forEach((msg) => msg.remove());
    const emptyState = feed.querySelector("[data-chat-empty]");
    if (emptyState) emptyState.classList.remove("is-hidden");
    feed.scrollTop = 0;
  }
  document.querySelectorAll("[data-chat-item] .history__item").forEach((el) => {
    el.classList.remove("is-current");
    el.removeAttribute("aria-current");
    el.querySelectorAll(".history__tag--current").forEach((tag) => tag.remove());
  });
  try {
    const url = new URL(window.location.href);
    if (url.searchParams.has("chat_id")) {
      url.searchParams.delete("chat_id");
      window.history.replaceState({}, "", url.pathname + (url.search || ""));
    }
  } catch (err) {
    // ignore URL manipulation errors
  }
}

async function loadChat(chatId) {
  if (!chatId) return;
  const stopBtn = document.querySelector("[data-chat-stop]");
  const waiting = document.querySelector("[data-chat-waiting]");
  if (waiting && !waiting.classList.contains("is-hidden") && stopBtn) {
    stopBtn.click();
  }
  try {
    const res = await fetch(`/chat/messages/${encodeURIComponent(chatId)}`);
    if (!res.ok) return;
    const payload = await res.json();
    if (!payload.status) return;

    const activeInput = document.getElementById("active_chat_id");
    if (activeInput) activeInput.value = payload.chat_id;

    if (payload.collection_name) {
      const collSelect = document.querySelector("select[name='collection_name']");
      if (collSelect && collSelect.value !== payload.collection_name) {
        collSelect.value = payload.collection_name;
        updateCollectionBanner(collSelect);
      }
    }

    const headerTitle = document.querySelector("[data-chat-header-title]");
    if (headerTitle) headerTitle.textContent = payload.title || `Czat #${payload.chat_id}`;

    const msgCount = document.querySelector("[data-chat-msg-count]");
    const countVal = (payload.messages || []).length;
    if (msgCount) {
      msgCount.textContent = String(countVal);
      msgCount.classList.toggle("is-hidden", countVal === 0);
    }

    const feed = document.querySelector("[data-chat-feed]");
    if (!feed) return;

    feed.querySelectorAll(".chat-msg:not([data-chat-waiting])").forEach((msg) => msg.remove());
    const emptyState = feed.querySelector("[data-chat-empty]");
    if (emptyState) emptyState.classList.add("is-hidden");

    (payload.messages || []).forEach((msg) => {
      renderChatMessage(feed, msg);
    });

    document.querySelectorAll("[data-chat-item]").forEach((item) => {
      const link = item.querySelector(".history__item");
      if (!link) return;
      const isCurrent = item.dataset.chatId === String(payload.chat_id);
      link.classList.toggle("is-current", isCurrent);
      if (isCurrent) {
        link.setAttribute("aria-current", "true");
      } else {
        link.removeAttribute("aria-current");
        link.querySelectorAll(".history__tag--current").forEach((tag) => tag.remove());
      }
    });

    try {
      const url = new URL(window.location.href);
      url.searchParams.set("chat_id", String(payload.chat_id));
      window.history.replaceState({}, "", url.pathname + url.search);
    } catch (err) {
      // ignore URL manipulation errors
    }

    feed.scrollTop = feed.scrollHeight;
  } catch (err) {
    console.error("Cannot load chat messages", err);
  }
}

function renderChatMessage(feed, msg) {
  const isUser = msg.role === "user";
  const authorName = isUser
    ? (document.querySelector(".user-chip__name")?.textContent || "Ty")
    : "Asystent";
  const avatarLetter = isUser ? authorName.charAt(0).toUpperCase() : "";

  const msgDiv = document.createElement("div");
  msgDiv.className = `chat-msg chat-msg--${msg.role}`;
  msgDiv.dataset.msgRole = msg.role;

  let sourcesHtml = "";
  if (msg.groups && msg.groups.length > 0) {
    const collName = document.querySelector("select[name='collection_name']")?.value || "";
    const totalFrags = msg.fragments_count || msg.groups.reduce((acc, g) => acc + ((g.fragments && g.fragments.length) || 1), 0);
    const totalChunksSuffix = totalFrags > msg.groups.length
      ? ` · ${t("chat_chunks_count", { n: totalFrags }, "{n} fragmentów")}`
      : "";
    sourcesHtml = `
      <div class="chat-msg__sources">
        <details class="chat-sources-accordion">
          <summary class="chat-sources-accordion__summary">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="chat-sources-icon"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>
            <span>Źródła (${msg.groups.length})${escapeHtml(totalChunksSuffix)}</span>
          </summary>
          <div class="chat-sources-list">
            ${msg.groups.map(g => {
              const frags = Array.isArray(g.fragments) && g.fragments.length > 0
                ? g.fragments
                : [{ page: g.page, text: g.quote }];
              const multi = frags.length > 1;
              const pagesLabel = Array.isArray(g.pages) && g.pages.length > 1
                ? `s. ${g.pages.join(", ")}`
                : (g.page ? `s. ${g.page}` : "");
              const sourceColl = g.collection_name || collName;
              const docName = g.original_document_name || g.display_name || g.name;
              const collBadge = g.collection_display_name || g.collection_name || "";
              const basePreviewUrl = sourceColl
                ? `/collections/documents/preview?collection_name=${encodeURIComponent(sourceColl)}&document_name=${encodeURIComponent(docName)}`
                : "";
              const previewUrl = basePreviewUrl
                ? `${basePreviewUrl}${g.page ? `#page-${g.page}` : ""}`
                : "";
              const showAllLabel = t("chat_chunk_show_all", { n: frags.length }, `Pokaż wszystkie (${frags.length})`);
              const hideAllLabel = t("chat_chunk_hide_all", {}, "Zwiń listę");
              return `
              <div class="chat-source-item${multi ? " chat-source-item--multi" : ""}" data-source-group="${g.n}" data-active-chunk="0" data-total-chunks="${frags.length}">
                <div class="chat-source-item__head">
                  <span class="chat-source-item__badge">${g.n}</span>
                  ${collBadge ? `<span class="badge badge--brand badge--sm">${escapeHtml(collBadge)}</span>` : ""}
                  <strong class="chat-source-item__name">${escapeHtml(docName)}</strong>
                  ${pagesLabel ? `<span class="chat-source-item__page">${escapeHtml(pagesLabel)}</span>` : ""}
                  ${multi ? `
                    <span class="chat-source-item__count">${escapeHtml(t("chat_chunks_count", { n: frags.length }, `${frags.length} fragmentów`))}</span>
                    <div class="chat-source-nav" data-source-nav>
                      <button type="button" class="chat-source-nav__btn" data-chunk-step="-1" title="${escapeHtml(t("chat_chunk_prev", {}, "Poprzedni fragment"))}" aria-label="${escapeHtml(t("chat_chunk_prev", {}, "Poprzedni fragment"))}">‹</button>
                      <span class="chat-source-nav__pos" data-chunk-pos>1 / ${frags.length}</span>
                      <button type="button" class="chat-source-nav__btn" data-chunk-step="1" title="${escapeHtml(t("chat_chunk_next", {}, "Następny fragment"))}" aria-label="${escapeHtml(t("chat_chunk_next", {}, "Następny fragment"))}">›</button>
                      <button type="button" class="chat-source-nav__all" data-chunk-toggle-all data-label-show="${escapeHtml(showAllLabel)}" data-label-hide="${escapeHtml(hideAllLabel)}">${escapeHtml(showAllLabel)}</button>
                    </div>
                  ` : ""}
                  ${previewUrl ? `<a href="${previewUrl}" target="_blank" rel="noopener" class="chat-source-item__preview-link" data-source-preview-link data-base-href="${basePreviewUrl}" title="Podgląd dokumentu">↗</a>` : ""}
                </div>
                ${multi ? `
                  <div class="chat-source-chips" role="tablist" aria-label="${escapeHtml(g.name)}">
                    ${frags.map((f, idx) => `
                      <button type="button" class="chat-source-chip${idx === 0 ? " is-active" : ""}" data-chunk-select="${idx}" role="tab" aria-selected="${idx === 0 ? "true" : "false"}">
                        #${idx + 1}${f.page ? ` · s. ${escapeHtml(f.page)}` : (f.chunk !== undefined && f.chunk !== null ? ` · chunk ${escapeHtml(f.chunk)}` : "")}
                      </button>
                    `).join("")}
                  </div>
                ` : ""}
                <div class="chat-source-chunks" data-source-chunks>
                  ${frags.map((f, idx) => `
                    <div class="chat-source-chunk${idx === 0 ? " is-active" : ""}" data-source-chunk="${idx}" data-chunk-page="${escapeHtml(f.page || "")}">
                      ${multi ? `
                        <div class="chat-source-chunk__meta">
                          <span class="chat-source-chunk__num">#${idx + 1}</span>
                          ${f.page ? `<span class="chat-source-chunk__tag">strona ${escapeHtml(f.page)}</span>` : ""}
                          ${f.chunk !== undefined && f.chunk !== null ? `<span class="chat-source-chunk__tag">chunk ${escapeHtml(f.chunk)}</span>` : ""}
                          ${typeof f.score === "number" && f.score > 0 ? `<span class="chat-source-chunk__score">${f.score.toFixed(3)}</span>` : ""}
                        </div>
                      ` : ""}
                      ${f.text ? `<p class="chat-source-item__quote">${f.left ? `<span class="chat-source-chunk__ctx">…${escapeHtml(f.left)} </span>` : ""}${escapeHtml(f.text)}${f.right ? `<span class="chat-source-chunk__ctx"> ${escapeHtml(f.right)}…</span>` : ""}</p>` : ""}
                    </div>
                  `).join("")}
                </div>
              </div>
            `;
            }).join("")}
          </div>
        </details>
      </div>
    `;
  }

  let actionsHtml = "";
  if (!isUser) {
    actionsHtml = `
      <div class="chat-msg__actions">
        <button type="button" class="btn btn--ghost btn--xs" data-copy-answer title="Kopiuj odpowiedź">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
          <span>Kopiuj</span>
        </button>
        ${msg.plain && msg.groups && msg.groups.length > 0 ? `
          <button type="button" class="btn btn--ghost btn--xs" data-copy-with-sources title="Kopiuj ze źródłami">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/></svg>
            <span>Kopiuj ze źródłami</span>
          </button>
        ` : ""}
        ${msg.answer_id ? `
          <button type="button" class="btn btn--ghost btn--xs btn--icon chat-rate-btn${msg.rate_value === 1 ? " is-active" : ""}" data-rate-btn="1" data-answer-id="${msg.answer_id}" title="Dobra odpowiedź" aria-label="Dobra odpowiedź">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/></svg>
          </button>
          <button type="button" class="btn btn--ghost btn--xs btn--icon chat-rate-btn${msg.rate_value === 0 ? " is-active" : ""}" data-rate-btn="0" data-answer-id="${msg.answer_id}" title="Zła odpowiedź" aria-label="Zła odpowiedź">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z"/></svg>
          </button>
        ` : ""}
      </div>
    `;
  }

  msgDiv.innerHTML = `
    <div class="chat-msg__avatar" aria-hidden="true">
      ${isUser ? `<span>${avatarLetter}</span>` : `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2 2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z"/><rect x="4" y="8" width="16" height="12" rx="2"/><circle cx="9" cy="14" r="1.5"/><circle cx="15" cy="14" r="1.5"/></svg>`}
    </div>
    <div class="chat-msg__content">
      <div class="chat-msg__header">
        <span class="chat-msg__author">${authorName}</span>
        ${msg.date_time ? `<time class="chat-msg__time">${msg.date_time}</time>` : ""}
        ${msg.generation_time ? `<span class="chat-msg__time">(${typeof msg.generation_time === 'number' ? msg.generation_time.toFixed(1) : msg.generation_time}s)</span>` : ""}
      </div>
      <div class="chat-msg__body markdown markdown-body">
        ${msg.html || escapeHtml(msg.text || "").replace(/\n/g, "<br>")}
      </div>
      ${sourcesHtml}
      ${actionsHtml}
    </div>
  `;

  bindChatMessageEvents(msgDiv, msg);

  const waiting = feed.querySelector("[data-chat-waiting]");
  if (waiting) {
    feed.insertBefore(msgDiv, waiting);
  } else {
    feed.appendChild(msgDiv);
  }
  const msgCount = document.querySelector("[data-chat-msg-count]");
  if (msgCount) {
    const totalMsgs = feed.querySelectorAll(".chat-msg:not([data-chat-waiting])").length;
    msgCount.textContent = String(totalMsgs);
    msgCount.classList.toggle("is-hidden", totalMsgs === 0);
  }
}

function bindChatMessageEvents(msgDiv, msg = {}) {
  msgDiv.querySelectorAll("[data-copy-answer]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const textToCopy = msg.plain || msg.text || btn.dataset.plainText || msgDiv.querySelector(".chat-msg__body")?.innerText || "";
      navigator.clipboard.writeText(textToCopy).then(() => {
        const labelEl = btn.querySelector("span") || btn;
        const orig = labelEl.textContent;
        labelEl.textContent = "Skopiowano!";
        setTimeout(() => { labelEl.textContent = orig; }, 2000);
      });
    });
  });

  msgDiv.querySelectorAll("[data-copy-with-sources]").forEach((btn) => {
    btn.addEventListener("click", () => {
      let full = msg.plain || msg.text || btn.dataset.plainText || "";
      if (msg.groups && msg.groups.length > 0) {
        full += "\n\nŹródła:\n" + msg.groups.map(g => `[${g.n}] ${g.name}` + (g.page ? ` (s. ${g.page})` : "")).join("\n");
      } else {
        const items = Array.from(msgDiv.querySelectorAll(".chat-source-item"));
        if (items.length > 0) {
          full += "\n\nŹródła:\n" + items.map((el) => {
            const n = el.dataset.sourceGroup || "";
            const name = el.querySelector(".chat-source-item__name")?.textContent || "";
            const page = el.querySelector(".chat-source-item__page")?.textContent || "";
            return `[${n}] ${name}` + (page ? ` (${page})` : "");
          }).join("\n");
        }
      }
      navigator.clipboard.writeText(full).then(() => {
        const labelEl = btn.querySelector("span") || btn;
        const orig = labelEl.textContent;
        labelEl.textContent = "Skopiowano!";
        setTimeout(() => { labelEl.textContent = orig; }, 2000);
      });
    });
  });

  msgDiv.querySelectorAll("[data-rate-btn]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const answerId = btn.dataset.answerId;
      const rateVal = btn.dataset.rateBtn;
      if (!answerId) return;
      let comment = "";
      if (rateVal === "0") {
        comment = window.prompt("Co można poprawić w tej odpowiedzi? (opcjonalnie)") || "";
      }
      try {
        const res = await fetch("/chat/rate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            answer_id: answerId,
            rate_value: Number(rateVal),
            rate_value_max: 1,
            rate_comment: comment,
          }),
        });
        const rJson = await res.json();
        if (rJson.status) {
          btn.classList.add("is-active");
          const sibling = btn.parentElement.querySelector(`[data-rate-btn='${rateVal === "1" ? "0" : "1"}']`);
          if (sibling) sibling.classList.remove("is-active");
        }
      } catch (e) {
        console.error("Failed to rate", e);
      }
    });
  });

  const selectSourceChunk = (sourceItem, nextIndex) => {
    if (!sourceItem) return;
    const chunks = Array.from(sourceItem.querySelectorAll("[data-source-chunk]"));
    if (!chunks.length) return;
    const total = chunks.length;
    const clamped = ((nextIndex % total) + total) % total;
    sourceItem.dataset.activeChunk = String(clamped);

    chunks.forEach((chunk, idx) => {
      chunk.classList.toggle("is-active", idx === clamped);
    });

    sourceItem.querySelectorAll("[data-chunk-select]").forEach((chip) => {
      const active = Number(chip.dataset.chunkSelect) === clamped;
      chip.classList.toggle("is-active", active);
      chip.setAttribute("aria-selected", active ? "true" : "false");
    });

    const pos = sourceItem.querySelector("[data-chunk-pos]");
    if (pos) pos.textContent = `${clamped + 1} / ${total}`;

    const activeChunkEl = chunks[clamped];
    const page = activeChunkEl?.dataset.chunkPage || "";
    const previewLink = sourceItem.querySelector("[data-source-preview-link]");
    if (previewLink && previewLink.dataset.baseHref) {
      previewLink.href = `${previewLink.dataset.baseHref}${page ? `#page-${page}` : ""}`;
    }
  };

  msgDiv.querySelectorAll(".chat-source-item--multi").forEach((sourceItem) => {
    sourceItem.querySelectorAll("[data-chunk-step]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const step = Number(btn.dataset.chunkStep) || 0;
        const current = Number(sourceItem.dataset.activeChunk) || 0;
        if (sourceItem.classList.contains("is-expanded-all")) {
          sourceItem.classList.remove("is-expanded-all");
          const toggleAllBtn = sourceItem.querySelector("[data-chunk-toggle-all]");
          if (toggleAllBtn && toggleAllBtn.dataset.labelShow) {
            toggleAllBtn.textContent = toggleAllBtn.dataset.labelShow;
          }
        }
        selectSourceChunk(sourceItem, current + step);
      });
    });

    sourceItem.querySelectorAll("[data-chunk-select]").forEach((chip) => {
      chip.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const targetIdx = Number(chip.dataset.chunkSelect) || 0;
        selectSourceChunk(sourceItem, targetIdx);
        if (sourceItem.classList.contains("is-expanded-all")) {
          const chunkEl = sourceItem.querySelector(`[data-source-chunk='${targetIdx}']`);
          chunkEl?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    });

    const toggleAllBtn = sourceItem.querySelector("[data-chunk-toggle-all]");
    if (toggleAllBtn) {
      toggleAllBtn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const expanded = sourceItem.classList.toggle("is-expanded-all");
        toggleAllBtn.textContent = expanded
          ? (toggleAllBtn.dataset.labelHide || "Zwiń listę")
          : (toggleAllBtn.dataset.labelShow || "Wszystkie");
      });
    }
  });

  msgDiv.querySelectorAll(".fn-badge").forEach((badge) => {
    badge.addEventListener("click", () => {
      const fnNum = badge.dataset.fn;
      const fnFrag = badge.dataset.fnFrag;
      const targetSource = msgDiv.querySelector(`[data-source-group='${fnNum}']`);
      if (targetSource) {
        const details = targetSource.closest("details");
        if (details) details.open = true;
        if (targetSource.classList.contains("chat-source-item--multi")) {
          if (fnFrag !== undefined && fnFrag !== "") {
            selectSourceChunk(targetSource, Number(fnFrag) || 0);
          } else {
            // If clicking the same document footnote repeatedly, cycle through its chunks
            const total = Number(targetSource.dataset.totalChunks) || 1;
            if (total > 1 && targetSource.dataset.lastClickedFn === "true") {
              const current = Number(targetSource.dataset.activeChunk) || 0;
              selectSourceChunk(targetSource, current + 1);
            }
            targetSource.dataset.lastClickedFn = "true";
          }
        }
        targetSource.scrollIntoView({ behavior: "smooth", block: "nearest" });
        targetSource.classList.add("is-highlighted");
        setTimeout(() => targetSource.classList.remove("is-highlighted"), 2000);
      }
    });
  });
}

function initChat() {
  const container = document.querySelector("[data-chat-container]");
  if (!container) return;

  initChatHistory(document);

  container.querySelectorAll(".chat-msg:not([data-chat-waiting])").forEach((msgDiv) => {
    bindChatMessageEvents(msgDiv);
  });

  const form = container.querySelector("[data-chat-form]");
  const textarea = container.querySelector("[data-chat-input]");
  const sendBtn = container.querySelector("[data-chat-send]");
  const sendSpinner = container.querySelector("[data-chat-spinner]");
  const feed = container.querySelector("[data-chat-feed]");
  const waiting = container.querySelector("[data-chat-waiting]");
  const timer = container.querySelector("[data-chat-timer]");
  const stopBtn = container.querySelector("[data-chat-stop]");
  const emptyState = container.querySelector("[data-chat-empty]");

  const setSendingState = (busy) => {
    if (sendBtn) {
      sendBtn.disabled = busy;
      sendBtn.classList.toggle("is-sending", busy);
    }
    if (sendSpinner) {
      sendSpinner.classList.toggle("is-hidden", !busy);
    }
  };

  let abortController = null;
  let timerInterval = null;

  // Global new chat buttons (inside chat card; history panel buttons are bound in initChatHistory)
  container.querySelectorAll("[data-chat-new]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      resetChatToNew();
      if (textarea) textarea.focus();
    });
  });

  // Sample questions chips
  document.querySelectorAll("[data-sample-question]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const q = chip.dataset.sampleQuestion;
      if (textarea && q) {
        textarea.value = q;
        textarea.dispatchEvent(new Event("input"));
        form?.dispatchEvent(new Event("submit", { cancelable: true }));
      }
    });
  });

  // Auto-resize textarea
  if (textarea) {
    textarea.addEventListener("input", () => {
      textarea.style.height = "auto";
      textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
    });

    textarea.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        form?.dispatchEvent(new Event("submit", { cancelable: true }));
      }
    });
  }

  // Stop button
  if (stopBtn) {
    stopBtn.addEventListener("click", () => {
      if (abortController) {
        abortController.abort();
        abortController = null;
      }
      if (timerInterval) {
        clearInterval(timerInterval);
        timerInterval = null;
      }
      if (waiting) waiting.classList.add("is-hidden");
      setSendingState(false);
    });
  }

  // Form submit
  if (form) {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const question = (textarea?.value || "").trim();
      if (!question) return;

      const activeChatInput = document.getElementById("active_chat_id");
      const activeChatId = activeChatInput ? activeChatInput.value : "";

      // Collect sidebar parameters from search form
      const sidebarForm = document.getElementById("search-params-form") || document.getElementById("search-form") || document.querySelector(".panel--sidebar form") || form;
      const formData = new FormData(sidebarForm);

      // Explicitly collect parameters if sidebarForm was the chat input form itself
      const paramsEl = document.querySelector("[data-params]");
      if (paramsEl && (sidebarForm === form || !formData.has("collection_name"))) {
        paramsEl.querySelectorAll("input, select, textarea").forEach((field) => {
          if (!field.name || field.disabled) return;
          if (field.type === "checkbox" || field.type === "radio") {
            if (field.checked) formData.append(field.name, field.value || "on");
          } else if (field.multiple && field.tagName === "SELECT") {
            Array.from(field.selectedOptions).forEach((opt) => formData.append(field.name, opt.value));
          } else {
            formData.set(field.name, field.value);
          }
        });
      }

      // Ensure active collection_name is explicitly set
      const collSelect = document.querySelector("select[name='collection_name']");
      if (collSelect && collSelect.value) {
        formData.set("collection_name", collSelect.value);
      }

      formData.set("question", question);
      if (activeChatId) {
        formData.set("active_chat_id", activeChatId);
      }

      // Add user message to feed immediately
      if (emptyState) emptyState.classList.add("is-hidden");
      renderChatMessage(feed, {
        role: "user",
        text: question,
        html: escapeHtml(question).replace(/\n/g, "<br>"),
        date_time: "przed chwilą",
      });

      // Clear textarea
      if (textarea) {
        textarea.value = "";
        textarea.style.height = "auto";
      }

      feed.scrollTop = feed.scrollHeight;

      // Show waiting indicator
      let seconds = 0;
      if (timer) timer.textContent = "0 s";
      if (waiting) waiting.classList.remove("is-hidden");
      setSendingState(true);
      feed.scrollTop = feed.scrollHeight;

      timerInterval = setInterval(() => {
        seconds += 1;
        if (timer) timer.textContent = `${seconds} s`;
      }, 1000);

      abortController = new AbortController();

      try {
        const response = await fetch("/chat/ask", {
          method: "POST",
          body: formData,
          signal: abortController.signal,
        });

        if (timerInterval) {
          clearInterval(timerInterval);
          timerInterval = null;
        }
        if (waiting) waiting.classList.add("is-hidden");
        setSendingState(false);

        if (!response.ok) {
          const errData = await response.json().catch(() => ({}));
          const errMsg = errData.error || "Wystąpił błąd podczas generowania odpowiedzi.";
          renderChatMessage(feed, {
            role: "assistant",
            html: `<div class="banner banner--error">${escapeHtml(errMsg)}</div>`,
          });
          feed.scrollTop = feed.scrollHeight;
          return;
        }

        const payload = await response.json();
        if (payload.status) {
          if (activeChatInput) activeChatInput.value = payload.chat_id;
          const headerTitle = document.querySelector("[data-chat-header-title]");
          if (headerTitle && payload.title) headerTitle.textContent = payload.title;

          try {
            const url = new URL(window.location.href);
            if (payload.chat_id) {
              url.searchParams.set("chat_id", String(payload.chat_id));
              window.history.replaceState({}, "", url.pathname + url.search);
            }
          } catch (err) {
            // ignore URL manipulation errors
          }

          renderChatMessage(feed, {
            role: "assistant",
            html: payload.html,
            plain: payload.plain,
            groups: payload.groups,
            answer_id: payload.answer_id,
            generation_time: payload.generation_time,
          });

          const msgCount = document.querySelector("[data-chat-msg-count]");
          if (msgCount && feed) {
            const countVal = feed.querySelectorAll(".chat-msg:not([data-chat-waiting])").length;
            msgCount.textContent = String(countVal);
            msgCount.classList.toggle("is-hidden", countVal === 0);
          }

          // Refresh history panel
          const collSelect = document.querySelector("select[name='collection_name']");
          const names = selectedCollectionNames();
          if (collSelect && names.length) {
            refreshChatHistory(names, (collSelect.selectedOptions[0]?.textContent || collSelect.value).trim());
          }
        } else {
          renderChatMessage(feed, {
            role: "assistant",
            html: `<div class="banner banner--error">${escapeHtml(payload.error || "Błąd")}</div>`,
          });
        }
      } catch (err) {
        if (timerInterval) {
          clearInterval(timerInterval);
          timerInterval = null;
        }
        if (waiting) waiting.classList.add("is-hidden");
        setSendingState(false);
        if (err.name !== "AbortError") {
          console.error("Chat request failed", err);
          renderChatMessage(feed, {
            role: "assistant",
            html: `<div class="banner banner--error">Nie udało się połączyć z serwerem.</div>`,
          });
        }
      } finally {
        feed.scrollTop = feed.scrollHeight;
      }
    });
  }
}

/* ---------------------------------------------------------------- init */
document.addEventListener("DOMContentLoaded", () => {
  initThemeToggle();
  initNavToggle();
  initTabs();
  const rememberedFilters = initParamsMemory();
  initSliders();
  initParamsPanel();
  initParamsCollapse();
  initMultiCollectionSelector();
  initCollectionBanner();
  initCollectionFilters(rememberedFilters);
  initCollectionSettings();
  initCollectionFilter();
  initCollectionIndexing();
  initDropzone();
  initMetadataFileInput();
  initChunkPreview();
  initChunkingMode();
  initCollectionChunking();
  initCollectionNamePreview();
  initExamples();
  initConditionalFields();
  initFormBusyStates();
  initClamps();
  initScoreBars();
  initViewSwitches();
  initHitFilters();
  initHitExpanders();
  initHitsToggles();
  initHighlights();
  initCopyButtons();
  initAnswerFootnotes();
  initGenerativeAnswer();
  initHistory();
  initChat();
  initConfirmDialogs();
  initDocList();
  initDocVisibility();
  initCollectionSharing();
  initCollectionDetails();
  initIndexingStatus();
  initAutosubmit();
  initDismiss();
  initCloseWindow();
});

/* ------------------------- refresh category/document filters on demand */
function initCollectionFilters(rememberedFilters) {
  const filters = document.querySelector("[data-filter-collections]");
  if (!filters) return;
  const panel = filters.closest("[data-params]");
  const primary = panel.querySelector("select[name='collection_name']");
  const settings = collectionSettingsData();
  let selection = JSON.parse(filters.dataset.filterCollections);
  let request = null;

  const update = (selected, options) => {
    COLLECTION_FIELDS.forEach((name) => {
      const select = filters.querySelector(`select[name="${name}"]`);
      if (options) {
        const values = options[name] || [];
        const fragment = document.createDocumentFragment();
        values.forEach((value) => fragment.append(new Option(value, value)));
        select.replaceChildren(fragment);
        filters.querySelector(`[data-count-for="${name}"]`).textContent = values.length;
      } else if (!(name in selected)) {
        return;
      }
      selectSettingOptions(select, selected[name]);
      select.dispatchEvent(new Event("picker:refresh"));
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
  };

  const load = async (names, selected) => {
    request?.abort();
    // Do not show or submit options from the previous collection selection.
    if (names.length) filters.setAttribute("aria-busy", "true");
    else filters.removeAttribute("aria-busy");
    update({}, {});
    if (!names.length) return;

    const controller = new AbortController();
    request = controller;
    const query = new URLSearchParams();
    names.forEach((name) => query.append("collection_names", name));
    let options;
    try {
      const response = await fetch(`/api/options?${query}`, { signal: controller.signal });
      if (!response.ok) return;
      const payload = await response.json();
      if (payload.status) options = payload.body;
    } catch (error) {
      if (!controller.signal.aborted) console.error("Cannot refresh collection filters", error);
    } finally {
      // In particular, changing only the second collection invalidates the
      // previous request even when the primary collection stayed the same.
      if (!controller.signal.aborted) {
        filters.removeAttribute("aria-busy");
        if (options) {
          update(selected, options);
          if (names.length === 1) updateCollectionBanner(primary, options.documents.length);
        } else {
          panel.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
    }
  };

  const sync = (initial = false) => {
    const names = selectedCollectionNames();
    if (sameCollectionNames(selection, names)) {
      if (initial && rememberedFilters) update(rememberedFilters);
      return;
    }
    const previousPrimary = selection[0];
    selection = names;
    if (!initial && document.querySelector("[data-chat-container]")) resetChatToNew();
    const label = (primary.selectedOptions[0]?.textContent || "").trim();
    if (names[0] !== previousPrimary) refreshHistory(names[0] || "", label);
    refreshChatHistory(names, names.length === 1 ? label : "");
    // Settings for one collection are never copied to a wider selection.
    const saved = names.length === 1 ? settings?.collections[names[0]]?.fields : null;
    load(names, (initial && rememberedFilters) || saved || {});
  };

  panel.addEventListener("change", (event) => {
    const field = event.target;
    if (field === primary || field.name === "collection_names" || field.matches("[data-coll-picker]")) {
      sync();
    }
  });
  sync(true);
}
