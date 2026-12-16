import { useContext } from "react";
import { DateFormatContext } from "../../contexts";
import type { IdentityField, RequestWorkflowItem } from "../../types";
import { employeeLabelFromRow, formatDate } from "../../utils/date";

export function RequestRemarks({
  items,
  employeeLabelFields,
}: {
  items: RequestWorkflowItem[];
  employeeLabelFields: IdentityField[];
}) {
  const dateFormat = useContext(DateFormatContext);
  if (!items.length) return null;
  return (
    <section className="cycle-request-remarks" aria-label="员工备注">
      <header>
        <strong>员工备注</strong>
        <span>{items.length} 条</span>
      </header>
      <ul>
        {items.map((item) => {
          const employeeLabel = employeeLabelFromRow({ ...item }, employeeLabelFields);
          return (
            <li key={item.request_id}>
              <span className="cycle-request-remarks-who">
                <strong title={employeeLabel}>{employeeLabel}</strong>
                <small>{formatDate(item.request_date, dateFormat)}</small>
              </span>
              <p>{item.remarks || item.request_content}</p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
