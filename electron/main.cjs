const { app, BrowserWindow, dialog, ipcMain, screen } = require("electron");
const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { spawn } = require("node:child_process");
const runtime = require("./runtime.cjs");

const repoRoot = path.resolve(__dirname, "..");
const runtimeConfig = runtime.launchConfig(repoRoot, app.isPackaged);
const logsDir = path.join(runtimeConfig.home, "logs");
const electronLogPath = path.join(logsDir, "electron-main.log");
let sidecar = null;
let apiConfig = null;
let sidecarStderr = "";
let startupErrorShown = false;

const WINDOW_STATE_FILE = "window-state.json";
const WINDOW_MIN_WIDTH = 1440;
const WINDOW_MIN_HEIGHT = 900;
const WINDOW_MAX_WIDTH = 2048;
const WINDOW_MAX_HEIGHT = 1120;
const WINDOW_SIZE_PRESETS = Object.freeze({
  "1440x900": { width: 1440, height: 900 },
  "1920x1080": { width: 1920, height: 1080 },
});

function clamp(value, minimum, maximum) {
  return Math.min(maximum, Math.max(minimum, value));
}

function windowStatePath() {
  return path.join(app.getPath("userData"), WINDOW_STATE_FILE);
}

function readWindowState() {
  try {
    const state = JSON.parse(fs.readFileSync(windowStatePath(), "utf8"));
    if (![state.x, state.y, state.width, state.height].every(Number.isFinite)) return null;
    return state;
  } catch {
    return null;
  }
}

function intersectionArea(bounds, workArea) {
  const left = Math.max(bounds.x, workArea.x);
  const top = Math.max(bounds.y, workArea.y);
  const right = Math.min(bounds.x + bounds.width, workArea.x + workArea.width);
  const bottom = Math.min(bounds.y + bounds.height, workArea.y + workArea.height);
  return Math.max(0, right - left) * Math.max(0, bottom - top);
}

function centeredBounds(workArea) {
  const width = Math.min(
    workArea.width,
    clamp(Math.round(workArea.width * 0.9), WINDOW_MIN_WIDTH, WINDOW_MAX_WIDTH),
  );
  const height = Math.min(
    workArea.height,
    clamp(Math.round(workArea.height * 0.88), WINDOW_MIN_HEIGHT, WINDOW_MAX_HEIGHT),
  );
  return {
    x: workArea.x + Math.floor((workArea.width - width) / 2),
    y: workArea.y + Math.floor((workArea.height - height) / 2),
    width,
    height,
  };
}

function initialWindowBounds() {
  const displays = screen.getAllDisplays();
  const fallbackDisplay = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  const state = readWindowState();
  if (!state) return centeredBounds(fallbackDisplay.workArea);

  const targetDisplay = displays
    .map((display) => ({ display, area: intersectionArea(state, display.workArea) }))
    .sort((left, right) => right.area - left.area)[0];
  if (!targetDisplay || targetDisplay.area < 160 * 80) return centeredBounds(fallbackDisplay.workArea);

  const workArea = targetDisplay.display.workArea;
  const width = Math.min(workArea.width, clamp(Math.round(state.width), WINDOW_MIN_WIDTH, WINDOW_MAX_WIDTH));
  const height = Math.min(workArea.height, clamp(Math.round(state.height), WINDOW_MIN_HEIGHT, WINDOW_MAX_HEIGHT));
  return {
    x: clamp(Math.round(state.x), workArea.x, workArea.x + workArea.width - width),
    y: clamp(Math.round(state.y), workArea.y, workArea.y + workArea.height - height),
    width,
    height,
  };
}

function saveWindowBounds(window) {
  if (window.isDestroyed() || window.isFullScreen()) return;
  try {
    fs.writeFileSync(windowStatePath(), `${JSON.stringify(window.getNormalBounds(), null, 2)}\n`, "utf8");
  } catch (error) {
    appendLog(`Window state save failed: ${errorMessage(error)}`);
  }
}

async function confirmRendererLeave(window, action) {
  if (window.isDestroyed() || window.webContents.isDestroyed()) return true;
  try {
    return Boolean(await window.webContents.executeJavaScript(
      `window.__schedulerConfirmLeave?.(${JSON.stringify(action)}) ?? true`,
      true,
    ));
  } catch (error) {
    appendLog(`Leave confirmation failed: ${errorMessage(error)}`);
    return false;
  }
}

function ensureLogsDir() {
  fs.mkdirSync(logsDir, { recursive: true });
}

function errorMessage(error) {
  if (error instanceof Error) {
    return error.stack || error.message;
  }
  return String(error);
}

function appendLog(message) {
  try {
    ensureLogsDir();
    fs.appendFileSync(electronLogPath, `[${new Date().toISOString()}] ${message}\n`);
  } catch { /* An unwritable log must not hide the original startup error. */ }
}

function handleStartupError(error) {
  if (startupErrorShown) return;
  startupErrorShown = true;
  const message = error instanceof Error ? error.message : String(error);
  appendLog(`Startup failed: ${errorMessage(error)}`);
  const detail = sidecarStderr ? `\n\n后台记录：\n${sidecarStderr.slice(-4000)}` : "";
  dialog.showErrorBox("启动失败", `${message}${detail}\n\n日志文件：${electronLogPath}\n请运行成品包中的“运行环境检查.exe”获取诊断报告。`);
  app.quit();
}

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

async function startSidecar() {
  runtime.preflight(repoRoot, runtimeConfig, app.isPackaged);
  const port = await getFreePort();
  const token = crypto.randomBytes(24).toString("hex");
  const baseUrl = `http://127.0.0.1:${port}`;
  const env = {
    ...runtimeConfig.env,
    LOCAL_SCHEDULER_API_TOKEN: token,
  };
  const args = [
    ...runtimeConfig.prefix,
    "--host",
    "127.0.0.1",
    "--port",
    String(port),
    "--token",
    token,
  ];
  sidecar = spawn(runtimeConfig.executable, args, {
    cwd: repoRoot,
    env,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
  });
  sidecar.stdout.on("data", (chunk) => appendLog(`[sidecar stdout] ${chunk.toString().trimEnd()}`));
  sidecar.on("exit", (code) => {
    if (code !== 0 && code !== null) {
      appendLog(`Scheduler API exited with code ${code}`);
    }
  });
  sidecar.on("error", (error) => appendLog(`Scheduler API failed to start: ${errorMessage(error)}`));
  sidecar.stderr.on("data", (chunk) => {
    sidecarStderr = (sidecarStderr + chunk.toString("utf8")).slice(-12000);
    appendLog(`[sidecar stderr] ${chunk.toString("utf8").trimEnd()}`);
  });
  apiConfig = {
    baseUrl,
    token,
    logoUrl: pathToFileURL(path.join(repoRoot, "assets", "zhishi-logo.png")).toString(),
  };
  await runtime.waitForHealth(baseUrl, token, sidecar);
}

async function createWindow() {
  await startSidecar();
  const bounds = initialWindowBounds();
  const window = new BrowserWindow({
    show: false,
    ...bounds,
    minWidth: WINDOW_MIN_WIDTH,
    minHeight: WINDOW_MIN_HEIGHT,
    title: "本地客服排班",
    backgroundColor: "#f6f7fb",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });

  let shown = false;
  const showWindow = () => {
    if (shown || window.isDestroyed()) {
      return;
    }
    shown = true;
    window.show();
  };
  window.once("ready-to-show", showWindow);
  window.webContents.once("did-finish-load", () => setTimeout(showWindow, 120));
  setTimeout(showWindow, 8000);

  let saveTimer = null;
  let allowClose = false;
  let closePromptPending = false;
  let reloadPromptPending = false;
  const scheduleBoundsSave = () => {
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      saveTimer = null;
      saveWindowBounds(window);
    }, 320);
  };
  window.on("move", scheduleBoundsSave);
  window.on("resize", scheduleBoundsSave);
  window.on("close", (event) => {
    if (saveTimer) clearTimeout(saveTimer);
    saveWindowBounds(window);
    if (allowClose) return;
    event.preventDefault();
    if (closePromptPending) return;
    closePromptPending = true;
    void confirmRendererLeave(window, "关闭应用")
      .then((confirmed) => {
        if (!confirmed || window.isDestroyed()) return;
        allowClose = true;
        window.close();
      })
      .finally(() => {
        closePromptPending = false;
      });
  });

  window.webContents.on("before-input-event", (event, input) => {
    const key = input.key.toLowerCase();
    const isReload = input.type === "keyDown" && (key === "f5" || (input.control && key === "r"));
    if (!isReload) return;
    event.preventDefault();
    if (reloadPromptPending) return;
    reloadPromptPending = true;
    void confirmRendererLeave(window, "重新加载应用")
      .then((confirmed) => {
        if (confirmed && !window.isDestroyed()) window.webContents.reload();
      })
      .finally(() => {
        reloadPromptPending = false;
      });
  });

  window.webContents.on("will-prevent-unload", (event) => {
    const choice = dialog.showMessageBoxSync(window, {
      type: "warning",
      buttons: ["留在应用", "放弃并继续"],
      defaultId: 0,
      cancelId: 0,
      title: "存在未保存内容",
      message: "当前页面有未保存内容。",
      detail: "继续将放弃这些修改；留在应用可返回处理或保存。",
    });
    if (choice === 1) event.preventDefault();
  });

  const devUrl = process.env.VITE_DEV_SERVER_URL;
  const builtIndex = path.join(repoRoot, "app-dist", "index.html");
  if (devUrl) {
    await window.loadURL(devUrl);
  } else if (app.isPackaged || fs.existsSync(builtIndex)) {
    await window.loadFile(builtIndex);
  } else {
    dialog.showErrorBox(
      "启动失败",
      "未找到桌面客户端页面。请双击“启动排班工具.bat”启动，它会先生成页面再打开客户端。"
    );
    app.quit();
  }
}

ipcMain.handle("scheduler:config", () => apiConfig);

ipcMain.on("scheduler:theme-background", (event, theme) => {
  const targetWindow = BrowserWindow.fromWebContents(event.sender);
  if (!targetWindow || targetWindow.isDestroyed()) return;
  targetWindow.setBackgroundColor(theme === "dark" ? "#151719" : "#f6f7fb");
});

ipcMain.handle("scheduler:set-window-size", (event, preset) => {
  const targetWindow = BrowserWindow.fromWebContents(event.sender);
  const requested = WINDOW_SIZE_PRESETS[preset];
  if (!targetWindow || targetWindow.isDestroyed() || !requested) return null;

  if (targetWindow.isFullScreen()) targetWindow.setFullScreen(false);
  if (targetWindow.isMaximized()) targetWindow.unmaximize();
  const workArea = screen.getDisplayMatching(targetWindow.getBounds()).workArea;
  const width = Math.min(workArea.width, requested.width);
  const height = Math.min(workArea.height, requested.height);
  const bounds = {
    x: workArea.x + Math.floor((workArea.width - width) / 2),
    y: workArea.y + Math.floor((workArea.height - height) / 2),
    width,
    height,
  };
  targetWindow.setBounds(bounds, true);
  saveWindowBounds(targetWindow);
  return { ...bounds, constrained: width !== requested.width || height !== requested.height };
});

function dialogOwner(event) {
  const owner = BrowserWindow.fromWebContents(event.sender);
  return owner && !owner.isDestroyed() ? owner : null;
}

async function showOwnedOpenDialog(event, options) {
  const owner = dialogOwner(event);
  return owner ? dialog.showOpenDialog(owner, options) : dialog.showOpenDialog(options);
}

async function showOwnedSaveDialog(event, options) {
  const owner = dialogOwner(event);
  return owner ? dialog.showSaveDialog(owner, options) : dialog.showSaveDialog(options);
}

ipcMain.handle("scheduler:pick-file", async (event) => {
  const result = await showOwnedOpenDialog(event, {
    properties: ["openFile"],
    filters: [{ name: "Excel", extensions: ["xlsx", "xls", "xlsm"] }],
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle("scheduler:pick-settings-backup", async (event) => {
  const result = await showOwnedOpenDialog(event, {
    properties: ["openFile"],
    filters: [{ name: "设置备份", extensions: ["json"] }],
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle("scheduler:save-path", async (event, defaultName) => {
  const result = await showOwnedSaveDialog(event, {
    defaultPath: defaultName || "schedule.xlsx",
    filters: [{ name: "Excel", extensions: ["xlsx"] }],
  });
  return result.canceled ? null : result.filePath;
});

ipcMain.handle("scheduler:save-settings-backup-path", async (event, defaultName) => {
  const result = await showOwnedSaveDialog(event, {
    defaultPath: defaultName || "scheduler-settings.json",
    filters: [{ name: "设置备份", extensions: ["json"] }],
  });
  return result.canceled ? null : result.filePath;
});

process.on("uncaughtException", handleStartupError);
process.on("unhandledRejection", handleStartupError);

app.whenReady().then(createWindow).catch(handleStartupError);

app.on("window-all-closed", () => {
  if (sidecar && !sidecar.killed) {
    sidecar.kill();
  }
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("before-quit", () => {
  if (sidecar && !sidecar.killed) {
    sidecar.kill();
  }
});
