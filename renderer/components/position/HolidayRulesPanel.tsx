import { CalendarBlank as CalendarDays, Info, Plus, Trash as Trash2 } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import { scheduler } from "../../api";
import type { LocalHoliday, StaffingPolicy } from "../../types";
import { failureMessage } from "../../utils/errors";
import { GlassDatePicker } from "../controls/GlassDatePicker";
import { GlassSelect } from "../controls/GlassSelect";
import { Panel } from "../layout/Panel";

const EMPTY_POLICY: StaffingPolicy = { holidays: [] };

export type HolidayRulesHandle = {
  validate: () => string;
  save: () => Promise<{ ok: boolean; message: string }>;
  discard: () => void;
};

function clonePolicy(policy: StaffingPolicy): StaffingPolicy {
  return { holidays: policy.holidays.map((holiday) => ({ ...holiday })) };
}

function comparablePolicy(policy: StaffingPolicy): StaffingPolicy {
  return {
    holidays: policy.holidays.filter((holiday) =>
      Boolean(holiday.holiday_date) || Boolean(holiday.holiday_name.trim()) || holiday.day_type !== "holiday" || holiday.staffing_mode !== "normal",
    ),
  };
}

function validatePolicy(policy: StaffingPolicy): string {
  const dates = new Set<string>();
  for (const holiday of policy.holidays) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(holiday.holiday_date)) return "请为每条日期规则填写有效日期。";
    if (!holiday.holiday_name.trim()) return "请为每条日期规则填写名称。";
    if (!["holiday", "makeup_workday"].includes(holiday.day_type)) return "日期类型无效，请重新选择。";
    if (!["minimum", "normal", "buffer"].includes(holiday.staffing_mode)) return "节假日人数倾向无效，请重新选择。";
    if (dates.has(holiday.holiday_date)) return "同一天只能保存一条日期规则。";
    dates.add(holiday.holiday_date);
  }
  return "";
}

export const HolidayRulesPanel = forwardRef<HolidayRulesHandle, { busy: boolean; active?: boolean; onDirtyChange: (dirty: boolean) => void }>(function HolidayRulesPanel({ busy, active = true, onDirtyChange }, ref) {
  const [policy, setPolicy] = useState<StaffingPolicy>(EMPTY_POLICY);
  const [baseline, setBaseline] = useState<StaffingPolicy>(EMPTY_POLICY);
  const [loadError, setLoadError] = useState("");
  const [feedback, setFeedback] = useState<{ tone: "error" | "success"; message: string } | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const helpRef = useRef<HTMLDivElement | null>(null);
  const helpTriggerRef = useRef<HTMLButtonElement | null>(null);
  const loadedRef = useRef(false);
  const dirtyRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const value = await scheduler.get<StaffingPolicy>("/staffing-policy");
      const next = clonePolicy(value || EMPTY_POLICY);
      setPolicy(next);
      setBaseline(clonePolicy(next));
      setLoadError("");
    } catch (error) {
      setLoadError(failureMessage("读取法定节假日", error));
    }
  }, []);

  // 离开再回来时重新读一次，避免设置备份恢复后这里还显示旧规则；有未保存修改时不动草稿。
  useEffect(() => {
    if (!active) return;
    if (loadedRef.current && dirtyRef.current) return;
    loadedRef.current = true;
    void load();
  }, [active, load]);

  const isDirty = JSON.stringify(policy) !== JSON.stringify(baseline);
  dirtyRef.current = isDirty;
  useEffect(() => { onDirtyChange(isDirty); }, [isDirty, onDirtyChange]);

  useEffect(() => {
    if (!helpOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setHelpOpen(false);
        helpTriggerRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [helpOpen]);

  const updateHoliday = useCallback((index: number, key: keyof LocalHoliday, value: string) => {
    setPolicy((current) => ({
      ...current,
      holidays: current.holidays.map((holiday, holidayIndex) => {
        if (holidayIndex !== index) return holiday;
        const next = { ...holiday, [key]: value } as LocalHoliday;
        return key === "day_type" && value === "makeup_workday" ? { ...next, staffing_mode: "normal" } : next;
      }),
    }));
    setFeedback(null);
  }, []);

  const applyHolidayDateRange = useCallback((index: number, start: string, end: string) => {
    if (!start || !end) {
      updateHoliday(index, "holiday_date", start);
      return;
    }
    const startDate = new Date(`${start}T00:00:00Z`);
    const endDate = new Date(`${end}T00:00:00Z`);
    const dates: string[] = [];
    for (let cursor = startDate; cursor <= endDate; cursor = new Date(cursor.getTime() + 86400000)) {
      dates.push(cursor.toISOString().slice(0, 10));
    }
    setPolicy((current) => {
      const existing = new Set(current.holidays.map((holiday, holidayIndex) => holidayIndex === index ? "" : holiday.holiday_date));
      const currentRow = current.holidays[index];
      const additions = dates.slice(1).filter((date) => !existing.has(date)).map((date) => ({ ...currentRow, holiday_date: date }));
      const next = current.holidays.map((holiday, holidayIndex) => holidayIndex === index ? { ...holiday, holiday_date: dates[0] } : holiday);
      return { ...current, holidays: [...next, ...additions] };
    });
    setFeedback(null);
  }, [updateHoliday]);

  const addHoliday = useCallback(() => {
    setPolicy((current) => ({
      ...current,
      holidays: [...current.holidays, { holiday_date: "", holiday_name: "", day_type: "holiday", staffing_mode: "normal" }],
    }));
    setFeedback(null);
  }, []);

  const removeHoliday = useCallback((index: number) => {
    setPolicy((current) => ({ ...current, holidays: current.holidays.filter((_, holidayIndex) => holidayIndex !== index) }));
    setFeedback(null);
  }, []);

  useImperativeHandle(ref, () => ({
    validate: () => validatePolicy(comparablePolicy(policy)),
    discard: () => {
      setPolicy(clonePolicy(baseline));
      setFeedback(null);
    },
    save: async () => {
      const toSave = comparablePolicy(policy);
      const error = validatePolicy(toSave);
      if (error) {
        setFeedback({ tone: "error", message: error });
        return { ok: false, message: error };
      }
      try {
        const saved = await scheduler.put<StaffingPolicy>("/staffing-policy", toSave);
        const next = clonePolicy(saved);
        setPolicy(next);
        setBaseline(clonePolicy(next));
        setFeedback({ tone: "success", message: `已保存 ${next.holidays.length} 条日期规则` });
        return { ok: true, message: "" };
      } catch (error) {
        const message = failureMessage("保存日期规则", error);
        setFeedback({ tone: "error", message });
        return { ok: false, message };
      }
    },
  }), [baseline, policy]);

  return (
    <Panel className="staffing-policy-panel holiday-rules-panel" title="节假日与调休" description="日期类型与当天人数倾向，保存后用于下一次排班。" icon={CalendarDays}>
      <div className="staffing-holiday-editor">
        <div className="staffing-policy-explanation holiday-rail-note">
          <div><strong>未登记日期按普通工作日处理</strong><span>法定节假日未排班记为节假日 OFF，不抵扣每周休息目标；调休工作日按普通工作日计算。</span></div>
          <div
            ref={helpRef}
            className="holiday-rule-help"
            onMouseEnter={() => setHelpOpen(true)}
            onMouseLeave={() => setHelpOpen(false)}
            onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setHelpOpen(false); }}
          >
            <button ref={helpTriggerRef} type="button" className="holiday-rule-help-trigger" aria-expanded={helpOpen} aria-controls="holiday-rule-help-popover" onFocus={() => setHelpOpen(true)} onClick={() => setHelpOpen((current) => !current)}><Info size={16} /><span>它和高级规则是什么关系？</span></button>
            <AnimatePresence>{helpOpen && <motion.div id="holiday-rule-help-popover" className="holiday-rule-help-popover" role="tooltip" initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}><strong>不是同层权重</strong><span>系统先按日期类型和人数倾向确定当天目标人数；请假、岗位资格、每天一班、最低/最高人数等保护仍优先；高级规则最后在可用人员之间优化休息、公平、个人需求和班次体验。</span><small>悬停或聚焦查看，按 Esc 关闭。</small></motion.div>}</AnimatePresence>
          </div>
        </div>
        <div className="staffing-holiday-heading">
          <div>
            <strong>日期规则{policy.holidays.length > 0 ? ` · ${policy.holidays.length} 条` : ""}</strong>
            {policy.holidays.length > 0 && <span>补班日无需选择人数倾向。</span>}
          </div>
          <button type="button" className="button secondary" onClick={addHoliday} disabled={busy} title="新增节假日或调休工作日"><Plus size={16} /><span>新增日期</span></button>
        </div>
        {loadError && <div className="staffing-holiday-empty" role="alert"><strong>日期规则暂时无法读取</strong><span>{loadError}</span></div>}
        {!loadError && (policy.holidays.length ? (
          <div className="staffing-holiday-list holiday-rail-list">
            <div className="staffing-holiday-head" aria-hidden="true"><span>日期</span><span>名称</span><span>日期类型</span><span>节假日人数</span><span /></div>
            {policy.holidays.map((holiday, index) => (
              <div className="staffing-holiday-row" key={`${holiday.holiday_date}-${index}`}>
                <div className="staffing-holiday-date"><span>日期</span><GlassDatePicker value={holiday.holiday_date} ariaLabel="节假日或调休工作日日期" disabled={busy} rangeSelection onRangeChange={(start, end) => applyHolidayDateRange(index, start, end)} onChange={(value) => updateHoliday(index, "holiday_date", value)} /></div>
                <label><span>名称</span><input value={holiday.holiday_name} disabled={busy} placeholder={holiday.day_type === "holiday" ? "例如：国庆节" : "例如：国庆调休补班"} onChange={(event) => updateHoliday(index, "holiday_name", event.target.value)} /></label>
                <label><span>日期类型</span><GlassSelect value={holiday.day_type} options={[{ value: "holiday", label: "法定节假日" }, { value: "makeup_workday", label: "调休工作日" }]} ariaLabel={`${holiday.holiday_name || "此日期"}的日期类型`} onChange={(value) => updateHoliday(index, "day_type", value)} disabled={busy} allowEmpty={false} /></label>
                <label><span>节假日人数</span><GlassSelect value={holiday.day_type === "makeup_workday" ? "normal" : holiday.staffing_mode} options={[{ value: "minimum", label: "尽量少排" }, { value: "normal", label: "按平时安排" }, { value: "buffer", label: "适当多排" }]} ariaLabel={`${holiday.holiday_name || "此日期"}的人数倾向`} onChange={(value) => updateHoliday(index, "staffing_mode", value)} disabled={busy || holiday.day_type === "makeup_workday"} allowEmpty={false} /></label>
                <button type="button" className="staffing-holiday-remove" onClick={() => removeHoliday(index)} disabled={busy} title={`删除${holiday.holiday_name || "此日期规则"}`} aria-label={`删除${holiday.holiday_name || "此日期规则"}`}><Trash2 size={16} /></button>
              </div>
            ))}
          </div>
        ) : (
          <div className="staffing-holiday-empty"><strong>尚未登记日期规则</strong><span>需要登记节假日或补班日时，点击「新增日期」添加一行。</span></div>
        ))}
      </div>
      <AnimatePresence initial={false}>
        {feedback && <motion.div key={feedback.message} className={feedback.tone === "error" ? "staffing-policy-result error" : "staffing-policy-result success"} role={feedback.tone === "error" ? "alert" : "status"} initial={{ opacity: 0, y: 5 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -3 }} transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}>{feedback.message}</motion.div>}
      </AnimatePresence>
    </Panel>
  );
});
