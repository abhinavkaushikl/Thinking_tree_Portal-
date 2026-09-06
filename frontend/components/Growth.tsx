"use client";

/**
 * The waiting state, which is not a spinner.
 *
 * A tree grows out of the topic while the model works, and the system
 * reports what it is doing in its own voice. The sketch is deliberately
 * generic — the real structure replaces it the moment it arrives.
 */

import { motion, useReducedMotion } from "framer-motion";
import { useMemo } from "react";
import { GROWTH_STAGES } from "@/lib/store";

interface Sprout {
  x: number;
  y: number;
  r: number;
  parent: { x: number; y: number };
  at: number;
}

/** A small radial arrangement: three limbs, each forking twice. */
function useSprouts(): Sprout[] {
  return useMemo(() => {
    const out: Sprout[] = [];
    const root = { x: 0, y: 0 };
    const limbs = [-125, -60, -18].map((deg, i) => {
      const a = (deg * Math.PI) / 180;
      const node = { x: Math.cos(a) * 74, y: Math.sin(a) * 74 };
      out.push({ ...node, r: 4.5, parent: root, at: 0.5 + i * 0.42 });
      return { node, a, i };
    });

    limbs.forEach(({ node, a, i }) => {
      for (let k = 0; k < 2; k++) {
        const spread = (k === 0 ? -0.42 : 0.4) + (i - 1) * 0.05;
        const leaf = {
          x: node.x + Math.cos(a + spread) * 58,
          y: node.y + Math.sin(a + spread) * 58,
        };
        out.push({ ...leaf, r: 2.8, parent: node, at: 1.9 + i * 0.4 + k * 0.28 });
      }
    });

    return out;
  }, []);
}

export function Growth({ topic, stage }: { topic: string; stage: number }) {
  const sprouts = useSprouts();
  const still = useReducedMotion();

  return (
    <motion.div
      className="growth"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={still ? { opacity: 0 } : { opacity: 0, filter: "blur(14px)" }}
      transition={{ duration: still ? 0.2 : 0.9, ease: [0.16, 1, 0.3, 1] }}
    >
      <svg viewBox="-190 -150 380 300" width="380" height="300" aria-hidden="true">
        {sprouts.map((s, i) => (
          <motion.line
            key={`e${i}`}
            x1={s.parent.x}
            y1={s.parent.y}
            x2={s.x}
            y2={s.y}
            stroke="rgba(111, 227, 214, .34)"
            strokeWidth={s.r > 3 ? 1.1 : 0.7}
            initial={{ pathLength: 0, opacity: 0 }}
            animate={{ pathLength: 1, opacity: 1 }}
            transition={{ duration: 1.5, delay: s.at, ease: [0.16, 1, 0.3, 1] }}
          />
        ))}

        {sprouts.map((s, i) => (
          <motion.circle
            key={`n${i}`}
            cx={s.x}
            cy={s.y}
            r={s.r}
            fill="#6fe3d6"
            initial={{ scale: 0, opacity: 0 }}
            animate={{ scale: 1, opacity: 0.85 }}
            transition={{ type: "spring", stiffness: 150, damping: 13, delay: s.at + 1.2 }}
            style={{ transformOrigin: `${s.x}px ${s.y}px`, filter: "drop-shadow(0 0 6px rgba(111,227,214,.8))" }}
          />
        ))}

        {/* The seed: already there, pulsing, waiting for its branches.

            The pulse is the one animation on this screen that never stops, and
            MotionConfig cannot switch it off on its own — it would drop the
            scale and leave the opacity blinking forever, which is the part that
            actually draws the eye. So reduced motion gets a seed that is simply
            lit and still. */}
        <motion.circle
          cx={0}
          cy={0}
          r={9}
          fill="#8ff2e6"
          animate={still ? { scale: 1, opacity: 0.9 } : { scale: [1, 1.16, 1], opacity: [0.85, 1, 0.85] }}
          transition={still ? { duration: 0 } : { duration: 2.6, repeat: Infinity, ease: "easeInOut" }}
          style={{ transformOrigin: "0px 0px", filter: "drop-shadow(0 0 16px rgba(143,242,230,.9))" }}
        />
      </svg>

      <p className="growth-topic">{topic}</p>

      <ol className="growth-stages">
        {GROWTH_STAGES.map((label, i) => (
          <li
            key={label}
            className="growth-stage"
            data-state={i === stage ? "active" : i < stage ? "done" : "waiting"}
          >
            {label}
          </li>
        ))}
      </ol>
    </motion.div>
  );
}
