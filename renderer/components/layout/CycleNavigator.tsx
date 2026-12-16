import {
  ArrowRight,
  CalendarBlank,
  CaretDown,
  CaretLeft,
  CaretRight,
  Check,
  MagnifyingGlass,
  Plus,
  X,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useCurrentCycle } from "../../contexts";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_PANEL_TRANSITION } from "../../motion";
import type { Cycle } from "../../types";
import { weekdayLabel } from "../../utils/date";

function cycleDays(cycle: Cycle): number {
  const start = new Date(`${cycle.start_date}T00:00:00Z`).getTime();
  const end = new Date(`${cycle.end_date}T00:00:00Z`).getTime();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return 0;
  return Math.round((end - start) / 86400000) + 1;
}

function matchesCycle(cycle: Cycle, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [cycle.name, cycle.start_date, cycle.end_date, String(cycle.id), cycle.start_date.slice(0, 4)]
    .join(" ")
    .toLowerCase()
    .includes(needle);
}

function CycleDialog({
  cycles,
  currentCycleId,
  onSelect,
  onManage,
  onClose,
}: {
  cycles: Cycle[];
  currentCycleId: number | null;
  onSelect: (cycleId: number) => void;
  onManage: () => void;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const titleId = "cycle-dialog-title";
  const filtered = useMemo(() => [...cycles]
    .sort((left, right) => right.start_date.localeCompare(left.start_date) || right.id - left.id)
    .filter((cycle) => matchesCycle(cycle, query)), [cycles, query]);
  const groups = useMemo(() => {
    const map = new Map<string, Cycle[]>();
    filtered.forEach((cycle) => {
      const year = cycle.start_date.slice(0, 4) || "未标日期";
      map.set(year, [...(map.get(year) || []), cycle]);
    });
    return [...map.entries()];
  }, [filtered]);
  const close = () => onClose();

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
    };
  }, []);
  useDialogFocus(dialogRef, { onDismiss: close, restoreFocus: true });

  return (
    <dialog
      ref={dialogRef}
      className="cycle-dialog"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <motion.div
        className="cycle-dialog-layer"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={OVERLAY_BACKDROP_TRANSITION}
        onClick={(event) => {
          if (event.target === event.currentTarget) close();
        }}
      >
        <motion.section
          className="cycle-dialog-panel"
          initial={{ opacity: 0, y: -10, scale: 0.985 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -8, scale: 0.985 }}
          transition={OVERLAY_PANEL_TRANSITION}
          aria-label="全部排班周期"
        >
          <header className="cycle-dialog-head">
            <span className="cycle-dialog-mark"><CalendarBlank size={20} weight="duotone" aria-hidden="true" /></span>
            <div>
              <h2 id={titleId}>排班周期</h2>
              <p>共 {cycles.length} 期 · 按开始日期排序，当前周期已标出</p>
            </div>
            <button type="button" className="icon-only-button cycle-dialog-close" aria-label="关闭周期列表" title="关闭 (Esc)" onClick={close}>
              <X size={17} />
            </button>
          </header>
          <div className="cycle-dialog-search">
            <MagnifyingGlass size={18} aria-hidden="true" />
            <input
              data-dialog-initial-focus
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.nativeEvent.isComposing) return;
                if (event.key === "Enter" && filtered.length) {
                  event.preventDefault();
                  onSelect(filtered[0].id);
                }
              }}
              placeholder="搜索周期名称、年份或日期，如 2026-07 或 7月"
              aria-label="搜索排班周期"
            />
            {query && <button type="button" className="icon-only-button" aria-label="清空搜索" title="清空搜索" onClick={() => setQuery("")}><X size={15} /></button>}
          </div>
          <div className="cycle-dialog-body" role="listbox" aria-label="排班周期列表">
            {groups.length ? groups.map(([year, rows]) => (
              <section key={year} className="cycle-dialog-group" aria-label={`${year} 年`}>
                <h3>{year} 年 <small>{rows.length} 期</small></h3>
                {rows.map((cycle) => {
                  const current = cycle.id === currentCycleId;
                  const days = cycleDays(cycle);
                  return (
                    <button
                      type="button"
                      key={cycle.id}
                      role="option"
                      aria-selected={current}
                      className={current ? "cycle-dialog-row is-current" : "cycle-dialog-row"}
                      onClick={() => onSelect(cycle.id)}
                    >
                      <span className="cycle-dialog-row-date">
                        <strong>{cycle.start_date}</strong>
                        <span>至</span>
                        <strong>{cycle.end_date}</strong>
                      </span>
                      <span className="cycle-dialog-row-name">
                        <strong title={cycle.name}>{cycle.name}</strong>
                        <small>{days ? `${days} 天` : "日期待核对"} · {weekdayLabel(cycle.start_date)}开始</small>
                      </span>
                      {current ? <span className="cycle-dialog-row-current"><Check size={14} />当前周期</span> : <ArrowRight size={16} aria-hidden="true" />}
                    </button>
                  );
                })}
              </section>
            )) : (
              <div className="cycle-dialog-empty" role="status">
                <MagnifyingGlass size={22} aria-hidden="true" />
                <strong>没有匹配的周期</strong>
                <span>试试换一个名称、年份或日期片段。</span>
                <button type="button" className="button quiet" onClick={() => setQuery("")}>清空搜索</button>
              </div>
            )}
          </div>
          <footer className="cycle-dialog-foot">
            <span>可用顶部左侧按钮逐期切换；上一期/下一期按开始日期排列。</span>
            <div>
              <button type="button" className="button" onClick={onManage}><Plus size={15} />管理周期</button>
            </div>
          </footer>
        </motion.section>
      </motion.div>
    </dialog>
  );
}

export function CycleNavigator({ onManage }: { onManage: () => void }) {
  const { cycles, currentCycle, currentCycleId, requestCycleChange } = useCurrentCycle();
  const [open, setOpen] = useState(false);
  const [dialogMounted, setDialogMounted] = useState(false);
  const sorted = useMemo(() => [...cycles].sort((left, right) => left.start_date.localeCompare(right.start_date) || left.id - right.id), [cycles]);
  const currentIndex = sorted.findIndex((cycle) => cycle.id === currentCycleId);
  const previous = currentIndex > 0 ? sorted[currentIndex - 1] : null;
  const next = currentIndex >= 0 && currentIndex < sorted.length - 1 ? sorted[currentIndex + 1] : null;
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (open) setDialogMounted(true);
  }, [open]);

  const select = (cycleId: number) => {
    if (!requestCycleChange(cycleId)) return;
    setOpen(false);
  };
  const switchBy = (cycle: Cycle | null) => {
    if (!cycle) return;
    requestCycleChange(cycle.id);
  };
  const manage = () => {
    setOpen(false);
    onManage();
  };

  return (
    <div className="cycle-navigator" aria-label="周期导航">
      <div className="cycle-navigator-stepper">
        <button
          type="button"
          className="cycle-arrow"
          aria-label={previous ? `上一期：${previous.name}` : "已经是第一期"}
          title={previous ? `上一期：${previous.name}` : "已经是第一期"}
          disabled={!previous}
          onClick={() => switchBy(previous)}
        >
          <CaretLeft size={17} />
        </button>
        <button
          ref={triggerRef}
          type="button"
          className={open ? "cycle-current is-open" : "cycle-current"}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-label={currentCycle ? `当前周期 ${currentCycle.name}，点击查看全部 ${cycles.length} 期` : "选择排班周期"}
          onClick={() => setOpen(true)}
        >
          <span className="cycle-current-mark"><CalendarBlank size={18} weight="duotone" aria-hidden="true" /></span>
          <span className="cycle-current-copy">
            <small>{currentCycle ? `当前周期 · 共 ${cycles.length} 期` : `共 ${cycles.length} 期`}</small>
            <strong title={currentCycle?.name}>{currentCycle?.name || "选择排班周期"}</strong>
          </span>
          {currentCycle && <span className="cycle-current-range">{currentCycle.start_date} 至 {currentCycle.end_date}</span>}
          <CaretDown size={15} className="cycle-current-caret" aria-hidden="true" />
        </button>
        <button
          type="button"
          className="cycle-arrow"
          aria-label={next ? `下一期：${next.name}` : "已经是最后一期"}
          title={next ? `下一期：${next.name}` : "已经是最后一期"}
          disabled={!next}
          onClick={() => switchBy(next)}
        >
          <CaretRight size={17} />
        </button>
      </div>
      {createPortal(
        <AnimatePresence onExitComplete={() => setDialogMounted(false)}>
          {open && dialogMounted && (
            <CycleDialog
              cycles={cycles}
              currentCycleId={currentCycleId}
              onSelect={select}
              onManage={manage}
              onClose={() => setOpen(false)}
            />
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
