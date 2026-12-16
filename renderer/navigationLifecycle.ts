import { startTransition, useCallback, useEffect, useRef } from "react";

const PAGE_ENTRY_ANIMATIONS = new Set(["page-header-enter", "page-content-enter"]);

function nextFrame(): Promise<void> {
  return new Promise((resolve) => window.requestAnimationFrame(() => resolve()));
}

export async function waitForViewEntryMotion(view: string): Promise<void> {
  await nextFrame();
  const root = document.querySelector<HTMLElement>(`[data-view="${CSS.escape(view)}"]`);
  if (!root || root.getAttribute("aria-hidden") === "true") return;
  const animations = root.getAnimations({ subtree: true }).filter((animation) => (
    PAGE_ENTRY_ANIMATIONS.has((animation as CSSAnimation).animationName)
  ));
  if (!animations.length) return;
  await Promise.allSettled(animations.map((animation) => animation.finished));
}

export async function commitViewData(
  view: string,
  isCurrent: () => boolean,
  apply: () => void,
): Promise<boolean> {
  await waitForViewEntryMotion(view);
  if (!isCurrent()) return false;
  startTransition(apply);
  return true;
}

export function useActiveRequestGate(isActive = true) {
  const generationRef = useRef(0);
  const activeRef = useRef(isActive);
  activeRef.current = isActive;

  useEffect(() => {
    if (!isActive) generationRef.current += 1;
  }, [isActive]);

  const begin = useCallback(() => {
    generationRef.current += 1;
    return generationRef.current;
  }, []);
  const isCurrent = useCallback(
    (generation: number) => activeRef.current && generationRef.current === generation,
    [],
  );
  const invalidate = useCallback(() => {
    generationRef.current += 1;
  }, []);

  return { begin, invalidate, isCurrent };
}
