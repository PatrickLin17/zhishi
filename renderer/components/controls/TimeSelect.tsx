import { GlassSelect } from "./GlassSelect";

const hourOptions = Array.from({ length: 24 }, (_, hour) => {
  const value = String(hour).padStart(2, "0");
  return { value, label: value };
});

const minuteOptions = Array.from({ length: 60 }, (_, minute) => {
  const value = String(minute).padStart(2, "0");
  return { value, label: value };
});

function normalizedParts(value: string): [string, string] {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  return match ? [match[1], match[2]] : ["00", "00"];
}

export function TimeSelect({
  value,
  ariaLabel,
  onChange,
  disabled = false,
  readOnly = false,
  pending = false,
  validationKey,
}: {
  value: string;
  ariaLabel: string;
  onChange?: (value: string) => void;
  disabled?: boolean;
  readOnly?: boolean;
  pending?: boolean;
  validationKey?: string;
}) {
  const [hour, minute] = normalizedParts(value);
  if (readOnly) {
    return <output className="time-select time-select-readonly" aria-label={ariaLabel} aria-busy={pending || undefined} data-position-validation={validationKey}>
      {pending ? <span style={{ gridColumn: "1 / -1" }}>计算中…</span> : <><span>{hour}</span><i>:</i><span>{minute}</span></>}
    </output>;
  }
  return <div className="time-select" role="group" aria-label={ariaLabel} data-position-validation={validationKey}>
    <GlassSelect
      className="time-select-part"
      value={hour}
      options={hourOptions}
      ariaLabel={`${ariaLabel}小时`}
      allowEmpty={false}
      disabled={disabled}
      onChange={(nextHour) => onChange?.(`${nextHour}:${minute}`)}
    />
    <span aria-hidden="true">:</span>
    <GlassSelect
      className="time-select-part"
      value={minute}
      options={minuteOptions}
      ariaLabel={`${ariaLabel}分钟`}
      allowEmpty={false}
      disabled={disabled}
      onChange={(nextMinute) => onChange?.(`${hour}:${nextMinute}`)}
    />
  </div>;
}
