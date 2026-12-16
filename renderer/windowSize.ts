export type WindowSizePreset = "1440x900" | "1920x1080";

export const WINDOW_SIZE_OPTIONS: Array<{ value: WindowSizePreset; label: string; description: string }> = [
  { value: "1440x900", label: "1440 × 900", description: "标准窗口" },
  { value: "1920x1080", label: "1920 × 1080", description: "宽屏窗口" },
];

export const WINDOW_SIZE_STORAGE_KEY = "scheduler:window-size";
const WINDOW_SIZE_FALLBACK: WindowSizePreset = "1440x900";

function isWindowSizePreset(value: unknown): value is WindowSizePreset {
  return WINDOW_SIZE_OPTIONS.some((option) => option.value === value);
}

export function readWindowSizePreference(): WindowSizePreset | null {
  try {
    const stored = window.localStorage.getItem(WINDOW_SIZE_STORAGE_KEY);
    if (stored === null || isWindowSizePreset(stored)) return stored;
    window.localStorage.setItem(WINDOW_SIZE_STORAGE_KEY, WINDOW_SIZE_FALLBACK);
    return WINDOW_SIZE_FALLBACK;
  } catch {
    return null;
  }
}

export async function applyWindowSizePreference(preset: WindowSizePreset): Promise<{ constrained: boolean } | null> {
  const result = await window.schedulerApi?.setWindowSize?.(preset) ?? null;
  try {
    window.localStorage.setItem(WINDOW_SIZE_STORAGE_KEY, preset);
  } catch {
    // Resizing still succeeds when local storage is unavailable.
  }
  return result;
}
