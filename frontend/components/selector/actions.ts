/**
 * The action boundary.
 *
 * This is the single seam between the Selector's UI and whatever eventually
 * answers it. Today every action resolves to a console line and a toast; when
 * the agent layer arrives it replaces the body of `handleSelectionAction` and
 * nothing above it has to change.
 *
 * The payload is deliberately richer than the mock needs. Selected text alone
 * is not answerable — "why does that happen" means nothing without the sentence
 * it came from — so the context and the document are captured at selection
 * time, while the range still exists, rather than being rediscovered later.
 */

import type { Rect } from "@/lib/selection";

export type SelectionActionId = "explain" | "define" | "save" | "more";

export interface SelectionActionPayload {
  action: SelectionActionId;
  /** Exactly what the reader highlighted, whitespace-trimmed. */
  selectedText: string;
  /** The block it sits in, so a pronoun in the selection still resolves. */
  context: string | null;
  /** Which lesson this came from. Null before a lesson is open. */
  documentId: string | null;
  /** Viewport rects at selection time — a side panel may want to point back. */
  rects: Rect[];
  timestamp: number;
}

export interface SelectionAction {
  id: SelectionActionId;
  label: string;
  /** Announced to assistive tech, where the bare verb is too terse. */
  hint: string;
}

/**
 * The first version's verbs.
 *
 * Three, not six: this bar appears over prose the reader is mid-sentence in,
 * and a wide menu asks them to stop and choose rather than to keep reading.
 */
export const SELECTION_ACTIONS: SelectionAction[] = [
  { id: "explain", label: "Explain", hint: "Explain the selected text" },
  { id: "define", label: "Define", hint: "Define the selected text" },
  { id: "save", label: "Save", hint: "Save the selected text" },
];

/** Held separately so the overflow control never widens the row on mobile. */
export const MORE_ACTION: SelectionAction = {
  id: "more",
  label: "•••",
  hint: "More actions",
};

/**
 * Perform an action on a selection.
 *
 * Mock only. No network, no model, no storage — see the module comment for
 * where the real implementation goes.
 */
export function handleSelectionAction(payload: SelectionActionPayload): void {
  // Grouped rather than logged flat: the payload is the thing worth inspecting
  // while wiring the real handler, and a single line would bury it.
  /* eslint-disable no-console */
  console.groupCollapsed(
    `[selector] ${payload.action} — "${truncate(payload.selectedText, 60)}"`,
  );
  console.log("selectedText:", payload.selectedText);
  console.log("context:", payload.context);
  console.log("documentId:", payload.documentId);
  console.log("rects:", payload.rects);
  console.log("timestamp:", new Date(payload.timestamp).toISOString());
  console.groupEnd();
  /* eslint-enable no-console */
}

export function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;
}

/** What the toast says after an action. Sentence case, names the thing acted on. */
export function actionToastMessage(payload: SelectionActionPayload): string {
  const verb: Record<SelectionActionId, string> = {
    explain: "Explain",
    define: "Define",
    save: "Save",
    more: "More",
  };
  return `${verb[payload.action]} — “${truncate(payload.selectedText, 40)}”`;
}
