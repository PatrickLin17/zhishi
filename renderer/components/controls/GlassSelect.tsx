import { optionsWithValues } from "../../utils/rows";
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Check, CaretDown as ChevronDown, MagnifyingGlass } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useFloatingMenu } from "../../hooks/useFloatingMenu";
import type { SelectOption } from "../../types";

export function GlassSelect({
  value,
  options,
  placeholder = "请选择",
  ariaLabel,
  onChange,
  disabled = false,
  className = "",
  allowEmpty = true,
  searchable = false,
  searchPlaceholder = "搜索选项",
}: {
  value: string;
  options: SelectOption[];
  placeholder?: string;
  ariaLabel?: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  className?: string;
  allowEmpty?: boolean;
  searchable?: boolean;
  searchPlaceholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [query, setQuery] = useState("");
  const menuId = useId();
  const activeOptionRef = useRef<HTMLButtonElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const blankOption = options.find((option) => option.value === "");
  const menuOptions = options.filter((option) => option.value !== "");
  const allOptions = optionsWithValues(menuOptions, value ? [value] : []);
  const current = allOptions.find((option) => option.value === value);
  const blankLabel = blankOption?.label || placeholder;
  const normalizedQuery = query.trim().toLocaleLowerCase("zh-CN");
  const filteredOptions = normalizedQuery
    ? allOptions.filter((option) => option.label.toLocaleLowerCase("zh-CN").includes(normalizedQuery) || option.value.toLocaleLowerCase("zh-CN").includes(normalizedQuery))
    : allOptions;
  const visibleOptions = allowEmpty && !normalizedQuery ? [{ value: "", label: blankLabel }, ...filteredOptions] : filteredOptions;
  const selectedIndex = Math.max(0, visibleOptions.findIndex((option) => option.value === value));
  const closeMenu = useCallback((restoreFocus = false) => {
    setOpen(false);
    setQuery("");
    if (restoreFocus) window.requestAnimationFrame(() => triggerRef.current?.focus({ preventScroll: true }));
  }, []);
  const { triggerRef, menuRef, style } = useFloatingMenu(open, () => closeMenu(false));

  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!open) return;
    setActiveIndex(selectedIndex);
    if (searchable) window.requestAnimationFrame(() => searchInputRef.current?.focus({ preventScroll: true }));
  }, [open, searchable, selectedIndex]);

  useEffect(() => {
    if (!open) return;
    activeOptionRef.current?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open]);

  function choose(index: number) {
    const option = visibleOptions[index];
    if (!option) return;
    onChange(option.value);
    closeMenu(true);
  }

  function moveActive(nextIndex: number, openMenu = true) {
    if (!visibleOptions.length) return;
    setActiveIndex(Math.max(0, Math.min(visibleOptions.length - 1, nextIndex)));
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
      moveActive(open ? activeIndex + 1 : selectedIndex + 1);
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      moveActive(open ? activeIndex - 1 : selectedIndex - 1);
      return;
    }
    if (event.key === "Home") {
      event.preventDefault();
      moveActive(0);
      return;
    }
    if (event.key === "End") {
      event.preventDefault();
      moveActive(visibleOptions.length - 1);
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (open) choose(activeIndex);
      else {
        moveActive(selectedIndex);
        setOpen(true);
      }
    }
  }

  function handleSearchKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const nextIndex = event.key === "ArrowDown" ? Math.min(visibleOptions.length - 1, activeIndex + 1) : Math.max(0, activeIndex - 1);
      setActiveIndex(nextIndex);
      window.requestAnimationFrame(() => activeOptionRef.current?.focus({ preventScroll: true }));
      return;
    }
    if (event.key === "Enter" && visibleOptions.length) {
      event.preventDefault();
      choose(activeIndex);
    }
  }

  return (
    <div className={`glass-select ${className}`}>
      <button
        ref={triggerRef}
        type="button"
        className="glass-select-trigger"
        aria-label={ariaLabel || placeholder}
        aria-haspopup="listbox"
        aria-controls={open ? menuId : undefined}
        aria-activedescendant={open ? `${menuId}-option-${activeIndex}` : undefined}
        aria-expanded={open}
        disabled={disabled}
        onClick={() => {
          if (open) closeMenu(false);
          else {
            setActiveIndex(selectedIndex);
            setOpen(true);
          }
        }}
        onKeyDown={handleKeyDown}
      >
        <span className={current ? "" : "placeholder"}>{current?.label || blankLabel}</span>
        <ChevronDown size={15} />
      </button>
      {createPortal(
        <AnimatePresence>
          {open && (
            <motion.div
              ref={menuRef}
              className="glass-select-menu"
              style={style}
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
            >
              {searchable && (
                <label className="glass-select-search">
                  <MagnifyingGlass size={14} aria-hidden="true" />
                  <input
                    ref={searchInputRef}
                    type="search"
                    value={query}
                    placeholder={searchPlaceholder}
                    aria-label={searchPlaceholder}
                    onChange={(event) => {
                      setQuery(event.target.value);
                      setActiveIndex(0);
                    }}
                    onKeyDown={handleSearchKeyDown}
                  />
                </label>
              )}
              <div id={menuId} className="glass-select-options" role="listbox" aria-label={ariaLabel || placeholder}>
              {visibleOptions.length ? visibleOptions.map((option, index) => {
                const optionClass = [
                  "glass-option",
                  option.value === value ? "selected" : "",
                  index === activeIndex ? "active" : "",
                ].filter(Boolean).join(" ");
                return (
                  <button
                    key={option.value || "__empty"}
                    ref={index === activeIndex ? activeOptionRef : undefined}
                    id={`${menuId}-option-${index}`}
                    type="button"
                    tabIndex={-1}
                    className={optionClass}
                    role="option"
                    aria-selected={option.value === value}
                    onPointerMove={() => setActiveIndex(index)}
                    onClick={() => choose(index)}
                  >
                    <span>{option.label}</span>
                    {option.value === value && <Check size={14} />}
                  </button>
                );
              }) : <div className="glass-option empty" role="option" aria-disabled="true">没有匹配的员工</div>}
              </div>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
