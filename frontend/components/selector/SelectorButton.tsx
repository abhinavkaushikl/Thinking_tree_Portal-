"use client";

/**
 * SelectorButton.
 *
 * Joins the reading page's existing floating rail rather than starting a second
 * floating system — same pill, same stock, same hairline as the tree toggle
 * directly beneath it. It is a reading tool, and it should look like the one
 * already there.
 */

import { motion, useReducedMotion } from "framer-motion";
import { useEffect, useState } from "react";

interface Props {
  enabled: boolean;
  onToggle: () => void;
}

export function SelectorButton({ enabled, onToggle }: Props) {
  const still = useReducedMotion();
  const [hint, setHint] = useState(false);

  /**
   * A one-line hint the first moment the mode comes on.
   *
   * Deliberately not a modal or a coach mark: the reader is mid-paragraph, and
   * the instruction is one short sentence. It carries role="status" so it is
   * announced rather than only seen — which is what lets it time out without
   * anyone missing it. The button's own pressed state is the durable signal.
   */
  useEffect(() => {
    if (!enabled) {
      setHint(false);
      return;
    }
    setHint(true);
    const id = setTimeout(() => setHint(false), 3600);
    return () => clearTimeout(id);
  }, [enabled]);

  return (
    <div className="selector-slot">
      <motion.button
        type="button"
        className="rail-pill selector-toggle"
        data-on={enabled ? "true" : undefined}
        aria-pressed={enabled}
        aria-label={enabled ? "Disable text selector" : "Enable text selector"}
        onClick={onToggle}
        data-cursor={enabled ? "Selector on" : "Select text"}
        initial={{ opacity: 0, x: -14 }}
        animate={{ opacity: 1, x: 0 }}
        transition={
          still
            ? { duration: 0.14 }
            : { type: "spring", stiffness: 260, damping: 28 }
        }
        whileTap={still ? undefined : { scale: 0.94 }}
      >
        {/* The glyph changes shape, not just colour, between states — a tick
            for on, a selection reticle for off — so the mode is legible
            without relying on the accent being perceivable. */}
        <svg viewBox="0 0 24 24" aria-hidden="true" className="rail-glyph">
          {enabled ? (
            <path d="M5 12.5 L10 17.5 L19 6.5" />
          ) : (
            <>
              {/* corner marks + an I-beam: the shape of a text selection */}
              <path d="M4 8 V5 H7 M17 5 H20 V8 M20 16 V19 H17 M7 19 H4 V16" />
              <path d="M12 8 V16 M10.5 8 H13.5 M10.5 16 H13.5" />
            </>
          )}
        </svg>
        <span className="rail-label">Selector</span>
      </motion.button>

      {hint && (
        <motion.p
          className="selector-hint"
          role="status"
          initial={still ? { opacity: 0 } : { opacity: 0, x: -6 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ duration: still ? 0.12 : 0.2 }}
        >
          Select text to interact with it
        </motion.p>
      )}
    </div>
  );
}
