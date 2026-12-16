import type { ScheduleJob, StaffingStrategy } from "../types";
import { schedulePerformanceProfiles, staffingStrategies } from "./schedulePage";

export const GENERATION_PREFERENCES_STORAGE_KEY = "scheduler:generation-preferences";

export type GenerationPreferences = {
  performance_profile: ScheduleJob["performance_profile"];
  staffing_strategy: StaffingStrategy;
};

export const DEFAULT_GENERATION_PREFERENCES: GenerationPreferences = {
  performance_profile: "balanced",
  staffing_strategy: "balanced",
};

const validProfiles = new Set<string>(schedulePerformanceProfiles.map((item) => item.value));
const validStrategies = new Set<string>(staffingStrategies.map((item) => item.value));

export function normalizeGenerationPreferences(value: Partial<GenerationPreferences> | null | undefined): GenerationPreferences {
  const profile = String(value?.performance_profile || "");
  const strategy = String(value?.staffing_strategy || "");
  return {
    performance_profile: validProfiles.has(profile) ? profile as GenerationPreferences["performance_profile"] : DEFAULT_GENERATION_PREFERENCES.performance_profile,
    staffing_strategy: validStrategies.has(strategy) ? strategy as StaffingStrategy : DEFAULT_GENERATION_PREFERENCES.staffing_strategy,
  };
}

export function readGenerationPreferences(): GenerationPreferences {
  try {
    const raw = window.localStorage.getItem(GENERATION_PREFERENCES_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_GENERATION_PREFERENCES };
    return normalizeGenerationPreferences(JSON.parse(raw) as Partial<GenerationPreferences>);
  } catch {
    return { ...DEFAULT_GENERATION_PREFERENCES };
  }
}

export function writeGenerationPreferences(value: GenerationPreferences): boolean {
  try {
    window.localStorage.setItem(GENERATION_PREFERENCES_STORAGE_KEY, JSON.stringify(normalizeGenerationPreferences(value)));
    return true;
  } catch {
    return false;
  }
}

export function sameGenerationPreferences(left: GenerationPreferences, right: GenerationPreferences): boolean {
  return left.performance_profile === right.performance_profile && left.staffing_strategy === right.staffing_strategy;
}
