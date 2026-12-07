/* 更新日志页：导航外壳（shell.js）+ 从服务器按页拉取更新日志，渲染时间线、计数、筛选与分页。
   - 每个版本：版本号（可点，带锚点）、日期、平台、条数；当前页全部变化直接列出（不折叠、不弹层）。
   - 筛选与分页：平台（全部 / Windows / macOS / Linux）× 类型（全部 / 新增 / 优化 / 修复）× 页码（每页 5 个版本）；
     选项后的数字跟着另一项条件变；条件与页码记在地址栏（?pf=macos&t=fix&page=2），可直接分享与前进后退。
   - 文字一律用 textContent 写入，不拼 HTML。 */
import { initShell } from "./shell.js?v=2ecd34881f36";
import { createReleaseNotesPager } from "./release-notes.js?v=36cc25263008";

initShell();

const d = document;
const $ = (s, r = d) => r.querySelector(s);
const $$ = (s, r = d) => [...r.querySelectorAll(s)];
const el = (tag, cls, text) => { const e = d.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

const PAGE_SIZE = 5;
const TYPE = { feature: "新增", improve: "优化", fix: "修复" };
const PF = { windows: "Windows", macos: "macOS", linux: "Linux" };
const VERSION_HASH_RE = /^v(\d{1,5}(?:\.\d{1,5}){1,3})$/;
const reduce = matchMedia("(prefers-reduced-motion: reduce)");
const navH = () => parseFloat(getComputedStyle(d.documentElement).getPropertyValue("--nav")) || 60;
const fmtDate = (s) => { const [y, m, dd] = s.split("-").map(Number); return { full: `${y} 年 ${m} 月 ${dd} 日`, short: `${m} 月 ${dd} 日` }; };

const list = $("#cl-list"), statusEl = $("#cl-status"), empty = $("#cl-empty"), pager = $("#cl-pager"), bar = $("#cl-bar");
const emptyText = empty.textContent;

const state = { pf: "", t: "", page: 1 };
let lastPage = { items: [], total: 0, offset: 0, limit: PAGE_SIZE, summary: null };
let hasLoaded = false;

function readQueryFromLocation() {
  const q = new URLSearchParams(location.search);
  const pf = PF[q.get("pf")] ? q.get("pf") : "";
  const t = TYPE[q.get("t")] ? q.get("t") : "";
  const rawPage = q.get("page");
  const parsedPage = rawPage && /^\d+$/.test(rawPage) ? Math.max(1, Number(rawPage)) : 1;
  return { pf, t, page: parsedPage, hasExplicitPage: rawPage !== null };
}

function hashVersion() {
  if (!location.hash) return "";
  let raw = "";
  try { raw = decodeURIComponent(location.hash.slice(1)); } catch { return ""; }
  const m = VERSION_HASH_RE.exec(raw);
  return m ? m[1] : "";
}

function syncUrl(mode = "push", keepHash = false) {
  const q = new URLSearchParams();
  if (state.pf) q.set("pf", state.pf);
  if (state.t) q.set("t", state.t);
  if (state.page > 1) q.set("page", String(state.page));
  const next = location.pathname + (q.toString() ? "?" + q : "") + (keepHash ? location.hash : "");
  const cur = location.pathname + location.search + location.hash;
  if (next === cur) return;
  if (mode === "replace") history.replaceState(null, "", next);
  else history.pushState(null, "", next);
}

/* 顶部三项统计：始终展示已发布的全部非空版本总量与最近日期 */
function renderStats(summary) {
  const set = (k, v, small) => { const dd = $(`[data-stat="${k}"]`); dd.textContent = v; if (small) dd.append(el("small", "", small)); };
  set("releases", String(summary.releases ?? 0), "个");
  set("changes", String(summary.changes ?? 0), "项");
  set("latest", summary.latestDate ? fmtDate(summary.latestDate).short : "—");
}

/* 筛选按钮：更新选中态与联动计数（平台按当前类型统计，类型按当前平台统计） */
function syncFilters(summary) {
  const pfCounts = summary?.platformCounts || {};
  const tCounts = summary?.typeCounts || {};
  $$('[data-filter="pf"] button').forEach((b) => {
    const k = pfCounts[b.dataset.v] ?? 0;
    $("i", b).textContent = summary ? String(k) : "";
    b.disabled = Boolean(summary) && !k && b.dataset.v !== state.pf;
  });
  $$('[data-filter="t"] button').forEach((b) => {
    const k = tCounts[b.dataset.v] ?? 0;
    $("i", b).textContent = summary ? String(k) : "";
    b.disabled = Boolean(summary) && !k && b.dataset.v !== state.t;
  });
  $$("[data-filter]").forEach((g) => $$("button", g).forEach((b) => {
    b.setAttribute("aria-checked", String(b.dataset.v === state[g.dataset.filter]));
  }));
}

function renderList(items, latestVersion) {
  list.textContent = "";
  items.forEach((r) => {
    const isLatest = Boolean(latestVersion && r.version === latestVersion);
    const art = el("article", "rel" + (isLatest ? " rel--latest" : ""));
    art.id = "v" + r.version;
    art.dataset.pf = r.platforms.join(" ");
    const h = el("header", "rel__h");
    const v = el("p", "rel__v"), a = el("a", "", r.version);
    a.href = "#" + art.id;
    v.append(a);
    if (isLatest) v.append(el("span", "rel__new", "最新"));
    const dt = fmtDate(r.date), time = el("time", "", dt.full);
    time.dateTime = r.date;
    const date = el("p", "rel__d"); date.append(time);
    const meta = el("p", "rel__meta");
    r.platforms.forEach((p) => meta.append(el("span", "pf", PF[p] || p)));
    const n = el("span", "rel__n", `${r.changes.length} 项${state.t ? TYPE[state.t] : "变化"}`);
    meta.append(n);
    h.append(v, date, meta);
    const ul = el("ul", "rel__c");
    r.changes.forEach((c) => {
      const li = el("li");
      li.dataset.t = c.type;
      li.append(el("span", "ty ty--" + c.type, TYPE[c.type] || c.type), el("span", "", c.text));
      ul.append(li);
    });
    art.append(h, ul);
    list.append(art);
  });
}

/* 计算页码槽位：总页数超过 7 时使用省略号，保持按钮数量稳定、窄屏不溢出 */
function pageTokens(page, totalPages) {
  if (totalPages <= 7) return Array.from({ length: totalPages }, (_, i) => i + 1);
  if (page <= 4) return [1, 2, 3, 4, 5, "…", totalPages];
  if (page >= totalPages - 3) return [1, "…", totalPages - 4, totalPages - 3, totalPages - 2, totalPages - 1, totalPages];
  return [1, "…", page - 1, page, page + 1, "…", totalPages];
}

function renderPager(data) {
  const totalPages = Math.max(1, Math.ceil(data.total / data.limit));
  if (data.total <= data.limit || !data.items.length) {
    pager.hidden = true;
    pager.textContent = "";
    return;
  }
  pager.textContent = "";
  const start = data.offset + 1;
  const end = data.offset + data.items.length;
  const rangeText = start === end
    ? `第 ${start} 个版本，共 ${data.total} 个`
    : `第 ${start}–${end} 个版本，共 ${data.total} 个`;
  pager.append(el("p", "cl-pager__info", rangeText));

  const nav = el("div", "cl-pager__nav");
  const prev = el("button", "cl-pager__btn cl-pager__step", "上一页");
  prev.type = "button";
  prev.dataset.page = String(state.page - 1);
  prev.disabled = state.page <= 1;
  nav.append(prev);

  for (const tok of pageTokens(state.page, totalPages)) {
    if (tok === "…") {
      const gap = el("span", "cl-pager__gap", "…");
      gap.setAttribute("aria-hidden", "true");
      nav.append(gap);
      continue;
    }
    const btn = el("button", "cl-pager__btn", String(tok));
    btn.type = "button";
    btn.dataset.page = String(tok);
    btn.setAttribute("aria-label", `第 ${tok} 页`);
    if (tok === state.page) btn.setAttribute("aria-current", "page");
    nav.append(btn);
  }

  const next = el("button", "cl-pager__btn cl-pager__step", "下一页");
  next.type = "button";
  next.dataset.page = String(state.page + 1);
  next.disabled = state.page >= totalPages;
  nav.append(next);

  pager.append(nav);
  pager.hidden = false;
}

function scrollToListTop() {
  const target = Math.max(0, Math.round(bar.getBoundingClientRect().top + scrollY - navH()));
  if (scrollY > target + 4) {
    scrollTo({ top: target, behavior: reduce.matches ? "instant" : "smooth" });
  }
}

const releasePager = createReleaseNotesPager({
  onLoading(loading, meta) {
    if (meta.silent) return;
    if (!hasLoaded) {
      statusEl.hidden = !loading;
      empty.hidden = true;
      return;
    }
    list.classList.toggle("is-loading", loading);
    list.setAttribute("aria-busy", String(loading));
  },
  onData(data, meta) {
    const totalPages = Math.max(1, Math.ceil(data.total / data.limit));
    // URL 中传入越界页码（如 ?page=99）时自动修正到最后一页，避免误报空状态。
    if (data.total > 0 && !data.items.length && state.page > totalPages) {
      state.page = totalPages;
      syncUrl("replace", false);
      void loadCurrent({ scrollTop: false });
      return;
    }

    const actualPage = Math.floor(data.offset / data.limit) + 1;
    if (actualPage !== state.page) {
      state.page = actualPage;
      syncUrl("replace", Boolean(meta.locateHash));
    }

    hasLoaded = true;
    lastPage = data;
    statusEl.hidden = true;
    list.classList.remove("is-loading");
    list.removeAttribute("aria-busy");

    if (data.summary) {
      renderStats(data.summary);
      syncFilters(data.summary);
    }
    renderList(data.items, data.summary?.latestVersion);
    empty.textContent = emptyText;
    empty.hidden = data.items.length > 0;
    renderPager(data);

    if (meta.locateHash && location.hash) {
      try {
        const target = d.getElementById(decodeURIComponent(location.hash.slice(1)));
        if (target) target.scrollIntoView();
      } catch { /* 忽略非法 hash */ }
    } else if (meta.scrollTop) {
      scrollToListTop();
    }
    window.__clReady = true;
  },
  onError(_err, meta) {
    statusEl.hidden = true;
    list.classList.remove("is-loading");
    list.removeAttribute("aria-busy");
    if (meta.silent && hasLoaded) return;
    list.textContent = "";
    pager.hidden = true;
    empty.textContent = "更新日志暂时没加载出来，请稍后刷新再试。";
    empty.hidden = false;
  },
});

function loadCurrent(meta = {}) {
  const version = meta.locateHash ? hashVersion() : "";
  return releasePager.load(
    {
      limit: PAGE_SIZE,
      offset: (state.page - 1) * PAGE_SIZE,
      pf: state.pf,
      t: state.t,
      version,
    },
    meta,
  );
}

function selectFilter(kind, value) {
  if (state[kind] === value) return;
  state[kind] = value;
  state.page = 1;
  syncFilters(lastPage.summary);
  syncUrl("push", false);
  void loadCurrent({ scrollTop: true });
}

/* 筛选：点选；方向键在一组里移动（radiogroup 的键盘习惯） */
$$("[data-filter]").forEach((g) => {
  g.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b || b.disabled) return;
    selectFilter(g.dataset.filter, b.dataset.v);
  });
  g.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const bs = $$("button:not([disabled])", g), i = bs.findIndex((b) => b.dataset.v === state[g.dataset.filter]);
    const nb = bs[(i + (e.key === "ArrowRight" ? 1 : -1) + bs.length) % bs.length];
    if (nb) {
      selectFilter(g.dataset.filter, nb.dataset.v);
      nb.focus();
      e.preventDefault();
    }
  });
});

/* 分页点击 */
pager.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-page]");
  if (!b || b.disabled) return;
  const nextPage = Number(b.dataset.page);
  if (!Number.isInteger(nextPage) || nextPage < 1 || nextPage === state.page) return;
  state.page = nextPage;
  syncUrl("push", false);
  void loadCurrent({ scrollTop: true });
});

/* 浏览器前进 / 后退 */
addEventListener("popstate", () => {
  const next = readQueryFromLocation();
  state.pf = next.pf;
  state.t = next.t;
  state.page = next.page;
  syncFilters(lastPage.summary);
  void loadCurrent({ scrollTop: false });
});

/* 版本头吸顶的位置要让开筛选条：把筛选条的实际高度写进 --bar（换行时会变高） */
const syncBar = () => d.documentElement.style.setProperty("--bar", bar.offsetHeight + "px");
new ResizeObserver(syncBar).observe(bar); syncBar();

const initial = readQueryFromLocation();
state.pf = initial.pf;
state.t = initial.t;
state.page = initial.page;
syncFilters(null);
statusEl.hidden = false;
void loadCurrent({ locateHash: !initial.hasExplicitPage && Boolean(location.hash) });

/* 自检（截图脚本调用）：全量统计、当前页渲染数、分页信息、横向滚动、文字是否被截断 */
window.__cl = () => {
  const vis = $$(".rel:not([hidden])", list);
  const clipped = $$(".rel__c li:not([hidden]) span:last-child, .rel__v, .seg button, .cl-pager__btn")
    .filter((e) => e.scrollWidth > e.clientWidth + 1).length;
  const totalPages = Math.max(1, Math.ceil(lastPage.total / (lastPage.limit || PAGE_SIZE)));
  return {
    releases: lastPage.summary ? lastPage.summary.releases : lastPage.items.length,
    changes: lastPage.summary ? lastPage.summary.changes : lastPage.items.reduce((s, r) => s + r.changes.length, 0),
    shown: vis.length,
    shownChanges: $$(".rel__c li:not([hidden])", list).length,
    page: state.page,
    totalPages,
    totalMatched: lastPage.total,
    pageSize: lastPage.limit || PAGE_SIZE,
    hScroll: d.documentElement.scrollWidth > innerWidth,
    clipped,
    errs: window.__errs,
  };
};
