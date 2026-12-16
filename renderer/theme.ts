export type ThemePreference = "light" | "dark";

export const THEME_STORAGE_KEY = "scheduler:theme";
export const THEME_TRANSITION_SECONDS = 0.52;
const THEME_TRANSITION_DEFAULT_EASING = "cubic-bezier(0.65, 0, 0.35, 1)";
const THEME_TRANSITION_CLEANUP_BUFFER_MS = 80;

type BrowserViewTransition = {
  ready: Promise<void>;
  finished: Promise<void>;
  skipTransition(): void;
};

type ViewTransitionDocument = Document & {
  startViewTransition?: (update: () => void) => BrowserViewTransition;
};

type ActiveThemeTransition = {
  animation: Animation | null;
  desiredTheme: ThemePreference;
  settled: boolean;
  toTheme: ThemePreference;
  transition: BrowserViewTransition;
};

let activeTransition: ActiveThemeTransition | null = null;
let fallbackTimer: number | null = null;

function isThemePreference(value: unknown): value is ThemePreference {
  return value === "light" || value === "dark";
}

function syncTheme(theme: ThemePreference): void {
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.style.colorScheme = theme;
  window.schedulerApi?.setThemeBackground(theme);
}

function readThemeMotion(root: HTMLElement): { duration: number; easing: string } {
  const styles = window.getComputedStyle(root);
  const rawDuration = styles.getPropertyValue("--motion-theme").trim();
  const parsedDuration = Number.parseFloat(rawDuration);
  const duration = Number.isFinite(parsedDuration)
    ? rawDuration.endsWith("ms")
      ? parsedDuration
      : rawDuration.endsWith("s")
        ? parsedDuration * 1000
        : THEME_TRANSITION_SECONDS * 1000
    : THEME_TRANSITION_SECONDS * 1000;
  return {
    duration,
    easing: styles.getPropertyValue("--motion-theme-ease").trim() || THEME_TRANSITION_DEFAULT_EASING,
  };
}

function clearThemeTransitionMarker(root: HTMLElement): void {
  delete root.dataset.themeTransitioning;
}

function finishThemeTransition(state: ActiveThemeTransition): void {
  if (activeTransition !== state || state.settled) return;
  state.settled = true;
  activeTransition = null;
  document.removeEventListener("pointerdown", bridgeThemeControlPointer, true);
  clearThemeTransitionMarker(document.documentElement);
  try {
    state.transition.skipTransition();
  } catch {
    // The browser can finish between the animation event and transition cleanup.
  }
  syncTheme(state.desiredTheme);
}

function retargetThemeTransition(state: ActiveThemeTransition): void {
  const animation = state.animation;
  if (!animation || state.settled) return;
  const wantsForward = state.desiredTheme === state.toTheme;
  if ((wantsForward && animation.playbackRate < 0) || (!wantsForward && animation.playbackRate > 0)) {
    animation.reverse();
    return;
  }
  animation.play();
}

function bridgeThemeControlPointer(event: PointerEvent): void {
  const state = activeTransition;
  if (!state || state.settled) return;
  const control = [...document.querySelectorAll<HTMLElement>("[data-theme-value]")].find((candidate) => {
    const rect = candidate.getBoundingClientRect();
    return event.clientX >= rect.left && event.clientX <= rect.right
      && event.clientY >= rect.top && event.clientY <= rect.bottom;
  });
  const theme = control?.dataset.themeValue;
  if (!control || !isThemePreference(theme) || theme === state.desiredTheme) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  // Chromium routes pointer hit-testing to the document root while a View
  // Transition snapshot is active. Re-dispatch the intended control click so
  // React state and the underlying theme state reverse together.
  control.click();
}

function startThemeTransition(root: HTMLElement, theme: ThemePreference): void {
  const alreadyTransitioning = root.dataset.themeTransitioning === "true";
  root.dataset.themeTransitioning = "true";
  if (!alreadyTransitioning) {
    // Commit transition rules before token changes. Reversals then continue from
    // the browser's current computed colors instead of restarting at an endpoint.
    void window.getComputedStyle(root).backgroundColor;
  }
  syncTheme(theme);
  const { duration } = readThemeMotion(root);
  fallbackTimer = window.setTimeout(() => {
    clearThemeTransitionMarker(root);
    fallbackTimer = null;
  }, duration + THEME_TRANSITION_CLEANUP_BUFFER_MS);
}

export function readThemePreference(): ThemePreference {
  const paintedTheme = document.documentElement.dataset.theme;
  if (isThemePreference(paintedTheme)) return paintedTheme;
  try {
    const storedTheme = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (isThemePreference(storedTheme)) return storedTheme;
  } catch {
    // Local storage can be unavailable in locked-down browser previews.
  }
  return "light";
}

export function applyThemePreference(theme: ThemePreference, _trigger?: HTMLElement | null): void {
  const root = document.documentElement;
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // The visible state still changes even when persistence is unavailable.
  }

  if (activeTransition) {
    activeTransition.desiredTheme = theme;
    syncTheme(theme);
    retargetThemeTransition(activeTransition);
    return;
  }

  const currentTheme = readThemePreference();
  if (currentTheme === theme) {
    syncTheme(theme);
    return;
  }

  if (fallbackTimer !== null) {
    window.clearTimeout(fallbackTimer);
    fallbackTimer = null;
  }

  const startViewTransition = (document as ViewTransitionDocument).startViewTransition;
  if (!startViewTransition) {
    startThemeTransition(root, theme);
    return;
  }

  let transition: BrowserViewTransition;
  try {
    transition = startViewTransition.call(document, () => syncTheme(theme));
  } catch {
    startThemeTransition(root, theme);
    return;
  }
  const state: ActiveThemeTransition = {
    animation: null,
    desiredTheme: theme,
    settled: false,
    toTheme: theme,
    transition,
  };
  activeTransition = state;
  root.dataset.themeTransitioning = "view";
  document.addEventListener("pointerdown", bridgeThemeControlPointer, true);
  void transition.ready.then(() => {
    if (activeTransition !== state || state.settled) return;
    const { duration, easing } = readThemeMotion(root);
    const animation = root.animate(
      { opacity: [0, 1] },
      {
        duration,
        easing,
        fill: "both",
        pseudoElement: "::view-transition-new(root)",
      } as KeyframeAnimationOptions,
    );
    state.animation = animation;
    animation.onfinish = () => finishThemeTransition(state);
    retargetThemeTransition(state);
  }).catch(() => finishThemeTransition(state));
  void transition.finished.catch(() => finishThemeTransition(state));
}
