import { ArrowRight, Clock } from "@phosphor-icons/react";
import { useRef } from "react";

const day = 1440;
const ticks = [0, 3, 6, 9, 12, 15, 18, 21, 24];
const padded = (n: number) => String(n).padStart(2, "0");
const clockText = (minute: number) => `${padded(Math.floor(minute / 60) % 24)}:${padded(minute % 60)}`;
const percent = (minutes: number) => `${minutes * 100 / day}%`;

function minutes(value: string) {
  const [hour, minute] = value.split(":").map(Number);
  return hour * 60 + minute;
}

function TimeHandle({ label, value, change, start = false }: {
  start?: boolean;
  label: string;
  value: number;
  change: (time: string) => void;
}) {
  const dragging = useRef(false);
  return (
    <input type="range" min={start ? 0 : 1} max={start ? day - 1 : day} step={1} value={value}
      aria-label={label} aria-valuetext={clockText(value)}
      title={`${label} · ${clockText(value)}`}
      onPointerDown={() => { dragging.current = true; }}
      onPointerUp={() => { dragging.current = false; }}
      onPointerCancel={() => { dragging.current = false; }}
      onBlur={() => { dragging.current = false; }}
      onKeyDown={() => { dragging.current = false; }}
      onChange={(event) => {
        const minute = event.currentTarget.valueAsNumber;
        const snapped = dragging.current ? Math.round(minute / 15) * 15 : minute;
        // Only the end handle represents midnight at the right edge.
        const step = dragging.current ? 15 : 1;
        change(clockText(start ? Math.min(snapped, day - step) : Math.max(snapped, step)));
      }} />
  );
}

export function DutyTimeRange({ start, end, onStart, onEnd }: {
  start: string;
  end: string;
  onStart: (time: string) => void;
  onEnd: (time: string) => void;
}) {
  const a = minutes(start);
  const b = minutes(end);
  // The scheduling service treats equal endpoints as a full day.
  const tomorrow = b <= a;
  const duration = b - a + (tomorrow ? day : 0);
  const hours = Math.floor(duration / 60);
  const rest = duration % 60;
  const endHandle = b || day;
  const separate = Math.abs(a - endHandle) < 48;
  return (
    <div className="duty-time-range">
      <div className="duty-range-heading">
        <span className="duty-field-title">值班时段</span>
        <div className="duty-clock-pair">
          <Clock weight="duotone" size={18} aria-hidden />
          <input type="time" aria-label="开始时间" value={start} onChange={(e) => { if (e.target.value) onStart(e.target.value); }} />
          <ArrowRight size={15} aria-hidden />
          {tomorrow && <b>次日</b>}
          <input type="time" aria-label="结束时间" value={end} onChange={(e) => { if (e.target.value) onEnd(e.target.value); }} />
        </div>
        <span className="duty-range-duration">{hours ? `${hours} 小时` : ""}{rest ? ` ${rest} 分钟` : ""}</span>
      </div>
      <div className={`duty-time-axis${separate ? " is-close" : ""}`}>
        <div className="duty-time-track" aria-hidden>
          <i style={{ left: percent(a), right: tomorrow ? 0 : percent(day - b) }} />
          {tomorrow && b > 0 && <i style={{ left: 0, right: percent(day - b) }} />}
        </div>
        <TimeHandle start label="拖动开始时间" value={a} change={onStart} />
        <TimeHandle label="拖动结束时间" value={endHandle} change={onEnd} />
        <div className="duty-time-ticks" aria-hidden>{ticks.map((hour) => (
          <span key={hour} style={{ left: percent(hour * 60) }}>{padded(hour)}</span>
        ))}</div>
      </div>
    </div>
  );
}
