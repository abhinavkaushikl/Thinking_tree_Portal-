"use client";

/**
 * Tree-mode toggle.
 *
 * Sits on the left, opposite the explanation panel, so the two halves of the
 * interface are spatially distinct: understanding arrives on the right, the map
 * of where you have been opens on the left.
 *
 * Hidden until there is something to map. A toggle that opens an empty tree
 * teaches the reader it is not worth pressing, and they stop looking at it.
 */

import { motion } from "framer-motion";

interface Props {
  open: boolean;
  count: number;
  onToggle: () => void;
}

export function TreeModeToggle({ open, count, onToggle }: Props) {
  if (count === 0) return null;

  return (
    <motion.button
      type="button"
      className="rail-pill tree-toggle"
      data-open={open ? "true" : undefined}
      onClick={onToggle}
      aria-pressed={open}
      aria-label={open ? "Close your exploration map" : "Open your exploration map"}
      data-cursor={open ? "Close" : "Your map"}
      initial={{ opacity: 0, x: -14 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ type: "spring", stiffness: 260, damping: 28 }}
      whileTap={{ scale: 0.94 }}
    >
      {/* Three nodes and two links — the shape of the thing it opens, drawn
          rather than labelled with an icon font. */}
      <svg viewBox="0 0 24 24" aria-hidden="true" className="rail-glyph tree-toggle-glyph">
        <path d="M7 12 L15 6 M7 12 L15 18" />
        <circle cx="7" cy="12" r="3" />
        <circle cx="16" cy="6" r="2.2" />
        <circle cx="16" cy="18" r="2.2" />
      </svg>
      <span className="rail-label tree-toggle-label">Tree</span>
      <span className="tree-toggle-count">{count}</span>
    </motion.button>
  );
}
