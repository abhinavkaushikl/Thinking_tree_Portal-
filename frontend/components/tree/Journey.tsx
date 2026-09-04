"use client";

/**
 * EXPLORE on a small screen.
 *
 * A constellation you can't comfortably pan with a thumb is worse than a
 * path you can scroll, so below the breakpoint the same tree is rendered
 * as a vertical descent — same nodes, same order, same destinations.
 */

import { motion } from "framer-motion";
import type { KnowledgeTree } from "@/lib/parse";

export function Journey({
  tree,
  visited,
  onOpen,
}: {
  tree: KnowledgeTree;
  visited: string[];
  onOpen: (id: string) => void;
}) {
  const root = tree.nodes[tree.rootId];
  const seen = new Set(visited);

  return (
    <motion.div
      className="journey"
      initial={{ opacity: 0, y: 18 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }}
    >
      <header className="journey-head">
        <p className="kicker">Your knowledge tree</p>
        <h1>{root.label}</h1>
      </header>

      {root.childIds.map((branchId) => {
        const branch = tree.nodes[branchId];
        return (
          <div className="journey-limb" key={branchId}>
            <button
              type="button"
              className="journey-node"
              data-kind="branch"
              data-visited={seen.has(branchId)}
              onClick={() => onOpen(branchId)}
            >
              <span className="label">{branch.label}</span>
              {branch.detail && <span className="detail">{branch.detail}</span>}
            </button>

            <div className="journey-leaves">
              {branch.childIds.map((leafId) => {
                const leaf = tree.nodes[leafId];
                return (
                  <button
                    key={leafId}
                    type="button"
                    className="journey-node"
                    data-kind="leaf"
                    data-visited={seen.has(leafId)}
                    onClick={() => onOpen(leafId)}
                  >
                    <span className="label">{leaf.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        );
      })}
    </motion.div>
  );
}
