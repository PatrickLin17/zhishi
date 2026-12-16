import assert from "node:assert/strict";
import { applyLocalPreferenceParts } from "../renderer/utils/settingsBackup.ts";

const preferences = { theme: "dark", window_size: "1920x1080" };

{
  const calls = [];
  const failures = await applyLocalPreferenceParts(preferences, {
    applyTheme: (value) => calls.push(`theme:${value}`),
    themeIsStored: () => true,
    applyWindowSize: (value) => calls.push(`window:${value}`),
    windowSizeIsStored: () => true,
    errorMessage: (action, error) => `${action}:${error}`,
  });
  assert.deepEqual(failures, []);
  assert.deepEqual(calls, ["theme:dark", "window:1920x1080"]);
}

{
  let windowAttempted = false;
  const failures = await applyLocalPreferenceParts(preferences, {
    applyTheme: () => {},
    themeIsStored: () => false,
    applyWindowSize: () => { windowAttempted = true; },
    windowSizeIsStored: () => true,
    errorMessage: (action, error) => `${action}:${error}`,
  });
  assert.equal(windowAttempted, true);
  assert.equal(failures.length, 1);
  assert.match(failures[0], /主题.*未能持久保存/);
}

{
  let windowAttempted = false;
  const failures = await applyLocalPreferenceParts(preferences, {
    applyTheme: () => { throw new Error("theme failed"); },
    themeIsStored: () => false,
    applyWindowSize: () => { windowAttempted = true; },
    windowSizeIsStored: () => false,
    errorMessage: (action, error) => `${action}:${error instanceof Error ? error.message : error}`,
  });
  assert.equal(windowAttempted, true);
  assert.equal(failures.length, 2);
  assert.match(failures[0], /恢复界面主题:theme failed/);
  assert.match(failures[1], /窗口尺寸.*未能持久保存/);
}

console.log("settings backup local-preference contract passed");
