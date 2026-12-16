const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

function stateRoot(repoRoot, packaged, env = process.env) {
  if (env.LOCAL_SCHEDULER_HOME) return path.resolve(env.LOCAL_SCHEDULER_HOME);
  if (!packaged) return repoRoot;
  return path.join(env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local"), "LocalScheduler");
}

function launchConfig(repoRoot, packaged, env = process.env) {
  const home = stateRoot(repoRoot, packaged, env);
  const executable = packaged
    ? path.join(repoRoot, "backend", "local-scheduler-api.exe")
    : env.LOCAL_SCHEDULER_PYTHON || path.join(repoRoot, ".venv", "Scripts", "python.exe");
  const childEnv = { ...env, PYTHONIOENCODING: "utf-8", PYTHONUTF8: "1" };
  if (packaged) {
    for (const key of Object.keys(childEnv)) {
      if (/^PYTHON(HOME|PATH)$/i.test(key)) delete childEnv[key];
    }
    childEnv.LOCAL_SCHEDULER_HOME = home;
  } else {
    childEnv.PYTHONPATH = path.join(repoRoot, "src");
  }
  return { home, executable, env: childEnv, prefix: packaged ? [] : ["-m", "local_scheduler.api.server"] };
}

function preflight(repoRoot, config, packaged) {
  const required = [config.executable, path.join(repoRoot, "electron", "preload.cjs"), path.join(repoRoot, "assets", "zhishi-logo.png")];
  if (packaged || !process.env.VITE_DEV_SERVER_URL) required.push(path.join(repoRoot, "app-dist", "index.html"));
  for (const file of required) {
    if (!fs.existsSync(file)) {
      throw new Error(packaged
        ? `运行文件缺失：${file}\n请重新完整解压成品 ZIP；若仍缺失，请查看安全软件的隔离记录。`
        : `开发运行文件缺失：${file}\n请先运行“启动排班工具.bat”；普通使用者请下载 Releases 中的成品 ZIP。`);
    }
  }
  const directories = [config.home, path.join(config.home, "logs"), path.join(config.home, "tmp")];
  directories.push(path.dirname(config.env.LOCAL_SCHEDULER_DB || path.join(config.home, "data", "scheduler.db")));
  for (const directory of directories) {
    try {
      fs.mkdirSync(directory, { recursive: true });
      const probe = path.join(directory, `.write-check-${process.pid}-${Date.now()}`);
      fs.writeFileSync(probe, "", { flag: "wx" });
      fs.unlinkSync(probe);
    } catch (error) {
      throw new Error(`运行目录不可写：${directory}\n请检查账户权限、磁盘空间或 LOCAL_SCHEDULER_HOME / LOCAL_SCHEDULER_DB 配置。`, { cause: error });
    }
  }
}

function healthRequest(baseUrl, token, timeoutMs = 1500) {
  return new Promise((resolve, reject) => {
    const request = http.get(`${baseUrl}/health`, { headers: { "x-scheduler-token": token } }, (response) => {
      let body = "";
      response.setEncoding("utf8");
      response.on("data", (chunk) => { body += chunk; if (body.length > 65536) request.destroy(new Error("后台就绪响应过大")); });
      response.on("error", reject);
      response.on("end", () => {
        try {
          if (response.statusCode !== 200 || JSON.parse(body).ok !== true) throw new Error(`后台就绪检查返回 ${response.statusCode}`);
          resolve();
        } catch (error) { reject(error); }
      });
    });
    const deadline = setTimeout(() => request.destroy(new Error("本机后台连接超时")), timeoutMs);
    request.on("close", () => clearTimeout(deadline));
    request.on("error", reject);
  });
}

async function waitForHealth(baseUrl, token, child, timeoutMs = 60000) {
  let failure = null;
  const onError = (error) => { failure = error; };
  child.on("error", onError);
  try {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (failure) throw new Error(`本地后台无法启动（${failure.code || failure.message}）。请检查运行文件是否完整、是否有执行权限或被安全软件拦截。`, { cause: failure });
      if (child.exitCode !== null || child.signalCode) throw new Error(`本地后台提前退出（退出码 ${child.exitCode ?? child.signalCode}）。具体原因见下方后台记录。`);
      try { await healthRequest(baseUrl, token, Math.min(1500, deadline - Date.now())); return; } catch { /* Retry only the readiness check. */ }
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    throw new Error("等待本地后台就绪超过 60 秒。请运行“运行环境检查.exe”，检查文件、目录权限和本机通信；诊断报告可帮助定位原因。");
  } finally {
    child.removeListener("error", onError);
  }
}

module.exports = { stateRoot, launchConfig, preflight, healthRequest, waitForHealth };
