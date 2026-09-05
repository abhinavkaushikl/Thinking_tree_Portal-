/**
 * Finding term occurrences inside already-rendered text.
 *
 * Pure and synchronous: the reader is looking at the page while this runs, so
 * it must not allocate per keystroke or re-scan the whole document per token.
 */

import type { TermMarker } from "./api";

export interface TermSpan {
  /** Plain text before the match. Empty when the match starts the segment. */
  before: string;
  /** The matched surface text, kept exactly as written so the prose is unchanged. */
  match: string;
  /** The marker that matched, for the click handler. */
  marker: TermMarker;
}

export interface SplitResult {
  spans: TermSpan[];
  /** Trailing text after the last match. */
  rest: string;
}

/**
 * Build one case-insensitive alternation for every term.
 *
 * One regex rather than a pass per term: a course can carry fifteen markers
 * and a hundred text nodes, and fifteen hundred scans per render is where the
 * typing lag would come from.
 *
 * Longest-first so "self-attention" wins over "attention" — otherwise the
 * shorter term matches first and the longer one can never be clicked.
 */
export function buildTermMatcher(terms: TermMarker[]): RegExp | null {
  if (!terms.length) return null;

  const byLength = [...terms].sort((a, b) => b.term.length - a.term.length);
  const alternation = byLength
    .map((t) => t.term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .join("|");

  // A trailing (?:e?s)? absorbs the plural.
  //
  // The first LLM call stores the term in its singular form ("accretion disk")
  // while the prose it wrote uses the plural ("accretion disks"). With a bare
  // \b the two never meet — there is no word boundary between "k" and "s" —
  // so the term was silently unclickable. Found by matching real stored terms
  // against the real course text: 1 of 9 never matched.
  //
  // \b still closes the match, so "cell" does not match inside "cellular".
  return new RegExp(`\\b(${alternation})(?:e?s)?\\b`, "gi");
}

export function buildTermIndex(terms: TermMarker[]): Map<string, TermMarker> {
  return new Map(terms.map((t) => [t.term.toLowerCase(), t]));
}

/**
 * Split one text run into alternating plain text and term matches.
 *
 * Returns the input untouched when nothing matches, so paragraphs with no
 * terminology cost one regex test and no allocation.
 */
export function splitOnTerms(
  text: string,
  matcher: RegExp | null,
  index: Map<string, TermMarker>,
): SplitResult {
  if (!matcher || !text) return { spans: [], rest: text };

  matcher.lastIndex = 0;
  const spans: TermSpan[] = [];
  let cursor = 0;
  let m: RegExpExecArray | null;

  while ((m = matcher.exec(text)) !== null) {
    // m[1] is the term without any plural suffix the pattern absorbed, so the
    // lookup uses it while the rendered text keeps m[0] exactly as written.
    const marker = index.get((m[1] ?? m[0]).toLowerCase());
    if (!marker) continue;
    spans.push({
      before: text.slice(cursor, m.index),
      match: m[0],
      marker,
    });
    cursor = m.index + m[0].length;
    // Zero-length matches would loop forever; defensive, cheap.
    if (m[0].length === 0) matcher.lastIndex += 1;
  }

  return { spans, rest: text.slice(cursor) };
}
