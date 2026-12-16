import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

const COLOR_PRESETS = ["#1677FF", "#13C2C2", "#52C41A", "#FAAD14", "#FA8C16", "#F5222D", "#EB2F96", "#722ED1", "#8C8C8C"];

export function ColorSwatchField({ value, onChange, ariaLabel, disabled = false }: { value: string; onChange: (next: string) => void; ariaLabel: string; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState<{ left: number; top: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const close = useCallback(() => {
    setOpen(false);
    triggerRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (popoverRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      triggerRef.current?.focus();
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  function toggle() {
    if (!triggerRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    setAnchor({ left: Math.max(12, rect.left - 8), top: rect.bottom + 8 });
    setOpen((current) => !current);
  }

  const current = value.toUpperCase();

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="color-swatch-trigger"
        style={{ ["--swatch" as string]: value }}
        aria-label={`${ariaLabel}，当前 ${current}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={toggle}
        disabled={disabled}
        title="选择颜色"
      />
      {createPortal(
        <AnimatePresence>
          {open && anchor && (
            <motion.div
              ref={popoverRef}
              className="color-swatch-popover"
              role="dialog"
              aria-label={`${ariaLabel}颜色`}
              style={{ left: anchor.left, top: anchor.top }}
              initial={{ opacity: 0, y: -4, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -4, scale: 0.98 }}
              transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
            >
              <div className="color-swatch-grid">
                {COLOR_PRESETS.map((color) => (
                  <button
                    key={color}
                    type="button"
                    className={color === current ? "active" : ""}
                    style={{ ["--swatch" as string]: color }}
                    aria-label={color}
                    aria-pressed={color === current}
                    onClick={() => { onChange(color); close(); }}
                  />
                ))}
              </div>
              <label className="color-swatch-custom">
                <input type="color" value={value} aria-label="自定义颜色" onChange={(event) => onChange(event.target.value.toUpperCase())} />
                <span>自定义</span>
              </label>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </>
  );
}
