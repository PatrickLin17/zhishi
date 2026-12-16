import assert from "node:assert/strict";
import {
  createPersonalCpdSelectionState,
  personalCpdSelectionReducer,
  personalCpdStableKey,
} from "../renderer/utils/personalCpdSelection.ts";

const rows = [
  { employee_code: "E001", employee_name: "张晴", position_name: "热线" },
  { employee_code: "E002", employee_name: "李晨", position_name: "在线" },
  { employee_code: "E003", employee_name: "王悦", position_name: "售后" },
  { employee_code: "E004", employee_name: "赵宁", position_name: "热线" },
  { employee_code: "E005", employee_name: "陈楠", position_name: "在线" },
];
const [A, B, C, D, E] = rows.map(personalCpdStableKey);

class PersonalCpdComponentHarness {
  constructor(selected = []) {
    this.state = createPersonalCpdSelectionState(selected);
    this.pointerId = 7;
    this.rowOrder = [A, B, C, D, E];
    this.scrollTop = 0;
  }

  dispatch(action) {
    this.state = personalCpdSelectionReducer(this.state, action);
  }

  pointerDown(key, x = 9, y = 9) {
    this.dispatch({ type: "pointer-start", pointerId: this.pointerId, key, clientX: x, clientY: y });
  }

  pointerMove(keys, x = 9, y = 20, buttons = 1, insideWindow = true) {
    this.dispatch({ type: "pointer-move", pointerId: this.pointerId, clientX: x, clientY: y, buttons, hoveredKeys: Array.isArray(keys) ? keys : [keys], insideWindow });
  }

  pointerUp(key, insideWindow = true) {
    this.dispatch({ type: "pointer-end", pointerId: this.pointerId, releasedKey: key, insideWindow });
  }

  click(key) {
    this.pointerDown(key);
    this.pointerUp(key);
  }

  drag(startKey, path) {
    this.pointerDown(startKey);
    path.forEach((key, index) => this.pointerMove(key, 9, 20 + index * 12));
    this.pointerUp(path.at(-1) ?? startKey);
  }

  keyboardSpace(key) {
    this.dispatch({ type: "keyboard-toggle", key });
  }

  cancelGesture() {
    this.dispatch({ type: "cancel-gesture" });
  }

  rowAtViewportY(clientY) {
    return this.rowOrder[Math.floor((clientY + this.scrollTop) / 40)];
  }

  selected() {
    return [...this.state.selectedKeys].sort();
  }
}

function expectSelection(harness, expected, message) {
  assert.deepEqual(harness.selected(), [...expected].sort(), message);
}

// 点 -> 拖 -> 点：最后一次单击只能改变被点行。
{
  const component = new PersonalCpdComponentHarness();
  component.click(A);
  component.drag(B, [B, C, D]);
  component.click(C);
  expectSelection(component, [A, B, D], "click after drag must toggle only the clicked row");
}

// 反向和重复经过同一行，每次手势只应用冻结的唯一意图一次。
{
  const component = new PersonalCpdComponentHarness();
  component.drag(A, [A, B, C, B, A, C]);
  expectSelection(component, [A, B, C], "reverse and repeated traversal must remain idempotent");
  component.drag(B, [B, C, B, A, C]);
  expectSelection(component, [], "dragging from a selected row must clear every visited row with one frozen intent");
}

// 浏览器合并快速移动事件时，一帧携带的整段路径也不能漏掉中间行。
{
  const component = new PersonalCpdComponentHarness();
  component.pointerDown(A);
  component.pointerMove([A, B, C, D], 9, 160);
  component.pointerUp(D);
  expectSelection(component, [A, B, C, D], "one coalesced move must apply every row crossed by the sampled path");
}

// 已选起拖不会反选手势开始时未选的其他行。
{
  const component = new PersonalCpdComponentHarness([A, C]);
  component.drag(A, [A, B, C]);
  expectSelection(component, [], "selected-start drag must only apply the clear intent");
}

// 快速连点依次提交，不与浏览器原生 checked 再次写入。
{
  const component = new PersonalCpdComponentHarness();
  [A, A, A, A, A].forEach((key) => component.click(key));
  expectSelection(component, [A], "five rapid clicks must produce five and only five toggles");
}

// 滚动后仍按视口下的稳定行身份拖动。
{
  const component = new PersonalCpdComponentHarness();
  component.scrollTop = 80;
  const start = component.rowAtViewportY(5);
  const next = component.rowAtViewportY(45);
  component.drag(start, [start, next]);
  expectSelection(component, [C, D], "scroll offset must resolve the rows currently under the pointer");
}

// 筛选/排序改变数组位置后，业务行键保持不变。
{
  const before = rows.map(personalCpdStableKey);
  const afterSort = [...rows].reverse().map(personalCpdStableKey);
  const afterFilter = rows.filter((row) => row.position_name === "热线").map(personalCpdStableKey);
  assert.equal(afterSort.indexOf(A), 4, "the fixture must actually reorder the row");
  assert.equal(before[0], afterSort[4], "stable identity must not depend on the sorted array index");
  assert.ok(afterFilter.includes(A), "filtering must preserve the same business identity");
  const component = new PersonalCpdComponentHarness([A]);
  component.rowOrder = afterSort;
  component.click(A);
  expectSelection(component, [], "clicking a reordered row must update that same row only");
}

// 键盘只调用状态机一次。
{
  const component = new PersonalCpdComponentHarness();
  component.keyboardSpace(B);
  component.keyboardSpace(B);
  expectSelection(component, [], "two keyboard Space events must produce exactly two toggles");
}

// pointercancel、失去按钮、失去捕获/窗口焦点、窗外释放和页面退场均恢复开始快照。
for (const cancelKind of ["pointercancel", "buttons-zero", "lost-capture", "window-blur", "move-outside-window", "outside-window", "page-exit"]) {
  const component = new PersonalCpdComponentHarness([E]);
  component.pointerDown(A);
  component.pointerMove(B);
  if (cancelKind === "buttons-zero") component.pointerMove(C, 9, 44, 0);
  else if (cancelKind === "move-outside-window") component.pointerMove(C, -1, 44, 1, false);
  else if (cancelKind === "outside-window") component.pointerUp(B, false);
  else component.cancelGesture();
  expectSelection(component, [E], `${cancelKind} must restore the frozen start snapshot`);
}

// 完整页面离场后，现有延迟退场逻辑清空临时选择；返回不会留下旧高亮。
{
  const component = new PersonalCpdComponentHarness([A, B]);
  component.dispatch({ type: "replace", keys: [] });
  expectSelection(component, [], "page return must start without the previous temporary selection");
}

console.log("personal CPD production state-machine event sequences passed");
