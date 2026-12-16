import { CaretDown, CaretUp, Minus, Plus } from "@phosphor-icons/react";
import { forwardRef, type ComponentProps } from "react";

type NativeNumberInputProps = Omit<ComponentProps<"input">, "type" | "value" | "onChange">;

export type NumericInputProps = NativeNumberInputProps & {
  value: string | number;
  onValueChange: (value: string) => void;
  inputClassName?: string;
  stepperUnit?: string;
};

function decimalPlaces(value: string | number | undefined): number {
  const text = String(value ?? "");
  if (!text.includes(".")) return 0;
  return text.split(".")[1]?.length ?? 0;
}

export const NumericInput = forwardRef<HTMLInputElement, NumericInputProps>(function NumericInput(
  { value, onValueChange, stepperUnit, className = "", inputClassName = "", min, max, step = 1, disabled, readOnly, ...inputProps },
  ref,
) {
  const numericValue = Number(value);
  const minValue = min === undefined ? null : Number(min);
  const maxValue = max === undefined ? null : Number(max);
  const stepValue = step === "any" ? 1 : Number(step) || 1;
  const canStep = !disabled && !readOnly;
  const atMinimum = Number.isFinite(numericValue) && minValue !== null && numericValue <= minValue;
  const atMaximum = Number.isFinite(numericValue) && maxValue !== null && numericValue >= maxValue;
  const controlLabel = String(inputProps["aria-label"] || inputProps.name || "数字");

  const applyStep = (direction: -1 | 1) => {
    if (!canStep) return;
    const fallback = direction > 0
      ? (minValue ?? 0) - stepValue
      : (maxValue ?? minValue ?? 0) + stepValue;
    const base = Number.isFinite(numericValue) ? numericValue : fallback;
    let next = base + direction * stepValue;
    if (minValue !== null) next = Math.max(minValue, next);
    if (maxValue !== null) next = Math.min(maxValue, next);
    const precision = Math.max(decimalPlaces(step), decimalPlaces(min), decimalPlaces(max), decimalPlaces(value));
    onValueChange(String(Number(next.toFixed(Math.min(precision, 8)))));
  };

  return (
    <div className={["numeric-input", className].filter(Boolean).join(" ")}>
      <input
        {...inputProps}
        ref={ref}
        className={inputClassName}
        type="number"
        value={value}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        readOnly={readOnly}
        onChange={(event) => onValueChange(event.target.value)}
      />
      {stepperUnit && <span className="numeric-input-unit" aria-hidden>{stepperUnit}</span>}
      <span className="numeric-input-stepper" aria-hidden="false">
        <button type="button" tabIndex={-1} aria-label={`${controlLabel}增加`} title="增加" disabled={!canStep || atMaximum} onClick={() => applyStep(1)}>
          {stepperUnit ? <Plus size={16} weight="bold" /> : <CaretUp size={11} weight="bold" />}
        </button>
        <button type="button" tabIndex={-1} aria-label={`${controlLabel}减少`} title="减少" disabled={!canStep || atMinimum} onClick={() => applyStep(-1)}>
          {stepperUnit ? <Minus size={16} weight="bold" /> : <CaretDown size={11} weight="bold" />}
        </button>
      </span>
    </div>
  );
});
