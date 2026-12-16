import { CaretDown, CheckCircle, Clock, MagnifyingGlass, Megaphone, PaperPlaneTilt, SpinnerGap as Loader2, UserCheck, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { scheduler } from "../../api";
import { confirmationLanguage, confirmationStateLabel } from "../../utils/terminology";
import type {
  SchedulePublicationDelivery,
  SchedulePublicationDeliveries,
  SchedulePublicationPreview,
  SchedulePublicationRecord,
  SchedulePublicationStatus,
} from "../../types";

const valueTransition = { duration: 0.18, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] };

function actionLabel(action: SchedulePublicationRecord["action"]): string {
  if (action === "publish") return "确认";
  if (action === "republish") return "重新确认";
  return "取消确认";
}

function publicationTime(value: string | null | undefined): string {
  if (!value) return "尚未记录";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN", { hour12: false });
}

function deliveryStatusSentence(row: SchedulePublicationDelivery): string {
  if (row.status === "confirmed") return "员工已回执，确认收到这份班表";
  if (row.status === "delivered") {
    return row.needs_reconfirmation
      ? "班次有变化，已重新通知，等待再次回执"
      : "班表已通知，等待员工回执";
  }
  return row.needs_reconfirmation
    ? "班次有变化，需要再次通知并回执"
    : "尚未通知";
}

function deliveryEventLabel(action: string): string {
  if (action === "confirmed") return "员工已回执";
  if (action === "delivered") return "班表已通知";
  return "等待通知";
}

export function SchedulePublicationPanel({
  cycleId,
  status,
  history,
  open,
  onClose,
  onChanged,
  onToast,
}: {
  cycleId: number;
  status: SchedulePublicationStatus;
  history: SchedulePublicationRecord[];
  open: boolean;
  onClose: () => void;
  onChanged: () => Promise<void>;
  onToast: (message: string) => void;
}) {
  const preferredPublicationId = status.execution_publication?.publication_id
    ?? history.find((item) => item.action !== "withdraw")?.publication_id
    ?? history[0]?.publication_id
    ?? null;
  const [selectedPublicationId, setSelectedPublicationId] = useState<number | null>(preferredPublicationId);
  const [preview, setPreview] = useState<SchedulePublicationPreview | null>(null);
  const [deliveries, setDeliveries] = useState<SchedulePublicationDeliveries | null>(null);
  const [expandedDeliveryId, setExpandedDeliveryId] = useState<number | null>(null);
  const [deliveryNotes, setDeliveryNotes] = useState<Record<number, string>>({});
  const [previewLoading, setPreviewLoading] = useState(false);
  const [actionLoading, setActionLoading] = useState<"publish" | "withdraw" | number | "">("");
  const [deliveryLoading, setDeliveryLoading] = useState(false);
  const [deliverySearch, setDeliverySearch] = useState("");
  const [deliveryFilter, setDeliveryFilter] = useState<"all" | "pending" | "delivered" | "confirmed">("all");
  const [error, setError] = useState("");
  const [publicationDetailsOpen, setPublicationDetailsOpen] = useState(false);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const deliveryActionRefs = useRef(new Map<number, HTMLButtonElement>());
  const deliveryDetailRefs = useRef(new Map<number, HTMLButtonElement>());
  const openRef = useRef(open);
  const publicationRef = useRef(selectedPublicationId);
  openRef.current = open;
  publicationRef.current = selectedPublicationId;
  const selectedPublication = useMemo(
    () => history.find((item) => item.publication_id === selectedPublicationId) || null,
    [history, selectedPublicationId],
  );
  const selectedIsExecution = selectedPublicationId === status.execution_publication?.publication_id;
  const currentIsExecution = Boolean(status.current_version && status.execution_version && status.current_version.version_id === status.execution_version.version_id);

  useEffect(() => {
    if (!open) return;
    if (selectedPublicationId && history.some((item) => item.publication_id === selectedPublicationId)) return;
    setSelectedPublicationId(preferredPublicationId);
  }, [history, open, preferredPublicationId, selectedPublicationId]);

  useEffect(() => {
    if (!open || !selectedPublicationId) {
      setDeliveries(null);
      setExpandedDeliveryId(null);
      setDeliverySearch("");
      setDeliveryFilter("all");
      return;
    }
    let disposed = false;
    setDeliveryLoading(true);
    setDeliverySearch("");
    setDeliveryFilter("all");
    setError("");
    scheduler.get<SchedulePublicationDeliveries>(`/schedule/${cycleId}/publications/${selectedPublicationId}/deliveries`)
      .then((result) => {
        if (disposed) return;
        setDeliveries(result);
        setExpandedDeliveryId(null);
      })
      .catch((caught) => {
        if (!disposed) setError(confirmationLanguage(caught instanceof Error ? caught.message : String(caught)));
      })
      .finally(() => {
        if (!disposed) setDeliveryLoading(false);
      });
    return () => {
      disposed = true;
    };
  }, [cycleId, open, selectedPublicationId]);

  useEffect(() => {
    if (!open) {
      setPublicationDetailsOpen(false);
      return undefined;
    }
    // When the cycle is already published, the header action is about recording
    // delivery/confirmation. Open the employee records directly instead of
    // hiding them behind a second disclosure click.
    if (status.state === "published") setPublicationDetailsOpen(true);
    returnFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frame = window.requestAnimationFrame(() => closeButtonRef.current?.focus({ preventScroll: true }));
    return () => {
      window.cancelAnimationFrame(frame);
      window.requestAnimationFrame(() => {
        if (returnFocusRef.current?.isConnected) returnFocusRef.current.focus({ preventScroll: true });
      });
    };
  }, [open, status.state]);

  async function createPreview() {
    if (!status.current_version) return;
    setPreviewLoading(true);
    setPreview(null);
    setError("");
    try {
      const result = await scheduler.post<SchedulePublicationPreview>(`/schedule/${cycleId}/publications/preview`, {
        version_id: status.current_version.version_id,
      });
      setPreview(result);
    } catch (caught) {
      setError(confirmationLanguage(caught instanceof Error ? caught.message : String(caught)));
    } finally {
      setPreviewLoading(false);
    }
  }

  async function publishPreview() {
    if (!preview) return;
    setActionLoading("publish");
    setError("");
    try {
      const result = await scheduler.post<SchedulePublicationRecord>(`/schedule/${cycleId}/publications`, {
        version_id: preview.target_version.version_id,
        write_guard: preview.write_guard,
        operator_name: "desktop",
      });
      setPreview(null);
      await onChanged();
      setSelectedPublicationId(result.publication_id);
      onToast("班表已确认；员工个人班表已生成，尚未记录通知或回执。班次没有变化。");
    } catch (caught) {
      setError(confirmationLanguage(caught instanceof Error ? caught.message : String(caught)));
    } finally {
      setActionLoading("");
    }
  }

  async function withdrawPublication() {
    const publicationId = status.execution_publication?.publication_id;
    if (!publicationId) return;
    const confirmed = window.confirm("确认取消当前班表的确认状态？\n取消后，员工将不再以这个版本作为已确认班表；不会删除历史、回滚版本或调整班次。");
    if (!confirmed) return;
    setActionLoading("withdraw");
    setError("");
    try {
      await scheduler.post(`/schedule/${cycleId}/publications/${publicationId}/withdraw`, {
        operator_name: "desktop",
      });
      setPreview(null);
      await onChanged();
      onToast("已取消确认；历史班表、确认说明和通知记录仍然保留。");
    } catch (caught) {
      setError(confirmationLanguage(caught instanceof Error ? caught.message : String(caught)));
    } finally {
      setActionLoading("");
    }
  }

  async function updateDeliveryStatus(row: SchedulePublicationDelivery, nextStatus: "delivered" | "confirmed") {
    if (!selectedPublicationId) return;
    const publicationId = selectedPublicationId;
    const focusedBefore = document.activeElement;
    setActionLoading(row.delivery_id);
    setError("");
    try {
      await scheduler.post(`/schedule/${cycleId}/publications/${selectedPublicationId}/deliveries/status`, {
        delivery_ids: [row.delivery_id],
        status: nextStatus,
        operator_name: "desktop",
        note: deliveryNotes[row.delivery_id] || "",
      });
      const refreshed = await scheduler.get<SchedulePublicationDeliveries>(`/schedule/${cycleId}/publications/${selectedPublicationId}/deliveries`);
      setDeliveries(refreshed);
      setDeliveryNotes((current) => ({ ...current, [row.delivery_id]: "" }));
      await onChanged();
      onToast(nextStatus === "delivered" ? `已记录 ${row.employee_name} 的班表已通知。` : `已记录 ${row.employee_name} 已回执收到班表。`);
    } catch (caught) {
      setError(confirmationLanguage(caught instanceof Error ? caught.message : String(caught)));
    } finally {
      setActionLoading("");
      window.requestAnimationFrame(() => {
        if (!openRef.current || publicationRef.current !== publicationId) return;
        if (document.activeElement !== document.body && document.activeElement !== focusedBefore) return;
        const target = deliveryActionRefs.current.get(row.delivery_id) ?? deliveryDetailRefs.current.get(row.delivery_id);
        target?.focus({ preventScroll: true });
      });
    }
  }

  const visibleBrief = preview?.brief || selectedPublication?.brief || status.latest_event?.brief;
  const busy = previewLoading || Boolean(actionLoading);
  const deliveryRows = deliveries?.rows ?? [];
  const deliverySummary = deliveries?.summary ?? {
    total: deliveryRows.length,
    confirmed: deliveryRows.filter((row) => row.status === "confirmed").length,
    unconfirmed: deliveryRows.filter((row) => row.status !== "confirmed").length,
  };
  const deliveryQuery = deliverySearch.trim().toLowerCase();
  const deliveryFilterOptions = [
    { value: "all" as const, label: "全部", count: deliveryRows.length },
    { value: "pending" as const, label: "未通知", count: deliveryRows.filter((row) => row.status === "pending").length },
    { value: "delivered" as const, label: "已通知", count: deliveryRows.filter((row) => row.status === "delivered").length },
    { value: "confirmed" as const, label: "已回执", count: deliveryRows.filter((row) => row.status === "confirmed").length },
  ];
  const filteredDeliveryRows = deliveryRows.filter((row) => {
    if (deliveryFilter !== "all" && row.status !== deliveryFilter) return false;
    if (!deliveryQuery) return true;
    return `${row.employee_name} ${row.employee_alias || ""} ${row.employee_code}`.toLowerCase().includes(deliveryQuery);
  });

  return createPortal(
    <div
      id="schedule-publication-drawer"
      className={`schedule-side-stack schedule-publication-drawer publication-drawer-portal${open ? " is-open" : ""}`}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !open) return;
        event.preventDefault();
        onClose();
      }}
    >
      <div className="schedule-decision-drawer-heading">
        <div>
          <span>{currentIsExecution && !status.can_publish ? "员工通知与回执" : "确认班表"}</span>
          <strong>{confirmationStateLabel(status.state, status.state_label)} · {status.execution_version?.version_name || "员工暂无已确认班表"}</strong>
        </div>
        <button ref={closeButtonRef} type="button" className="icon-button schedule-decision-close" onClick={onClose} title="关闭确认面板" aria-label="关闭确认面板">
          <X size={16} />
        </button>
      </div>

      <div className="publication-drawer-body">
      <section className={`publication-state-block state-${status.state}`} aria-live="polite">
        <div>
          <span>{currentIsExecution ? "当前已确认班表" : status.state === "changed_after_publication" ? "工作版本（待重新确认）" : "工作版本（尚未确认）"}</span>
          <strong>{status.current_version?.version_name || "尚无版本"}</strong>
        </div>
        {!currentIsExecution && <div>
          <span>员工当前执行</span>
          <strong>{status.execution_version?.version_name || "当前没有已确认班表"}</strong>
        </div>}
        {status.execution_version && <div className="publication-delivery-inline">
          <span>员工回执</span>
          <strong>{status.delivery_summary.confirmed}/{status.delivery_summary.total} 已回执</strong>
          {status.delivery_summary.unconfirmed > 0 && <small>{status.delivery_summary.unconfirmed} 人待回执</small>}
        </div>}
      </section>

      <AnimatePresence initial={false} mode="sync">
        {preview && (
          <motion.section className="publication-preview" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={valueTransition}>
            <div className="publication-section-heading">
              <span>确认前核对</span>
              <strong>{confirmationLanguage(preview.brief.title)}</strong>
            </div>
            <div className="publication-summary-grid">
              <div><span>受影响员工</span><strong>{preview.summary.affected_employee_count}</strong></div>
              <div><span>班次变化</span><strong>{preview.summary.changed_assignment_count}</strong></div>
              <div><span>锁定保留</span><strong>{preview.summary.locked_preserved_count}</strong></div>
              <div><span>确认后冲突</span><strong>{preview.summary.conflicts_after.total}</strong></div>
            </div>
            <small>确认后会生成 {preview.delivery_count} 份员工个人班表；不会调整班次，也不会自动记为已通知。</small>
          </motion.section>
        )}
      </AnimatePresence>

      {error && <div className="inline-warning publication-error" role="alert"><strong>操作未完成</strong><span>{error}</span></div>}

      {(visibleBrief || selectedPublicationId || history.length > 0) && (
        <details
          className="schedule-secondary-disclosure publication-secondary-disclosure"
          open={publicationDetailsOpen}
          onToggle={(event) => setPublicationDetailsOpen(event.currentTarget.open)}
        >
          <summary>
            <span>员工记录与确认历史</span>
            <small>
              {selectedPublicationId
                ? selectedIsExecution
                  ? "按员工查看与记录"
                  : "历史记录，仅供查看"
                : history.length
                  ? `${history.length} 条确认记录`
                  : "查看本次确认说明"}
            </small>
          </summary>
          <div className="publication-secondary-content">
            {visibleBrief && <section className="publication-brief-section">
              <div className="publication-section-heading">
                <span>确认说明</span>
                <strong>{confirmationLanguage(visibleBrief.title) || "本次确认变化"}</strong>
              </div>
              {visibleBrief.summary_lines?.length ? (
                <ul>{visibleBrief.summary_lines.map((line) => <li key={line}>{confirmationLanguage(line)}</li>)}</ul>
              ) : visibleBrief.message ? <p>{confirmationLanguage(visibleBrief.message)}</p> : null}
            </section>}

            {selectedPublicationId && <section className="publication-delivery-section">
              <div className="publication-section-heading">
                <span>员工通知与回执</span>
                <strong>{selectedIsExecution ? "当前已确认班表，按员工记录通知与回执" : "历史确认，仅供查看"}</strong>
              </div>
              {deliveryLoading ? <div className="publication-loading"><Loader2 className="spin" size={16} /> 正在读取员工班表</div> : deliveryRows.length ? (
                <>
                  <div className="publication-delivery-actions">
                    <span>{deliverySummary.confirmed}/{deliverySummary.total} 已回执</span>
                    <small>{deliverySummary.unconfirmed > 0 ? `${deliverySummary.unconfirmed} 人待回执` : "所有员工均已回执"}</small>
                  </div>
                  {deliveryRows.length > 5 && (
                    <div className="publication-delivery-tools">
                      <label className="publication-delivery-search">
                        <MagnifyingGlass size={14} aria-hidden="true" />
                        <input
                          value={deliverySearch}
                          onChange={(event) => setDeliverySearch(event.target.value)}
                          placeholder="搜索姓名或工号"
                          aria-label="搜索员工"
                        />
                        {deliverySearch && (
                          <button type="button" className="publication-delivery-search-clear" aria-label="清空搜索" title="清空搜索" onClick={() => setDeliverySearch("")}>
                            <X size={13} aria-hidden="true" />
                          </button>
                        )}
                      </label>
                      <div className="publication-delivery-filters" role="group" aria-label="按通知与回执状态筛选">
                        {deliveryFilterOptions.map((option) => (
                          <button
                            key={option.value}
                            type="button"
                            className={deliveryFilter === option.value ? "is-active" : ""}
                            aria-pressed={deliveryFilter === option.value}
                            onClick={() => setDeliveryFilter(option.value)}
                          >
                            {option.label}<span>{option.count}</span>
                          </button>
                        ))}
                      </div>
                      <small className="publication-delivery-count">显示 {filteredDeliveryRows.length} / {deliveryRows.length} 人</small>
                    </div>
                  )}
                  {filteredDeliveryRows.length ? (
                    <div className="publication-delivery-list">
                      {filteredDeliveryRows.map((row) => {
                      const expanded = expandedDeliveryId === row.delivery_id;
                      const rowBusy = actionLoading === row.delivery_id;
                      const nextStatus = row.status === "pending" ? "delivered" : row.status === "delivered" ? "confirmed" : null;
                      return (
                        <article key={row.delivery_id} className={`publication-delivery-row status-${row.status}${row.needs_reconfirmation ? " needs-reconfirmation" : ""}`}>
                          <div className="publication-delivery-row-main">
                            <span className="publication-delivery-person">
                              <strong title={`${row.employee_name}${row.employee_alias ? `（${row.employee_alias}）` : ""}`}>{row.employee_name}{row.employee_alias ? `（${row.employee_alias}）` : ""}</strong>
                              <small>{row.employee_code}</small>
                            </span>
                            <span className="publication-delivery-state">
                              <strong>{deliveryStatusSentence(row)}</strong>
                              {row.status_inherited && <small>班次未变化，沿用上次记录</small>}
                            </span>
                            {selectedIsExecution && nextStatus ? (
                              <button
                                ref={(node) => { if (node) deliveryActionRefs.current.set(row.delivery_id, node); else deliveryActionRefs.current.delete(row.delivery_id); }}
                                type="button"
                                className="button primary publication-delivery-primary"
                                onClick={() => void updateDeliveryStatus(row, nextStatus)}
                                disabled={busy}
                                title={busy && !rowBusy ? "请等待当前操作完成" : undefined}
                              >
                                {rowBusy ? <Loader2 className="spin" size={15} /> : nextStatus === "delivered" ? <PaperPlaneTilt size={15} /> : <UserCheck size={15} />}
                                <span>{rowBusy ? "正在记录" : nextStatus === "delivered" ? "标记已通知" : "标记已回执"}</span>
                              </button>
                            ) : row.status === "confirmed" ? <CheckCircle className="publication-delivery-complete" size={18} weight="fill" /> : null}
                          </div>
                          <button
                            ref={(node) => { if (node) deliveryDetailRefs.current.set(row.delivery_id, node); else deliveryDetailRefs.current.delete(row.delivery_id); }}
                            type="button"
                            className="publication-delivery-detail-toggle"
                            aria-expanded={expanded}
                            onClick={() => setExpandedDeliveryId((current) => current === row.delivery_id ? null : row.delivery_id)}
                          >
                            <Clock size={14} />
                            <span>{expanded ? "收起记录" : "查看备注与时间"}</span>
                            <CaretDown size={13} aria-hidden="true" />
                          </button>
                          <AnimatePresence initial={false}>
                            {expanded && (
                              <motion.div
                                className="publication-delivery-detail"
                                initial={{ height: 0, opacity: 0 }}
                                animate={{ height: "auto", opacity: 1 }}
                                exit={{ height: 0, opacity: 0 }}
                                transition={valueTransition}
                              >
                                <div className="publication-delivery-times">
                                  <span><small>本次确认</small><strong>{publicationTime(row.published_at)}</strong></span>
                                  <span><small>班表已通知</small><strong>{publicationTime(row.delivered_at)}</strong></span>
                                  <span><small>员工已回执</small><strong>{publicationTime(row.confirmed_at)}</strong></span>
                                </div>
                                {selectedIsExecution && nextStatus && (
                                  <label className="publication-delivery-note">
                                    <span>本次记录备注（可选）</span>
                                    <textarea
                                      value={deliveryNotes[row.delivery_id] || ""}
                                      maxLength={500}
                                      rows={2}
                                      placeholder="例如：电话中已通知；无需填写沟通渠道"
                                      onChange={(event) => setDeliveryNotes((current) => ({ ...current, [row.delivery_id]: event.target.value }))}
                                    />
                                  </label>
                                )}
                                {(row.events || []).some((event) => String(event.note || "").trim()) && (
                                  <div className="publication-delivery-event-notes">
                                    {(row.events || []).filter((event) => String(event.note || "").trim()).map((event) => (
                                      <span key={`${event.source_delivery_id || row.delivery_id}-${event.event_id}`}>
                                        <small>{deliveryEventLabel(String(event.action || ""))} · {publicationTime(String(event.created_at || ""))}</small>
                                        <strong>{String(event.note || "")}</strong>
                                      </span>
                                    ))}
                                  </div>
                                )}
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </article>
                      );
                      })}
                    </div>
                  ) : (
                    <div className="publication-delivery-empty">
                      <span>没有符合当前搜索或筛选的员工。</span>
                      <button type="button" className="mini-link-button" onClick={() => { setDeliverySearch(""); setDeliveryFilter("all"); }}>清空筛选</button>
                    </div>
                  )}
                  {!selectedIsExecution && <small>历史员工班表、通知时间、回执时间和备注均保留可查，但不能继续记录。</small>}
                </>
              ) : <div className="quiet-empty compact">这次确认没有员工个人班表。</div>}
            </section>}

            {history.length > 0 && <section className="publication-history-section">
              <div className="publication-section-heading">
                <span>确认历史</span>
                <strong>{history.length} 条确认记录</strong>
              </div>
              <div className="publication-history-list">
                {history.map((item) => (
                  <button type="button" key={item.publication_id} className={item.publication_id === selectedPublicationId ? "is-selected" : ""} onClick={() => { setSelectedPublicationId(item.publication_id); setPreview(null); }}>
                    <span><strong>{actionLabel(item.action)} · 版本 #{item.version_id}</strong><small>{publicationTime(item.created_at)}</small></span>
                    <em>{item.delivery_summary?.confirmed || 0}/{item.delivery_summary?.total || 0} 已回执</em>
                  </button>
                ))}
              </div>
            </section>}
            {status.can_withdraw && (
              <details className="publication-manage">
                <summary>管理已确认班表</summary>
                <div>
                  <span>取消确认后，员工将不再以这份班表作为当前执行安排；历史、确认说明和回执记录仍会保留。</span>
                  <button type="button" className="button danger" onClick={() => void withdrawPublication()} disabled={busy}>
                    {actionLoading === "withdraw" ? <Loader2 className="spin" size={16} /> : <X size={16} />}
                    <span>{actionLoading === "withdraw" ? "正在取消确认" : "取消确认"}</span>
                  </button>
                </div>
              </details>
            )}
          </div>
        </details>
      )}
      </div>

      <footer className="publication-drawer-footer">
        <AnimatePresence initial={false} mode="sync">
          {preview ? (
            <motion.div key="preview-actions" className="publication-preview-actions" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={valueTransition}>
              <button type="button" className="button primary" onClick={() => void publishPreview()} disabled={busy}>
                {actionLoading === "publish" ? <Loader2 className="spin" size={16} /> : <CheckCircle size={16} />}
                <span>{actionLoading === "publish" ? "正在确认" : `${status.state === "draft" ? "确认班表" : "重新确认班表"} ${preview.target_version.version_name}`}</span>
              </button>
              <button type="button" className="button" onClick={() => setPreview(null)} disabled={busy}>暂不确认</button>
            </motion.div>
          ) : (
            <motion.div key="primary-actions" className="publication-primary-actions" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -4 }} transition={valueTransition}>
              {status.can_publish && (
                <button type="button" className="button primary" onClick={() => void createPreview()} disabled={busy}>
                  {previewLoading ? <Loader2 className="spin" size={16} /> : <Megaphone size={16} />}
                  <span>{previewLoading ? "正在准备确认信息" : status.state === "draft" ? "确认班表" : "重新确认班表"}</span>
                </button>
              )}
              {!status.can_publish && status.can_withdraw && (
                <>
                  <span className="publication-action-summary">已记录 {deliverySummary.confirmed}/{deliverySummary.total} 已回执</span>
                  <button type="button" className="button primary" onClick={onClose} disabled={busy}>完成</button>
                </>
              )}
              {!status.can_publish && !status.can_withdraw && <span className="publication-action-empty">先生成班表版本，再确认班表。</span>}
            </motion.div>
          )}
        </AnimatePresence>
      </footer>
    </div>,
    document.body,
  );
}
