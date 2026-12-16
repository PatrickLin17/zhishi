import { CalendarBlank as CalendarDays, CaretLeft as ChevronLeft, CaretRight as ChevronRight, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { dateParts } from "../../utils/date";
import { useFloatingMenu } from "../../hooks/useFloatingMenu";
import { NumericInput } from "./NumericInput";

type CalendarDate = { year: number; month: number; day: number };

const weekdayLabels = ["日", "一", "二", "三", "四", "五", "六"];
const monthLabels = ["1 月", "2 月", "3 月", "4 月", "5 月", "6 月", "7 月", "8 月", "9 月", "10 月", "11 月", "12 月"];
const MIN_CALENDAR_YEAR = 1000;
const MAX_CALENDAR_YEAR = 9999;

function localToday(): CalendarDate {
  const today = new Date();
  return { year: today.getFullYear(), month: today.getMonth(), day: today.getDate() };
}

function toCalendarDate(value: string): CalendarDate | null {
  const parts = dateParts(value);
  return parts ? { year: parts.year, month: parts.month - 1, day: parts.day } : null;
}

function toDateValue(date: CalendarDate): string {
  return `${date.year}-${String(date.month + 1).padStart(2, "0")}-${String(date.day).padStart(2, "0")}`;
}

function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
}

function addDays(date: CalendarDate, amount: number): CalendarDate {
  const next = new Date(Date.UTC(date.year, date.month, date.day + amount));
  return { year: next.getUTCFullYear(), month: next.getUTCMonth(), day: next.getUTCDate() };
}

function addMonths(date: CalendarDate, amount: number): CalendarDate {
  const nextMonth = new Date(Date.UTC(date.year, date.month + amount, 1));
  const year = nextMonth.getUTCFullYear();
  const month = nextMonth.getUTCMonth();
  return { year, month, day: Math.min(date.day, daysInMonth(year, month)) };
}

function weekdayText(date: CalendarDate): string {
  return weekdayLabels[new Date(Date.UTC(date.year, date.month, date.day)).getUTCDay()];
}

function isCalendarYear(year: number): boolean {
  return Number.isInteger(year) && year >= MIN_CALENDAR_YEAR && year <= MAX_CALENDAR_YEAR;
}

export function GlassDatePicker({
  value,
  ariaLabel,
  onChange,
  disabled = false,
  rangeSelection = false,
  onRangeChange,
  rangeValue,
}: {
  value: string;
  ariaLabel: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  rangeSelection?: boolean;
  onRangeChange?: (start: string, end: string) => void;
  rangeValue?: { start: string; end: string };
}) {
  const [open, setOpen] = useState(false);
  const selectedDate = useMemo(() => toCalendarDate(rangeValue?.start || value), [rangeValue?.start, value]);
  const [viewDate, setViewDate] = useState<CalendarDate>(() => selectedDate ?? localToday());
  const [activeDate, setActiveDate] = useState<CalendarDate>(() => selectedDate ?? localToday());
  const [pickerView, setPickerView] = useState<"days" | "months">("days");
  const [rangeMode, setRangeMode] = useState(false);
  const [rangeAnchor, setRangeAnchor] = useState<CalendarDate | null>(null);
  const [yearInput, setYearInput] = useState(() => String(viewDate.year));
  const activeDayRef = useRef<HTMLButtonElement | null>(null);
  const yearInputRef = useRef<HTMLInputElement | null>(null);
  const restoreFocusTimerRef = useRef<number | null>(null);
  const menuId = useId();
  const cancelFocusRestore = useCallback(() => {
    if (restoreFocusTimerRef.current === null) return;
    window.clearTimeout(restoreFocusTimerRef.current);
    restoreFocusTimerRef.current = null;
  }, []);
  const close = useCallback((restoreFocus = false) => {
    cancelFocusRestore();
    setOpen(false);
    setPickerView("days");
    if (restoreFocus) {
      restoreFocusTimerRef.current = window.setTimeout(() => {
        restoreFocusTimerRef.current = null;
        triggerRef.current?.focus({ preventScroll: true });
      }, 200);
    }
  }, [cancelFocusRestore]);
  const requestClose = useCallback(() => close(false), [close]);
  const { triggerRef, menuRef, style } = useFloatingMenu(open, requestClose);

  const setActiveCalendarDate = useCallback((next: CalendarDate) => {
    setActiveDate(next);
    setViewDate({ year: next.year, month: next.month, day: 1 });
  }, []);

  const setCalendarView = useCallback((year: number, month: number) => {
    setViewDate({ year, month, day: 1 });
    setActiveDate((current) => ({ year, month, day: Math.min(current.day, daysInMonth(year, month)) }));
  }, []);

  const openCalendar = useCallback(() => {
    cancelFocusRestore();
    const next = selectedDate ?? localToday();
    setActiveCalendarDate(next);
    setYearInput(String(next.year));
    setPickerView("days");
    setRangeMode(rangeSelection);
    setRangeAnchor(null);
    setOpen(true);
  }, [cancelFocusRestore, selectedDate, setActiveCalendarDate]);

  useEffect(() => cancelFocusRestore, [cancelFocusRestore]);

  useEffect(() => {
    if (!open || pickerView !== "days") return;
    const frame = window.requestAnimationFrame(() => activeDayRef.current?.focus({ preventScroll: true }));
    return () => window.cancelAnimationFrame(frame);
  }, [activeDate.day, activeDate.month, activeDate.year, open, pickerView]);

  useEffect(() => {
    if (!open || pickerView !== "months") return;
    const frame = window.requestAnimationFrame(() => yearInputRef.current?.focus({ preventScroll: true }));
    return () => window.cancelAnimationFrame(frame);
  }, [open, pickerView]);

  useEffect(() => {
    if (disabled) close(false);
  }, [close, disabled]);

  const cells = useMemo(() => {
    const firstWeekday = new Date(Date.UTC(viewDate.year, viewDate.month, 1)).getUTCDay();
    const result: Array<CalendarDate | null> = Array.from({ length: firstWeekday }, () => null);
    for (let day = 1; day <= daysInMonth(viewDate.year, viewDate.month); day += 1) {
      result.push({ year: viewDate.year, month: viewDate.month, day });
    }
    while (result.length % 7) result.push(null);
    return result;
  }, [viewDate.month, viewDate.year]);

  function chooseDate(date: CalendarDate) {
    if (rangeSelection && rangeMode && onRangeChange) {
      if (!rangeAnchor) {
        setRangeAnchor(date);
        setActiveCalendarDate(date);
        return;
      }
      const anchorValue = toDateValue(rangeAnchor);
      const dateValue = toDateValue(date);
      const startValue = anchorValue <= dateValue ? anchorValue : dateValue;
      const endValue = anchorValue <= dateValue ? dateValue : anchorValue;
      onRangeChange(startValue, endValue);
      setRangeAnchor(null);
      close(true);
      return;
    }
    onChange(toDateValue(date));
    close(true);
  }

  function moveMonth(amount: number) {
    setActiveCalendarDate(addMonths(activeDate, amount));
  }

  function applyYearInput() {
    const nextYear = Number(yearInput);
    if (isCalendarYear(nextYear)) {
      setCalendarView(nextYear, viewDate.month);
      setYearInput(String(nextYear));
      return;
    }
    setYearInput(String(viewDate.year));
  }

  function chooseMonth(month: number) {
    const typedYear = Number(yearInput);
    const year = isCalendarYear(typedYear) ? typedYear : viewDate.year;
    setYearInput(String(year));
    setCalendarView(year, month);
    setPickerView("days");
  }

  function returnToToday() {
    const today = localToday();
    setYearInput(String(today.year));
    setActiveCalendarDate(today);
    setPickerView("days");
  }

  function handleDayKeyDown(event: KeyboardEvent<HTMLButtonElement>, date: CalendarDate) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close(true);
      return;
    }
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      setActiveCalendarDate(addDays(date, -1));
      return;
    }
    if (event.key === "ArrowRight") {
      event.preventDefault();
      setActiveCalendarDate(addDays(date, 1));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveCalendarDate(addDays(date, -7));
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveCalendarDate(addDays(date, 7));
      return;
    }
    if (event.key === "Home") {
      event.preventDefault();
      setActiveCalendarDate({ ...date, day: 1 });
      return;
    }
    if (event.key === "End") {
      event.preventDefault();
      setActiveCalendarDate({ ...date, day: daysInMonth(date.year, date.month) });
      return;
    }
    if (event.key === "PageUp") {
      event.preventDefault();
      moveMonth(event.shiftKey ? -12 : -1);
      return;
    }
    if (event.key === "PageDown") {
      event.preventDefault();
      moveMonth(event.shiftKey ? 12 : 1);
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      chooseDate(date);
    }
  }

  function handleCalendarKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.defaultPrevented) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close(true);
    }
  }

  const selectedValue = selectedDate ? toDateValue(selectedDate) : "";
  const displayValue = rangeValue?.start && rangeValue.end
    ? `${rangeValue.start} 至 ${rangeValue.end}`
    : selectedValue;
  const todayValue = toDateValue(localToday());

  return (
    <div className="glass-date-picker">
      <button
        ref={triggerRef}
        type="button"
        className="glass-date-picker-trigger"
        aria-label={ariaLabel}
        aria-haspopup="dialog"
        aria-controls={open ? menuId : undefined}
        aria-expanded={open}
        disabled={disabled}
        onClick={() => {
          if (open) close(false);
          else openCalendar();
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape" && open) {
            event.preventDefault();
            event.stopPropagation();
            close(true);
          } else if (event.key === "Enter" || event.key === " " || event.key === "ArrowDown") {
            event.preventDefault();
            if (!open) openCalendar();
          }
        }}
      >
        <span className={displayValue ? "" : "placeholder"}>{displayValue || "选择日期"}</span>
        <motion.span
          className="glass-date-picker-icon"
          animate={{ rotate: open ? 180 : 0 }}
          transition={{ type: "spring", stiffness: 210, damping: 18, mass: 0.82 }}
        >
          <CalendarDays size={15} />
        </motion.span>
      </button>
      {(selectedValue || (rangeValue?.start && rangeValue.end)) && (
        <button
          type="button"
          className="glass-date-picker-clear"
          aria-label={`清空${ariaLabel}`}
          title={`清空${ariaLabel}`}
          disabled={disabled}
          onClick={() => {
            if (rangeSelection && onRangeChange) onRangeChange("", "");
            else onChange("");
            close(false);
          }}
        >
          <X size={13} />
        </button>
      )}
      {createPortal(
        <AnimatePresence>
          {open && (
            <motion.div
              ref={menuRef}
              id={menuId}
              className="glass-date-picker-menu"
              role="dialog"
              aria-label={`${ariaLabel}日历`}
              style={style}
              onKeyDown={handleCalendarKeyDown}
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
            >
              {pickerView === "days" ? (
                <>
                  <div className="glass-date-picker-heading">
                    <button type="button" className="glass-date-picker-nav" aria-label="上一个月" onClick={() => moveMonth(-1)}><ChevronLeft size={16} /></button>
                    <button
                      type="button"
                      className="glass-date-picker-title"
                      aria-label={`选择年份和月份，当前为 ${viewDate.year} 年 ${viewDate.month + 1} 月`}
                      aria-expanded="false"
                      onClick={() => {
                        setYearInput(String(viewDate.year));
                        setPickerView("months");
                      }}
                    >
                      <strong aria-live="polite">{viewDate.year} 年 {viewDate.month + 1} 月</strong>
                    </button>
                    <button type="button" className="glass-date-picker-nav" aria-label="下一个月" onClick={() => moveMonth(1)}><ChevronRight size={16} /></button>
                  </div>
                  <div className="glass-date-picker-weekdays" aria-hidden="true">
                    {weekdayLabels.map((label) => <span key={label}>{label}</span>)}
                  </div>
                  <div className="glass-date-picker-days" role="grid" aria-label={`${viewDate.year} 年 ${viewDate.month + 1} 月`}>
                    {cells.map((date, index) => {
                      if (!date) return <span key={`blank-${index}`} aria-hidden="true" />;
                      const dateValue = toDateValue(date);
                      const rangeStart = rangeValue?.start || selectedValue;
                      const rangeEnd = rangeValue?.end || rangeStart;
                      const isSelected = dateValue === rangeStart || dateValue === rangeEnd;
                      const isInRange = Boolean(rangeValue?.start && rangeValue?.end && dateValue >= rangeStart && dateValue <= rangeEnd);
                      const isToday = dateValue === todayValue;
                      const isActive = date.year === activeDate.year && date.month === activeDate.month && date.day === activeDate.day;
                      return (
                        <button
                          key={dateValue}
                          ref={isActive ? activeDayRef : undefined}
                          type="button"
                          role="gridcell"
                          tabIndex={isActive ? 0 : -1}
                          className={["glass-date-picker-day", isSelected ? "selected" : "", isInRange ? "in-range" : "", isToday ? "today" : ""].filter(Boolean).join(" ")}
                          aria-label={`${date.year} 年 ${date.month + 1} 月 ${date.day} 日，星期${weekdayText(date)}${isSelected ? "，已选中" : ""}`}
                          aria-selected={isSelected}
                          onClick={() => chooseDate(date)}
                          onKeyDown={(event) => handleDayKeyDown(event, date)}
                        >
                          {date.day}
                        </button>
                      );
                    })}
                  </div>
                  {rangeSelection && <button type="button" className="glass-date-picker-range-toggle" onClick={() => { setRangeMode((current) => !current); setRangeAnchor(null); }}>{rangeMode ? "切换为单日选择" : "选择起始日和截止日"}</button>}
                  <div className="glass-date-picker-help">{rangeMode ? (rangeAnchor ? "请再选择截止日" : "请先选择起始日") : "方向键选择日期，Enter 确认，Esc 关闭"}</div>
                </>
              ) : (
                <div className="glass-date-picker-jump" aria-label="选择年份和月份">
                  <div className="glass-date-picker-year-control">
                    <span>年份</span>
                    <NumericInput
                        className="glass-date-picker-year-stepper"
                        ref={yearInputRef}
                        min={MIN_CALENDAR_YEAR}
                        max={MAX_CALENDAR_YEAR}
                        step="1"
                        value={yearInput}
                        aria-label="年份"
                        onValueChange={(nextValue) => {
                          setYearInput(nextValue);
                          const nextYear = Number(nextValue);
                          if (isCalendarYear(nextYear)) setCalendarView(nextYear, viewDate.month);
                        }}
                        onBlur={applyYearInput}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            applyYearInput();
                          }
                        }}
                    />
                    <button type="button" className="glass-date-picker-today" onClick={returnToToday}>回到今天</button>
                  </div>
                  <div className="glass-date-picker-months" role="group" aria-label={`${viewDate.year} 年月份`}>
                    {monthLabels.map((label, month) => (
                      <button
                        key={label}
                        type="button"
                        className={month === viewDate.month ? "active" : ""}
                        aria-pressed={month === viewDate.month}
                        onClick={() => chooseMonth(month)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
