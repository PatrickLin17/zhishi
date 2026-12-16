import { useEffect, useRef, type RefObject } from "react";

const focusableSelector = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

function focusableIn(container: HTMLElement) {
  return [...container.querySelectorAll<HTMLElement>(focusableSelector)].filter(
    (element) => element.getClientRects().length > 0 && element.getAttribute("aria-hidden") !== "true",
  );
}

export function useDialogFocus(
  dialogRef: RefObject<HTMLElement | null>,
  { onDismiss, dismissible = true, active = true, restoreFocus = true, returnFocusTo }: { onDismiss: () => void; dismissible?: boolean; active?: boolean; restoreFocus?: boolean; returnFocusTo?: HTMLElement | null },
) {
  const dismissRef = useRef(onDismiss);
  const dismissibleRef = useRef(dismissible);
  const restoreFocusRef = useRef(restoreFocus);
  restoreFocusRef.current = restoreFocus;
  const returnFocusRef = useRef(returnFocusTo);
  returnFocusRef.current = returnFocusTo;

  useEffect(() => {
    dismissRef.current = onDismiss;
  }, [onDismiss]);

  useEffect(() => {
    dismissibleRef.current = dismissible;
  }, [dismissible]);

  useEffect(() => {
    if (!active) return undefined;
    const dialog = dialogRef.current;
    if (!dialog) return undefined;
    window.dispatchEvent(new Event("scheduler:modal-open"));
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frame = window.requestAnimationFrame(() => {
      const preferred = dialog.querySelector<HTMLElement>("[data-dialog-initial-focus]");
      (preferred && !preferred.matches(":disabled") ? preferred : focusableIn(dialog)[0] || dialog).focus({ preventScroll: true });
    });
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && dismissibleRef.current) {
        event.preventDefault();
        dismissRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = focusableIn(dialog);
      if (!focusable.length) {
        event.preventDefault();
        dialog.focus({ preventScroll: true });
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (event.shiftKey && (active === first || !dialog.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !dialog.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    };
    const handleWindowKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== "Escape" || !dismissibleRef.current) return;
      event.preventDefault();
      dismissRef.current();
    };
    dialog.addEventListener("keydown", handleKeyDown);
    window.addEventListener("keydown", handleWindowKeyDown);
    return () => {
      window.cancelAnimationFrame(frame);
      dialog.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("keydown", handleWindowKeyDown);
      window.requestAnimationFrame(() => {
        const target = returnFocusRef.current ?? previouslyFocused;
        if (restoreFocusRef.current && target?.isConnected) target.focus({ preventScroll: true });
      });
    };
  }, [active, dialogRef]);
}
