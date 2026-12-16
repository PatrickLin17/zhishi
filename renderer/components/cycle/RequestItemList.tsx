import { useContext } from "react";
import { DateFormatContext } from "../../contexts";
import type { IdentityField, RequestWorkflowItem } from "../../types";
import { requestSnapshotLabel, systemTimeLabel, type RequestHistoryState } from "../../utils/cycleDemandPage";
import { employeeLabelFromRow, formatDate, weekdayLabel } from "../../utils/date";

export function RequestItemList({
  items,
  employeeLabelFields,
  decidingRequestId,
  onDecide,
  histories,
  onLoadHistory,
  ariaLabel,
  className = "",
}: {
  items: RequestWorkflowItem[];
  employeeLabelFields: IdentityField[];
  decidingRequestId: number | null;
  onDecide: (item: RequestWorkflowItem, decision: string, actionLabel: string) => void;
  histories: Record<number, RequestHistoryState>;
  onLoadHistory: (requestId: number) => void;
  ariaLabel: string;
  className?: string;
}) {
  const dateFormat = useContext(DateFormatContext);
  return (
    <div className={`cycle-request-list ${className}`.trim()} aria-label={ariaLabel}>
      {items.map((item) => {
        const history = histories[item.request_id];
        const employeeLabel = employeeLabelFromRow({ ...item }, employeeLabelFields);
        const dateLabel = formatDate(item.request_date, dateFormat);
        const weekday = weekdayLabel(item.request_date);
        return (
          <article key={item.request_id} className={`cycle-request-item status-${item.decision_status}`}>
            <div className="cycle-request-item-main">
              <div className="cycle-request-item-who">
                <strong title={employeeLabel}>{employeeLabel}</strong>
                <span>{dateLabel}{weekday ? ` ${weekday}` : ""}</span>
              </div>
              <div className="cycle-request-item-want">
                <div className="cycle-request-item-tags">
                  <span className={`request-level ${item.requirement_level}`}>{item.requirement_level_label}</span>
                  <span className={`cycle-request-status status-${item.decision_status}`}>{item.decision_status_label}</span>
                </div>
                <strong className="cycle-request-item-content" title={item.request_content}>{item.request_content}</strong>
                {item.remarks && (
                  <p className="cycle-request-item-remark">
                    <span>备注：</span>
                    {item.remarks}
                  </p>
                )}
              </div>
              {item.allowed_decisions.length > 0 && item.decision_status !== "cancelled" && (
                <div className="request-decision-actions" aria-label={`${employeeLabel}的需求取舍`}>
                  {item.allowed_decisions.map((decision) => (
                    <button
                      type="button"
                      key={decision.value}
                      className={decision.selected ? "request-decision-action selected" : "request-decision-action"}
                      disabled={decision.selected || decidingRequestId !== null}
                      aria-pressed={decision.selected}
                      onClick={() => onDecide(item, decision.value, decision.label)}
                    >
                      {decidingRequestId === item.request_id && !decision.selected ? "正在保存" : decision.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <details
              className="request-audit-details"
              onToggle={(event) => {
                if (event.currentTarget.open) onLoadHistory(item.request_id);
              }}
            >
              <summary>备注与修改记录</summary>
              <div className="request-audit-content">
                <div className="request-audit-meta">
                  <span>备注</span><strong>{item.remarks || "无备注"}</strong>
                  <span>最近更新</span><strong>{systemTimeLabel(item.audit_summary.updated_at)}</strong>
                </div>
                {history?.loading && <div className="quiet-empty compact">正在读取修改记录…</div>}
                {history?.error && <div className="inline-warning" role="alert">{history.error}</div>}
                {history?.rows.map((entry) => (
                  <div className="request-history-row" key={entry.event_id}>
                    <span>{systemTimeLabel(entry.changed_at)}</span>
                    <strong>{entry.action_label}</strong>
                    <small>{requestSnapshotLabel(entry.before)} → {requestSnapshotLabel(entry.after)}</small>
                  </div>
                ))}
              </div>
            </details>
          </article>
        );
      })}
    </div>
  );
}
