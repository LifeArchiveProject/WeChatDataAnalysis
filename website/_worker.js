const PLATFORMS = new Set(["windows", "macos", "linux"]);
const CHANGE_TYPES = new Set(["feature", "improve", "fix"]);
const BOOLS = new Set(["0", "1", "true", "false"]);
const VERSION_RE = /^\d{1,5}(?:\.\d{1,5}){1,3}$/;

// 仅白名单转发分页与筛选参数，避免暴露任何上游内部参数。
function applyQueryParams(incoming, upstreamUrl) {
  upstreamUrl.searchParams.delete("sync");
  const limit = incoming.get("limit");
  if (limit !== null && /^\d+$/.test(limit)) {
    const n = Number(limit);
    if (n >= 1 && n <= 500) upstreamUrl.searchParams.set("limit", String(n));
  }
  const offset = incoming.get("offset");
  if (offset !== null && /^\d+$/.test(offset)) {
    upstreamUrl.searchParams.set("offset", String(Number(offset)));
  }
  const platform = incoming.get("platform");
  if (platform && PLATFORMS.has(platform)) upstreamUrl.searchParams.set("platform", platform);
  const type = incoming.get("type");
  if (type && CHANGE_TYPES.has(type)) upstreamUrl.searchParams.set("type", type);
  const nonEmpty = incoming.get("non_empty");
  if (nonEmpty !== null && BOOLS.has(nonEmpty)) upstreamUrl.searchParams.set("non_empty", nonEmpty);
  const summary = incoming.get("summary");
  if (summary !== null && BOOLS.has(summary)) upstreamUrl.searchParams.set("summary", summary);
  const version = incoming.get("version");
  if (version && VERSION_RE.test(version)) upstreamUrl.searchParams.set("version", version);
}

export default {
  async fetch(request, env) {
    const reqUrl = new URL(request.url);
    const path = reqUrl.pathname;
    const stream = path === "/api/release-notes/events";
    if (path !== "/api/release-notes" && !stream) return env.ASSETS.fetch(request);

    // SSE 保留 no-transform 避免边缘缓冲；JSON 允许边缘自动压缩以减少传输体积。
    const headers = {
      "Cache-Control": stream ? "no-store, no-transform" : "no-store",
      "X-Content-Type-Options": "nosniff",
    };
    if (request.method !== "GET") {
      return new Response(null, { status: 405, headers: { ...headers, Allow: "GET" } });
    }

    const accept = stream ? "text/event-stream" : "application/json";
    try {
      const url = new URL(env.CHANGELOG_URL);
      if (stream) {
        url.pathname += "/events";
        url.search = "";
      } else {
        applyQueryParams(reqUrl.searchParams, url);
      }
      const upstream = await fetch(url, {
        headers: { Accept: accept },
        cache: "no-store",
        redirect: "manual",
        signal: request.signal,
      });
      const contentType = upstream.headers.get("Content-Type");
      if (upstream.status !== 200 || contentType?.split(";")[0] !== accept) {
        throw new Error("Invalid release notes response");
      }
      return new Response(upstream.body, { headers: { ...headers, "Content-Type": contentType } });
    } catch {
      // 流暂不可用时关闭连接，由浏览器重连。
      if (stream) return new Response(null, { headers: { ...headers, "Content-Type": accept } });
      return Response.json({ error: "更新日志暂时无法获取" }, { status: 502, headers });
    }
  },
};
