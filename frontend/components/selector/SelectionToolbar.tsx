"use client";

/**
 * SelectionToolbar.
 *
 * The contextual row that appears beside a selection. It measures itself and
 * reports its size up, because the manager cannot place it correctly without
 * knowing how tall it actually is — and on a narrow screen the row wraps, so a
 * hardcoded height would put it straight over the words it points at.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useLayoutEffect, useRef } from "react";
import type { ToolbarPosition } from "@/lib/selection";
import {
  MORE_ACTION,
  SELECTION_ACTIONS,
  type SelectionAction,
  type SelectionActionId,
} from "./actions";

interface Props {
  position: ToolbarPosition | null;
  selectedText: string;
  activeAction: string | null;
  onAction: (id: SelectionActionId) => void;
  onMeasure: (size: { width: number; height: number }) => void;
  /** Held while a button is pressed so the selection survives the click. */
  onHold: (holding: boolean) => void;
}

export function SelectionToolbar({
  position,
  selectedText,
  activeAction,
  onAction,
  onMeasure,
  onHold,
}: Props) {
  const still = useReducedMotion();
  const ref = useRef<HTMLDivElement>(null);
  const open = Boolean(position && selectedText);

  // Measured in a layout effect so the size is reported before paint — the
  // toolbar is never briefly visible in the wrong place.
  useLayoutEffect(() => {
    if (!open || !ref.current) return;
    const { width, height } = ref.current.getBoundingClientRect();
    if (width && height) onMeasure({ width, height });
  }, [open, onMeasure, selectedText]);

  const all: SelectionAction[] = [...SELECTION_ACTIONS, MORE_ACTION];

  return (
    <AnimatePresence>
      {open && position && (
        <motion.div
          ref={ref}
          className="sel-toolbar"
          data-placement={position.placement}
          role="toolbar"
          aria-label={`Actions for the selected text`}
          style={{ left: position.x, top: position.y }}
          initial={still ? { opacity: 0 } : { opacity: 0, scale: 0.96, y: position.placement === "above" ? 4 : -4 }}
          animate={still ? { opacity: 1 } : { opacity: 1, scale: 1, y: 0 }}
          exit={still ? { opacity: 0 } : { opacity: 0, scale: 0.98, transition: { duration: 0.1 } }}
          transition={still ? { duration: 0.12 } : { duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
          /* Pressing the toolbar must not collapse the selection it acts on.
             preventDefault here stops the browser moving focus out of the text,
             which is what would clear it before the handler ever runs. */
          onPointerDown={(e) => {
            e.preventDefault();
            onHold(true);
          }}
          onPointerUp={() => onHold(false)}
          onPointerLeave={() => onHold(false)}
        >
          {all.map((action) => (
            <button
              key={action.id}
              type="button"
              className="sel-action"
              data-id={action.id}
              data-pressed={activeAction === action.id ? "true" : undefined}
              aria-label={action.hint}
              onClick={() => onAction(action.id)}
            >
              {action.label}
            </button>
          ))}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
