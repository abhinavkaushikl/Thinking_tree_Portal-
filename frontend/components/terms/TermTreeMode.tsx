"use client";

/**
 * Tree mode — the reader's exploration map.
 *
 * Reuses KnowledgeTree wholesale rather than drawing a second graph. That
 * component is already a tuned force simulation with pan, zoom, hover and
 * click; a parallel implementation would mean two layouts that have to feel
 * identical forever. lib/termTree.ts adapts the shape; the physics is untouched.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Questionnaire } from "@/components/terms/Questionnaire";
import { TidyTree } from "@/components/terms/TidyTree";
import {
  buildQuestionnaire,
  summarizeSession,
  type QuestionnaireResponse,
  type TermTreeNode,
} from "@/lib/api";

interface Props {
  open: boolean;
  topic: string;
  sessionId: string | null;
  nodes: TermTreeNode[];
  onClose: () => void;
  /** Opening a node opens its explanation — the same panel as clicking a word. */
  onOpen: (termId: string, term: string) => void;
}

/** Marked terms inside a run of prose — the reader's own path through it. */
function Marked({ text }: { text: string }) {
  return (
    <>
      {text
        .split(/(\*\*[^*]+\*\*)/g)
        .filter(Boolean)
        .map((part, i) =>
          part.startsWith("**") && part.endsWith("**") ? (
            <em key={i} className="recap-term">
              {part.slice(2, -2)}
            </em>
          ) : (
            <span key={i}>{part}</span>
          ),
        )}
    </>
  );
}

/**
 * The revision document: "## " sections of prose.
 *
 * The model marks terms with asterisks inside headings too, where the emphasis
 * is redundant — the heading IS the term. Stripped there, kept in the body.
 */
function Document({ text }: { text: string }) {
  const blocks = text
    .split(/^##\s+/m)
    .map((b) => b.trim())
    .filter(Boolean);

  return (
    <>
      {blocks.map((block, i) => {
        const [heading, ...rest] = block.split("\n");
        const paragraphs = rest
          .join("\n")
          .split(/\n{2,}/)
          .map((para) => para.replace(/\s+/g, " ").trim())
          .filter(Boolean);

        return (
          <section key={i} className="doc-section">
            <h3>{heading.replace(/\*\*/g, "").trim()}</h3>
            {paragraphs.map((para, j) => (
              <p key={j}>
                <Marked text={para} />
              </p>
            ))}
          </section>
        );
      })}
    </>
  );
}

export function TermTreeMode({
  open,
  topic,
  sessionId,
  nodes,
  onClose,
  onOpen,
}: Props) {
  const [recap, setRecap] = useState<string | null>(null);
  const [recapping, setRecapping] = useState(false);
  const [recapError, setRecapError] = useState<string | null>(null);
  const [paper, setPaper] = useState<QuestionnaireResponse | null>(null);
  const [setting, setSetting] = useState(false);
  const [paperError, setPaperError] = useState<string | null>(null);
  const still = useReducedMotion();
  // The API already returns a connected tree; the layout only needs its edges.
  const opened = useMemo(
    () => nodes.filter((n) => n.kind === "term" && n.explored).length,
    [nodes],
  );

  const askForRecap = useCallback(async () => {
    if (!sessionId || recapping) return;
    setRecapping(true);
    setRecapError(null);
    setPaper(null);
    setPaperError(null);
    try {
      const res = await summarizeSession(sessionId);
      setRecap(res.summary);
    } catch (e) {
      setRecapError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setRecapping(false);
    }
  }, [sessionId, recapping]);

  const askForPaper = useCallback(async () => {
    if (!sessionId || setting) return;
    setSetting(true);
    setPaperError(null);
    setRecap(null);
    setRecapError(null);
    try {
      setPaper(await buildQuestionnaire(sessionId));
    } catch (e) {
      setPaperError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setSetting(false);
    }
  }, [sessionId, setting]);

  // A new term opened means the old recap is about a smaller journey than the
  // reader has now taken, so it is dropped rather than shown stale. The paper
  // goes with it — questions set before they read more are the wrong paper.
  useEffect(() => {
    setRecap(null);
    setRecapError(null);
    setPaper(null);
    setPaperError(null);
  }, [opened]);

  // "Revise this" jumps from a wrong answer back to the node it came from,
  // which means leaving the paper — the explanation is the thing they need.
  const revise = useCallback(
    (term: string) => {
      const node = nodes.find(
        (n) => n.kind === "term" && n.label.toLowerCase() === term.toLowerCase(),
      );
      if (node) onOpen(node.id, node.label);
    },
    [nodes, onOpen],
  );

  const items = useMemo(
    () =>
      nodes.map((n) => ({
        id: n.id,
        parentId: n.parent_id,
        label: n.label,
        kind: n.kind,
        explored: n.explored,
      })),
    [nodes],
  );

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && items.length > 0 && (
        <motion.div
          className="tree-mode"
          role="dialog"
          aria-modal="true"
          aria-label="Your exploration map"
          initial={still ? { opacity: 0 } : { opacity: 0, scale: 0.985 }}
          animate={still ? { opacity: 1 } : { opacity: 1, scale: 1 }}
          exit={still ? { opacity: 0 } : { opacity: 0, scale: 0.99 }}
          // Heavier than the side panel: this covers the page, so it should
          // feel like a surface being drawn over rather than a note landing.
          transition={
            still
              ? { duration: 0.14 }
              : { type: "spring", stiffness: 190, damping: 26, mass: 1 }
          }
        >
          <header className="tree-mode-head">
            {/* No eyebrow above the heading, no tracked capitals, no meta
                string joined with middle dots — the question the reader asked
                is the only title this needs, and the count is the one fact
                worth stating. */}
            <h2 className="tree-mode-title">{topic || "Your exploration"}</h2>
            <p className="tree-mode-count">{opened} opened</p>
            {opened > 0 && (
              <div className="tree-mode-tools">
                <button
                  type="button"
                  className="tree-mode-recap"
                  onClick={recap ? () => setRecap(null) : askForRecap}
                  disabled={recapping || setting}
                  data-cursor={recap ? "Back to map" : "Summarise"}
                >
                  {recapping
                    ? "Writing…"
                    : recap
                      ? "Back to the map"
                      : "Revise what you learned"}
                </button>
                <button
                  type="button"
                  className="tree-mode-recap"
                  onClick={
                    paper || paperError
                      ? () => {
                          setPaper(null);
                          setPaperError(null);
                        }
                      : askForPaper
                  }
                  disabled={recapping || setting}
                  data-cursor={paper ? "Back to map" : "Test me"}
                >
                  {setting
                    ? "Setting…"
                    : paper || paperError
                      ? "Back to the map"
                      : "Test yourself"}
                </button>
              </div>
            )}
            <button
              type="button"
              className="tree-mode-close"
              onClick={onClose}
              aria-label="Close the map"
              data-cursor="Close"
            >
              ×
            </button>
          </header>

          <AnimatePresence mode="wait" initial={false}>
            {paper || paperError ? (
              <motion.article
                key="quiz"
                className="recap"
                initial={still ? { opacity: 0 } : { opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, transition: { duration: 0.12 } }}
                transition={
                  still ? { duration: 0.12 } : { type: "spring", stiffness: 240, damping: 28 }
                }
              >
                {paperError ? (
                  <>
                    <p className="recap-error">{paperError}</p>
                    <button type="button" className="tree-mode-recap" onClick={askForPaper}>
                      Try again
                    </button>
                  </>
                ) : paper && paper.questions.length > 0 ? (
                  <Questionnaire
                    questions={paper.questions}
                    level={paper.level}
                    onRevise={revise}
                  />
                ) : (
                  <p className="recap-error">
                    Open a few more terms and there will be something to ask about.
                  </p>
                )}
              </motion.article>
            ) : recap || recapError ? (
              <motion.article
                key="recap"
                className="recap"
                initial={still ? { opacity: 0 } : { opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, transition: { duration: 0.12 } }}
                transition={
                  still ? { duration: 0.12 } : { type: "spring", stiffness: 240, damping: 28 }
                }
              >
                {recapError ? (
                  <>
                    <p className="recap-error">{recapError}</p>
                    <button type="button" className="tree-mode-recap" onClick={askForRecap}>
                      Try again
                    </button>
                  </>
                ) : (
                  <Document text={recap ?? ""} />
                )}
              </motion.article>
            ) : (
              <motion.div
                key="map"
                className="tidy-swap"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0, transition: { duration: 0.12 } }}
              >
                {/* Pages are structure, not vocabulary — TidyTree only makes
                    terms clickable; there is nothing to explain about a page. */}
                <TidyTree items={items} onOpen={onOpen} />
              </motion.div>
            )}
          </AnimatePresence>

          <p className="tree-mode-hint">
            {recap
              ? "Written from everything you read."
              : "Pick a word to read it again."}
          </p>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
