import type { Icon as PhosphorIcon } from "@phosphor-icons/react";
import type { ReactNode } from "react";
import { pageName, type ViewKey } from "../../pageRegistry";

export function PageHeader({
  icon: Icon,
  page,
  subtitle,
  actions,
  secondaryActions,
  primaryAction,
}: {
  icon: PhosphorIcon;
  page: ViewKey;
  subtitle: string;
  actions?: ReactNode;
  secondaryActions?: ReactNode;
  primaryAction?: ReactNode;
}) {
  return (
    <div className="page-header">
      <div className="page-kicker">
        <Icon size={19} />
      </div>
      <div className="page-header-copy">
        <h1 className="page-title" tabIndex={-1}>{pageName(page)}</h1>
        <p>{subtitle}</p>
      </div>
      {(actions || secondaryActions || primaryAction) && (
        <div className="page-actions">
          {secondaryActions && <div className="page-actions-secondary">{secondaryActions}</div>}
          {actions}
          {primaryAction && <div className="page-actions-primary">{primaryAction}</div>}
        </div>
      )}
    </div>
  );
}
