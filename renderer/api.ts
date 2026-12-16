import { messageFromUnknown } from "./utils/errors";

const fallbackBaseUrl = import.meta.env.VITE_SCHEDULER_API_URL || "";
const serviceUnavailableMessage = "无法连接本地排班服务，请重新打开客户端或检查本地服务是否启动。";
const desktopOnlyMessage = "文件导入需要在桌面客户端中使用，请双击“启动排班工具.bat”打开，不要直接在浏览器里打开页面。";

function friendlyNetworkMessage(error: unknown): string {
  const message = messageFromUnknown(error);
  if (/fail(?:ed)? to fetch|fetch failed|networkerror|load failed|econnrefused|econnreset/i.test(message)) {
    return serviceUnavailableMessage;
  }
  return message || serviceUnavailableMessage;
}

async function responseErrorMessage(response: Response): Promise<string> {
  const text = await response.text();
  let detail = text;
  if (text) {
    try {
      const payload = JSON.parse(text) as { detail?: unknown };
      detail = payload.detail === undefined ? text : String(payload.detail);
    } catch {
      detail = text;
    }
  }
  return detail ? `请求失败（${response.status}）：${detail}` : `请求失败（${response.status}）`;
}

async function request<T>(method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE", route: string, body?: unknown): Promise<T> {
  if (window.schedulerApi) {
    try {
      if (method === "GET") return await window.schedulerApi.get<T>(route);
      if (method === "POST") return await window.schedulerApi.post<T>(route, body);
      if (method === "PUT") return await window.schedulerApi.put<T>(route, body);
      if (method === "PATCH") return await window.schedulerApi.patch<T>(route, body);
      return await window.schedulerApi.delete<T>(route, body);
    } catch (error) {
      throw new Error(friendlyNetworkMessage(error));
    }
  }
  if (!fallbackBaseUrl) {
    throw new Error(desktopOnlyMessage);
  }
  let response: Response;
  try {
    response = await fetch(`${fallbackBaseUrl}${route}`, {
      method,
      headers: { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new Error(friendlyNetworkMessage(error));
  }
  if (!response.ok) {
    throw new Error(await responseErrorMessage(response));
  }
  return response.json();
}

const inFlightGets = new Map<string, Promise<unknown>>();

function get<T>(route: string): Promise<T> {
  const existing = inFlightGets.get(route);
  if (existing) return existing as Promise<T>;
  const pending = request<T>("GET", route).finally(() => {
    if (inFlightGets.get(route) === pending) inFlightGets.delete(route);
  });
  inFlightGets.set(route, pending);
  return pending;
}

export function withPositionScope(route: string, positionScope: string[]): string {
  if (!positionScope.length) return route;
  const [path, existingQuery = ""] = route.split("?", 2);
  const query = new URLSearchParams(existingQuery);
  positionScope.forEach((position) => query.append("position_scope", position));
  return `${path}?${query.toString()}`;
}

export const scheduler = {
  get,
  post: <T>(route: string, body?: unknown) => request<T>("POST", route, body),
  put: <T>(route: string, body?: unknown) => request<T>("PUT", route, body),
  patch: <T>(route: string, body?: unknown) => request<T>("PATCH", route, body),
  delete: <T>(route: string, body?: unknown) => request<T>("DELETE", route, body),
  pickFile: () => {
    if (!window.schedulerApi) {
      return Promise.reject(new Error(desktopOnlyMessage));
    }
    return window.schedulerApi.pickFile();
  },
  pickSettingsBackup: () => {
    if (!window.schedulerApi) {
      return Promise.reject(new Error(desktopOnlyMessage));
    }
    return window.schedulerApi.pickSettingsBackup();
  },
  chooseExportPath: (defaultName?: string) => {
    if (!window.schedulerApi) {
      return Promise.reject(new Error(desktopOnlyMessage));
    }
    return window.schedulerApi.chooseExportPath(defaultName);
  },
  chooseSettingsBackupPath: (defaultName?: string) => {
    if (!window.schedulerApi) {
      return Promise.reject(new Error(desktopOnlyMessage));
    }
    return window.schedulerApi.chooseSettingsBackupPath(defaultName);
  },
  getConfig: () => window.schedulerApi?.getConfig() ?? Promise.resolve({ baseUrl: fallbackBaseUrl, token: "", logoUrl: "" }),
};
