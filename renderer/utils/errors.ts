import type { Notify } from "../types";
import { confirmationLanguage } from "./terminology";

export function messageFromUnknown(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}


export function failureMessage(action: string, error: unknown): string {
  const message = confirmationLanguage(messageFromUnknown(error));
  return message ? `${action}失败：${message}` : `${action}失败`;
}


export function notifyFailure(onToast: Notify, action: string, error: unknown) {
  onToast(failureMessage(action, error), "error");
}
