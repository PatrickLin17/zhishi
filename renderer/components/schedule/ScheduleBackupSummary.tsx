import { AnimatePresence, motion } from "motion/react";
import { createPortal } from "react-dom";
import { useCallback, useId, useState } from "react";
import { useFloatingMenu } from "../../hooks/useFloatingMenu";
import type { AnyRow, SchedulePreflight } from "../../types";
import { rowValue, splitMultiValue } from "../../utils/rows";

function BackupPosition({ position, count, names }: { position: string; count: number; names: string[] }) {
  const [open, setOpen] = useState(false);
  const tipId = useId();
  const close = useCallback(() => setOpen(false), []);
  const show = useCallback(() => setOpen(true), []);
  const { triggerRef, menuRef, style } = useFloatingMenu(open, close);

  return <>
    <button
      ref={triggerRef}
      type="button"
      className="schedule-backup-trigger"
      aria-label={`${position}，${count} 人可支援，悬停或聚焦查看名单`}
      aria-describedby={open ? tipId : undefined}
      onPointerEnter={show}
      onPointerLeave={close}
      onFocus={show}
      onBlur={close}
      onClick={show}
      onKeyDown={(event) => {
        if (event.key === "Escape") { event.preventDefault(); close(); }
      }}
    >
      <span>{position}</span><strong>{count} 人可支援</strong>
    </button>
    {createPortal(<AnimatePresence initial={false}>
      {open && <motion.div
        ref={menuRef}
        id={tipId}
        role="tooltip"
        className="schedule-backup-tooltip"
        style={style}
        initial={{ opacity: 0, y: -4, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: -4, scale: 0.98 }}
        transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
      >
        <strong>{position} · {count} 人可支援</strong>
        {names.length > 0 && <div>{names.join("、")}</div>}
        {count === 0 && <div>本次排班人员中暂无该岗位的支援人员。</div>}
        {count > names.length && <div>人员名单尚未完整，请刷新班表后查看。</div>}
      </motion.div>}
    </AnimatePresence>, document.body)}
  </>;
}

export function ScheduleBackupSummary({ preflight, employees, loading, historical, error }: {
  preflight: SchedulePreflight;
  employees: AnyRow[];
  loading: boolean;
  historical: boolean;
  error: string;
}) {
  const scopedIds = new Set(preflight.request_status_rows.map((row) => String(row.employee_id)));
  const counts = new Map((Array.isArray(preflight.backup_availability_summary.by_position)
    ? preflight.backup_availability_summary.by_position as AnyRow[] : [])
    .map((row) => [rowValue(row, "position_name"), Number(row.backup_employees) || 0]));
  return <div className="schedule-backup-summary" aria-label="岗位支援人数">
    <span className="schedule-backup-label">跨岗支援</span>
    {historical ? <span>历史版本以当时班表为准</span>
      : loading ? <span>正在读取支援人数…</span>
      : error ? <span>支援信息暂不可用</span>
      : preflight.backup_mode !== "within_scope" ? <span>仅使用本岗人员</span>
      : preflight.position_scope.map((position) => {
        const names = employees.filter((employee) => scopedIds.has(rowValue(employee, "id"))
          && rowValue(employee, "status") === "active"
          && splitMultiValue(rowValue(employee, "backup_positions")).includes(position))
          .map((employee) => `${rowValue(employee, "name")}${employee.alias ? `（${rowValue(employee, "alias")}）` : ""}`);
        return <BackupPosition key={position} position={position} count={counts.get(position) || 0} names={names} />;
      })}
  </div>;
}
