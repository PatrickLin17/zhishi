const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const runtime = require("../electron/runtime.cjs");

async function main() {
  const config = runtime.launchConfig("C:\\程序 (测试)\\app", true, {
    LOCALAPPDATA: "C:\\用户\\AppData\\Local", PYTHONHOME: "invalid", PYTHONPATH: "invalid", LOCAL_SCHEDULER_PYTHON: "invalid",
  });
  assert.equal(config.executable, "C:\\程序 (测试)\\app\\backend\\local-scheduler-api.exe");
  assert.equal(config.env.PYTHONPATH, undefined);
  assert.equal(config.env.PYTHONHOME, undefined);
  assert.equal(config.env.LOCAL_SCHEDULER_HOME, "C:\\用户\\AppData\\Local\\LocalScheduler");
  assert.deepEqual(config.prefix, []);
  const dev = runtime.launchConfig("C:\\source", false, { LOCAL_SCHEDULER_HOME: path.join(os.tmpdir(), "runtime-check") });
  assert.deepEqual(dev.prefix, ["-m", "local_scheduler.api.server"]);
  assert.throws(() => runtime.preflight("C:\\missing", dev, false), /开发运行文件缺失/);

  const server = http.createServer((request, response) => {
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify({ ok: request.headers["x-scheduler-token"] === "test" }));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const url = `http://127.0.0.1:${server.address().port}`;
  try {
    await runtime.healthRequest(url, "test");
    await assert.rejects(runtime.healthRequest(url, "wrong"), /后台就绪检查/);
    const missing = spawn(path.join(os.tmpdir(), "missing-runtime-executable.exe"));
    const started = Date.now();
    await assert.rejects(runtime.waitForHealth("http://127.0.0.1:1", "test", missing), /无法启动/);
    assert.ok(Date.now() - started < 5000, "spawn failures must surface promptly");
    const exited = { exitCode: 7, on() {}, removeListener() {} };
    await assert.rejects(runtime.waitForHealth(url, "test", exited), /提前退出/);
    const alive = { exitCode: null, on() {}, removeListener() {} };
    await assert.rejects(runtime.waitForHealth("http://127.0.0.1:1", "test", alive, 100), /未就绪|超过/);
  } finally { await new Promise((resolve) => server.close(resolve)); }
  console.log("runtime launch checks passed: isolated interpreter, missing files, readiness, token, early exit, timeout");
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
