"use strict";

const { randomBytes } = require("node:crypto");

function backendUrl(port, allowRemoteCalls) {
  const tls = ["1", "true", "yes", "on"].includes(String(allowRemoteCalls).trim().toLowerCase());
  return `${tls ? "https" : "http"}://127.0.0.1:${port}/`;
}

function createBackendSession(url, childEnv) {
  const origin = new URL(url).origin;
  const value = randomBytes(32).toString("hex");
  childEnv.WECHAT_TOOL_DESKTOP_SESSION = value;
  return {
    owns(url) {
      try {
        const target = new URL(url);
        return ["http:", "https:"].includes(target.protocol) && target.origin === origin &&
          !target.username && !target.password;
      } catch {
        return false;
      }
    },
    authorize(headers) {
      headers.Authorization = `Bearer ${value}`;
    },
  };
}

function rendererHeaders(details, ownerId, backend) {
  const headers = { ...details.requestHeaders };
  // Chromium can reuse headers on redirects. Re-evaluate each hop, even after a restart.
  const allowed = ownerId && details.webContentsId === ownerId && backend?.owns(details.url) &&
    (details.resourceType === "mainFrame" || !details.frame?.url || backend.owns(details.frame.url));
  for (const name of Object.keys(headers)) {
    if (name.toLowerCase() !== "authorization") continue;
    if (allowed || /^Bearer [0-9a-f]{64}$/i.test(headers[name])) delete headers[name];
  }
  if (allowed) backend.authorize(headers);
  return headers;
}

module.exports = { backendUrl, createBackendSession, rendererHeaders };
