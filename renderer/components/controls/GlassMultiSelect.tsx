import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Check, CaretDown as ChevronDown } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useFloatingMenu } from "../../hooks/useFloatingMenu";
import type { SelectOption } from "../../types";
import { joinMultiValue, optionsWithValues, splitMultiValue } from "../../utils/rows";

export function GlassMultiSelect({
  value,
  options,
  placeholder = "请选择",
  ariaLabel,
  onChange,
  disabled = false,
}: {
  value: string;
  options: SelectOption[];
  placeholder?: string;
  ariaLabel?: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const menuId = useId();
  const activeOptionRef = useRef<HTMLButtonElement | null>(null);
  const selected = splitMultiValue(value);
  const allOptions = optionsWithValues(options, selected);
  const selectedSet = new Set(selected);
  const allOptionValues = allOptions.map((option) => option.value).filter(Boolean);
  const allSelected = allOptionValues.length > 0 && allOptionValues.every((optionValue) => selectedSet.has(optionValue));
  const labels = selected
    .map((item) => allOptions.find((option) => option.value === item)?.label || item)
    .filter(Boolean);
  const selectableCount = allOptions.length + (allOptionValues.length ? 1 : 0);
  const closeMenu = useCallback((restoreFocus = false) => {
    setOpen(false);
    if (restoreFocus) window.requestAnimationFrame(() => triggerRef.current?.focus({ preventScroll: true }));
  }, []);
  const { triggerRef, menuRef, style } = useFloatingMenu(open, () => closeMenu(false));

  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!open) return;
    setActiveIndex(0);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    activeOptionRef.current?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open]);

  function toggle(optionValue: string) {
    const next = selectedSet.has(optionValue)
      ? selected.filter((item) => item !== optionValue)
      : [...selected, optionValue];
    onChange(joinMultiValue(next));
  }

  function toggleAll() {
    onChange(allSelected ? "" : joinMultiValue(allOptionValues));
  }

  function activate(index: number) {
    if (index < allOptions.length) toggle(allOptions[index].value);
    else if (allOptionValues.length) toggleAll();
  }

  function moveActive(nextIndex: number, openMenu = true) {
    if (!selectableCount) return;
    setActiveIndex(Math.max(0, Math.min(selectableCount - 1, nextIndex)));
    if (openMenu) setOpen(true);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (disabled) return;
    if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
      return;
    }
    if (event.key === "Tab") {
      if (open) setOpen(false);
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      moveActive(open ? activeIndex + 1 : 0);
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      moveActive(open ? activeIndex - 1 : 0);
      return;
    }
    if (event.key === "Home") {
      event.preventDefault();
      moveActive(0);
      return;
    }
    if (event.key === "End") {
      event.preventDefault();
      moveActive(selectableCount - 1);
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (open) activate(activeIndex);
      else {
        moveActive(0);
        setOpen(true);
      }
    }
  }

  return (
    <div className="glass-select glass-multi-select">
      <button
        ref={triggerRef}
        type="button"
        className="glass-select-trigger"
        aria-label={ariaLabel || placeholder}
        aria-haspopup="listbox"
        aria-controls={open ? menuId : undefined}
        aria-activedescendant={open && selectableCount ? `${menuId}-option-${activeIndex}` : undefined}
        aria-expanded={open}
        disabled={disabled}
        onClick={() => {
          if (open) closeMenu(false);
          else {
            setActiveIndex(0);
            setOpen(true);
          }
        }}
        onKeyDown={handleKeyDown}
      >
        <span className={labels.length ? "multi-value" : "placeholder"}>{labels.length ? labels.join("、") : placeholder}</span>
        <ChevronDown size={15} />
      </button>
      {createPortal(
        <AnimatePresence>
          {open && (
            <motion.div
              ref={menuRef}
              id={menuId}
              className="glass-select-menu glass-multi-menu"
              role="listbox"
              aria-label={ariaLabel || placeholder}
              aria-multiselectable="true"
              style={style}
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
            >
              {allOptions.length ? allOptions.map((option, index) => {
                const checked = selectedSet.has(option.value);
                return (
                  <button
                    key={option.value}
                    ref={index === activeIndex ? activeOptionRef : undefined}
                    id={`${menuId}-option-${index}`}
                    type="button"
                    tabIndex={-1}
                    className={`glass-option${checked ? " selected" : ""}${index === activeIndex ? " active" : ""}`}
                    role="option"
                    aria-selected={checked}
                    onPointerMove={() => setActiveIndex(index)}
                    onClick={() => toggle(option.value)}
                  >
                    <span>{option.label}</span>
                    <i className={checked ? "multi-check checked" : "multi-check"}>{checked && <Check size={13} />}</i>
                  </button>
                );
              }) : (
                <div className="glass-option empty" role="option" aria-disabled="true">暂无可选岗位</div>
              )}
              {allOptionValues.length > 0 && (
                <button
                  ref={activeIndex === allOptions.length ? activeOptionRef : undefined}
                  id={`${menuId}-option-${allOptions.length}`}
                  type="button"
                  tabIndex={-1}
                  className={`glass-bulk-option${activeIndex === allOptions.length ? " active" : ""}`}
                  role="option"
                  aria-selected={allSelected}
                  onPointerMove={() => setActiveIndex(allOptions.length)}
                  onClick={toggleAll}
                >
                  {allSelected ? "取消全选" : "全选"}
                </button>
              )}
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
