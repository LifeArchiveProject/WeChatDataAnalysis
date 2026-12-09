const path = require("node:path");
const { spawn } = require("node:child_process");
const { constants } = require("node:os");
const {
  applySourceRuntimeEnvironment,
  ensureSourceNativeCore,
} = require("../src/source-native-core-bootstrap.cjs");

try {
  const runtime = ensureSourceNativeCore();
  const env = applySourceRuntimeEnvironment({ ...process.env }, runtime);
  console.log(`[dev:backend] Native core: ${runtime.reason}`);

  const backend = spawn("uv", ["run", "--no-sync", "main.py"], {
    cwd: path.resolve(__dirname, "..", ".."),
    env,
    stdio: "inherit",
  });

  for (const signal of ["SIGINT", "SIGTERM"]) {
    process.once(signal, () => backend.kill(signal));
  }
  backend.on("error", (error) => {
    console.error(`[dev:backend] Failed to start uv: ${error.message}`);
    process.exitCode = 1;
  });
  backend.on("exit", (code, signal) => {
    process.exitCode = code ?? (128 + constants.signals[signal]);
  });
} catch (error) {
  console.error(`[dev:backend] ${error.message}`);
  process.exitCode = 1;
}
