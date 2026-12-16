import { ArrowLeft, ArrowRight, BookOpen, CaretRight, Check, MagnifyingGlass, X, type Icon } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import { OVERLAY_PANEL_TRANSITION } from "../../motion";
import { PAGE_KEYS, pageName, type ViewKey } from "../../pageRegistry";
import { isVisibleGuideTarget, matchesTask, pageSteps, tasks, tourFor, TOUR_KEY, type GuideStep } from "./workspaceGuide";

type HelpMode = "intro" | "page" | "find";
type Close = (destination?: ViewKey) => void;
type Navigate = (view: ViewKey) => boolean | void;

type GuideBounds = { x: number; y: number; spot: { x: number; y: number; width: number; height: number } | null };

const CARD_MARGIN = 16;
const TARGET_GAP = 22;

function clamp(value: number, minimum: number, maximum: number) {
  return Math.min(maximum, Math.max(minimum, value));
}

function centerBounds(card: HTMLElement): GuideBounds {
  const width = card.offsetWidth || 380;
  const height = card.offsetHeight || 380;
  return {
    x: Math.max(CARD_MARGIN, (window.innerWidth - width) / 2),
    y: Math.max(CARD_MARGIN, (window.innerHeight - height) / 2 - 12),
    spot: null,
  };
}

function guideBounds(target: HTMLElement, card: HTMLElement): GuideBounds {
  const width = window.innerWidth;
  const height = window.innerHeight;
  const rect = target.getBoundingClientRect();
  const cardWidth = card.offsetWidth || 380;
  const cardHeight = card.offsetHeight || 320;
  const sidebar = document.querySelector<HTMLElement>(".sidebar")?.getBoundingClientRect();
  const inSidebar = Boolean(sidebar && rect.left >= sidebar.left - 4 && rect.right <= sidebar.right + 4);
  let x = CARD_MARGIN;
  let y = CARD_MARGIN;

  if (inSidebar && sidebar) {
    x = sidebar.right + 24;
    y = rect.top - 14;
  } else {
    const spaceBelow = height - rect.bottom - CARD_MARGIN;
    const spaceAbove = rect.top - CARD_MARGIN;
    const spaceRight = width - rect.right - CARD_MARGIN;
    const spaceLeft = rect.left - CARD_MARGIN;
    const wideTarget = rect.width > width * 0.52;
    if (wideTarget) {
      x = clamp(rect.right - cardWidth - 12, CARD_MARGIN, width - cardWidth - CARD_MARGIN);
      y = spaceBelow >= cardHeight + 14
        ? rect.bottom + 14
        : spaceAbove >= cardHeight + 14
          ? rect.top - cardHeight - 14
          : height - cardHeight - CARD_MARGIN;
    } else if (spaceBelow >= cardHeight + TARGET_GAP) {
      x = clamp(rect.left + rect.width / 2 - cardWidth / 2, CARD_MARGIN, width - cardWidth - CARD_MARGIN);
      y = rect.bottom + TARGET_GAP;
    } else if (spaceRight >= cardWidth + TARGET_GAP) {
      x = rect.right + TARGET_GAP;
      y = clamp(rect.top + rect.height / 2 - cardHeight / 2, CARD_MARGIN, height - cardHeight - CARD_MARGIN);
    } else if (spaceLeft >= cardWidth + TARGET_GAP) {
      x = rect.left - TARGET_GAP - cardWidth;
      y = clamp(rect.top + rect.height / 2 - cardHeight / 2, CARD_MARGIN, height - cardHeight - CARD_MARGIN);
    } else if (spaceAbove >= cardHeight + TARGET_GAP) {
      x = clamp(rect.left + rect.width / 2 - cardWidth / 2, CARD_MARGIN, width - cardWidth - CARD_MARGIN);
      y = rect.top - TARGET_GAP - cardHeight;
    } else {
      x = clamp(rect.left, CARD_MARGIN, width - cardWidth - CARD_MARGIN);
      y = Math.max(CARD_MARGIN, height - cardHeight - CARD_MARGIN);
    }
  }

  x = clamp(x, CARD_MARGIN, Math.max(CARD_MARGIN, width - cardWidth - CARD_MARGIN));
  y = clamp(y, CARD_MARGIN, Math.max(CARD_MARGIN, height - cardHeight - CARD_MARGIN));
  return {
    x,
    y,
    spot: { x: rect.left - 6, y: rect.top - 6, width: rect.width + 12, height: rect.height + 12 },
  };
}

function findGuideTarget(targets: string[], view: ViewKey): HTMLElement | null {
  const scope = document.querySelector<HTMLElement>(`[data-view="${view}"]:not([inert])`);
  for (const selector of targets) {
    for (const element of scope?.querySelectorAll<HTMLElement>(selector) || []) {
      if (isVisibleGuideTarget(element)) return element;
    }
    // A few tutorial anchors live in the shell (e.g. the cycle navigator).
    for (const element of document.querySelectorAll<HTMLElement>(selector)) {
      if (isVisibleGuideTarget(element)) return element;
    }
  }
  return null;
}

function HelpDialog({ children, label, close }: { children: ReactNode; label: string; close: Close }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (!node.open) node.showModal();
    return () => {
      if (node.open) node.close();
    };
  }, []);
  useDialogFocus(dialog, { onDismiss: () => close(), restoreFocus: true });
  return (
    <dialog
      ref={dialog}
      aria-label={label}
      className="workspace-help"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      {children}
    </dialog>
  );
}

function TaskFinder({ active, close, icons }: { active: ViewKey; close: Close; icons: Record<ViewKey, Icon> }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const matches = PAGE_KEYS.filter((view) => matchesTask(view, query));
  const selected = matches[index];
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!index) list.current?.scrollTo(0, 0);
    else list.current?.children[index]?.scrollIntoView({ block: "nearest" });
  }, [index, query]);
  return (
    <div className="finder-backdrop" onClick={(event) => { if (event.target === event.currentTarget) close(); }}>
      <motion.section
        className="task-finder"
        initial={{ opacity: 0, y: -12, scale: 0.985 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: -10, scale: 0.985 }}
        transition={OVERLAY_PANEL_TRANSITION}
      >
        <div className="finder-input">
          <MagnifyingGlass size={21} aria-hidden />
          <input
            role="combobox"
            aria-label="查找功能"
            aria-expanded="true"
            aria-controls="task-results"
            aria-autocomplete="list"
            aria-activedescendant={selected && `task-${selected}`}
            data-dialog-initial-focus
            placeholder="按页面或任务查找，如「导入需求」「补休」「值班」"
            value={query}
            onChange={(event) => { setIndex(0); setQuery(event.target.value); }}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing || !matches.length) return;
              if (event.key === "Enter") {
                event.preventDefault();
                close(selected);
              } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
                event.preventDefault();
                setIndex((value) => (value + (event.key === "ArrowUp" ? -1 : 1) + matches.length) % matches.length);
              }
            }}
          />
          <button className="icon-only-button" type="button" aria-label="关闭查找" onClick={() => close()}><X size={17} /></button>
        </div>
        <div id="task-results" role="listbox" aria-label="可前往的页面" className="finder-list" ref={list}>
          {matches.map((view, itemIndex) => {
            const PageIcon = icons[view];
            return (
              <div
                role="option"
                aria-selected={selected === view}
                key={view}
                id={`task-${view}`}
                onPointerMove={() => setIndex(itemIndex)}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => close(view)}
              >
                <PageIcon size={19} aria-hidden />
                <strong>{pageName(view)}</strong>
                <span>{tasks[view]}</span>
                {view === active ? <small>当前页</small> : <CaretRight size={15} aria-hidden />}
              </div>
            );
          })}
        </div>
        {!matches.length && <p role="status">没有匹配的功能，试试「导入需求」「岗位」「导出」。</p>}
        <footer>上下键选择 · 回车前往 · Esc 关闭</footer>
      </motion.section>
    </div>
  );
}

function FocusGuide({
  initial,
  active,
  hasCycles,
  navigate,
  close,
}: {
  initial: "intro" | "page";
  active: ViewKey;
  hasCycles: boolean;
  navigate: Navigate;
  close: Close;
}) {
  const introSteps = useMemo(() => tourFor(hasCycles), [hasCycles]);
  const [localSteps, setLocalSteps] = useState<GuideStep[]>(() => initial === "page" ? pageSteps(active) : []);
  const [local, setLocal] = useState(initial === "page");
  const [index, setIndex] = useState(0);
  const usingLocal = local && localSteps.length > 0;
  const steps = usingLocal ? localSteps : introSteps;
  const safeIndex = Math.min(index, Math.max(0, steps.length - 1));
  const step = steps[safeIndex];
  const isWelcome = step?.kind === "welcome";
  const isLast = safeIndex === steps.length - 1;
  const headingId = useId();
  const card = useRef<HTMLElement>(null);
  const [bounds, setBounds] = useState<GuideBounds | null>(null);
  const targetView = step?.view;

  useEffect(() => {
    setIndex((current) => Math.min(current, Math.max(0, steps.length - 1)));
  }, [steps.length]);

  const goToStep = useCallback((nextIndex: number) => {
    if (nextIndex < 0 || nextIndex >= steps.length) return;
    const nextStep = steps[nextIndex];
    if (!usingLocal && nextStep.view && nextStep.view !== active) {
      const moved = navigate(nextStep.view);
      if (moved === false) return;
    }
    setIndex(nextIndex);
  }, [active, navigate, steps, usingLocal]);

  const closeGuide = useCallback(() => close(), [close]);
  const next = useCallback(() => {
    if (isLast) closeGuide();
    else goToStep(safeIndex + 1);
  }, [closeGuide, goToStep, isLast, safeIndex]);
  const previous = useCallback(() => {
    if (safeIndex > 0) goToStep(safeIndex - 1);
  }, [goToStep, safeIndex]);

  const toggleMode = useCallback(() => {
    if (usingLocal) {
      setLocal(false);
      setIndex(0);
      return;
    }
    const currentSteps = pageSteps(active);
    if (!currentSteps.length) return;
    setLocalSteps(currentSteps);
    setLocal(true);
    setIndex(0);
  }, [active, usingLocal]);

  useLayoutEffect(() => {
    const panel = card.current;
    if (!panel) return undefined;
    let cancelled = false;
    let timer: number | null = null;
    let resizeObserver: ResizeObserver | null = null;
    let mutationObserver: MutationObserver | null = null;
    let observedTarget: HTMLElement | null = null;
    let scrolledTarget: HTMLElement | null = null;
    let frame = 0;
    const settleTimers: number[] = [];
    const startedAt = performance.now();
    const scope = document.querySelector<HTMLElement>(`[data-view="${active}"]:not([inert])`);
    const page = scope?.querySelector<HTMLElement>(".page") || null;

    const measure = () => {
      if (cancelled) return;
      if (isWelcome) {
        setBounds(centerBounds(panel));
        return;
      }
      if (targetView && active !== targetView) return;
      const target = findGuideTarget(step?.targets || [], active);
      if (!target) {
        if (performance.now() - startedAt > 900) setBounds(centerBounds(panel));
        if (performance.now() - startedAt < 4200) timer = window.setTimeout(measure, 120);
        return;
      }
      if (target !== scrolledTarget) {
        scrolledTarget = target;
        const rect = target.getBoundingClientRect();
        const outside = rect.top < 80 || rect.bottom > window.innerHeight - 24 || rect.left < 8 || rect.right > window.innerWidth - 8;
        if (outside) {
          target.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" as ScrollBehavior });
          frame = window.requestAnimationFrame(measure);
          return;
        }
      }
      setBounds(guideBounds(target, panel));
      // Data loading can re-order header actions after the target first appears.
      // Keep re-measuring briefly so the spotlight follows the settled position.
      if (performance.now() - startedAt < 4200) {
        if (timer !== null) window.clearTimeout(timer);
        timer = window.setTimeout(measure, 140);
      }
      if (target !== observedTarget) {
        resizeObserver?.disconnect();
        resizeObserver = new ResizeObserver(scheduleMeasure);
        resizeObserver.observe(target);
        resizeObserver.observe(panel);
        if (page) resizeObserver.observe(page);
        // Header actions and loaded data can move the target without changing its size.
        // Observe the page subtree during the first seconds so the spotlight follows it.
        mutationObserver?.disconnect();
        if (scope) {
          mutationObserver = new MutationObserver(scheduleMeasure);
          mutationObserver.observe(scope, { childList: true, subtree: true, characterData: true });
          settleTimers.push(window.setTimeout(() => mutationObserver?.disconnect(), 6000));
        }
        [320, 700, 1200, 2000, 3200].forEach((delay) => settleTimers.push(window.setTimeout(scheduleMeasure, delay)));
        observedTarget = target;
      }
    };
    function scheduleMeasure() {
      if (cancelled || frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        measure();
      });
    }
    frame = window.requestAnimationFrame(measure);
    const animationEnd = () => scheduleMeasure();
    page?.addEventListener("animationend", animationEnd);
    scope?.addEventListener("animationend", animationEnd);
    [320, 900, 1600].forEach((delay) => settleTimers.push(window.setTimeout(scheduleMeasure, delay)));
    window.addEventListener("resize", scheduleMeasure);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      settleTimers.forEach((settleTimer) => window.clearTimeout(settleTimer));
      window.cancelAnimationFrame(frame);
      resizeObserver?.disconnect();
      mutationObserver?.disconnect();
      page?.removeEventListener("animationend", animationEnd);
      scope?.removeEventListener("animationend", animationEnd);
      window.removeEventListener("resize", scheduleMeasure);
    };
  }, [active, isWelcome, step, targetView]);

  if (!step) return null;
  const showSpot = Boolean(bounds?.spot && !isWelcome && (!targetView || active === targetView));
  const hasPageGuide = usingLocal || pageSteps(active).length > 0;
  const stepLocation = step.view && !isWelcome ? pageName(step.view) : "";
  const roadmap = hasCycles
    ? ["准备需求", "生成班表", "检查与确认", "值班与交付"]
    : ["配置岗位", "准备人员", "创建周期", "生成班表"];

  return (
    <div
      className={showSpot ? "focus-guide" : "focus-guide unfocused"}
      onKeyDown={(event) => {
        if (event.key === "ArrowRight" && !event.repeat) {
          event.preventDefault();
          next();
        } else if (event.key === "ArrowLeft" && !event.repeat) {
          event.preventDefault();
          previous();
        }
      }}
    >
      <AnimatePresence>
        {showSpot && bounds?.spot && (
          <motion.div
            key="guide-spot"
            aria-hidden="true"
            className="guide-spot"
            initial={{ opacity: 0, ...bounds.spot }}
            animate={{ opacity: 1, ...bounds.spot }}
            exit={{ opacity: 0 }}
            transition={OVERLAY_PANEL_TRANSITION}
          />
        )}
      </AnimatePresence>
      <motion.section
        ref={card}
        className={isWelcome ? "guide-anchor is-welcome" : "guide-anchor"}
        aria-labelledby={headingId}
        initial={{ opacity: 0, x: 0, y: 0 }}
        animate={{ opacity: bounds ? 1 : 0, x: bounds?.x ?? 0, y: bounds?.y ?? 0 }}
        transition={OVERLAY_PANEL_TRANSITION}
      >
        <div className={isWelcome ? "guide-card is-welcome" : "guide-card"}>
          <header className="guide-head">
            <span className="guide-brand"><BookOpen size={18} weight="duotone" aria-hidden="true" />织时 · 使用教程</span>
            {stepLocation && <span className="guide-location">{stepLocation}</span>}
            <span className="guide-count">{safeIndex + 1} / {steps.length}</span>
            <button type="button" className="icon-only-button guide-close" title="关闭教程 (Esc)" aria-label="关闭教程" onClick={() => closeGuide()}><X size={16} /></button>
          </header>
          <div className="guide-progress" aria-hidden="true">
            {steps.map((item, i) => <i key={`${item.title}-${i}`} className={i <= safeIndex ? "filled" : ""} />)}
          </div>
          <div className="guide-copy" aria-live="polite" aria-atomic="true">
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={`${usingLocal ? "local" : "intro"}-${safeIndex}-${step.title}`}
                initial={{ opacity: 0, y: 7 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -5 }}
                transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
              >
                {isWelcome ? (
                  <div className="guide-welcome">
                    <span className="guide-welcome-mark"><BookOpen size={24} weight="duotone" aria-hidden="true" /></span>
                    <span className="guide-eyebrow">首次使用导览 · 约 1 分钟</span>
                    <h2 id={headingId}>{step.title}</h2>
                    <p>{step.detail}</p>
                    <ol className="guide-roadmap" aria-label="导览路线">
                      {roadmap.map((item, itemIndex) => (
                        <li key={item}><span>{itemIndex + 1}</span><strong>{item}</strong></li>
                      ))}
                    </ol>
                    <p className="guide-welcome-note">使用左右方向键切换步骤，Esc 随时退出；稍后可在左下角「使用教程」重看。</p>
                  </div>
                ) : (
                  <>
                    <h2 id={headingId}>{step.title}</h2>
                    <p>{step.detail}</p>
                  </>
                )}
              </motion.div>
            </AnimatePresence>
          </div>
          <div className="guide-links">
            {isWelcome && <span className="guide-hint">真实页面 · 聚焦关键操作 · 不提交任何业务操作</span>}
            {!isWelcome && usingLocal && step.view && step.view !== active && (
              <button type="button" onClick={() => close(step.view)}>前往{pageName(step.view)}<ArrowRight size={14} aria-hidden="true" /></button>
            )}
            {hasPageGuide && (
              <button type="button" onClick={toggleMode}>{usingLocal ? (hasCycles ? "完整入门" : "入门导览") : "本页用法"}</button>
            )}
          </div>
          <footer>
            <button type="button" className="button quiet" onClick={() => closeGuide()}>{isWelcome ? "直接进入" : usingLocal ? "关闭本页用法" : "跳过教程"}</button>
            {steps.length > 1 && (
              <button type="button" className="button" disabled={safeIndex === 0} onClick={previous}>
                <ArrowLeft size={14} aria-hidden="true" />上一步
              </button>
            )}
            <button type="button" className="button primary" data-dialog-initial-focus onClick={next}>
              {isWelcome ? "开始导览" : isLast ? "完成" : "下一步"}
              {!isLast && <ArrowRight size={14} aria-hidden="true" />}
              {isLast && <Check size={14} aria-hidden="true" />}
            </button>
          </footer>
        </div>
      </motion.section>
    </div>
  );
}

export function WorkspaceHelp({
  active,
  ready,
  hasCycles,
  navigate,
  icons,
}: {
  active: ViewKey;
  ready: boolean;
  hasCycles: boolean;
  navigate: Navigate;
  icons: Record<ViewKey, Icon>;
}) {
  const [mode, setMode] = useState<HelpMode | null>(null);
  const pending = useRef<ViewKey | undefined>(undefined);
  const checked = useRef(false);

  useEffect(() => {
    if (!ready || checked.current) return;
    checked.current = true;
    if (active !== "overview" || mode) return;
    try {
      if (!localStorage.getItem(TOUR_KEY)) setMode("intro");
    } catch { /* With storage unavailable, keep the manual guide accessible. */ }
  }, [active, mode, ready]);

  useEffect(() => {
    if (!ready || mode) return undefined;
    const find = (event: KeyboardEvent) => {
      if (!event.ctrlKey || event.altKey || event.shiftKey || event.key.toLowerCase() !== "k" || event.defaultPrevented || event.isComposing) return;
      if (document.querySelector('dialog[open], [aria-modal="true"], .busy-overlay, [aria-expanded="true"][aria-haspopup="listbox"]')) return;
      event.preventDefault();
      setMode("find");
    };
    window.addEventListener("keydown", find);
    return () => window.removeEventListener("keydown", find);
  }, [mode, ready]);

  const close: Close = useCallback((destination) => {
    pending.current = destination;
    if (mode !== "find") {
      try { localStorage.setItem(TOUR_KEY, "seen"); } catch { /* Local preference is optional. */ }
    }
    setMode(null);
  }, [mode]);

  return (
    <div className="workspace-tools">
      <button type="button" className="nav-item" onClick={() => setMode("find")} aria-keyshortcuts="Control+k" disabled={!ready}>
        <span className="nav-item-content"><MagnifyingGlass size={17} /><span>查找功能</span></span><kbd>Ctrl K</kbd>
      </button>
      <button type="button" className="nav-item" onClick={() => setMode(active === "overview" ? "intro" : "page")} disabled={!ready}>
        <span className="nav-item-content"><BookOpen size={17} /><span>使用教程</span></span>
      </button>
      {createPortal(
        <AnimatePresence onExitComplete={() => {
          const destination = pending.current;
          pending.current = undefined;
          if (destination) navigate(destination);
        }}>
          {mode && (
            <HelpDialog label={mode === "find" ? "查找功能" : "使用教程"} close={close}>
              {mode === "find" ? (
                <TaskFinder active={active} icons={icons} close={close} />
              ) : (
                <FocusGuide initial={mode} active={active} hasCycles={hasCycles} navigate={navigate} close={close} />
              )}
            </HelpDialog>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </div>
  );
}
