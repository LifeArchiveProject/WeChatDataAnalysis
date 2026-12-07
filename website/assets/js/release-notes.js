const API_URL = "/api/release-notes";
const PLATFORMS = ["windows", "macos", "linux"];
const CHANGE_TYPES = ["feature", "improve", "fix"];

// 兼容旧版全量响应：当服务端尚未返回 total / summary 时，在前端完成筛选、统计与切片。
function computeSummary(allNonEmpty, pf, t) {
  const platformCounts = { "": 0, windows: 0, macos: 0, linux: 0 };
  const typeCounts = { "": 0, feature: 0, improve: 0, fix: 0 };
  let totalChanges = 0;

  for (const r of allNonEmpty) {
    const pfs = new Set(r.platforms || []);
    const pfMatch = !pf || pfs.has(pf);
    const changes = r.changes || [];
    totalChanges += changes.length;
    for (const c of changes) {
      if (!t || c.type === t) {
        platformCounts[""] += 1;
        for (const p of pfs) {
          if (p in platformCounts) platformCounts[p] += 1;
        }
      }
      if (pfMatch) {
        typeCounts[""] += 1;
        if (c.type in typeCounts) typeCounts[c.type] += 1;
      }
    }
  }

  const latest = allNonEmpty[0] || null;
  return {
    releases: allNonEmpty.length,
    changes: totalChanges,
    latestVersion: latest ? latest.version : null,
    latestDate: latest ? latest.date : null,
    platformCounts,
    typeCounts,
  };
}

function sliceLocally(allNonEmpty, { limit, offset, pf, t, version }) {
  const filtered = [];
  for (const r of allNonEmpty) {
    if (pf && !(r.platforms || []).includes(pf)) continue;
    const changes = t ? (r.changes || []).filter((c) => c.type === t) : (r.changes || []);
    if (!changes.length) continue;
    filtered.push(t ? { ...r, changes } : r);
  }
  const total = filtered.length;
  let effectiveOffset = offset;
  if (version && offset === 0) {
    const idx = filtered.findIndex((r) => r.version === version);
    if (idx >= 0) effectiveOffset = Math.floor(idx / limit) * limit;
  }
  const items = filtered.slice(effectiveOffset, effectiveOffset + limit);
  return {
    items,
    total,
    offset: effectiveOffset,
    limit,
    hasMore: effectiveOffset + items.length < total,
    summary: computeSummary(allNonEmpty, pf, t),
  };
}

function buildRequestUrl({ limit, offset, pf, t, nonEmpty, summary, version }) {
  const params = new URLSearchParams();
  if (limit != null) params.set("limit", String(limit));
  if (offset) params.set("offset", String(offset));
  if (pf) params.set("platform", pf);
  if (t) params.set("type", t);
  if (nonEmpty) params.set("non_empty", "1");
  if (summary) params.set("summary", "1");
  if (version && !offset) params.set("version", version);
  const qs = params.toString();
  return qs ? `${API_URL}?${qs}` : API_URL;
}

function isServerPaged(payload) {
  return (
    typeof payload?.total === "number" &&
    typeof payload?.offset === "number" &&
    payload?.summary &&
    typeof payload.summary === "object"
  );
}

/**
 * 轻量监听更新日志（供首页等只需少量条目的场景使用；支持传 { limit: 1, nonEmpty: true }）。
 */
export function watchReleaseNotes(render, unavailable, options = {}) {
  const requestUrl = buildRequestUrl({
    limit: options.limit,
    nonEmpty: options.nonEmpty,
  });
  let renderedRevision;
  let announcedRevision;
  let loading = false;

  async function refresh() {
    if (loading) return;
    loading = true;
    const requestedRevision = announcedRevision;
    try {
      const response = await fetch(requestUrl, { cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const { items, revision } = await response.json();
      if (typeof revision !== "string" || !Array.isArray(items)) throw new Error("更新日志数据不完整");
      // 读取期间收到通知时，只采用已包含该版本的响应。
      if (announcedRevision !== requestedRevision && revision !== announcedRevision) return;
      if (revision !== renderedRevision) {
        render(items.filter((item) => Array.isArray(item.changes) && item.changes.length));
        renderedRevision = revision;
      }
    } catch {
      if (renderedRevision === undefined) unavailable?.();
    } finally {
      loading = false;
      if (announcedRevision !== requestedRevision && announcedRevision !== renderedRevision) void refresh();
    }
  }

  const events = new EventSource(API_URL + "/events");
  events.addEventListener("changed", ({ data }) => {
    try {
      announcedRevision = JSON.parse(data).revision;
    } catch {
      return;
    }
    if (announcedRevision !== renderedRevision) void refresh();
  });
  void refresh();
}

/**
 * 分页与筛选控制器：按页向服务端拉取、同一 revision 内存缓存、SSE 变更后自动刷新当前页。
 */
export function createReleaseNotesPager({ onData, onLoading, onError }) {
  let activeRevision;
  let announcedRevision;
  let currentQuery = null;
  let requestSeq = 0;
  let controller = null;
  let failed = false;
  let fallbackAllItems = null; // 仅在服务端尚未升级分页接口时暂存全量非空列表
  const pageCache = new Map();

  function cacheKey({ limit, offset, pf, t }) {
    return `${limit}|${offset}|${pf}|${t}`;
  }

  function resetForRevision(revision) {
    if (revision === activeRevision) return;
    activeRevision = revision;
    pageCache.clear();
    fallbackAllItems = null;
  }

  async function load(rawQuery, meta = {}) {
    const query = {
      limit: rawQuery.limit || 5,
      offset: Math.max(0, rawQuery.offset || 0),
      pf: PLATFORMS.includes(rawQuery.pf) ? rawQuery.pf : "",
      t: CHANGE_TYPES.includes(rawQuery.t) ? rawQuery.t : "",
      version: rawQuery.version || "",
    };
    currentQuery = query;

    // 同一 revision 命中页缓存时直接返回，翻回已看页面无须重复请求。
    if (!meta.force && activeRevision !== undefined) {
      if (fallbackAllItems) {
        const sliced = sliceLocally(fallbackAllItems, query);
        onData({ ...sliced, revision: activeRevision }, { ...meta, fromCache: true });
        return;
      }
      if (!query.version) {
        const hit = pageCache.get(cacheKey(query));
        if (hit) {
          onData(hit, { ...meta, fromCache: true });
          return;
        }
      }
    }

    if (controller) controller.abort();
    controller = new AbortController();
    const seq = ++requestSeq;
    const requestedRevision = announcedRevision;
    onLoading?.(true, meta);

    try {
      const reqUrl = buildRequestUrl({
        limit: query.limit,
        offset: query.offset,
        pf: query.pf,
        t: query.t,
        nonEmpty: true,
        summary: true,
        version: query.version,
      });
      const response = await fetch(reqUrl, { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const payload = await response.json();
      if (seq !== requestSeq) return;
      if (typeof payload?.revision !== "string" || !Array.isArray(payload?.items)) {
        throw new Error("更新日志数据不完整");
      }

      // 若请求期间 SSE 已广播更新版本而响应还是旧版，放弃本次结果并在 finally 重拉。
      if (announcedRevision !== requestedRevision && payload.revision !== announcedRevision) return;

      resetForRevision(payload.revision);

      let result;
      if (isServerPaged(payload)) {
        result = {
          items: payload.items,
          revision: payload.revision,
          total: payload.total,
          offset: payload.offset,
          limit: payload.limit || query.limit,
          hasMore: Boolean(payload.hasMore),
          summary: payload.summary,
        };
        pageCache.set(cacheKey({ ...query, offset: result.offset }), result);
      } else {
        // 向下兼容旧服务端：只过滤非空版本并在客户端完成筛选与分页。
        fallbackAllItems = payload.items.filter((item) => Array.isArray(item.changes) && item.changes.length);
        result = {
          ...sliceLocally(fallbackAllItems, query),
          revision: payload.revision,
        };
      }

      // 若之前带了 version 定位，更新 currentQuery 的真实 offset，供后续 SSE 刷新留在同一页。
      failed = false;
      currentQuery = { ...query, offset: result.offset, version: "" };
      onLoading?.(false, meta);
      onData(result, { ...meta, fromCache: false });
    } catch (err) {
      if (err?.name === "AbortError" || seq !== requestSeq) return;
      failed = true;
      onLoading?.(false, meta);
      onError?.(err, meta);
    } finally {
      if (
        seq === requestSeq &&
        currentQuery &&
        announcedRevision !== undefined &&
        announcedRevision !== requestedRevision &&
        announcedRevision !== activeRevision
      ) {
        void load(currentQuery, { silent: true, force: true });
      }
    }
  }

  const events = new EventSource(API_URL + "/events");
  events.addEventListener("changed", ({ data }) => {
    let nextRevision;
    try {
      nextRevision = JSON.parse(data).revision;
    } catch {
      return;
    }
    if (typeof nextRevision !== "string") return;
    announcedRevision = nextRevision;
    if (currentQuery && (failed || (activeRevision !== undefined && announcedRevision !== activeRevision))) {
      resetForRevision(undefined);
      void load(currentQuery, { silent: true, force: true });
    }
  });

  return {
    load,
    close() {
      if (controller) controller.abort();
      events.close();
    },
  };
}
