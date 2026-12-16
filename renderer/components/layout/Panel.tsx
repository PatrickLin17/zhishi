import type { Icon as PhosphorIcon } from "@phosphor-icons/react";
import type { ReactNode } from "react";

export function Panel({ title, titleHint, description, icon: Icon, children, actions, toolbar, className }: { title: string; titleHint?: ReactNode; description?: ReactNode; icon: PhosphorIcon; children: ReactNode; actions?: ReactNode; toolbar?: ReactNode; className?: string }) {
  return (
    <div className={className ? `panel ${className}` : "panel"}>
      <div className="panel-title">
        <div className="panel-title-copy">
          <Icon size={17} />
          <div>
            <div className="panel-title-heading">
              <strong>{title}</strong>
              {titleHint}
            </div>
            {description && <small>{description}</small>}
          </div>
        </div>
        {actions && <div className="panel-actions">{actions}</div>}
      </div>
      {toolbar && <div className="panel-toolbar">{toolbar}</div>}
      {children}
    </div>
  );
}
