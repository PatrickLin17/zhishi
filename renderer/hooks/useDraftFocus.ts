import { useCallback, useRef } from "react";
import type { AnyRow } from "../types";

// Match the new draft by identity, even when sorting moves it away from the end.
export function useDraftFocus() {
  const pending = useRef<AnyRow | null>(null);
  const requestDraftFocus = (row: AnyRow) => { pending.current = row; };
  const draftField = useCallback((row: AnyRow) => row !== pending.current ? undefined : (input: HTMLInputElement | null) => {
    if (!input || pending.current !== row) return;
    pending.current = null;
    if (input.closest("[inert], [hidden]")) return;
    input.focus({ preventScroll: true });
    input.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, []);
  return { requestDraftFocus, draftField };
}
