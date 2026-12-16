import { failureMessage } from "../utils/errors";
import { useCallback, useEffect, useRef, useState } from "react";
import type { DeferredDeletion, Notify } from "../types";

type PendingDeletion = DeferredDeletion & {
  commit: () => Promise<void>;
  remainingMs: number;
  startedAt: number | null;
  timer: number | null;
};

export function useDeferredDeletions(onToast: Notify, isActive = true) {
  const [pending, setPending] = useState<DeferredDeletion[]>([]);
  const pendingRef = useRef(new Map<string, PendingDeletion>());

  const clearPending = useCallback((id: string) => {
    const item = pendingRef.current.get(id);
    if (!item) return;
    if (item.timer !== null) window.clearTimeout(item.timer);
    pendingRef.current.delete(id);
    setPending((current) => current.filter((candidate) => candidate.id !== id));
  }, []);

  const startTimer = useCallback((id: string) => {
    const item = pendingRef.current.get(id);
    if (!item || item.timer !== null || !isActive) return;
    item.startedAt = Date.now();
    item.timer = window.setTimeout(() => {
      const current = pendingRef.current.get(id);
      if (!current) return;
      current.timer = null;
      pendingRef.current.delete(id);
      setPending((entries) => entries.filter((candidate) => candidate.id !== id));
      void current.commit().catch((error) => onToast(failureMessage("删除", error), "error"));
    }, item.remainingMs);
  }, [isActive, onToast]);

  useEffect(() => () => {
    pendingRef.current.forEach((item) => {
      if (item.timer !== null) window.clearTimeout(item.timer);
    });
    pendingRef.current.clear();
  }, []);

  useEffect(() => {
    if (isActive) {
      pendingRef.current.forEach((_, id) => startTimer(id));
      return;
    }
    pendingRef.current.forEach((item) => {
      if (item.timer === null || item.startedAt === null) return;
      window.clearTimeout(item.timer);
      item.remainingMs = Math.max(0, item.remainingMs - (Date.now() - item.startedAt));
      item.timer = null;
      item.startedAt = null;
    });
  }, [isActive, startTimer]);

  const queue = useCallback((item: Omit<DeferredDeletion, "id"> & { commit: () => Promise<void> }) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const pendingItem: PendingDeletion = {
      id,
      label: item.label,
      undo: item.undo,
      commit: item.commit,
      remainingMs: 5000,
      startedAt: null,
      timer: null,
    };
    pendingRef.current.set(id, pendingItem);
    setPending((current) => [...current, pendingItem]);
    startTimer(id);
  }, [startTimer]);

  const undo = useCallback((id: string) => {
    const item = pendingRef.current.get(id);
    if (!item) return;
    clearPending(id);
    item.undo();
  }, [clearPending]);

  const cancelAll = useCallback(() => {
    pendingRef.current.forEach((item) => {
      if (item.timer !== null) window.clearTimeout(item.timer);
    });
    pendingRef.current.clear();
    setPending([]);
  }, []);

  return { pending, queue, undo, cancelAll };
}
