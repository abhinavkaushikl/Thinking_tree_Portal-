/**
 * Motion constants.
 *
 * One place, so two components that should feel the same actually do. Springs
 * were previously written inline at every call site, which is how a codebase
 * ends up with six subtly different notions of "quick".
 *
 * These are starting points chosen by physical metaphor, not a palette to
 * sprinkle. A drawer is heavy because a drawer IS heavy; a button is dense
 * because rubber is dense. If a component does not match one of these
 * metaphors, give it its own values and say why — do not reach for the
 * nearest name.
 *
 * There are two motion systems in this app and the split is deliberate:
 *
 *   framer-motion (here)  — component interaction. Declarative, tied to React
 *                           state, unmounts cleanly with AnimatePresence.
 *   lib/physics.ts        — the canvas render loop and pointer-driven ambient
 *                           motion. One shared rAF writing straight to nodes,
 *                           which framer cannot do and should not try to.
 *
 * The boundary is "does React know about this value?" — if yes, it lives here.
 */

import type { Transition } from "framer-motion";

export const spring = {
  /** Ambient and atmospheric. Slow, soft, never urgent. */
  gentle: {
    type: "spring",
    stiffness: 120,
    damping: 20,
    mass: 0.8,
  },

  /** Anything answering a click directly. Arrives before you finish looking. */
  responsive: {
    type: "spring",
    stiffness: 420,
    damping: 28,
    mass: 0.55,
  },

  /** Surfaces with area — panels, sheets, the form column. Has weight. */
  heavy: {
    type: "spring",
    stiffness: 180,
    damping: 25,
    mass: 1.15,
  },

  /**
   * Dense rubber. Damping is below critical (2·√500 ≈ 45), which is what
   * gives the small overshoot on release — press, compress, spring back,
   * settle. Enough to feel, not enough to wobble.
   */
  press: {
    type: "spring",
    stiffness: 500,
    damping: 25,
    mass: 0.55,
  },

  /** Only where a rebound is the point. Rarely the right answer. */
  elastic: {
    type: "spring",
    stiffness: 300,
    damping: 15,
    mass: 0.7,
  },
} satisfies Record<string, Transition>;

/**
 * Press behaviour for a dense control.
 *
 * The downward nudge is what separates "pressed" from "shrunk" — a button
 * that only scales reads as receding, not as being pushed.
 */
export const pressable = {
  whileTap: { scale: 0.96, y: 1 },
  transition: spring.press,
} as const;

/**
 * A group whose children arrive in sequence.
 *
 * 60ms is under the threshold where it reads as a queue and over the one where
 * it reads as a single block, so the form appears to assemble rather than to
 * appear.
 */
export const stagger = (delayChildren = 0.1, staggerChildren = 0.06) => ({
  hidden: {},
  shown: { transition: { delayChildren, staggerChildren } },
});

/** One member of a staggered group. Rises a little, on the ambient spring. */
export const rise = {
  hidden: { opacity: 0, y: 14 },
  shown: { opacity: 1, y: 0, transition: spring.gentle },
};

/** The reduced-motion counterpart: same end state, no travel. */
export const riseStill = {
  hidden: { opacity: 0 },
  shown: { opacity: 1, transition: { duration: 0.18 } },
};
