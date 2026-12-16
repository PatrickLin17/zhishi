import { CalendarCheck, CaretLeft, CaretRight } from "@phosphor-icons/react";
import { useContext, useMemo } from "react";
import { DateFormatContext } from "../../contexts";
import type { Cycle, SelectOption } from "../../types";
import { formatDate } from "../../utils/date";
import { addDateDays, currentCycleWeekStart, isoDate, scheduleWeekEnd } from "../../utils/schedulePage";
import { GlassSelect } from "../controls/GlassSelect";

export function ScheduleWeekPicker({ cycle, weekStart, busy, onChange }: {
  cycle: Cycle;
  weekStart: string;
  busy: boolean;
  onChange: (start: string) => void;
}) {
  const format = useContext(DateFormatContext);
  const { start_date: start, end_date: end } = cycle;
  const weeks = useMemo(() => {
    const options: SelectOption[] = [];
    for (let day = start; day && day <= end; day = addDateDays(day, 7)) {
      const last = scheduleWeekEnd(day, end);
      const range = day === last ? formatDate(day, format) : `${formatDate(day, format)} 至 ${formatDate(last, format)}`;
      options.push({ value: day, label: `第 ${options.length + 1} 周 · ${range}` });
      if (last === end) break;
    }
    return options;
  }, [end, format, start]);
  const today = isoDate(new Date());
  const thisWeek = currentCycleWeekStart(cycle);
  const previous = weekStart && addDateDays(weekStart, -7);
  const next = weekStart && addDateDays(weekStart, 7);
  return (
    <div className="schedule-week-navigation" aria-label="选择班表周">
      <div className="schedule-matrix-heading"><span>排班明细</span></div>
      {weeks.length > 1 && <>
        <button type="button" className="icon-button" aria-label="上一周" title="上一周" disabled={busy || !previous || previous < start} onClick={() => onChange(previous)}>
          <CaretLeft size={16} />
        </button>
        <GlassSelect className="schedule-week-picker" ariaLabel="跳到指定周" value={weekStart} options={weeks} onChange={onChange} disabled={busy} allowEmpty={false} />
        <button type="button" className="icon-button" aria-label="下一周" title="下一周" disabled={busy || !next || next > end} onClick={() => onChange(next)}>
          <CaretRight size={16} />
        </button>
        {today >= start && today <= end && <button type="button" className="button" disabled={busy || weekStart === thisWeek} onClick={() => onChange(thisWeek)}>
          <CalendarCheck size={15} />回到本周
        </button>}
      </>}
    </div>
  );
}
