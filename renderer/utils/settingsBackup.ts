import type { LocalPreferences } from "../types";

export type LocalPreferenceAdapters = {
  applyTheme: (theme: LocalPreferences["theme"]) => void | Promise<void>;
  themeIsStored: (theme: LocalPreferences["theme"]) => boolean;
  applyWindowSize: (windowSize: LocalPreferences["window_size"]) => void | Promise<void>;
  windowSizeIsStored: (windowSize: LocalPreferences["window_size"]) => boolean;
  errorMessage: (action: string, error: unknown) => string;
};

export async function applyLocalPreferenceParts(
  preferences: LocalPreferences,
  adapters: LocalPreferenceAdapters,
): Promise<string[]> {
  const failures: string[] = [];
  try {
    await adapters.applyTheme(preferences.theme);
    if (!adapters.themeIsStored(preferences.theme)) {
      failures.push("主题已经显示，但未能持久保存到本机；重启后可能恢复原值。");
    }
  } catch (error) {
    failures.push(adapters.errorMessage("恢复界面主题", error));
  }

  try {
    await adapters.applyWindowSize(preferences.window_size);
    if (!adapters.windowSizeIsStored(preferences.window_size)) {
      failures.push("窗口尺寸已经调整，但未能持久保存到本机；重启后可能恢复原值。");
    }
  } catch (error) {
    failures.push(adapters.errorMessage("恢复窗口尺寸", error));
  }
  return failures;
}
