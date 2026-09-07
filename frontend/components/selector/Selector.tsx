"use client";

/**
 * Selector — the assembled layer.
 *
 * One place that joins the button, the manager and the toolbar, so the reading
 * page mounts a single component and knows nothing about the pieces. Everything
 * below this file is UI: the only thing that reaches outward is
 * handleSelectionAction, which is currently a mock.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { SelectionToolbar } from "./SelectionToolbar";
import { SelectorButton } from "./SelectorButton";
import { useSelectionManager } from "./SelectionManager";
import {
  actionToastMessage,
  handleSelectionAction,
  type SelectionActionId,
  type SelectionActionPayload,
} from "./actions";

interface Props {
  enabled: boolean;
  onToggle: () => void;
  /** The reading content. Selections outside it are ignored. */
  rootRef: React.RefObject<HTMLElement | null>;
  /** Which lesson is open, carried through to the action payload. */
  documentId: string | null;
  /**
   * Where a real action goes.
   *
   * Explain is answered by the explanation agent and rendered in the side
   * panel; the page owns that panel, so the request is raised rather than made
   * here. Anything this returns false for falls through to the mock, which is
   * still where Define and Save live.
   */
  onExplain?: (payload: SelectionActionPayload) => void;
}

export function Selector({ enabled, onToggle, rootRef, documentId, onExplain }: Props) {
  const still = useReducedMotion();
  const [toast, setToast] = useState<string | null>(null);
  /**
   * The toolbar and the toast are portalled to the body.
   *
   * The button belongs in the floating rail, but the rail is offset with
   * `translate`, and any transform on an ancestor makes that ancestor the
   * containing block for `position: fixed` descendants — the toolbar would be
   * placed relative to a 40px pill instead of the viewport, which puts it
   * nowhere near the text. The portal steps out of that ancestry entirely.
   */
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const {
    selectedText,
    selectionRects,
    selectionContext,
    selectionPosition,
    activeAction,
    setActiveAction,
    reportToolbarSize,
    holdToolbar,
    dismiss,
  } = useSelectionManager({ enabled, rootRef });

  const onAction = useCallback(
    (action: SelectionActionId) => {
      if (!selectedText) return;
      const payload = {
        action,
        selectedText,
        context: selectionContext,
        documentId,
        rects: selectionRects,
        timestamp: Date.now(),
      };
      // Pressed state first so the button acknowledges before anything else.
      setActiveAction(action);

      if (action === "explain" && onExplain) {
        // The panel is the acknowledgement — it opens immediately with its own
        // waiting state, so a toast on top of it would say the same thing twice.
        onExplain(payload);
        return;
      }

      // Define and Save are still UI-only.
      handleSelectionAction(payload);
      setToast(actionToastMessage(payload));
    },
    [
      selectedText,
      selectionContext,
      selectionRects,
      documentId,
      setActiveAction,
      onExplain,
    ],
  );

  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), 2400);
    return () => clearTimeout(id);
  }, [toast]);

  // The mode outlives any one selection: clicking away in the prose clears the
  // toolbar but leaves the Selector on, so the reader can immediately select
  // something else. Only the toggle turns it off.
  useEffect(() => {
    if (!enabled) setToast(null);
  }, [enabled]);

  const layer = (
    <>
      <SelectionToolbar
        position={selectionPosition}
        selectedText={selectedText}
        activeAction={activeAction}
        onAction={onAction}
        onMeasure={reportToolbarSize}
        onHold={holdToolbar}
      />

      <AnimatePresence>
        {toast && (
          <motion.p
            className="sel-toast"
            role="status"
            initial={still ? { opacity: 0 } : { opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={still ? { opacity: 0 } : { opacity: 0, y: 6, transition: { duration: 0.12 } }}
            transition={{ duration: still ? 0.12 : 0.2, ease: [0.16, 1, 0.3, 1] }}
            onClick={() => setToast(null)}
          >
            {toast}
          </motion.p>
        )}
      </AnimatePresence>
    </>
  );

  return (
    <>
      <SelectorButton enabled={enabled} onToggle={onToggle} />
      {mounted && createPortal(layer, document.body)}

      {/* Escape leaves the mode without hunting for the button — the same key
          that closes the panel and the map. */}
      <EscapeToExit enabled={enabled} onExit={onToggle} onDismiss={() => dismiss(true)} />
    </>
  );
}

/**
 * Escape steps out one level at a time: first the selection, then the mode.
 * Matching the term panel, where Escape goes up rather than straight out.
 */
function EscapeToExit({
  enabled,
  onExit,
  onDismiss,
}: {
  enabled: boolean;
  onExit: () => void;
  onDismiss: () => void;
}) {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed) onDismiss();
      else onExit();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [enabled, onExit, onDismiss]);
  return null;
}
