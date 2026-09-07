"use client";

/**
 * READ.
 *
 * Everything cosmic is unmounted by the time this renders. What is left
 * is type, measure and leading — plus two controls that get out of the
 * way as soon as the reader starts moving down the page.
 */

import { motion, useReducedMotion } from "framer-motion";
import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { Inline, ReadingBlock } from "@/lib/parse";
import type { ReaderMode } from "@/lib/store";
import type { TermMarker } from "@/lib/api";
import { buildTermIndex, buildTermMatcher, splitOnTerms } from "@/lib/terms";

/**
 * Term context.
 *
 * Passed through context rather than threaded as props because Tokens sits
 * four levels below Reader inside Blocks, and prop-drilling a click handler
 * through h2/h3/p/list/quote would touch every branch of the switch.
 */
const TermCtx = createContext<{
  matcher: RegExp | null;
  index: Map<string, TermMarker>;
  activeTerm: string | null;
  onTerm: (term: string, termId: string | null) => void;
}>({ matcher: null, index: new Map(), activeTerm: null, onTerm: () => {} });

/* ------------------------------------------------------------- inline */

/**
 * Real haptic feedback, where the device has a motor.
 *
 * 8ms is below the threshold where a buzz reads as an alert — it lands as the
 * click of a key rather than a notification. Guarded because `vibrate` is
 * absent on desktop Safari and throws on some engines when called without a
 * user gesture, and a missing motor must never break the click.
 */
function tap() {
  try {
    navigator.vibrate?.(8);
  } catch {
    /* no motor, or blocked — the visual press is the whole feedback */
  }
}

/**
 * Renders one plain text run, marking any prepared terms inside it.
 *
 * The term keeps its exact surface text and its place in the sentence — it is
 * a button only so it is keyboard-reachable and announced; visually it is the
 * same prose, with a faint dotted underline. No link colour, no icon, no badge.
 */
function TextRun({ text }: { text: string }) {
  const { matcher, index, activeTerm, onTerm } = useContext(TermCtx);
  const { spans, rest } = splitOnTerms(text, matcher, index);

  if (!spans.length) return <>{text}</>;

  return (
    <>
      {spans.map((s, i) => (
        <span key={i}>
          {s.before}
          <button
            type="button"
            className="term"
            data-open={activeTerm === s.marker.term ? "true" : undefined}
            data-difficulty={s.marker.difficulty}
            aria-label={`Explain ${s.marker.term}`}
            // The app draws its own cursor and sets `cursor: none !important`
            // globally, so a browser cursor style would never show. Using the
            // existing [data-cursor] channel means hovering a term reveals the
            // app's own label — the affordance appears only on approach, in
            // the design language already on the page.
            data-cursor="Explain"
            onPointerDown={tap}
            onClick={() => {
              // A drag that happens to finish on a term is a selection, not a
              // click on the word. Opening the panel there would throw away
              // what the reader just highlighted. True with the Selector off
              // too — an accidental drag should never open anything.
              const sel = window.getSelection();
              if (sel && !sel.isCollapsed) return;
              onTerm(s.marker.term, s.marker.term_id);
            }}
          >
            {s.match}
          </button>
        </span>
      ))}
      {rest}
    </>
  );
}

function Tokens({ tokens }: { tokens: Inline[] }) {
  return (
    <>
      {tokens.map((tok, i) => {
        if (tok.t === "strong") return <strong key={i}>{tok.v}</strong>;
        if (tok.t === "em") return <em key={i}>{tok.v}</em>;
        // Code spans are left alone: a term inside `code` is a literal, and
        // making it clickable would explain the wrong thing.
        if (tok.t === "code") return <code key={i}>{tok.v}</code>;
        return (
          <span key={i}>
            <TextRun text={tok.v} />
          </span>
        );
      })}
    </>
  );
}

function Blocks({ blocks }: { blocks: ReadingBlock[] }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.t) {
          case "h2":
            return (
              <h2 key={i} id={b.id}>
                <Tokens tokens={b.text} />
              </h2>
            );
          case "h3":
            return (
              <h3 key={i} id={b.id}>
                <Tokens tokens={b.text} />
              </h3>
            );
          case "p":
            return (
              <p key={i}>
                <Tokens tokens={b.text} />
              </p>
            );
          case "list":
            return b.ordered ? (
              <ol key={i}>
                {b.items.map((it, j) => (
                  <li key={j}>
                    <Tokens tokens={it} />
                  </li>
                ))}
              </ol>
            ) : (
              <ul key={i}>
                {b.items.map((it, j) => (
                  <li key={j}>
                    <Tokens tokens={it} />
                  </li>
                ))}
              </ul>
            );
          case "code":
            return (
              <pre key={i}>
                <code>{b.code}</code>
              </pre>
            );
          case "quote":
            return (
              <blockquote key={i}>
                <Tokens tokens={b.text} />
              </blockquote>
            );
          case "rule":
            return <hr key={i} />;
          case "callout":
            return (
              <aside key={i} className="callout" data-kind={b.kind}>
                <span className="callout-label">{b.label}</span>
                <div className="callout-body">
                  <Blocks blocks={b.blocks} />
                </div>
              </aside>
            );
          default:
            return null;
        }
      })}
    </>
  );
}

/**
 * The page setting itself.
 *
 * The sheet arrives first and empty; the type lands on it afterwards, in three
 * beats — title, the rule drawing itself underneath, then the body. That order
 * is the whole trick: a page that appears already full reads as a screen being
 * swapped, and a page that fills reads as something being printed for you.
 *
 * 130ms apart is far enough to register as a sequence and close enough that it
 * is still one moment rather than three.
 */
const PAGE = {
  dark: {},
  lit: { transition: { delayChildren: 0.34, staggerChildren: 0.13 } },
};
const SET = {
  dark: { opacity: 0, y: 12 },
  lit: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.8, ease: [0.16, 1, 0.3, 1], delayChildren: 0.22 },
  },
};
/* The rule draws rather than fades — it is a mark being made on the sheet. */
const RULE = {
  dark: { scaleX: 0 },
  lit: { scaleX: 1, transition: { duration: 0.7, ease: [0.16, 1, 0.3, 1] } },
};

/* ------------------------------------------------------------- reader */

export function Reader({
  title,
  blocks,
  mode,
  fontScale,
  canGoDeeper,
  onBack,
  onMode,
  onFont,
  onDeeper,
  terms,
  activeTerm,
  onTerm,
  articleRef,
  selecting,
}: {
  title: string;
  blocks: ReadingBlock[];
  mode: ReaderMode;
  fontScale: number;
  canGoDeeper: boolean;
  onBack: () => void;
  onMode: (mode: ReaderMode) => void;
  onFont: (delta: number) => void;
  onDeeper: () => void;
  /** Prepared terminology. Optional — the reader works identically without it. */
  terms?: TermMarker[];
  activeTerm?: string | null;
  onTerm?: (term: string, termId: string | null) => void;
  /** Receives the reading column, so the Selector can scope selections to it. */
  articleRef?: React.Ref<HTMLElement>;
  /** Puts the reading surface into selector mode — pointer and selection tint. */
  selecting?: boolean;
}) {
  // Rebuilt only when the term list changes, not on every scroll tick.
  const termCtx = useMemo(
    () => ({
      matcher: buildTermMatcher(terms ?? []),
      index: buildTermIndex(terms ?? []),
      activeTerm: activeTerm ?? null,
      onTerm: onTerm ?? (() => {}),
    }),
    [terms, activeTerm, onTerm],
  );

  const still = useReducedMotion();
  const [progress, setProgress] = useState(0);
  const [chromeHidden, setChromeHidden] = useState(false);
  const lastY = useRef(0);

  useEffect(() => {
    window.scrollTo(0, 0);
    lastY.current = 0;
    setProgress(0);
    setChromeHidden(false);
  }, [title]);

  useEffect(() => {
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const y = window.scrollY;
      setProgress(max > 0 ? Math.min(y / max, 1) : 0);

      // Reading downward hides the chrome; any upward intent brings it
      // back. The 90px grace stops it flickering at the top of the page.
      const dy = y - lastY.current;
      if (y < 90) setChromeHidden(false);
      else if (dy > 6) setChromeHidden(true);
      else if (dy < -6) setChromeHidden(false);
      lastY.current = y;
    };

    const onMove = (e: PointerEvent) => {
      if (e.clientY < 90) setChromeHidden(false);
    };

    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("pointermove", onMove);
    };
  }, []);

  return (
    <motion.div
      className="reader"
      data-reader={mode}
      data-selector={selecting ? "on" : undefined}
      style={{ ["--font-scale" as string]: fontScale }}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: still ? 0.2 : 0.5, ease: [0.16, 1, 0.3, 1] }}
    >
      <div className="reader-progress" aria-hidden="true">
        <span style={{ transform: `scaleX(${progress})` }} />
      </div>

      {/* The light the page arrives in. Blooms fast, then takes the rest of the
          moment to clear, so the type sets as it fades rather than after. */}
      {!still && (
        <motion.div
          className="reader-dawn"
          aria-hidden="true"
          initial={{ opacity: 0 }}
          animate={{ opacity: [0, 1, 0] }}
          transition={{ duration: 1.6, times: [0, 0.18, 1], ease: [0.16, 1, 0.3, 1] }}
        />
      )}

      <div className="reader-bar" data-hidden={chromeHidden}>
        <button className="reader-back" type="button" onClick={onBack}>
          <span aria-hidden="true">←</span>
          <span>Knowledge tree</span>
        </button>

        <p className="reader-where">{title}</p>

        <div className="reader-controls">
          <div className="font-steps">
            <button type="button" aria-label="Smaller text" disabled={fontScale <= 0.9} onClick={() => onFont(-0.05)}>
              <span className="s">A</span>
            </button>
            <button type="button" aria-label="Larger text" disabled={fontScale >= 1.25} onClick={() => onFont(0.05)}>
              <span className="m">A</span>
            </button>
          </div>

          <div className="mode-switch" role="group" aria-label="Reading mode">
            <button type="button" aria-pressed={mode === "day"} onClick={() => onMode("day")}>
              <span aria-hidden="true">☀</span> Day
            </button>
            <button type="button" aria-pressed={mode === "kindle"} onClick={() => onMode("kindle")}>
              <span aria-hidden="true">◐</span> Kindle
            </button>
          </div>
        </div>
      </div>

      <motion.article
        ref={articleRef}
        className="reader-article"
        variants={PAGE}
        initial={still ? false : "dark"}
        animate="lit"
      >
        <motion.header className="reader-chapter" variants={SET}>
          <h1>{title}</h1>
          <motion.div className="rule" variants={RULE} />
        </motion.header>

        <motion.div className="reader-ink" variants={SET}>
          <TermCtx.Provider value={termCtx}>
            <Blocks blocks={blocks} />
          </TermCtx.Provider>
        </motion.div>
      </motion.article>

      {canGoDeeper && (
        <section className="deeper">
          <div className="rule" />
          <p>Want to understand this deeper?</p>
          <button type="button" onClick={onDeeper}>
            Read deeper
          </button>
        </section>
      )}
    </motion.div>
  );
}
