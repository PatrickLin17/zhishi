import { CaretDown, Check, CheckCircle, IdentificationBadge, MoonStars, Plus, Sun, SunHorizon, Tag, TextAa, Trash } from "@phosphor-icons/react";
import { AnimatePresence, motion, useIsPresent } from "motion/react";
import { useLayoutEffect, useRef } from "react";
import type { AnyRow, DutyRosterSlot } from "../../types";
import { NumericInput } from "../controls/NumericInput";
import { DutyTimeRange } from "./DutyTimeRange";

type SlotFieldChange = <K extends keyof DutyRosterSlot>(key: K, value: DutyRosterSlot[K]) => void;

function DutyRosterSlotEditor({
  slot,
  index,
  positions,
  canRemove,
  onChange,
  onRemove,
}: {
  slot: DutyRosterSlot;
  index: number;
  positions: AnyRow[];
  canRemove: boolean;
  onChange: SlotFieldChange;
  onRemove: () => void;
}) {
  const present = useIsPresent();
  const positionNames = [...new Set([...positions.map((p) => String(p.position_name || "")), ...slot.eligible_positions].filter(Boolean))];
  const all = !slot.eligible_positions.length;
  return (
    <motion.section inert={!present} aria-label={`编辑值班职能 ${index + 1}`}
      className="duty-slot-form"
      initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -3 }}
      transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
    >
      <label className="duty-field duty-field-name">
        <span className="duty-field-title">值班职能</span>
        <span className="duty-text-control">
          <Tag size={17} aria-hidden />
          <input className="duty-slot-name" value={slot.task_group_name} placeholder="如 值班长" onChange={(event) => onChange("task_group_name", event.target.value)} />
        </span>
      </label>
      <DutyTimeRange start={slot.window_start} end={slot.window_end}
        onStart={(time) => onChange("window_start", time)} onEnd={(time) => onChange("window_end", time)} />
      <div className="duty-field duty-field-days">
        <span className="duty-field-title">每天人数</span>
        <NumericInput stepperUnit="人" min="1" value={slot.max_people_per_cell} aria-label={`值班职能 ${index + 1} 每天人数`}
          onValueChange={(value) => onChange("max_people_per_cell", Number(value) || 1)} />
      </div>
      <div className="duty-field duty-field-consecutive">
        <span className="duty-field-title">最多连续天数</span>
        <NumericInput stepperUnit={slot.max_consecutive_days ? "天" : "天 · 不限"} min="0" value={slot.max_consecutive_days}
          aria-label={`值班职能 ${index + 1} 最多连续值班天数`} title="设为 0 时不限制连续天数；到达上限的人员会在后续日期被跳过"
          onValueChange={(value) => onChange("max_consecutive_days", Number(value) || 0)} />
      </div>
      <div className="duty-slot-scope">
        <div className="duty-job-group" role="group" aria-label="参与岗位">
          <span className="duty-field-title">参与岗位</span>
          <button type="button" aria-pressed={all} onClick={() => { if (!all) onChange("eligible_positions", []); }}>
            {all && <Check size={14} weight="bold" />}全部岗位
          </button>
          {positionNames.map((name) => {
            const selected = slot.eligible_positions.includes(name);
            return (
              <button type="button" key={name} aria-pressed={selected} onClick={() => onChange("eligible_positions",
                selected ? slot.eligible_positions.filter((item) => item !== name) : [...slot.eligible_positions, name])}>
                {selected && <Check size={14} weight="bold" />}{name}
              </button>
            );
          })}
        </div>
        {canRemove && <button type="button" className="duty-row-remove" onClick={onRemove} aria-label={`移除值班职能 ${index + 1}`}>
          <Trash size={16} />移除职能
        </button>}
      </div>
      <details className="duty-slot-more">
        <summary><CaretDown size={14} aria-hidden />更多设置<small>值班身份、姓名分隔符</small></summary>
        <div className="duty-slot-more-fields">
          <label className="duty-field">
            <span className="duty-field-title">值班身份</span>
            <span className="duty-text-control">
              <IdentificationBadge size={18} aria-hidden />
              <input value={slot.role_name} placeholder="如 值班长" onChange={(event) => onChange("role_name", event.target.value)} />
            </span>
          </label>
          <label className="duty-field">
            <span className="duty-field-title">姓名分隔符</span>
            <span className="duty-text-control">
              <TextAa size={18} aria-hidden />
              <input value={slot.name_separator} onChange={(event) => onChange("name_separator", event.target.value)} />
            </span>
            <small className="duty-field-hint">同一格安排多人时，姓名之间显示这个符号。</small>
          </label>
        </div>
      </details>
    </motion.section>
  );
}

function PeriodIcon({ start }: { start: string }) {
  const hour = Number(start.slice(0, 2));
  const period = hour < 5 || hour >= 19 ? "night" : hour < 11 ? "morning" : hour < 16 ? "day" : "evening";
  const Glyph = period === "night" ? MoonStars : period === "day" ? Sun : SunHorizon;
  return <span className={`duty-period-icon is-${period}`} aria-hidden><Glyph weight="duotone" size={20} /></span>;
}

export function DutyRosterSlots({ slots, positions, index, setIndex, onChange, createSlot }: {
  index: number;
  setIndex: (index: number) => void;
  slots: DutyRosterSlot[];
  positions: AnyRow[];
  onChange: (slots: DutyRosterSlot[]) => void;
  createSlot: () => DutyRosterSlot;
}) {
  const active = Math.min(index, slots.length - 1);
  const editorRef = useRef<HTMLDivElement>(null);
  const focusNew = useRef(false);
  useLayoutEffect(() => {
    if (focusNew.current) {
      const input = editorRef.current?.querySelector<HTMLInputElement>(".duty-slot-form:not([inert]) .duty-slot-name");
      const list = editorRef.current?.previousElementSibling?.querySelector(".duty-slot-list");
      if (list) {
        list.scrollTop = list.scrollHeight;
        list.scrollLeft = list.scrollWidth;
      }
      input?.focus();
      input?.select();
      focusNew.current = false;
    }
  }, [slots.length]);
  const updateSlot: SlotFieldChange = (key, value) => {
    onChange(slots.map((slot, i) => i === active ? { ...slot, [key]: value } : slot));
  };
  return (
    <div className="duty-slot-editor">
      <div className="duty-slot-rail">
        <div className="duty-rail-heading">
          <strong>值班职能</strong>
          <button type="button" aria-label="添加值班职能" title="添加值班职能" onClick={() => {
            focusNew.current = true;
            setIndex(slots.length);
            onChange([...slots, createSlot()]);
          }}><Plus size={15} weight="bold" />添加</button>
        </div>
        <div className="duty-slot-list scroll-region" role="group" aria-label="选择要编辑的值班职能">
          {slots.map((slot, i) => (
            <button type="button" key={slot.id ? `slot-${slot.id}` : `new-${i}`} aria-pressed={i === active} onClick={() => setIndex(i)}>
              <PeriodIcon start={slot.window_start} />
              <span className="duty-row-label">
                <strong>{slot.task_group_name || `值班职能 ${i + 1}`}</strong>
                <small>{slot.window_start} – {slot.window_end} · {slot.max_people_per_cell} 人</small>
              </span>
              {active === i && <CheckCircle size={17} weight="fill" aria-hidden />}
            </button>
          ))}
        </div>
      </div>
      <div ref={editorRef} className="duty-slot-detail">
        <AnimatePresence initial={false}>
          <DutyRosterSlotEditor key={active} slot={slots[active]} index={active} positions={positions}
            canRemove={slots.length > 1} onChange={updateSlot} onRemove={() => {
              setIndex(Math.min(active, slots.length - 2));
              onChange(slots.filter((_, i) => i !== active));
            }} />
        </AnimatePresence>
      </div>
    </div>
  );
}
