import { motion } from "motion/react";
import { WarningCircle as AlertCircle, CheckCircle as CheckCircle2, Info, X } from "@phosphor-icons/react";
import { useEffect } from "react";
import type { ToastTone } from "../../types";

export function Toast({ toastId, message, tone = "success", onDone }: { toastId: number; message: string; tone?: ToastTone; onDone: (toastId: number) => void }) {
  useEffect(() => {
    if (tone === "error") return;
    const timer = window.setTimeout(() => onDone(toastId), 3400);
    return () => window.clearTimeout(timer);
  }, [onDone, toastId, tone]);
  const Icon = tone === "error" ? AlertCircle : tone === "info" ? Info : CheckCircle2;
  return (
    <motion.div
      className={`toast toast-${tone}`}
      initial={{ opacity: 0, x: "-50%", y: -18, scale: 0.92 }}
      animate={{ opacity: 1, x: "-50%", y: 0, scale: 1 }}
      exit={{ opacity: 0, x: "-50%", y: -14, scale: 0.94 }}
      transition={{ type: "spring", bounce: 0.22, duration: 0.46 }}
      role={tone === "error" ? "alert" : "status"}
      aria-live={tone === "error" ? "assertive" : "polite"}
      aria-atomic="true"
    >
      <motion.span
        className="toast-status-icon"
        initial={{ opacity: 0, scale: 0.72, rotate: tone === "success" ? -14 : 0 }}
        animate={{ opacity: 1, scale: 1, rotate: 0 }}
        transition={{ type: "spring", bounce: 0, duration: 0.32 }}
      >
        <Icon size={18} weight={tone === "success" ? "fill" : "regular"} />
      </motion.span>
      <span>{message}</span>
      {tone === "error" && <button type="button" className="toast-close" onClick={() => onDone(toastId)} aria-label="关闭错误提示" title="关闭错误提示"><X size={15} /></button>}
    </motion.div>
  );
}
