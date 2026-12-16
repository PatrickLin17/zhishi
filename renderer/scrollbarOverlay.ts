type ScrollAxis = "horizontal" | "vertical";

type ScrollbarOverlay = {
  track: HTMLDivElement;
  thumb: HTMLDivElement;
  axis: ScrollAxis;
};

type ScrollbarState = {
  horizontal?: ScrollbarOverlay;
  vertical?: ScrollbarOverlay;
  idleTimer?: number;
  updateFrame?: number;
  resizeObserver: ResizeObserver;
  mutationObserver: MutationObserver;
};

const IDLE_DELAY = 1600;
const MIN_THUMB_SIZE = 30;
const OVERFLOW_TOLERANCE_PX = 4;
const SCROLLABLE_OVERFLOW = new Set(["auto", "scroll", "overlay"]);
const states = new WeakMap<HTMLElement, ScrollbarState>();
const activeTargets = new Set<HTMLElement>();
const overlayTargets = new WeakMap<HTMLElement, HTMLElement>();
let hoveredHorizontalTarget: HTMLElement | null = null;

function scrollingAllowed(target: HTMLElement, axis: ScrollAxis) {
  const style = window.getComputedStyle(target);
  return SCROLLABLE_OVERFLOW.has(axis === "vertical" ? style.overflowY : style.overflowX);
}

function hasOverflow(target: HTMLElement, axis: ScrollAxis) {
  if (!scrollingAllowed(target, axis)) return false;
  return axis === "vertical"
    ? target.scrollHeight > target.clientHeight + OVERFLOW_TOLERANCE_PX
    : target.scrollWidth > target.clientWidth + OVERFLOW_TOLERANCE_PX;
}

function removeOverlay(state: ScrollbarState, axis: ScrollAxis) {
  state[axis]?.track.remove();
  delete state[axis];
}

function disposeTarget(target: HTMLElement) {
  const state = states.get(target);
  if (!state) return;
  if (state.idleTimer !== undefined) window.clearTimeout(state.idleTimer);
  if (state.updateFrame !== undefined) window.cancelAnimationFrame(state.updateFrame);
  state.resizeObserver.disconnect();
  state.mutationObserver.disconnect();
  removeOverlay(state, "horizontal");
  removeOverlay(state, "vertical");
  states.delete(target);
  activeTargets.delete(target);
  if (hoveredHorizontalTarget === target) hoveredHorizontalTarget = null;
}

function axisMetrics(target: HTMLElement, axis: ScrollAxis) {
  const vertical = axis === "vertical";
  return {
    client: vertical ? target.clientHeight : target.clientWidth,
    scroll: vertical ? target.scrollHeight : target.scrollWidth,
    offset: vertical ? target.scrollTop : target.scrollLeft,
  };
}

function overlayHost(target: HTMLElement) {
  return target.closest<HTMLElement>(".content-shell, .sidebar") ?? document.body;
}

function createOverlay(target: HTMLElement, axis: ScrollAxis) {
  const track = document.createElement("div");
  const thumb = document.createElement("div");
  track.className = `scrollbar-overlay scrollbar-overlay-${axis}`;
  track.dataset.scrollbarAxis = axis;
  track.dataset.scrollbarOwner = target.className;
  track.setAttribute("aria-hidden", "true");
  thumb.className = "scrollbar-overlay-thumb";
  track.append(thumb);
  overlayTargets.set(track, target);
  overlayHost(target).append(track);

  const overlay = { track, thumb, axis };
  thumb.addEventListener("pointerdown", (event) => beginThumbDrag(target, overlay, event));
  return overlay;
}

function beginThumbDrag(target: HTMLElement, overlay: ScrollbarOverlay, event: PointerEvent) {
  if (event.button !== 0 || !target.isConnected) return;
  event.preventDefault();
  event.stopPropagation();

  const vertical = overlay.axis === "vertical";
  const metrics = axisMetrics(target, overlay.axis);
  const trackLength = vertical ? overlay.track.clientHeight : overlay.track.clientWidth;
  const thumbLength = vertical ? overlay.thumb.clientHeight : overlay.thumb.clientWidth;
  const maximumScroll = Math.max(0, metrics.scroll - metrics.client);
  const maximumThumbOffset = Math.max(1, trackLength - thumbLength);
  const startPointer = vertical ? event.clientY : event.clientX;
  const startOffset = metrics.offset;

  const onPointerMove = (moveEvent: PointerEvent) => {
    const pointer = vertical ? moveEvent.clientY : moveEvent.clientX;
    target[vertical ? "scrollTop" : "scrollLeft"] = Math.max(
      0,
      Math.min(maximumScroll, startOffset + ((pointer - startPointer) / maximumThumbOffset) * maximumScroll),
    );
    revealScrollbars(target);
  };
  const finishDrag = () => {
    overlay.thumb.removeEventListener("pointermove", onPointerMove);
    overlay.thumb.removeEventListener("pointerup", finishDrag);
    overlay.thumb.removeEventListener("pointercancel", finishDrag);
    if (target.isConnected) revealScrollbars(target);
  };

  overlay.thumb.setPointerCapture(event.pointerId);
  overlay.thumb.addEventListener("pointermove", onPointerMove);
  overlay.thumb.addEventListener("pointerup", finishDrag);
  overlay.thumb.addEventListener("pointercancel", finishDrag);
  revealScrollbars(target);
}

function updateOverlay(target: HTMLElement, overlay: ScrollbarOverlay) {
  const rect = target.getBoundingClientRect();
  const vertical = overlay.axis === "vertical";
  const outsideViewport = rect.right <= 0 || rect.bottom <= 0 || rect.left >= window.innerWidth || rect.top >= window.innerHeight;
  if (outsideViewport) {
    overlay.track.style.display = "none";
    return;
  }

  const trackLength = Math.max(0, (vertical ? rect.height : rect.width) - 8);
  const metrics = axisMetrics(target, overlay.axis);
  const thumbLength = Math.min(trackLength, Math.max(MIN_THUMB_SIZE, (metrics.client / metrics.scroll) * trackLength));
  const maximumThumbOffset = Math.max(0, trackLength - thumbLength);
  const maximumScroll = Math.max(1, metrics.scroll - metrics.client);
  const thumbOffset = (metrics.offset / maximumScroll) * maximumThumbOffset;

  overlay.track.style.display = "block";
  overlay.track.style.width = vertical ? "7px" : `${trackLength}px`;
  overlay.track.style.height = vertical ? `${trackLength}px` : "7px";
  overlay.track.style.transform = `translate3d(${Math.round(vertical ? rect.right - 10 : rect.left + 4)}px, ${Math.round(vertical ? rect.top + 4 : rect.bottom - 10)}px, 0)`;
  overlay.thumb.style.width = vertical ? "100%" : `${thumbLength}px`;
  overlay.thumb.style.height = vertical ? `${thumbLength}px` : "100%";
  overlay.thumb.style.transform = `translate3d(${vertical ? 0 : thumbOffset}px, ${vertical ? thumbOffset : 0}px, 0)`;
}

function reconcileTarget(target: HTMLElement) {
  const state = states.get(target);
  if (!state) return;
  if (!target.isConnected) {
    disposeTarget(target);
    return;
  }

  const horizontal = hasOverflow(target, "horizontal");
  const vertical = hasOverflow(target, "vertical");
  if (!horizontal) removeOverlay(state, "horizontal");
  else if (!state.horizontal) state.horizontal = createOverlay(target, "horizontal");
  if (!vertical) removeOverlay(state, "vertical");
  else if (!state.vertical) state.vertical = createOverlay(target, "vertical");

  if (!horizontal && !vertical) {
    disposeTarget(target);
    return;
  }
  if (state.horizontal) updateOverlay(target, state.horizontal);
  if (state.vertical) updateOverlay(target, state.vertical);
}

function queueTargetUpdate(target: HTMLElement) {
  const state = states.get(target);
  if (!state || state.updateFrame !== undefined) return;
  state.updateFrame = window.requestAnimationFrame(() => {
    state.updateFrame = undefined;
    reconcileTarget(target);
  });
}

function observeTarget(target: HTMLElement) {
  const resizeObserver = new ResizeObserver(() => queueTargetUpdate(target));
  const mutationObserver = new MutationObserver(() => {
    const state = states.get(target);
    if (!state) return;
    resizeObserver.disconnect();
    resizeObserver.observe(target);
    Array.from(target.children).forEach((child) => {
      if (child instanceof HTMLElement) resizeObserver.observe(child);
    });
    queueTargetUpdate(target);
  });
  resizeObserver.observe(target);
  Array.from(target.children).forEach((child) => {
    if (child instanceof HTMLElement) resizeObserver.observe(child);
  });
  mutationObserver.observe(target, { childList: true, subtree: true, characterData: true });
  return { resizeObserver, mutationObserver };
}

function ensureState(target: HTMLElement) {
  let state = states.get(target);
  if (state) return state;
  const observers = observeTarget(target);
  state = { ...observers };
  states.set(target, state);
  return state;
}

function revealScrollbars(target: HTMLElement, horizontalOnly = false) {
  if (!target.isConnected) {
    disposeTarget(target);
    return;
  }
  const horizontal = hasOverflow(target, "horizontal");
  const vertical = hasOverflow(target, "vertical");
  if (!horizontal && !vertical) {
    disposeTarget(target);
    return;
  }

  const state = ensureState(target);
  if (horizontal && !state.horizontal) state.horizontal = createOverlay(target, "horizontal");
  if (vertical && !state.vertical) state.vertical = createOverlay(target, "vertical");
  reconcileTarget(target);
  activeTargets.add(target);
  state.horizontal?.track.classList.add("is-visible");
  if (!horizontalOnly) state.vertical?.track.classList.add("is-visible");
  if (state.idleTimer !== undefined) window.clearTimeout(state.idleTimer);
  state.idleTimer = window.setTimeout(() => {
    if (!target.isConnected) {
      disposeTarget(target);
      return;
    }
    if (hoveredHorizontalTarget !== target) state.horizontal?.track.classList.remove("is-visible");
    state.vertical?.track.classList.remove("is-visible");
    if (hoveredHorizontalTarget !== target) activeTargets.delete(target);
    state.idleTimer = undefined;
  }, IDLE_DELAY);
}

function findScrollableAncestor(start: EventTarget | null, axis?: ScrollAxis) {
  let current = start instanceof HTMLElement ? start : null;
  while (current && current !== document.body) {
    const owner = overlayTargets.get(current);
    if (owner && (!axis || hasOverflow(owner, axis))) return owner;
    if (axis ? hasOverflow(current, axis) : hasOverflow(current, "horizontal") || hasOverflow(current, "vertical")) return current;
    current = current.parentElement;
  }
  return null;
}

function updateHorizontalHover(start: EventTarget | null) {
  const next = findScrollableAncestor(start, "horizontal");
  if (next === hoveredHorizontalTarget) return;
  const previous = hoveredHorizontalTarget;
  hoveredHorizontalTarget = next;
  if (previous?.isConnected) revealScrollbars(previous, true);
  if (next) revealScrollbars(next, true);
}

document.addEventListener("pointerover", (event) => {
  if (event.pointerType === "mouse" || event.pointerType === "pen") updateHorizontalHover(event.target);
});
document.addEventListener("pointerout", (event) => {
  if (event.pointerType === "mouse" || event.pointerType === "pen") updateHorizontalHover(event.relatedTarget);
});

document.addEventListener("scroll", (event) => {
  activeTargets.forEach(queueTargetUpdate);
  if (event.target instanceof HTMLElement) revealScrollbars(event.target);
}, true);

document.addEventListener("focusin", (event) => {
  const target = findScrollableAncestor(event.target);
  if (target) revealScrollbars(target);
});

window.addEventListener("resize", () => activeTargets.forEach(queueTargetUpdate));
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") activeTargets.forEach(queueTargetUpdate);
});
