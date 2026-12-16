import type { PublicationState } from "../types";

/**
 * The product action is "确认班表" (a local confirmation), while the backend
 * and API keep their historical publication/publish naming. Use this helper
 * only for display text coming from the server so both layers stay coherent.
 */
export function confirmationLanguage(value: unknown): string {
  return String(value ?? "")
    .replace(/重新发布/g, "重新确认")
    .replace(/撤回发布/g, "取消确认")
    .replace(/发布记录/g, "确认记录")
    .replace(/发布说明/g, "确认说明")
    .replace(/发布历史/g, "确认历史")
    .replace(/发布预览/g, "确认预览")
    .replace(/发布状态/g, "确认状态")
    .replace(/发布抽屉/g, "确认面板")
    .replace(/正式发布/g, "已确认班表")
    .replace(/已发布/g, "已确认")
    .replace(/待发布/g, "待确认")
    .replace(/未发布/g, "未确认")
    .replace(/发布后/g, "确认后")
    .replace(/发布前/g, "确认前")
    .replace(/发布给员工/g, "确认后通知员工")
    .replace(/正式班表/g, "已确认班表")
    .replace(/较上一正式口径变化/g, "较上次确认变化")
    .replace(/上一正式口径/g, "上次确认")
    .replace(/正式口径/g, "确认口径")
    .replace(/正式执行版本/g, "当前执行版本")
    .replace(/正式执行/g, "当前执行")
    .replace(/发布/g, "确认");
}

export function confirmationStateLabel(state: PublicationState | string, fallback = ""): string {
  if (state === "draft") return "尚未确认";
  if (state === "published") return "已确认班表";
  if (state === "changed_after_publication") return "确认后有改动，待重新确认";
  if (state === "withdrawn") return "已取消确认";
  return fallback || String(state || "");
}
