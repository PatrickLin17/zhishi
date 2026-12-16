import { OVERLAY_BACKDROP_TRANSITION, OVERLAY_PANEL_TRANSITION } from "../../motion";
import { CheckCircle, FloppyDisk, SpinnerGap as Loader2, WarningCircle, X } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useId, useRef } from "react";
import { createPortal } from "react-dom";
import type { SettingsBackupPreview } from "../../types";
import { useDialogFocus } from "../../hooks/useDialogFocus";

export function SettingsBackupDialog({
  open,
  path,
  preview,
  busy,
  error,
  restoreFocus,
  returnFocusTo,
  onConfirm,
  onClose,
  onExitComplete,
}: {
  open: boolean;
  path: string;
  preview: SettingsBackupPreview;
  busy: boolean;
  error: string;
  restoreFocus: boolean;
  returnFocusTo?: HTMLElement | null;
  onConfirm: () => void;
  onClose: () => void;
  onExitComplete: () => void;
}) {
  const dialogRef = useRef<HTMLElement | null>(null);
  const headingId = useId();
  const descriptionId = useId();
  useDialogFocus(dialogRef, { onDismiss: onClose, dismissible: !busy, restoreFocus, returnFocusTo });

  return createPortal(
    <AnimatePresence onExitComplete={onExitComplete}>
      {open && (
        <motion.div
          className="dialog-backdrop import-dialog-backdrop"
          role="presentation"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={OVERLAY_BACKDROP_TRANSITION}
        >
          <motion.section
            ref={dialogRef}
            className="import-preflight-dialog settings-backup-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={headingId}
            aria-describedby={descriptionId}
            aria-busy={busy}
            tabIndex={-1}
            initial={{ opacity: 0, y: 8, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.985 }}
            transition={OVERLAY_PANEL_TRANSITION}
          >
            <div className="dialog-heading">
              <div>
                <h2 id={headingId}>预览设置变化</h2>
                <p id={descriptionId} title={path}>{path.split(/[\\/]/).pop()}</p>
              </div>
              <button type="button" className="icon-only-button" aria-label="关闭设置导入预览" title="关闭设置导入预览" data-dialog-initial-focus onClick={onClose} disabled={busy}>
                <X size={18} />
              </button>
            </div>

            <div className="dialog-scroll-content settings-backup-scroll">
              <div className={preview.has_changes ? "settings-backup-conclusion ready" : "settings-backup-conclusion unchanged"}>
                <CheckCircle size={18} aria-hidden="true" />
                <div>
                  <strong>{preview.has_changes ? "将更新以下设置" : "当前设置与备份一致"}</strong>
                  <span>{preview.has_changes ? "确认后采用备份中的设置；取消保留当前设置。" : "没有需要应用的变化，可以直接关闭。"}</span>
                </div>
              </div>

              {preview.changes.length > 0 && (
                <div className="settings-backup-change-list" aria-label="设置变化">
                  {preview.changes.map((change) => (
                    <div key={change.section}>
                      <strong>{change.title}</strong>
                      <span>{change.summary}</span>
                    </div>
                  ))}
                </div>
              )}

              {preview.warnings.length > 0 && (
                <div className="settings-backup-warnings" aria-label="兼容提醒">
                  <strong>应用前请留意</strong>
                  {preview.warnings.map((warning) => <p key={warning}>{warning}</p>)}
                </div>
              )}

              <details className="settings-backup-details">
                <summary>查看文件与校验信息</summary>
                <dl className="settings-backup-meta">
                  <div><dt>备份格式</dt><dd>第 {preview.format_version} 版{preview.migrated_from_version !== null ? `（由第 ${preview.migrated_from_version} 版转换）` : ""}</dd></div>
                  <div><dt>来源文件</dt><dd>{path}</dd></div>
                  <div><dt>内容校验值</dt><dd>{preview.content_digest}</dd></div>
                </dl>
              </details>

              <AnimatePresence initial={false}>
                {error && (
                  <motion.div
                    className="settings-backup-apply-error"
                    role="alert"
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
                  >
                    <WarningCircle size={17} />
                    <span>{error}</span>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>

            <div className="dialog-actions">
              <button type="button" className="button" onClick={onClose} disabled={busy}>取消</button>
              <button type="button" className="button primary" onClick={onConfirm} disabled={busy || !preview.has_changes}>
                {busy ? <Loader2 className="spin" size={16} /> : <FloppyDisk size={16} />}
                {busy ? "正在应用" : "确认本次变化"}
              </button>
            </div>
          </motion.section>
        </motion.div>
      )}
    </AnimatePresence>,
    document.body,
  );
}
