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
import type { PanelView } from "@/lib/store";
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
  /** Ancestry in the term tree. Where this node LIVES. */
  trail: TrailStep[];
  /**
   * How the reader actually got here, click by click.
   *
   * Distinct from `trail` on purpose. A term that already exists higher up
   * resolves to that shallower node rather than becoming a duplicate child —
   * so its ancestry is short even when the reader arrived four clicks deep,
   * and a breadcrumb built from ancestry silently vanishes exactly when they
   * are most lost. This records the route, which is what "how you got here"
   * actually means.
   */
  path: TrailStep[];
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
  /** Which shape the panel takes. See PanelView. */
  view: PanelView;
  onView: (view: PanelView) => void;
  /**
   * Explanations already fetched this session, keyed the same way the trail
   * steps are. Bubble mode shows the opening line of each earlier answer, and
   * re-fetching a term the reader has already read just to letter a balloon
   * would be a round trip for decoration.
   */
  seen: Record<string, string>;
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

/**
 * One balloon.
 *
 * `spent` is a step the reader has already passed through: it holds the opening
 * line of that answer and clicking it goes back. The live one carries the whole
 * explanation and its clickable words.
 *
 * The tail hangs off the bottom-left and points at whatever came next, so a
 * thread of these reads as a descent rather than a list. The last balloon has
 * no tail — nothing followed it yet.
 */
function Bubble({
  term,
  depth,
  spent,
  last,
  children,
  onBack,
  innerRef,
}: {
  term: string;
  depth: number;
  spent: boolean;
  last: boolean;
  children: React.ReactNode;
  onBack?: () => void;
  innerRef?: React.Ref<HTMLLIElement>;
}) {
  const still = useReducedMotion();
  const body = (
    <>
      <span className="tp-bubble-term">{term}</span>
      <div className="tp-bubble-body">{children}</div>
    </>
  );

  return (
    <motion.li
      ref={innerRef}
      className="tp-bubble-row"
      /* Each level steps in, capped at three so a deep thread does not walk
         itself off the edge of a 24rem panel. */
      style={{ ["--indent" as string]: `${Math.min(depth, 3) * 12}px` }}
      /* Only a balloon that just mounted plays this — the ones above it are
         already standing and React keeps them by key. */
      initial={still ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.96 }}
      animate={still ? { opacity: 1 } : { opacity: 1, y: 0, scale: 1 }}
      transition={
        still
          ? { duration: 0.14 }
          : { type: "spring", stiffness: 280, damping: 24, mass: 0.8 }
      }
    >
      {spent ? (
        <button
          type="button"
          className="tp-bubble"
          data-spent="true"
          data-tail={last ? undefined : "true"}
          onClick={onBack}
          /* Without this the accessible name is the whole opening sentence,
             which describes the answer but never says the thing is a way back
             to it. The visible text stays exactly as it is. */
          aria-label={`Back to ${term}`}
          data-cursor="Back to this"
        >
          {body}
        </button>
      ) : (
        <div className="tp-bubble" data-tail={last ? undefined : "true"}>
          {body}
        </div>
      )}
    </motion.li>
  );
}

/** First sentence, or a clean truncation — enough to recognise the answer. */
function opener(text: string): string {
  const flat = text.replace(/^##.*$/gm, " ").replace(/[*`]/g, "").replace(/\s+/g, " ").trim();
  const stop = flat.search(/[.!?](\s|$)/);
  const line = stop > 0 ? flat.slice(0, stop + 1) : flat;
  return line.length > 150 ? line.slice(0, 147).trimEnd() + "…" : line;
}

export function TermPanel({
  state,
  onClose,
  onRetry,
  onTerm,
  onTrail,
  onPromote,
  view,
  onView,
  seen,
}: Props) {
  const bubbles = view === "bubble";
  const panelRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const liveRef = useRef<HTMLLIElement>(null);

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
      const parent = state.path.length > 1 ? state.path[state.path.length - 2] : null;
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

  // Bring the newest balloon into view. A thread more than two deep runs past
  // the bottom of the panel, and the one that would fall off is the answer the
  // reader just asked for.
  useEffect(() => {
    if (!bubbles || !state || state.loading) return;
    liveRef.current?.scrollIntoView({
      behavior: still ? "auto" : "smooth",
      block: "nearest",
    });
  }, [bubbles, state?.term, state?.loading, still]);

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
              {state.path.length > 1 && !bubbles && (
                <nav className="tp-trail" aria-label="How you got here">
                  {state.path.slice(0, -1).map((step, i) => (
                    <button
                      key={`${step.term_id || step.term}-${i}`}
                      type="button"
                      className="tp-crumb"
                      onClick={() => onTrail(step)}
                    >
                      {step.term}
                    </button>
                  ))}
                </nav>
              )}
              {/* Prose needs a title because the sections below it are
                  anonymous. The thread does not: its last balloon is the
                  current term and says so itself, and printing the word twice
                  three inches apart reads as a mistake. The panel keeps its
                  aria-label either way, so nothing is lost to a screen reader. */}
              {!bubbles && <h3 className="tp-term">{state.term}</h3>}
            </div>
            <div className="tp-head-tools">
              <button
                type="button"
                className="tp-view"
                aria-pressed={bubbles}
                onClick={() => onView(bubbles ? "prose" : "bubble")}
                data-cursor={bubbles ? "Read as a note" : "Read as a thread"}
              >
                Bubbles
              </button>
              <button
                ref={closeRef}
                type="button"
                className="tp-close"
                onClick={onClose}
                aria-label="Close explanation"
              >
                ×
              </button>
            </div>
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
                // Prose remounts per term so the stagger replays and the depth
                // change is legible. The thread deliberately does not: its
                // earlier balloons are still on screen and still true, so it
                // keeps one key and lets only the newest one arrive.
                key={bubbles ? "thread" : state.term}
                variants={CONTENT}
                initial={still ? false : "hidden"}
                animate="shown"
              >
                {bubbles ? (
                  /* The route the reader took, one balloon per step. Every
                     earlier answer is a way back, so the thread IS the
                     navigation — same job the breadcrumb does in prose. */
                  <ol className="tp-thread">
                    {state.path.map((step, i) => {
                      const live = i === state.path.length - 1;
                      const key = step.term_id || step.term.toLowerCase();
                      return (
                        <Bubble
                          key={`${key}-${i}`}
                          term={step.term}
                          depth={i}
                          spent={!live}
                          last={live}
                          innerRef={live ? liveRef : undefined}
                          onBack={live ? undefined : () => onTrail(step)}
                        >
                          {live ? (
                            <Sections
                              markdown={state.explanation}
                              matcher={matcher}
                              index={index}
                              onTerm={onTerm}
                              parentTermId={state.termId}
                            />
                          ) : (
                            <p>{seen[key] ? opener(seen[key]) : "…"}</p>
                          )}
                        </Bubble>
                      );
                    })}
                  </ol>
                ) : (
                  <Sections
                    markdown={state.explanation}
                    matcher={matcher}
                    index={index}
                    onTerm={onTerm}
                    parentTermId={state.termId}
                  />
                )}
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
