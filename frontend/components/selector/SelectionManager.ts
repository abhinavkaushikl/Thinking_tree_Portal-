"use client";

/**
 * SelectionManager.
 *
 * Owns the selection state model and nothing else — it does not render, and it
 * does not know what an action does. The native Selection API does the actual
 * selecting; this watches it, decides when a selection is worth a toolbar, and
 * keeps the geometry current as the page moves underneath it.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  clearSelection,
  getSelectedText,
  getSelectionContext,
  getSelectionPosition,
  getSelectionRects,
  isSelectionInsideReader,
  type Rect,
  type ToolbarPosition,
} from "@/lib/selection";

export interface SelectionSnapshot {
  text: string;
  /**
   * The live range. Held because a future side panel will want to point back at
   * the exact words; it is NOT used for geometry after capture, since a range
   * held across a re-render can outlive the nodes it addresses.
   */
  range: Range | null;
  rects: Rect[];
  context: string | null;
}

const EMPTY: SelectionSnapshot = { text: "", range: null, rects: [], context: null };

/** Below this the toolbar is more disruptive than useful — a stray click-drag. */
const MIN_CHARS = 1;

export function useSelectionManager({
  enabled,
  rootRef,
}: {
  enabled: boolean;
  rootRef: React.RefObject<HTMLElement | null>;
}) {
  const [selection, setSelection] = useState<SelectionSnapshot>(EMPTY);
  const [position, setPosition] = useState<ToolbarPosition | null>(null);
  const [activeAction, setActiveAction] = useState<string | null>(null);

  /**
   * The toolbar measures itself and reports back, so positioning uses its real
   * size rather than a guess. A guess is wrong the moment the row wraps on a
   * narrow screen, and a toolbar positioned from a wrong height lands over the
   * text it is pointing at.
   */
  const toolbarSize = useRef({ width: 0, height: 0 });

  /** Set while a toolbar button is being pressed — see the pointerdown guard. */
  const holdingRef = useRef(false);

  const reposition = useCallback((rects: Rect[]) => {
    if (!rects.length) {
      setPosition(null);
      return;
    }
    setPosition(
      getSelectionPosition(rects, toolbarSize.current, {
        width: window.innerWidth,
        height: window.innerHeight,
      }),
    );
  }, []);

  const reportToolbarSize = useCallback(
    (size: { width: number; height: number }) => {
      const prev = toolbarSize.current;
      if (prev.width === size.width && prev.height === size.height) return;
      toolbarSize.current = size;
      // Re-place with the real measurement. Reading rects off the live
      // selection rather than state keeps this correct even mid-drag.
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return;
      reposition(getSelectionRects(sel.getRangeAt(0)));
    },
    [reposition],
  );

  const dismiss = useCallback(
    (alsoClearNative: boolean) => {
      setSelection(EMPTY);
      setPosition(null);
      setActiveAction(null);
      if (alsoClearNative) clearSelection();
    },
    [],
  );

  /**
   * Commit whatever is currently selected.
   *
   * Runs on pointer/key release rather than on every selectionchange: a toolbar
   * that tracks the drag flickers along under the cursor and lands somewhere
   * arbitrary. Reading finishes, then the tool appears.
   */
  const commit = useCallback(() => {
    if (!enabled) return;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      dismiss(false);
      return;
    }
    const range = sel.getRangeAt(0);
    if (!isSelectionInsideReader(range, rootRef.current)) {
      dismiss(false);
      return;
    }
    const text = getSelectedText(sel);
    if (text.length < MIN_CHARS) {
      dismiss(false);
      return;
    }
    const rects = getSelectionRects(range);
    if (!rects.length) {
      dismiss(false);
      return;
    }
    setSelection({
      text,
      range,
      rects,
      context: getSelectionContext(range, rootRef.current),
    });
    setActiveAction(null);
    reposition(rects);
  }, [enabled, rootRef, dismiss, reposition]);

  /* --- committing ------------------------------------------------------ */

  useEffect(() => {
    if (!enabled) return;
    // pointerup covers mouse, pen and the tap that ends a touch selection;
    // keyup covers shift+arrow, which is the only way a keyboard user selects.
    const onPointerUp = () => {
      if (holdingRef.current) return; // a press on the toolbar, not on prose
      // Deferred a frame: on pointerup the engine has not always finished
      // updating the selection, and reading it synchronously returns the
      // previous state on WebKit.
      requestAnimationFrame(commit);
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.key === "Shift" || e.key.startsWith("Arrow") || e.key === "a") commit();
    };
    document.addEventListener("pointerup", onPointerUp);
    document.addEventListener("keyup", onKeyUp);
    return () => {
      document.removeEventListener("pointerup", onPointerUp);
      document.removeEventListener("keyup", onKeyUp);
    };
  }, [enabled, commit]);

  /**
   * Collapse clears the toolbar.
   *
   * A plain click inside the prose empties the selection without any pointerup
   * worth committing, and the toolbar has to go with it.
   */
  useEffect(() => {
    if (!enabled) return;
    const onChange = () => {
      if (holdingRef.current) return;
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed) {
        setSelection((prev) => (prev.text ? EMPTY : prev));
        setPosition((prev) => (prev ? null : prev));
      }
    };
    document.addEventListener("selectionchange", onChange);
    return () => document.removeEventListener("selectionchange", onChange);
  }, [enabled]);

  /* --- keeping the toolbar where it belongs ---------------------------- */

  useEffect(() => {
    if (!enabled || !selection.text) return;

    // Re-derived from the live range, not from stored rects: the stored ones
    // describe where the text was before the page scrolled.
    let frame = 0;
    const recalc = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const sel = window.getSelection();
        if (!sel || sel.isCollapsed || sel.rangeCount === 0) return;
        const rects = getSelectionRects(sel.getRangeAt(0));
        if (!rects.length) return;
        setSelection((prev) => ({ ...prev, rects }));
        reposition(rects);
      });
    };

    // Capture phase so a scroll inside the article is caught as well as one on
    // the window; passive because none of this ever calls preventDefault.
    window.addEventListener("scroll", recalc, { passive: true, capture: true });
    window.addEventListener("resize", recalc, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", recalc, { capture: true });
      window.removeEventListener("resize", recalc);
    };
  }, [enabled, selection.text, reposition]);

  /* --- leaving the mode ------------------------------------------------ */

  // Turning the Selector off returns the page to plain reading. The native
  // selection is dropped too: leaving text highlighted after the tool that
  // highlighted it has gone reads as a stuck state.
  useEffect(() => {
    if (!enabled) dismiss(true);
  }, [enabled, dismiss]);

  /**
   * Held while a toolbar button is pressed.
   *
   * The toolbar also calls preventDefault on pointerdown so focus never leaves
   * the text, but that alone does not stop this hook's own pointerup handler
   * from firing and re-committing an unchanged selection. Both are needed.
   */
  const holdToolbar = useCallback((holding: boolean) => {
    holdingRef.current = holding;
  }, []);

  return {
    /** §10 state model. */
    selectedText: selection.text,
    selectionRange: selection.range,
    selectionRects: selection.rects,
    selectionContext: selection.context,
    selectionPosition: position,
    activeAction,

    setActiveAction,
    reportToolbarSize,
    holdToolbar,
    dismiss,
  };
}
