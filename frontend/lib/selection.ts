/**
 * Selection utilities.
 *
 * Everything here is pure and DOM-only: no React, no services, no knowledge of
 * what an action eventually does. The Selector feature is a reading tool, and
 * the maths that places a toolbar next to a range should not have to change
 * when the thing behind that toolbar becomes an agent.
 */

/**
 * A plain rectangle.
 *
 * `getClientRects()` hands back a live DOMRectList whose entries are recomputed
 * by the browser; copying to plain objects means a rect held in React state
 * still describes where the text WAS, not where it drifted to, and equality
 * checks behave.
 */
export interface Rect {
  top: number;
  left: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

export type Placement = "above" | "below";

export interface ToolbarPosition {
  /** Viewport coordinates — the toolbar is position: fixed, so these are direct. */
  x: number;
  y: number;
  placement: Placement;
}

/** Distance held between the selection and the toolbar. */
const GAP = 10;
/** Closest the toolbar is allowed to come to any viewport edge. */
const MARGIN = 8;

export function getSelectedText(selection: Selection | null): string {
  return (selection?.toString() ?? "").trim();
}

/**
 * Every rectangle the range covers.
 *
 * A selection is not one box. Three words wrapping across a line break produce
 * two rects, and a selection spanning paragraphs produces one per line. The
 * caller is expected to cope with all of them — see getSelectionPosition, which
 * anchors vertically to one end but horizontally to the union of all of them.
 *
 * Zero-area rects are dropped: ranges that touch a block boundary emit empty
 * rects at the seam, and those would drag a union box out to the full column
 * width for no reason.
 */
export function getSelectionRects(range: Range): Rect[] {
  return Array.from(range.getClientRects())
    .filter((r) => r.width > 0 && r.height > 0)
    .map((r) => ({
      top: r.top,
      left: r.left,
      right: r.right,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
    }));
}

/** The union of every rect — the selection's bounding region. */
export function getSelectionBounds(rects: Rect[]): Rect | null {
  if (!rects.length) return null;
  const top = Math.min(...rects.map((r) => r.top));
  const left = Math.min(...rects.map((r) => r.left));
  const right = Math.max(...rects.map((r) => r.right));
  const bottom = Math.max(...rects.map((r) => r.bottom));
  return { top, left, right, bottom, width: right - left, height: bottom - top };
}

/**
 * Where to put the toolbar.
 *
 * The two axes are anchored differently, on purpose.
 *
 * Vertically it hangs off one END of the selection: the top of the first rect
 * when it sits above, the bottom of the last when it flips below. Above is the
 * default, because a toolbar under the selection sits where the eye is about
 * to travel; it flips only when there is genuinely no room.
 *
 * Horizontally it centres on the UNION of every rect, not on the anchor rect.
 * A selection that begins near a line end produces a narrow first rect — the
 * two words that fitted before the wrap — and centring on that puts the
 * toolbar out at the right margin, nowhere near the bulk of what was
 * selected. The union is where the reader sees their selection to be.
 */
export function getSelectionPosition(
  rects: Rect[],
  toolbar: { width: number; height: number },
  viewport: { width: number; height: number },
): ToolbarPosition | null {
  if (!rects.length) return null;

  const first = rects[0];
  const last = rects[rects.length - 1];

  const fitsAbove = first.top - toolbar.height - GAP >= MARGIN;
  const placement: Placement = fitsAbove ? "above" : "below";

  const y = fitsAbove
    ? first.top - toolbar.height - GAP
    : last.bottom + GAP;

  // Centred on the whole selected region, then pulled back inside the viewport.
  // Clamping x rather than letting it overflow is what keeps a selection near
  // the right edge from introducing a horizontal scrollbar.
  const bounds = getSelectionBounds(rects)!;
  const rawX = bounds.left + bounds.width / 2 - toolbar.width / 2;
  const maxX = Math.max(MARGIN, viewport.width - toolbar.width - MARGIN);
  const x = Math.min(Math.max(rawX, MARGIN), maxX);

  // A selection scrolled almost out of frame would otherwise push the toolbar
  // off with it; it stops at the edge instead and stays reachable.
  const maxY = Math.max(MARGIN, viewport.height - toolbar.height - MARGIN);
  return { x, y: Math.min(Math.max(y, MARGIN), maxY), placement };
}

/**
 * Is this range inside the reading content?
 *
 * Guards against the panel, the map and the chrome — all of which hold
 * selectable prose that the Selector has no business acting on.
 */
export function isSelectionInsideReader(
  range: Range,
  root: HTMLElement | null,
): boolean {
  if (!root) return false;
  return root.contains(range.commonAncestorContainer);
}

/**
 * The block the selection sits in, as plain text.
 *
 * Kept because the eventual answer depends on it: "it" and "this" in a selected
 * clause mean nothing without the sentence around them. Captured at selection
 * time rather than at action time, since the range may be gone by then.
 */
export function getSelectionContext(range: Range, root: HTMLElement | null): string | null {
  const node = range.commonAncestorContainer;
  const el = node.nodeType === Node.ELEMENT_NODE ? (node as HTMLElement) : node.parentElement;
  if (!el || !root) return null;
  const block = el.closest("p, li, blockquote, h1, h2, h3, pre, .callout-body");
  if (!block || !root.contains(block)) return null;
  return (block.textContent ?? "").replace(/\s+/g, " ").trim() || null;
}

export function clearSelection(): void {
  const selection = window.getSelection();
  if (!selection) return;
  // removeAllRanges throws in a couple of older engines when there is nothing
  // to remove, and a failure to tidy up must never break the reading view.
  try {
    selection.removeAllRanges();
  } catch {
    /* nothing selected */
  }
}
