"use client";

/**
 * The exploration map: root on top, branches down.
 *
 * SVG, not canvas. At this size (tens of nodes) SVG gives real DOM elements —
 * focusable, hoverable, announced by a screen reader — for no measurable cost,
 * and removes the hit-testing the canvas version had to do by hand.
 *
 * Positions are computed by lib/tidyTree; physics only animates nodes INTO
 * them. That split is deliberate: the layout should be predictable enough to
 * remember, while the motion still feels alive.
 */

import { motion, useReducedMotion } from "framer-motion";
import { useMemo } from "react";
import { type LayoutInput, tidyLayout } from "@/lib/tidyTree";

interface Props {
  items: LayoutInput[];
  onOpen: (id: string, label: string) => void;
}

const PAD = 96;

/** Stroke weight by depth: the trunk is heaviest, branches thin outward.
 *  A drawn diagram varies its line; a uniform hairline reads as CAD. */
const INK = [2.2, 1.6, 1.15, 0.9, 0.75];
const inkFor = (d: number) => INK[Math.min(d, INK.length - 1)];

export function TidyTree({ items, onOpen }: Props) {
  const still = useReducedMotion();
  const layout = useMemo(() => tidyLayout(items), [items]);

  if (!layout) return null;

  const { nodes, edges, width, height } = layout;
  const viewBox = `${-PAD} ${-PAD} ${width + PAD * 2} ${height + PAD * 2}`;

  return (
    <div className="tidy-wrap">
      <svg
        className="tidy"
        viewBox={viewBox}
        // Fits whatever is there; a tree of four nodes and one of forty both
        // fill the space without the reader hunting for a zoom control.
        preserveAspectRatio="xMidYMid meet"
        role="tree"
        aria-label="Your exploration map"
      >
        <g className="tidy-edges">
          {edges.map(({ from, to }) => (
            <motion.path
              key={`${from.id}-${to.id}`}
              // Leaves from just under the parent WORD and arrives just above
              // the child word — the strokes join the words themselves, not a
              // pair of dots, because the words are what the reader stopped on.
              // Leaves clear of the parent word's underline and arrives above
              // the child's cap height, so a stroke never grazes type.
              d={`M ${from.x} ${from.y + 20}
                  C ${from.x} ${from.y + 60}, ${to.x} ${to.y - 52}, ${to.x} ${to.y - 22}`}
              className="tidy-edge"
              strokeWidth={inkFor(to.depth)}
              initial={still ? false : { pathLength: 0, opacity: 0 }}
              animate={{ pathLength: 1, opacity: 1 }}
              // One orchestrated sketch: the tree draws outward from the root,
              // each generation following the one before it.
              transition={
                still
                  ? { duration: 0 }
                  : {
                      pathLength: { duration: 0.5, ease: [0.33, 0.8, 0.3, 1] },
                      opacity: { duration: 0.2 },
                      delay: 0.09 * to.depth,
                    }
              }
            />
          ))}
        </g>

        <g className="tidy-nodes">
          {nodes.map((n) => (
            <motion.g
              key={n.id}
              className="tidy-node"
              data-kind={n.kind}
              data-explored={n.explored ? "true" : undefined}
              // Springs in from slightly above its resting place, staggered by
              // depth, so the tree visibly grows downward from the root.
              initial={still ? false : { opacity: 0, y: n.y - 14, x: n.x }}
              animate={{ opacity: 1, y: n.y, x: n.x }}
              transition={
                still
                  ? { duration: 0 }
                  : {
                      type: "spring",
                      stiffness: 300,
                      damping: 26,
                      mass: 0.7,
                      // Lands just after its incoming stroke finishes drawing.
                      delay: 0.09 * n.depth + 0.22,
                    }
              }
              onClick={() => n.kind === "term" && onOpen(n.id, n.label)}
              role="treeitem"
              aria-level={n.depth + 1}
              tabIndex={n.kind === "term" ? 0 : -1}
              onKeyDown={(e) => {
                if (n.kind === "term" && (e.key === "Enter" || e.key === " ")) {
                  e.preventDefault();
                  onOpen(n.id, n.label);
                }
              }}
            >
              {/* The word IS the node. Only a page carries an ink anchor,
                  because a page is structure rather than something read. */}
              <circle className="tidy-hit" r={34} />
              {n.kind === "page" && <circle className="tidy-anchor" r={3.5} />}
              {/* Opened words carry an underline as type decoration rather
                  than a drawn rule, so it scales with the word instead of
                  being a fixed stub that is short under "immune response" and
                  wide under "T-cell". */}
              <text
                className="tidy-label"
                data-underline={n.kind === "term" && n.explored ? "true" : undefined}
                y={n.kind === "page" ? 20 : 6}
              >
                {n.label.length > 28 ? `${n.label.slice(0, 27)}…` : n.label}
              </text>

            </motion.g>
          ))}
        </g>
      </svg>
    </div>
  );
}
