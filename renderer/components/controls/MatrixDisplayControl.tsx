import { SlidersHorizontal } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import type { MatrixRowDensity } from "../tables/MatrixTable";
import { useFloatingMenu } from "../../hooks/useFloatingMenu";

const densityOptions: Array<{ value: MatrixRowDensity; label: string }> = [
  { value: "compact", label: "紧凑" },
  { value: "standard", label: "标准" },
  { value: "comfortable", label: "舒展" },
];

export function MatrixDisplayControl({
  rowDensity,
  onRowDensityChange,
  disabled = false,
  disabledReason = "",
}: {
  rowDensity: MatrixRowDensity;
  onRowDensityChange: (value: MatrixRowDensity) => void;
  disabled?: boolean;
  disabledReason?: string;
}) {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const firstOptionRef = useRef<HTMLButtonElement | null>(null);
  const requestClose = useCallback(() => setOpen(false), []);
  const { triggerRef, menuRef, style } = useFloatingMenu(open, requestClose);

  const closeMenu = useCallback((restoreFocus = false) => {
    setOpen(false);
    if (restoreFocus) window.requestAnimationFrame(() => triggerRef.current?.focus({ preventScroll: true }));
  }, [triggerRef]);

  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!open) return;
    window.requestAnimationFrame(() => firstOptionRef.current?.focus({ preventScroll: true }));
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handleWindowKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
    };
    window.addEventListener("keydown", handleWindowKeyDown, true);
    return () => window.removeEventListener("keydown", handleWindowKeyDown, true);
  }, [closeMenu, open]);

  const handleTriggerKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "Escape" && open) {
      event.preventDefault();
      closeMenu();
    }
  };

  const handleMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  };

  const handleRadioGroupKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft", "Home", "End"].includes(event.key)) return;
    const radios = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]'));
    const currentIndex = radios.indexOf(document.activeElement as HTMLButtonElement);
    if (currentIndex < 0 || radios.length === 0) return;
    let nextIndex = currentIndex;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") nextIndex = (currentIndex + 1) % radios.length;
    else if (event.key === "ArrowUp" || event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + radios.length) % radios.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = radios.length - 1;
    event.preventDefault();
    radios[nextIndex]?.click();
    radios[nextIndex]?.focus({ preventScroll: true });
  };

  return (
    <div className="matrix-display-control">
      <button
        ref={triggerRef}
        type="button"
        className="button matrix-display-trigger"
        aria-haspopup="dialog"
        aria-controls={open ? menuId : undefined}
        aria-expanded={open}
        disabled={disabled}
        title={disabled ? disabledReason : "调整班表的行距（列宽可拖表头边缘）"}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={handleTriggerKeyDown}
      >
        <SlidersHorizontal size={16} />
        <span>表格设置</span>
      </button>
      {createPortal(
        <AnimatePresence>
          {open && (
            <motion.div
              ref={menuRef}
              id={menuId}
              className="matrix-display-popover"
              role="dialog"
              aria-label="班表显示设置"
              style={style}
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
              onKeyDown={handleMenuKeyDown}
            >
              <div className="matrix-display-popover-heading">
                <strong>表格设置</strong>
                <span>仅本页生效 · 列宽可拖表头边缘</span>
              </div>
              <div className="matrix-display-option-group" role="radiogroup" aria-label="班表行距" onKeyDown={handleRadioGroupKeyDown}>
                <span>行距</span>
                <div>
                  {densityOptions.map((option, index) => (
                    <button
                      key={option.value}
                      ref={index === 0 ? firstOptionRef : undefined}
                      type="button"
                      role="radio"
                      aria-checked={rowDensity === option.value}
                      className={rowDensity === option.value ? "selected" : ""}
                      onClick={() => onRowDensityChange(option.value)}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
