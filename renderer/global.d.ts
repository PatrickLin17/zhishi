export {};

declare global {
  interface SchedulerConfig {
    baseUrl: string;
    token: string;
    logoUrl: string;
  }

  interface SchedulerApi {
    getConfig(): Promise<SchedulerConfig>;
    get<T>(route: string): Promise<T>;
    post<T>(route: string, body?: unknown): Promise<T>;
    put<T>(route: string, body?: unknown): Promise<T>;
    patch<T>(route: string, body?: unknown): Promise<T>;
    delete<T>(route: string, body?: unknown): Promise<T>;
    pickFile(): Promise<string | null>;
    pickSettingsBackup(): Promise<string | null>;
    chooseExportPath(defaultName?: string): Promise<string | null>;
    chooseSettingsBackupPath(defaultName?: string): Promise<string | null>;
    setThemeBackground(theme: "light" | "dark"): void;
    setWindowSize(preset: "1440x900" | "1920x1080"): Promise<{ x: number; y: number; width: number; height: number; constrained: boolean } | null>;
  }

  interface Window {
    schedulerApi?: SchedulerApi;
  }
}
