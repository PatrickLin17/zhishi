import { ArrowsLeftRight as ArrowLeftRight } from "@phosphor-icons/react";
import type { MatrixAxis } from "../../types";

export function MatrixAxisToggle({ axis, onToggle }: { axis: MatrixAxis; onToggle: () => void }) {
  const nextLabel = axis === "date" ? "按员工查看" : "按日期查看";
  return <button type="button" className="panel-action-button" onClick={onToggle} title={nextLabel}><ArrowLeftRight size={15} />{nextLabel}</button>;
}
