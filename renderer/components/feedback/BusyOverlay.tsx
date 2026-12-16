import { AnimatePresence, motion } from "motion/react";
import { SpinnerGap as Loader2 } from "@phosphor-icons/react";
import { useEffect, useState } from "react";

export function BusyOverlay({ show, label, active = true, scope = "global" }: { show: boolean; label: string; active?: boolean; scope?: "global" | "page" }) {
  const [windowFocused, setWindowFocused] = useState(() => document.visibilityState === "visible" && document.hasFocus());
  useEffect(() => {
    const syncWindowFocus = () => setWindowFocused(document.visibilityState === "visible" && document.hasFocus());
    window.addEventListener("focus", syncWindowFocus);
    window.addEventListener("blur", syncWindowFocus);
    document.addEventListener("visibilitychange", syncWindowFocus);
    return () => {
      window.removeEventListener("focus", syncWindowFocus);
      window.removeEventListener("blur", syncWindowFocus);
      document.removeEventListener("visibilitychange", syncWindowFocus);
    };
  }, []);
  const visible = show && active;
  const waiting = visible && windowFocused;
  return (
    <AnimatePresence>
      {visible && (
        <motion.div
          className={scope === "page" ? "busy-overlay busy-overlay-page" : "busy-overlay"}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
          role="status"
          aria-live="polite"
          aria-atomic="true"
          aria-busy="true"
        >
          <div className={waiting ? "busy-pill is-waiting" : "busy-pill"}>
            <Loader2 className={waiting ? "spin" : ""} size={18} />
            {label}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
