"use client";

/**
 * The book, and the light it casts.
 *
 * In the reference this is the only light in the frame — small, high, and far
 * away, lighting a whole landscape from a few hundred pixels of warmth. That
 * ratio is the point: the glyph stays tiny and the glow reaches across the
 * page. Making the book bigger would turn it into a logo.
 *
 * Three nested falloffs rather than one, because a single radial gradient
 * reads as a flat disc. Real light falls off fast near the source and slowly
 * far from it, and stacking gradients at different radii is how you get that
 * curve out of CSS.
 *
 * The breathing was originally a 4% swing over eight seconds, which is a
 * still image with extra CPU. A candle does not hold steady — it wavers, and
 * the light it throws wavers further than the flame does. So the glyph moves a
 * little and the halo around it moves more, on a different period, so the two
 * never sync into a pulse.
 */

import { motion, useReducedMotion } from "framer-motion";
import { spring } from "@/motion/springs";

export function GoldenSource() {
  const still = useReducedMotion();

  return (
    <div className="au-source" aria-hidden="true">
      {/* The reach. Painted, not animated — a moving glow of this size would
          be repainting a quarter of the screen every frame. */}
      <div className="au-halo au-halo-far" />
      <div className="au-halo au-halo-mid" />

      <motion.div
        className="au-book"
        initial={still ? { opacity: 0 } : { opacity: 0, scale: 0.7, y: 10 }}
        animate={still ? { opacity: 1 } : { opacity: 1, scale: 1, y: 0 }}
        transition={still ? { duration: 0.3 } : { ...spring.gentle, delay: 0.25 }}
      >
        <motion.div
          className="au-book-breathe"
          animate={
            still ? undefined : { opacity: [0.86, 1, 0.9, 1, 0.86], y: [0, -3, 1, -2, 0] }
          }
          transition={
            still ? undefined : { duration: 6.5, repeat: Infinity, ease: "easeInOut" }
          }
        >
          {/* The thrown light wavers more than the source, and on a period
              that does not divide into it — otherwise the two lock into a
              single visible pulse. */}
          <motion.div
            className="au-halo au-halo-near"
            animate={still ? undefined : { opacity: [0.75, 1, 0.82, 1, 0.75], scale: [1, 1.12, 1.03, 1.09, 1] }}
            transition={still ? undefined : { duration: 9.2, repeat: Infinity, ease: "easeInOut" }}
          />
          {/* An open book, drawn as two lit leaves. Filled rather than
              stroked: it is a light source, not an icon. */}
          <svg viewBox="0 0 40 30" className="au-book-glyph">
            <path
              d="M20 8.6 C 17 5.4, 11.5 4.2, 6 5.2 L6 22.4 C 11.5 21.4, 17 22.6, 20 25.6 Z"
              fill="url(#leaf)"
            />
            <path
              d="M20 8.6 C 23 5.4, 28.5 4.2, 34 5.2 L34 22.4 C 28.5 21.4, 23 22.6, 20 25.6 Z"
              fill="url(#leaf)"
            />
            <path d="M20 8.6 V25.6" stroke="#7a5a24" strokeWidth="0.5" opacity=".5" />
            <defs>
              <linearGradient id="leaf" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#fff3d6" />
                <stop offset="100%" stopColor="#e0b978" />
              </linearGradient>
            </defs>
          </svg>
        </motion.div>
      </motion.div>
    </div>
  );
}
