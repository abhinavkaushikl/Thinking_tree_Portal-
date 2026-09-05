"use client";

/**
 * Side panel holding one term's contextual explanation.
 *
 * Opens beside the reading content rather than over it: the reader asked about
 * a word in a sentence they are part-way through, so navigating away — or
 * covering the passage — loses the very context that made them ask.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useEffect, useMemo, useRef } from "react";
import type { TermMarker, TrailStep } from "@/lib/api";
import { buildTermIndex, buildTermMatcher, splitOnTerms } from "@/lib/terms";

/**
 * Panel motion.
 *
 * A spring, not a tween, and matched to the app's own physics: lib/physics.ts
 * defaults to stiffness 170 and the cursor rides 130-640, so the panel sits in
 * that family — heavier than a cursor because it carries a page of text, but
 * still quick enough that it never feels like waiting.
 *
 * Damping is below critical (2*sqrt(240) ≈ 31), so it arrives with a touch of
 * overshoot and settles. That tiny bit of give is what reads as physical
 * rather than animated.
 */
const PANEL_SPRING = {
  type: "spring" as const,
  stiffness: 240,
  damping: 26,
  mass: 0.9,
};

/**
 * Sections settle in sequence rather than all at once.
 *
 * 45ms apart is below the threshold where it reads as a queue and above the
 * one where it reads as a single block — the panel appears to fill in, which
 * is what makes it feel like it has weight.
 */
const CONTENT = {
  hidden: {},
  shown: { transition: { staggerChildren: 0.045, delayChildren: 0.06 } },
};

const SECTION = {
  hidden: { opacity: 0, y: 10 },
  shown: { opacity: 1, y: 0, transition: { type: "spring" as const, stiffness: 320, damping: 30 } },
};

export interface TermPanelState {
  term: string;
  termId: string | null;
  explanation: string;
  loading: boolean;
  error: string | null;
  /** Path from the page down to this term. Drives the breadcrumb. */
  trail: TrailStep[];
  /** Terms inside THIS explanation — clicking one goes a level deeper. */
  terms: TermMarker[];
  depth: number;
  atCeiling: boolean;
  /** Which way the content should animate: deeper enters from the right. */
  direction: "deeper" | "back";
}

interface Props {
  state: TermPanelState | null;
  onClose: () => void;
  onRetry: () => void;
  /** Go a level deeper — a term inside the current explanation was clicked. */
  onTerm: (term: string, termId: string | null) => void;
  /** Jump to any ancestor via the breadcrumb. */
  onTrail: (step: TrailStep) => void;
  /** Promote this term to a full node in the knowledge tree. */
  onPromote?: (term: string) => void;
}

/**
 * Inline emphasis.
 *
 * The agent is told to write plain prose, but models reliably bold the term
 * they are defining anyway. Rendering the body as raw text showed the literal
 * asterisks, so the two inline forms that actually appear are handled here.
 * Deliberately not a markdown library: this is two patterns, and pulling in a
 * parser to render an aside would be a dependency for nothing.
 */
/**
 * One text run inside the panel, with any nested term made clickable.
 *
 * Reuses lib/terms.ts untouched — the same matcher that marks the page. That
 * is deliberate: the affordance must feel identical at every depth, or the
 * reader has to learn a second interaction for the same idea.
 */
function PanelRun({
  text,
  matcher,
  index,
  onTerm,
  parentTermId,
}: {
  text: string;
  matcher: RegExp | null;
  index: Map<string, TermMarker>;
  onTerm: (term: string, termId: string | null) => void;
  parentTermId: string | null;
}) {
  const { spans, rest } = splitOnTerms(text, matcher, index);
  if (!spans.length) return <>{text}</>;

  return (
    <>
      {spans.map((s, i) => (
        <span key={i}>
          {s.before}
          <button
            type="button"
            className="term term-nested"
            // A term that resolves to a shallower node is something the reader
            // has already been offered. Marking it lets the panel say "you
            // have seen this" without a label.
            data-known={s.marker.depth === 0 ? "true" : undefined}
            data-difficulty={s.marker.difficulty}
            data-cursor={s.marker.depth === 0 ? "Seen" : "Explain"}
            aria-label={`Explain ${s.marker.term}`}
            onPointerDown={() => {
              try {
                navigator.vibrate?.(8);
              } catch {
                /* no motor */
              }
            }}
            // The marker's OWN id, not the panel's. Sending the panel's id
            // asked the server to explain the term already on screen, which
            // re-rendered the same content and read as "clicking does nothing".
            onClick={() => onTerm(s.marker.term, s.marker.term_id)}
          >
            {s.match}
          </button>
        </span>
      ))}
      {rest}
    </>
  );
}

function Inline({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean);
  return (
    <>
      {parts.map((part, i) => {
        if (part.startsWith("**") && part.endsWith("**")) {
          return <strong key={i}>{part.slice(2, -2)}</strong>;
        }
        if (part.startsWith("`") && part.endsWith("`")) {
          return <code key={i}>{part.slice(1, -1)}</code>;
        }
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

/**
 * The second agent returns "## " sections. Rendered here rather than through
 * the course markdown parser because the shapes differ and reusing that parser
 * would couple panel layout to course layout.
 */
function Sections({
  markdown,
  matcher,
  index,
  onTerm,
  parentTermId,
}: {
  markdown: string;
  matcher: RegExp | null;
  index: Map<string, TermMarker>;
  onTerm: (term: string, termId: string | null) => void;
  parentTermId: string | null;
}) {
  const blocks = markdown
    .split(/^##\s+/m)
    .map((b) => b.trim())
    .filter(Boolean);

  return (
    <>
      {blocks.map((block, i) => {
        const [heading, ...rest] = block.split("\n");
        // Paragraphs inside one section are joined: the agent writes prose,
        // and a hard wrap mid-thought should not become a paragraph break.
        const body = rest.join(" ").replace(/\s+/g, " ").trim();
        if (!body) {
          return (
            <p key={i}>
              <Inline text={heading} />
            </p>
          );
        }
        return (
          <motion.section key={i} className="tp-section" variants={SECTION}>
            <h4>{heading.trim()}</h4>
            <p>
              <PanelRun
                text={body}
                matcher={matcher}
                index={index}
                onTerm={onTerm}
                parentTermId={parentTermId}
              />
            </p>
          </motion.section>
        );
      })}
    </>
  );
}

export function TermPanel({
  state,
  onClose,
  onRetry,
  onTerm,
  onTrail,
  onPromote,
}: Props) {
  const panelRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  // Rebuilt only when this panel's own term list changes.
  const matcher = useMemo(() => buildTermMatcher(state?.terms ?? []), [state?.terms]);
  const index = useMemo(() => buildTermIndex(state?.terms ?? []), [state?.terms]);

  // A reader who asked for less motion still gets the panel — it just appears
  // rather than springing. The information is never the thing withheld.
  const still = useReducedMotion();
  const enter = still
    ? { opacity: 0 }
    : { opacity: 0, x: 40, scale: 0.97 };
  const settled = still ? { opacity: 1 } : { opacity: 1, x: 0, scale: 1 };
  const leave = still
    ? { opacity: 0, transition: { duration: 0.12 } }
    : { opacity: 0, x: 32, scale: 0.98, transition: { duration: 0.16, ease: "easeIn" as const } };

  // Escape closes. Registered on the document so it works wherever focus sits —
  // the reader's cursor is usually still in the prose, not in the panel.
  useEffect(() => {
    if (!state) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Escape goes UP one level, not straight out. A reader three terms deep
      // pressing Escape means "back", not "throw away everything I opened".
      const parent = state.trail.length > 1 ? state.trail[state.trail.length - 2] : null;
      if (parent) onTrail(parent);
      else onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [state, onClose, onTrail]);

  // Move focus to the panel when it opens so a keyboard or screen-reader user
  // lands on the answer instead of hunting for it.
  useEffect(() => {
    if (state && !state.loading) closeRef.current?.focus();
  }, [state?.term, state?.loading]);

  return (
    <AnimatePresence>
      {state && (
        <motion.aside
          ref={panelRef}
          className="term-panel"
          role="complementary"
          aria-label={`Explanation of ${state.term}`}
          // Slides in from just off the right edge and scales up a hair, so
          // it reads as arriving rather than fading into existence. Leaving is
          // a tween: an exit that overshoots looks like the panel is being
          // flung, and the reader has already stopped caring about it.
          initial={enter}
          animate={settled}
          exit={leave}
          transition={still ? { duration: 0.12 } : PANEL_SPRING}
        >
          <header className="tp-head">
            <div className="tp-titles">
              {/* The path the reader took to get here. Every step is a way
                  back, so the breadcrumb IS the navigation — there is no
                  separate back button to find. */}
              {state.trail.length > 1 && (
                <nav className="tp-trail" aria-label="How you got here">
                  {state.trail.slice(0, -1).map((step) => (
                    <button
                      key={step.term_id}
                      type="button"
                      className="tp-crumb"
                      onClick={() => onTrail(step)}
                    >
                      {step.term}
                    </button>
                  ))}
                </nav>
              )}
              <h3 className="tp-term">{state.term}</h3>
            </div>
            <button
              ref={closeRef}
              type="button"
              className="tp-close"
              onClick={onClose}
              aria-label="Close explanation"
            >
              ×
            </button>
          </header>

          <div className="tp-body" aria-live="polite" aria-busy={state.loading}>
            {state.loading && (
              <div className="tp-loading">
                {/* Skeleton rather than a spinner: it shows the shape of what
                    is coming, so the panel does not reflow when it arrives. */}
                <span className="tp-skel tp-skel-h" />
                <span className="tp-skel" />
                <span className="tp-skel" />
                <span className="tp-skel tp-skel-h" />
                <span className="tp-skel" />
                <span className="tp-sr">Preparing explanation…</span>
              </div>
            )}

            {!state.loading && state.error && (
              <div className="tp-error">
                <p>{state.error}</p>
                <button type="button" className="tp-retry" onClick={onRetry}>
                  Try again
                </button>
              </div>
            )}

            {!state.loading && !state.error && (
              <motion.div
                // Keyed on the term so switching levels remounts and replays
                // the stagger — the panel visibly refills rather than swapping
                // text in place, which is what makes the depth change legible.
                key={state.term}
                variants={CONTENT}
                initial={still ? false : "hidden"}
                animate="shown"
              >
                <Sections
                  markdown={state.explanation}
                  matcher={matcher}
                  index={index}
                  onTerm={onTerm}
                  parentTermId={state.termId}
                />
                {state.atCeiling && onPromote && (
                  <p className="tp-ceiling">
                    You are deep in the detail here.{" "}
                    <button
                      type="button"
                      className="tp-promote"
                      onClick={() => onPromote(state.term)}
                    >
                      Explore {state.term} as its own topic
                    </button>
                  </p>
                )}
              </motion.div>
            )}
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
