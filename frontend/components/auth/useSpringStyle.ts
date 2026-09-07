"use client";

/**
 * Real springs, driven by the app's own integrator.
 *
 * Not framer-motion: this page's motion is meant to feel the same as the
 * cursor and the cosmos, which run on lib/physics. A second animation engine
 * on the same screen produces two subtly different notions of weight, and the
 * mismatch is exactly the thing that reads as "not quite right".
 *
 * Writes straight to the DOM node each frame rather than through React state.
 * A spring settling over ~600ms is ~36 renders of the whole form otherwise,
 * and none of them change anything React needs to know about.
 */

import { useEffect, useRef } from "react";
import { Spring, Spring2, onTick, prefersReducedMotion } from "@/lib/physics";

interface Config {
  stiffness?: number;
  damping?: number;
  mass?: number;
}

/**
 * One spring, applied to a node by a caller-supplied writer.
 *
 * `target` is read on every render, so it can be driven by ordinary state —
 * focus, validity, hover — while the animation between values stays physical.
 */
export function useSpringStyle<T extends HTMLElement>(
  target: number,
  apply: (node: T, value: number) => void,
  config: Config = {},
  initial = target,
) {
  const ref = useRef<T>(null);
  const spring = useRef<Spring | null>(null);
  const applyRef = useRef(apply);
  applyRef.current = apply;

  if (spring.current === null) spring.current = new Spring(initial, config);

  useEffect(() => {
    const s = spring.current!;
    const node = ref.current;
    if (!node) return;

    // Reduced motion still gets the end state — the information a spring
    // carries is where it lands, and only the travel is withheld.
    if (prefersReducedMotion()) {
      s.snap(target);
      applyRef.current(node, s.value);
      return;
    }

    s.set(target);
    // Deleting from the subscriber Set mid-iteration is safe, and it is what
    // keeps a settled form off the shared rAF loop entirely — a login screen
    // sitting idle should cost nothing per frame.
    let stop: (() => void) | null = null;
    stop = onTick((dt) => {
      applyRef.current(node, s.step(dt));
      if (s.settled) stop?.();
    });
    return () => stop?.();
  }, [target]);

  return ref;
}

/**
 * A node that drifts with the pointer.
 *
 * The whole point of the split screen is that the form floats in front of a
 * live sky. A little parallax is what sells that; a lot of it makes a form
 * you have to chase, so `depth` stays small.
 */
export function usePointerDrift<T extends HTMLElement>(depth = 10) {
  const ref = useRef<T>(null);

  useEffect(() => {
    const node = ref.current;
    if (!node || prefersReducedMotion()) return;

    const s = new Spring2(0, 0, { stiffness: 60, damping: 18 });
    const onMove = (e: PointerEvent) => {
      // Normalised to -1..1 from the centre of the viewport.
      s.set(
        (e.clientX / window.innerWidth) * 2 - 1,
        (e.clientY / window.innerHeight) * 2 - 1,
      );
    };
    // Coarse pointers have no hover position to follow, and a phone tilting is
    // not the same gesture — this is a mouse affordance only.
    const fine = window.matchMedia("(pointer: fine)").matches;
    if (!fine) return;

    window.addEventListener("pointermove", onMove, { passive: true });
    const stop = onTick((dt) => {
      s.step(dt);
      node.style.transform = `translate3d(${(-s.x.value * depth).toFixed(2)}px, ${(-s.y.value * depth).toFixed(2)}px, 0)`;
    });

    return () => {
      window.removeEventListener("pointermove", onMove);
      stop();
      node.style.transform = "";
    };
  }, [depth]);

  return ref;
}

/**
 * A control that leans toward the cursor as it approaches.
 *
 * Only within `radius`, and only a few pixels: the button is reaching for you,
 * not running away. Beyond the radius the spring targets zero and it settles
 * back on its own.
 */
export function useMagnetic<T extends HTMLElement>(radius = 120, pull = 0.28) {
  const ref = useRef<T>(null);

  useEffect(() => {
    const node = ref.current;
    if (!node || prefersReducedMotion()) return;
    if (!window.matchMedia("(pointer: fine)").matches) return;

    const s = new Spring2(0, 0, { stiffness: 190, damping: 20 });

    const onMove = (e: PointerEvent) => {
      const r = node.getBoundingClientRect();
      const dx = e.clientX - (r.left + r.width / 2);
      const dy = e.clientY - (r.top + r.height / 2);
      if (Math.hypot(dx, dy) < radius) s.set(dx * pull, dy * pull);
      else s.set(0, 0);
    };

    window.addEventListener("pointermove", onMove, { passive: true });
    const stop = onTick((dt) => {
      s.step(dt);
      node.style.transform = `translate3d(${s.x.value.toFixed(2)}px, ${s.y.value.toFixed(2)}px, 0)`;
    });

    return () => {
      window.removeEventListener("pointermove", onMove);
      stop();
      node.style.transform = "";
    };
  }, [radius, pull]);

  return ref;
}
