import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 0;
      server.close(() => resolve(port));
    });
    server.on("error", reject);
  });
}

async function waitFor(url, token) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { headers: { "x-scheduler-token": token } });
      if (response.ok) return response.json();
    } catch {
      // Keep waiting until the sidecar is ready.
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error("sidecar did not become ready");
}

await fs.promises.mkdir(path.join(repoRoot, "tmp"), { recursive: true });
const workDir = await fs.promises.mkdtemp(path.join(repoRoot, "tmp", "sidecar-smoke-"));
const port = await getFreePort();
const token = crypto.randomBytes(16).toString("hex");
const python = path.join(repoRoot, ".venv", "Scripts", "python.exe");
const env = {
  ...process.env,
  PYTHONPATH: path.join(repoRoot, "src"),
  LOCAL_SCHEDULER_API_TOKEN: token,
  LOCAL_SCHEDULER_HOME: workDir,
  LOCAL_SCHEDULER_DB: path.join(workDir, "scheduler.db"),
};
const child = spawn(
  python,
  ["-m", "local_scheduler.api.server", "--host", "127.0.0.1", "--port", String(port), "--token", token],
  { cwd: repoRoot, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] },
);

try {
  const baseUrl = `http://127.0.0.1:${port}`;
  const health = await waitFor(`${baseUrl}/health`, token);
  if (!health.ok) throw new Error("health returned not ok");
  const blocked = await fetch(`${baseUrl}/overview`);
  if (blocked.status !== 401) throw new Error(`token guard returned ${blocked.status}`);
  const overview = await fetch(`${baseUrl}/overview`, { headers: { "x-scheduler-token": token } });
  if (!overview.ok) throw new Error(`overview returned ${overview.status}`);
  console.log("sidecar smoke passed");
} finally {
  child.kill();
  await new Promise((resolve) => {
    if (child.exitCode !== null || child.signalCode !== null) return resolve();
    const timer = setTimeout(resolve, 5000);
    child.once("exit", () => {
      clearTimeout(timer);
      resolve();
    });
  });
  try {
    await fs.promises.rm(workDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  } catch (error) {
    console.warn(`Could not remove the isolated smoke database directory: ${error.message}`);
  }
}
