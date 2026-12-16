import { booleanLabel, truthyCell } from "../../utils/rows";

export function BooleanSwitch({
  value,
  ariaLabel,
  disabled = false,
  title,
  labels,
  onChange,
}: {
  value: string;
  ariaLabel?: string;
  disabled?: boolean;
  title?: string;
  labels?: { on: string; off: string };
  onChange: (value: string) => void;
}) {
  const enabled = truthyCell(value);
  const label = labels ? enabled ? labels.on : labels.off : booleanLabel(value);
  return (
    <button
      type="button"
      className={enabled ? "switch-control on" : "switch-control"}
      aria-label={ariaLabel}
      aria-pressed={enabled}
      disabled={disabled}
      title={title}
      onClick={() => onChange(enabled ? "否" : "是")}
    >
      <i />
      <span>{label}</span>
    </button>
  );
}
