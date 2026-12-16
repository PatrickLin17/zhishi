import type { AnyRow, DutyRosterSlot } from "../../types";

/** A work shift window that can cover a duty slot. */
export type DutyShiftWindow = {
  id: number;
  name: string;
  start: string;
  end: string;
  isNight: boolean;
};

const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/;
const FALLBACK_START = "09:00";
const FALLBACK_END = "18:00";

const text = (value: unknown) => String(value ?? "").trim();
const clock = (value: unknown) => text(value).slice(0, 5);

function minutes(value: string) {
  const [hour, minute] = value.split(":").map(Number);
  return hour * 60 + minute;
}

function interval(start: string, end: string): [number, number] {
  const left = minutes(start);
  const right = minutes(end);
  return [left, right <= left ? right + 1440 : right];
}

/** Reads the real work shifts so a new duty plan starts from a window that exists. */
export function dutyWorkShifts(rows: AnyRow[]): DutyShiftWindow[] {
  const shifts: DutyShiftWindow[] = [];
  for (const row of rows) {
    if (row.is_work_shift === false || row.is_work_shift === 0 || text(row.is_work_shift) === "否") continue;
    const start = clock(row.start_time);
    const end = clock(row.end_time);
    if (!CLOCK.test(start) || !CLOCK.test(end)) continue;
    shifts.push({
      id: Number(row.id) || 0,
      name: text(row.name),
      start,
      end,
      isNight: row.is_night === true || row.is_night === 1 || text(row.is_night) === "是",
    });
  }
  return shifts.sort((left, right) => (
    left.start.localeCompare(right.start)
    || left.end.localeCompare(right.end)
    || left.id - right.id
  ));
}

/** Mirrors the duty service rule: a shift must fully cover the duty window. */
export function dutyWindowCovered(start: string, end: string, shift: DutyShiftWindow) {
  const [dutyStart, dutyEnd] = interval(start, end);
  const [shiftStart, shiftEnd] = interval(shift.start, shift.end);
  return shiftStart <= dutyStart && shiftEnd >= dutyEnd;
}

export function dutyWindowCoveredByAny(start: string, end: string, shifts: DutyShiftWindow[]) {
  return shifts.some((shift) => dutyWindowCovered(start, end, shift));
}

export function defaultDutyShift(shifts: DutyShiftWindow[]) {
  return shifts[0] ?? null;
}

export function defaultDutyWindow(shifts: DutyShiftWindow[]) {
  const shift = defaultDutyShift(shifts);
  return shift
    ? { start: shift.start, end: shift.end, shift }
    : { start: FALLBACK_START, end: FALLBACK_END, shift: null };
}

/** `08:00–16:00 早班时段`, used by defaults and actionable suggestions. */
export function dutyShiftLabel(shift: Pick<DutyShiftWindow, "name" | "start" | "end">) {
  return `${shift.start}–${shift.end}${shift.name ? ` ${shift.name}时段` : " 时段"}`;
}

/**
 * Picks the next real work shift when the current duty window has no candidates.
 * An invalid window (for example 09:00–18:00) starts from the earliest shift, and
 * repeated clicks rotate through the remaining shifts instead of bouncing between two.
 */
export function suggestDutyShift(start: string, end: string, shifts: DutyShiftWindow[]) {
  const unique: DutyShiftWindow[] = [];
  for (const shift of shifts) {
    if (!unique.some((item) => item.start === shift.start && item.end === shift.end)) unique.push(shift);
  }
  if (!unique.length) return null;
  const currentIndex = unique.findIndex((shift) => shift.start === start && shift.end === end);
  if (currentIndex < 0) return unique[0];
  if (unique.length === 1) return null;
  return unique[(currentIndex + 1) % unique.length];
}

/** Default slot: the earliest real shift window, all staffed positions, one person per day. */
export function defaultDutySlot(shifts: DutyShiftWindow[]): DutyRosterSlot {
  const window = defaultDutyWindow(shifts);
  return {
    task_group_name: window.shift?.isNight ? "夜间值班" : "日间值班",
    eligible_positions: [],
    window_start: window.start,
    window_end: window.end,
    role_name: "值班",
    max_people_per_cell: 1,
    name_separator: " / ",
    max_consecutive_days: 3,
  };
}
