import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

export function useFloatingMenu(open: boolean, onRequestClose: () => void) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const closeRequestRef = useRef(onRequestClose);
  const [style, setStyle] = useState({ left: 0, top: 0, width: "max-content", minWidth: 0, maxWidth: window.innerWidth - 16, maxHeight: 320 });

  useEffect(() => {
    closeRequestRef.current = onRequestClose;
  }, [onRequestClose]);

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const viewportPadding = 8;
    const maxWidth = Math.max(0, window.innerWidth - viewportPadding * 2);
    const minWidth = Math.min(rect.width, maxWidth);
    const width = Math.min(maxWidth, Math.max(minWidth, menuRef.current?.offsetWidth ?? 0));
    const gap = 6;
    const belowTop = rect.bottom + gap;
    const belowSpace = window.innerHeight - belowTop - viewportPadding;
    const aboveSpace = rect.top - gap - viewportPadding;
    // Prefer the side with more room so long menus remain reachable near the
    // window edge (the menu itself still scrolls when neither side fits).
    // Keep the menu visually attached to the control whenever the viewport
    // can accommodate a useful list below it. Opening above merely because
    // there is more total space makes table-row menus appear detached.
    const placeAbove = belowSpace < 180 && aboveSpace > belowSpace && aboveSpace >= 120;
    const top = placeAbove
      ? Math.max(viewportPadding, rect.top - Math.min(320, aboveSpace) - gap)
      : belowTop;
    const maxHeight = Math.max(120, Math.min(320, placeAbove ? aboveSpace : belowSpace));
    const nextStyle = {
      left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
      top,
      width: "max-content",
      minWidth,
      maxWidth,
      maxHeight,
    };
    setStyle((previous) => Object.entries(nextStyle).every(([key, value]) => previous[key as keyof typeof previous] === value) ? previous : nextStyle);
  }, []);

  useLayoutEffect(() => {
    if (!open) return undefined;
    updatePosition();
    const resizeObserver = new ResizeObserver(updatePosition);
    if (triggerRef.current) resizeObserver.observe(triggerRef.current);
    if (menuRef.current) resizeObserver.observe(menuRef.current);
    const handlePointer = (event: PointerEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      closeRequestRef.current();
    };
    const handleModalOpen = () => closeRequestRef.current();
    window.addEventListener("pointerdown", handlePointer, true);
    window.addEventListener("scheduler:modal-open", handleModalOpen);
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      resizeObserver.disconnect();
      window.removeEventListener("pointerdown", handlePointer, true);
      window.removeEventListener("scheduler:modal-open", handleModalOpen);
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open, updatePosition]);

  return { triggerRef, menuRef, style };
}
