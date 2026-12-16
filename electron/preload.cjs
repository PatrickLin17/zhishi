const { contextBridge, ipcRenderer } = require("electron");

let configPromise = null;
const serviceUnavailableMessage = "无法连接本地排班服务，请重新打开客户端或检查本地服务是否启动。";

function config() {
  if (!configPromise) {
    configPromise = ipcRenderer.invoke("scheduler:config");
  }
  return configPromise;
}

function friendlyNetworkMessage(error) {
  const message = error instanceof Error ? error.message : String(error);
  if (/fail(?:ed)? to fetch|fetch failed|networkerror|load failed|econnrefused|econnreset/i.test(message)) {
    return serviceUnavailableMessage;
  }
  return message || serviceUnavailableMessage;
}

async function request(method, route, body) {
  const { baseUrl, token } = await config();
  if (!baseUrl) {
    throw new Error(serviceUnavailableMessage);
  }
  let response;
  try {
    response = await fetch(`${baseUrl}${route}`, {
      method,
      headers: {
        "content-type": "application/json",
        "x-scheduler-token": token,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new Error(friendlyNetworkMessage(error));
  }
  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const detail = payload?.detail || text;
    throw new Error(detail ? `请求失败（${response.status}）：${detail}` : `请求失败（${response.status}）`);
  }
  return payload;
}

contextBridge.exposeInMainWorld("schedulerApi", {
  getConfig: config,
  get: (route) => request("GET", route),
  post: (route, body) => request("POST", route, body),
  put: (route, body) => request("PUT", route, body),
  patch: (route, body) => request("PATCH", route, body),
  delete: (route, body) => request("DELETE", route, body),
  pickFile: () => ipcRenderer.invoke("scheduler:pick-file"),
  pickSettingsBackup: () => ipcRenderer.invoke("scheduler:pick-settings-backup"),
  chooseExportPath: (defaultName) => ipcRenderer.invoke("scheduler:save-path", defaultName),
  chooseSettingsBackupPath: (defaultName) => ipcRenderer.invoke("scheduler:save-settings-backup-path", defaultName),
  setThemeBackground: (theme) => ipcRenderer.send("scheduler:theme-background", theme),
  setWindowSize: (preset) => ipcRenderer.invoke("scheduler:set-window-size", preset),
});
