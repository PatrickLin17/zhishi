import { AnimatePresence, motion } from "motion/react";
import type { DeferredDeletion } from "../../types";

export function UndoDeletionToasts({ pending, onUndo }: { pending: DeferredDeletion[]; onUndo: (id: string) => void }) {
  return (
    <div className="undo-toast-stack" role="status" aria-live="polite" aria-atomic="false">
      <AnimatePresence>
        {pending.map((item) => (
        <motion.div
          key={item.id}
          className="undo-toast"
          initial={{ opacity: 0, y: -16, scale: 0.92 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -12, scale: 0.94 }}
          transition={{ type: "spring", bounce: 0.2, duration: 0.42 }}
        >
          <span className="undo-toast-message">{item.label}</span>
          <button type="button" onClick={() => onUndo(item.id)}>撤销</button>
        </motion.div>
        ))}
      </AnimatePresence>
    </div>
  );
}
