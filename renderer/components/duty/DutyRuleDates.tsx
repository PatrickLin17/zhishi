import { CalendarMinus, Check, Eraser, NotePencil, Plus, Trash } from "@phosphor-icons/react";
import { useLayoutEffect, useRef } from "react";
import type { AnyRow, DutyRosterDisplayOptions, DutyRosterPlan } from "../../types";
import { GlassDatePicker } from "../controls/GlassDatePicker";
import { GlassSelect } from "../controls/GlassSelect";

type Exclusions = DutyRosterPlan["exclusions"];
const colors = [
  ["#263D70", "靛蓝"], ["#6D4BC3", "紫罗兰"], ["#267A6A", "松绿"],
  ["#A85E16", "琥珀"], ["#B5475A", "玫红"],
] as const;

export function DutyExclusions({ employees, rows, onChange }: {
  employees: AnyRow[];
  rows: Exclusions;
  onChange: (rows: Exclusions) => void;
}) {
  const people = employees.filter((person) => person.status === "active");
  const options = people.map((person) => ({
    value: String(person.id), label: [person.name, person.employee_code].filter(Boolean).join(" · "),
  }));
  const list = useRef<HTMLDivElement>(null);
  const focusNew = useRef(false);
  useLayoutEffect(() => {
    if (!focusNew.current) return;
    list.current?.querySelector<HTMLButtonElement>(".duty-roster-exclusion:last-child .glass-select-trigger")?.focus();
    focusNew.current = false;
  }, [rows.length]);
  function add() {
    if (!people.length) return;
    focusNew.current = true;
    onChange([...rows, { employee_id: Number(people[0].id), employee_name: String(people[0].name), start_date: "", end_date: "", reason: "" }]);
  }
  return (
    <div className="duty-roster-exclusions" ref={list}>
      <div className="duty-exclusion-heading">
        <CalendarMinus size={24} weight="duotone" aria-hidden />
        <div>
          <strong>{rows.length ? `已设置 ${rows.length} 个排除区间` : "暂未排除人员"}</strong>
          <p>{people.length ? "指定人员在所选日期内不参与值班。只影响这个值班方案，不会改动人员班表和请假记录。" : "请先在人员管理中添加在职员工。"}</p>
        </div>
        {people.length > 0 && <button type="button" className="button" onClick={add}><Plus size={16} />添加排除人员</button>}
      </div>
      {rows.map((row, index) => {
        const update = (fields: Partial<Exclusions[number]>) => onChange(rows.map((item, i) => i === index ? { ...item, ...fields } : item));
        return (
          <div className="duty-roster-exclusion" key={row.id ?? `draft-${index}`}>
            <div className="duty-field">
              <span className="duty-field-title">不参与值班的人员</span>
              <GlassSelect ariaLabel={`区间 ${index + 1} 不参与值班的人员`} searchable searchPlaceholder="搜索姓名或工号"
                className="duty-roster-select" value={String(row.employee_id)} options={options} allowEmpty={false}
                onChange={(value) => update({ employee_id: Number(value), employee_name: String(people.find((p) => String(p.id) === value)?.name ?? "") })} />
            </div>
            <div className="duty-field">
              <span className="duty-field-title">开始日期</span>
              <GlassDatePicker ariaLabel={`区间 ${index + 1} 排除开始日期`} value={row.start_date} onChange={(start_date) => update({ start_date })} />
            </div>
            <div className="duty-field">
              <span className="duty-field-title">结束日期</span>
              <GlassDatePicker ariaLabel={`区间 ${index + 1} 排除结束日期`} value={row.end_date} onChange={(end_date) => update({ end_date })} />
            </div>
            <label className="duty-field">
              <span className="duty-field-title">排除原因</span>
              <span className="duty-text-control"><NotePencil size={17} aria-hidden />
                <input placeholder="选填" value={row.reason} onChange={(event) => update({ reason: event.target.value })} />
              </span>
            </label>
            <button type="button" className="duty-row-remove" aria-label={`移除排除区间 ${index + 1}`}
              onClick={() => onChange(rows.filter((_, i) => i !== index))}><Trash size={17} />移除</button>
          </div>
        );
      })}
    </div>
  );
}

export function DutyDateStyles({ dates, active, selectDate, value, formats, onChange }: {
  dates: string[];
  active: string;
  selectDate: (date: string) => void;
  value: DutyRosterDisplayOptions;
  formats: Array<{ value: DutyRosterDisplayOptions["date_format"]; label: string }>;
  onChange: (next: DutyRosterDisplayOptions) => void;
}) {
  const selected = value.date_colors[active];
  function paint(color: string) {
    if (!active || color === (selected || "")) return;
    const date_colors = { ...value.date_colors };
    if (color) date_colors[active] = color;
    else delete date_colors[active];
    onChange({ ...value, date_colors });
  }
  return (
    <section className="duty-roster-display-controls" aria-label="日期显示方式">
      <div className="duty-style-tools">
        <div className="duty-field">
          <span className="duty-field-title">日期显示</span>
          <GlassSelect ariaLabel="日期显示" className="duty-roster-select" value={value.date_format} options={formats}
            onChange={(format) => onChange({ ...value, date_format: format as DutyRosterDisplayOptions["date_format"] })} allowEmpty={false} />
        </div>
        {active && <div className="duty-field">
          <span className="duty-field-title">{active.slice(5)} 的列颜色</span>
          <div className="duty-roster-color-swatches" role="group" aria-label="选择日期列颜色">
            {colors.map(([color, label]) => (
              <button key={color} type="button" aria-pressed={selected === color} title={label}
                aria-label={`将 ${active} 标记为${label}`} onClick={() => paint(color)} style={{ backgroundColor: color }}>
                {selected === color && <Check size={17} weight="bold" />}
              </button>
            ))}
            <button type="button" title="清除日期列颜色" aria-label="清除日期列颜色" disabled={!selected} className="clear" onClick={() => paint("")}>
              <Eraser size={17} />
            </button>
          </div>
        </div>}
      </div>
      <div className="duty-roster-date-picker">
        <div className="duty-date-title"><strong>选择要标记的日期</strong>
          <span>已标记 {dates.filter((date) => value.date_colors[date]).length} 天</span>
        </div>
        <div className="duty-roster-date-list scroll-region">
          {dates.map((date) => {
            const color = value.date_colors[date];
            const label = colors.find(([hex]) => hex === color)?.[1];
            const weekday = "日一二三四五六"[new Date(`${date}T00:00:00`).getDay()];
            return <button key={date} type="button" className={active === date ? "active" : ""} aria-pressed={active === date}
              aria-label={`${date} 周${weekday}${color ? " · " + (label || "已标记") : ""}`} onClick={() => selectDate(date)}>
              <span>周{weekday}</span>{date.slice(5)}<i style={{ backgroundColor: color || "transparent" }} />
            </button>;
          })}
        </div>
        {!dates.length && <span>当前方案暂无可标记的日期。</span>}
      </div>
    </section>
  );
}
