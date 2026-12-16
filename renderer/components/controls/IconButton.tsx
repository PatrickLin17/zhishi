import type { Icon as PhosphorIcon } from "@phosphor-icons/react";
import type { Ref } from "react";

export function IconButton({
  icon: Icon,
  label,
  onClick,
  disabled,
  disabledReason,
  primary,
  variant,
  spinning,
  title,
  buttonRef,
}: {
  icon: PhosphorIcon;
  label: string;
  onClick?: () => void;
  disabled?: boolean;
  disabledReason?: string;
  primary?: boolean;
  variant?: "secondary" | "primary" | "quiet" | "danger";
  spinning?: boolean;
  title?: string;
  buttonRef?: Ref<HTMLButtonElement>;
}) {
  const resolvedVariant = variant ?? (primary ? "primary" : "secondary");
  return (
    <button
      ref={buttonRef}
      className={`button ${resolvedVariant}`}
      onClick={disabled ? undefined : onClick}
      disabled={disabled}
      title={disabled ? disabledReason : title ?? label}
      aria-label={label}
      aria-description={disabled && disabledReason ? disabledReason : undefined}
      aria-busy={spinning || undefined}
    >
      <Icon aria-hidden="true" className={spinning ? "icon-button-glyph spin" : "icon-button-glyph"} size={16} />
      <span>{label}</span>
    </button>
  );
}
