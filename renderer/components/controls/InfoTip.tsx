import { Info } from "@phosphor-icons/react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useId, useState, type ReactNode } from "react";
import { useFloatingMenu } from "../../hooks/useFloatingMenu";

export function InfoTip({ label, children }: { label: string; children: ReactNode }) {
  const [hovering, setHovering] = useState(false);
  const [pinned, setPinned] = useState(false);
  const tipId = useId();
  const open = hovering || pinned;
  const close = useCallback(() => {
    setHovering(false);
    setPinned(false);
  }, []);
  const { triggerRef, menuRef, style } = useFloatingMenu(open, close);

  return (
    <span className="info-tip">
      <button
        ref={triggerRef}
        type="button"
        className="info-tip-trigger"
        aria-label={label}
        aria-describedby={open ? tipId : undefined}
        aria-expanded={open}
        onPointerEnter={() => setHovering(true)}
        onPointerLeave={() => setHovering(false)}
        onFocus={() => setHovering(true)}
        onBlur={() => setHovering(false)}
        onClick={() => {
          if (pinned) close();
          else setPinned(true);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            close();
          }
        }}
      >
        <Info size={15} />
      </button>
      {createPortal(
        <AnimatePresence initial={false}>
          {open && (
            <motion.div
              ref={menuRef}
              id={tipId}
              className="info-tip-content"
              role="tooltip"
              style={style}
              initial={{ opacity: 0, y: -4, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -4, scale: 0.98 }}
              transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
            >
              {children}
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </span>
  );
}
