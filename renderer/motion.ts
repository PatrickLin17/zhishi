import type { Transition } from "motion/react";

/** Every modal overlay shares one rhythm so dialogs never open faster or
 *  slower than each other just because they were written on different days. */
export const OVERLAY_BACKDROP_TRANSITION: Transition = { duration: 0.2, ease: [0.16, 1, 0.3, 1] };
export const OVERLAY_PANEL_TRANSITION: Transition = { type: "spring", bounce: 0, duration: 0.32 };
/** Full-page covers travel further than a dialog panel, so they keep their own
 *  slightly longer settle instead of borrowing the dialog rhythm. */
export const OVERLAY_COVER_TRANSITION: Transition = { type: "spring", bounce: 0, duration: 0.36 };
