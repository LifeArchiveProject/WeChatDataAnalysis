const assert = require("node:assert/strict");
const test = require("node:test");
const { backendUrl, createBackendSession, rendererHeaders } = require("../src/backend-session.cjs");
const { resolveDesktopUiUrl } = require("../src/renderer-startup.cjs");

const root = backendUrl(10392);
const initial = { webContentsId: 5, resourceType: "mainFrame", url: root, requestHeaders: {} };

test("packaged navigation and same-origin resources use the child session", () => {
  const env = {};
  const session = createBackendSession(root, env);
  const url = resolveDesktopUiUrl({ isPackaged: true, startUrl: "http://localhost:3000", backendUrl: root });
  assert.equal(url, "http://127.0.0.1:10392/");
  assert.ok(/^[0-9a-f]{64}$/.test(env.WECHAT_TOOL_DESKTOP_SESSION));
  assert.ok(!JSON.stringify(session).includes(env.WECHAT_TOOL_DESKTOP_SESSION));
  for (const [resourceType, path] of [["mainFrame", ""], ["script", "_nuxt/app.js"], ["media", "api/sns/video"],
    ["xhr", "api/health"], ["other", "api/import_decrypted"]]) {
    const requestHeaders = { Range: "bytes=0-7", Accept: "text/event-stream" };
    const headers = rendererHeaders({ ...initial, url: url + path, resourceType, requestHeaders }, 5, session);
    assert.ok(headers.Authorization === `Bearer ${env.WECHAT_TOOL_DESKTOP_SESSION}`);
    assert.equal(headers.Range, requestHeaders.Range);
    assert.equal(headers.Accept, requestHeaders.Accept);
    assert.ok(!requestHeaders.Authorization);
  }
});

test("a redirected request, another window or an external frame cannot reuse the session", () => {
  const session = createBackendSession(root, {});
  const { Authorization } = rendererHeaders(initial, 5, session);
  assert.ok(Authorization);
  const redirected = { ...initial, requestHeaders: { authorization: Authorization } };
  for (const change of [
    { url: "https://other.example/" }, { url: "http://localhost:10392/" }, { url: backendUrl(10393) },
    { url: backendUrl(10392, "1") }, { webContentsId: 7 }, { webContentsId: undefined },
    { resourceType: "xhr", frame: { url: "https://other.example/" } },
  ]) {
    assert.ok(!Object.keys(rendererHeaders({ ...redirected, ...change }, 5, session)).length);
  }
  assert.ok(!Object.keys(rendererHeaders(redirected, 5, null)).length);
});

test("each restart rotates the credential and follows the selected port and scheme", () => {
  const first = rendererHeaders(initial, 5, createBackendSession(root, {}));
  for (const url of [root, backendUrl(11223), backendUrl(11223, "true")]) {
    const next = createBackendSession(url, {});
    const headers = rendererHeaders({ ...initial, url, requestHeaders: first }, 5, next);
    assert.ok(headers.Authorization && headers.Authorization !== first.Authorization);
    if (url !== root) assert.ok(!rendererHeaders(initial, 5, next).Authorization);
  }
  assert.equal(backendUrl(11223, "true"), "https://127.0.0.1:11223/");
});
