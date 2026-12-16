import { Warning as AlertTriangle, ArrowCounterClockwise, ArrowRight, CaretDown, ListChecks, Sparkle, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { type ReactNode, useRef } from "react";

export type ScheduleReviewSection = "candidates" | "history" | "check";

export function ScheduleReviewWorkspace({ activeSection, onSectionChange, attention, candidateSummary, historySummary, checkSummary, sectionTitles, visibleSections, candidates, history, check }: {
  activeSection: ScheduleReviewSection | null;
  onSectionChange: (section: ScheduleReviewSection | null) => void;
  attention?: { title: string; detail: string; action: string; onAction: () => void } | null;
  candidateSummary: string;
  historySummary: string;
  checkSummary: string;
  sectionTitles?: Partial<Record<ScheduleReviewSection, string>>;
  visibleSections?: ScheduleReviewSection[];
  candidates: ReactNode;
  history: ReactNode;
  check: ReactNode;
}) {
  const triggers = useRef<Partial<Record<ScheduleReviewSection, HTMLButtonElement | null>>>({});
  const allSections = [
    { id: "check" as const, label: "本版本检查", summary: checkSummary, icon: ListChecks, content: check },
    { id: "candidates" as const, label: "候选方案", summary: candidateSummary, icon: Sparkle, content: candidates },
    { id: "history" as const, label: "历史版本", summary: historySummary, icon: ArrowCounterClockwise, content: history },
  ];
  const sections = visibleSections ? allSections.filter((section) => visibleSections.includes(section.id)) : allSections;
  const selected = sections.find((section) => section.id === activeSection);

  function closeSection() {
    if (activeSection) triggers.current[activeSection]?.focus({ preventScroll: true });
    onSectionChange(null);
  }

  return (
    <section className="schedule-review-workspace" aria-label="班表复核与版本">
      <div className="schedule-review-navigation" aria-label="复核与版本">
        <div className="schedule-review-actions">
          <span className="schedule-review-label">复核与版本</span>
          {sections.map(({ id, label, summary, icon: Icon }) => (
            <button
              key={id}
              ref={(node) => { triggers.current[id] = node; }}
              id={`schedule-review-trigger-${id}`}
              type="button"
              className={activeSection === id ? "schedule-review-trigger is-active" : "schedule-review-trigger"}
              aria-expanded={activeSection === id}
              aria-controls={`schedule-review-panel-${id}`}
              title={sectionTitles?.[id] || `${label}：${summary}`}
              onClick={() => onSectionChange(activeSection === id ? null : id)}
            >
              <Icon size={15} aria-hidden="true" />
              <span><strong>{label}</strong><small>{summary}</small></span>
              <CaretDown size={12} aria-hidden="true" />
            </button>
          ))}
        </div>
        {attention && (
          <button type="button" className="schedule-review-attention" title={attention.detail} onClick={attention.onAction}>
            <AlertTriangle size={15} aria-hidden="true" />
            <span><strong>{attention.title}</strong><small className="sr-only">{attention.detail}</small></span>
            <span className="schedule-review-attention-action">{attention.action}<ArrowRight size={13} aria-hidden="true" /></span>
          </button>
        )}
      </div>
      <AnimatePresence initial={false} mode="wait">
        {selected && (
          <motion.div
            key={selected.id}
            id={`schedule-review-panel-${selected.id}`}
            className={`schedule-review-body section-${selected.id}`}
            role="region"
            aria-labelledby={`schedule-review-trigger-${selected.id}`}
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="schedule-review-heading"><strong>{selected.label}</strong><button type="button" className="mini-link-button" onClick={closeSection}><X size={14} aria-hidden="true" />收起</button></div>
            {selected.content}
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}
