export const PERSONAL_CPD_DRAG_THRESHOLD_PX = 6;

function keyPart(value: unknown): string {
  return value === undefined || value === null ? "" : String(value).trim();
}

export function personalCpdStableKey(row: Record<string, unknown>): string {
  const employeeCode = keyPart(row.employee_code);
  const employeeIdentity = employeeCode
    ? `code:${employeeCode}`
    : `person:${keyPart(row.employee_name)}\u001f${keyPart(row.alias)}`;
  return JSON.stringify([employeeIdentity, keyPart(row.position_name)]);
}

type PersonalCpdSelectionGesture = {
  pointerId: number;
  startKey: string;
  intent: boolean;
  startX: number;
  startY: number;
  dragging: boolean;
  visitedKeys: ReadonlySet<string>;
  startSnapshot: ReadonlySet<string>;
};

export type PersonalCpdSelectionState = {
  selectedKeys: ReadonlySet<string>;
  gesture: PersonalCpdSelectionGesture | null;
};

export type PersonalCpdSelectionAction =
  | { type: "replace"; keys: Iterable<string> }
  | { type: "pointer-start"; pointerId: number; key: string; clientX: number; clientY: number }
  | { type: "pointer-move"; pointerId: number; clientX: number; clientY: number; buttons: number; hoveredKeys?: readonly string[]; insideWindow: boolean }
  | { type: "pointer-end"; pointerId: number; releasedKey?: string; insideWindow: boolean }
  | { type: "keyboard-toggle"; key: string }
  | { type: "cancel-gesture" };

export function createPersonalCpdSelectionState(keys: Iterable<string> = []): PersonalCpdSelectionState {
  return { selectedKeys: new Set(keys), gesture: null };
}

function withIntent(selectedKeys: ReadonlySet<string>, key: string, intent: boolean): ReadonlySet<string> {
  if (!key || selectedKeys.has(key) === intent) return selectedKeys;
  const next = new Set(selectedKeys);
  if (intent) next.add(key);
  else next.delete(key);
  return next;
}

function applyGestureKey(
  selectedKeys: ReadonlySet<string>,
  gesture: PersonalCpdSelectionGesture,
  key?: string,
): { selectedKeys: ReadonlySet<string>; gesture: PersonalCpdSelectionGesture } {
  if (!key || gesture.visitedKeys.has(key)) return { selectedKeys, gesture };
  const visitedKeys = new Set(gesture.visitedKeys);
  visitedKeys.add(key);
  return {
    selectedKeys: withIntent(selectedKeys, key, gesture.intent),
    gesture: { ...gesture, visitedKeys },
  };
}

export function personalCpdSelectionReducer(
  state: PersonalCpdSelectionState,
  action: PersonalCpdSelectionAction,
): PersonalCpdSelectionState {
  switch (action.type) {
    case "replace":
      return createPersonalCpdSelectionState(action.keys);
    case "pointer-start": {
      if (state.gesture || !action.key) return state;
      const startSnapshot = new Set(state.selectedKeys);
      return {
        selectedKeys: state.selectedKeys,
        gesture: {
          pointerId: action.pointerId,
          startKey: action.key,
          intent: !startSnapshot.has(action.key),
          startX: action.clientX,
          startY: action.clientY,
          dragging: false,
          visitedKeys: new Set(),
          startSnapshot,
        },
      };
    }
    case "pointer-move": {
      const currentGesture = state.gesture;
      if (!currentGesture || currentGesture.pointerId !== action.pointerId) return state;
      if (!action.insideWindow || (action.buttons & 1) === 0) {
        return { selectedKeys: new Set(currentGesture.startSnapshot), gesture: null };
      }
      if (!currentGesture.dragging
        && Math.hypot(action.clientX - currentGesture.startX, action.clientY - currentGesture.startY) < PERSONAL_CPD_DRAG_THRESHOLD_PX) {
        return state;
      }
      let nextGesture = currentGesture.dragging ? currentGesture : { ...currentGesture, dragging: true };
      let nextSelection = state.selectedKeys;
      ({ selectedKeys: nextSelection, gesture: nextGesture } = applyGestureKey(nextSelection, nextGesture, nextGesture.startKey));
      for (const hoveredKey of action.hoveredKeys || []) {
        ({ selectedKeys: nextSelection, gesture: nextGesture } = applyGestureKey(nextSelection, nextGesture, hoveredKey));
      }
      return { selectedKeys: nextSelection, gesture: nextGesture };
    }
    case "pointer-end": {
      const currentGesture = state.gesture;
      if (!currentGesture || currentGesture.pointerId !== action.pointerId) return state;
      if (!action.insideWindow) {
        return { selectedKeys: new Set(currentGesture.startSnapshot), gesture: null };
      }
      if (currentGesture.dragging) return { selectedKeys: state.selectedKeys, gesture: null };
      if (action.releasedKey !== currentGesture.startKey) return { selectedKeys: state.selectedKeys, gesture: null };
      return {
        selectedKeys: withIntent(state.selectedKeys, currentGesture.startKey, currentGesture.intent),
        gesture: null,
      };
    }
    case "keyboard-toggle": {
      const selectedKeys = state.gesture ? new Set(state.gesture.startSnapshot) : state.selectedKeys;
      return { selectedKeys: withIntent(selectedKeys, action.key, !selectedKeys.has(action.key)), gesture: null };
    }
    case "cancel-gesture":
      return state.gesture
        ? { selectedKeys: new Set(state.gesture.startSnapshot), gesture: null }
        : state;
    default:
      return state;
  }
}
