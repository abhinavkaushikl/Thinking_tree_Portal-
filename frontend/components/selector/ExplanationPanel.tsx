"use client";

/**
 * The explanation, in the reading page's side panel.
 *
 * Reuses .term-panel — the same paper, position, shadow and dismissal as the
 * terminology panel — because this is the same side panel, not a second one.
 * What differs is the content, which is why it is a separate component rather
 * than a third mode inside TermPanel: an explanation agent and a definition
 * agent are independent capabilities that happen to share a surface.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useEffect, useRef } from "react";
import type { ExplanationPayload } from "@/lib/api";

export interface ExplanationPanelState {
  /** What the reader highlighted. Shown at the top so they can see the subject. */
  selectedText: string;
  loading: boolean;
  error: string | null;
  data: ExplanationPayload | null;
}

interface Props {
  state: ExplanationPanelState | null;
  onClose: () => void;
  onRetry: () => void;
}

const PANEL_SPRING = { type: "spring" as const, stiffness: 240, damping: 26, mass: 0.9 };

const CONTENT = {
  hidden: {},
  shown: { transition: { staggerChildren: 0.05, delayChildren: 0.06 } },
};
const SECTION = {
  hidden: { opacity: 0, y: 10 },
  shown: { opacity: 1, y: 0, transition: { type: "spring" as const, stiffness: 320, damping: 30 } },
};

/** Paragraph breaks survive; the model is asked to separate them with a blank line. */
function Prose({ text }: { text: string }) {
  const paras = text.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  return (
    <>
      {paras.map((p, i) => (
        <p key={i}>{p}</p>
      ))}
    </>
  );
}

export function ExplanationPanel({ state, onClose, onRetry }: Props) {
  const still = useReducedMotion();
  const closeRef = useRef<HTMLButtonElement>(null);

  const enter = still ? { opacity: 0 } : { opacity: 0, x: 40, scale: 0.97 };
  const settled = still ? { opacity: 1 } : { opacity: 1, x: 0, scale: 1 };
  const leave = still
    ? { opacity: 0, transition: { duration: 0.12 } }
    : { opacity: 0, x: 32, scale: 0.98, transition: { duration: 0.16, ease: "easeIn" as const } };

  // Escape closes. Matches the terminology panel, so one key does one thing
  // across the whole reading view.
  useEffect(() => {
    if (!state) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [state, onClose]);

  // Focus lands on the panel once there is something to read, so a keyboard or
  // screen-reader user is taken to the answer rather than left in the prose.
  useEffect(() => {
    if (state && !state.loading) closeRef.current?.focus();
  }, [state?.loading, state?.data]);

  return (
    <AnimatePresence>
      {state && (
        <motion.aside
          className="term-panel xp-panel"
          role="complementary"
          aria-label="Explanation of the selected text"
          initial={enter}
          animate={settled}
          exit={leave}
          transition={still ? { duration: 0.12 } : PANEL_SPRING}
        >
          <header className="tp-head">
            <div className="tp-titles">
              <p className="xp-kicker">Explaining</p>
              {/* The selection itself, quoted. Without it the reader has to
                  remember what they highlighted to trust the answer. */}
              <p className="xp-quote">{state.selectedText}</p>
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
              /* Not "Loading". The wait is the system reading the passage and
                 working out how to teach it, and saying so is the difference
                 between a spinner and a promise. */
              <div className="xp-waiting">
                <span className="xp-waiting-word">Understanding</span>
                <span className="xp-dots" aria-hidden="true">
                  <i /><i /><i />
                </span>
                <span className="tp-sr">Working out how to explain this…</span>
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

            {!state.loading && !state.error && state.data && (
              <motion.div
                key={state.data.title}
                variants={CONTENT}
                initial={still ? false : "hidden"}
                animate="shown"
              >
                <motion.h3 className="xp-title" variants={SECTION}>
                  {state.data.title}
                </motion.h3>

                <motion.section className="xp-section" variants={SECTION}>
                  <h4>The simple idea</h4>
                  <Prose text={state.data.core_idea} />
                </motion.section>

                <motion.section className="xp-section" variants={SECTION}>
                  <h4>The story</h4>
                  <Prose text={state.data.story} />
                </motion.section>

                <motion.section className="xp-section" variants={SECTION}>
                  <h4>Why this maps</h4>
                  <Prose text={state.data.connection} />
                </motion.section>

                {/* The one line worth keeping, set apart so it reads as the
                    thing to remember rather than a fourth paragraph. */}
                <motion.section className="xp-section xp-takeaway" variants={SECTION}>
                  <h4>In one line</h4>
                  <Prose text={state.data.takeaway} />
                </motion.section>
              </motion.div>
            )}
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
