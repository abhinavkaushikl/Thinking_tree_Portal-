"use client";

/**
 * The paper — ten questions on what the reader actually opened.
 *
 * Everything needed to grade a choice arrives with the questions, so selecting
 * an option resolves instantly and offline. That is the whole reason the
 * verdict can be immediate: a per-answer LLM call would be ten more waits and
 * ten more chances to hit a rate limit mid-paper.
 *
 * One question at a time. A wall of ten invites skimming for the shape of the
 * answers rather than thinking about the question in front of you.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useMemo, useState } from "react";
import type { Question } from "@/lib/api";

interface Props {
  questions: Question[];
  level: string;
  /** Deep-links "revise this" back to the node in the map. */
  onRevise: (term: string) => void;
}

export function Questionnaire({ questions, level, onRevise }: Props) {
  const [index, setIndex] = useState(0);
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [done, setDone] = useState(false);
  const still = useReducedMotion();

  const question = questions[index];
  const chosen = question ? picked[question.id] : undefined;
  const answered = chosen !== undefined;

  const score = useMemo(
    () =>
      questions.reduce((total, q) => {
        const pick = picked[q.id];
        const option = q.options.find((o) => o.id === pick);
        return total + (option?.correct ? 1 : 0);
      }, 0),
    [questions, picked],
  );

  // What they got wrong, and where to go back to. The list is the point of
  // the score card — a bare number tells them nothing they can act on.
  const missed = useMemo(
    () =>
      questions.filter((q) => {
        const option = q.options.find((o) => o.id === picked[q.id]);
        return option && !option.correct;
      }),
    [questions, picked],
  );

  if (done) {
    return (
      <motion.div
        className="quiz-card"
        initial={still ? { opacity: 0 } : { opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={
          still ? { duration: 0.14 } : { type: "spring", stiffness: 220, damping: 26 }
        }
      >
        <p className="quiz-score">
          {score} of {questions.length}
        </p>

        {missed.length === 0 ? (
          <p className="quiz-clear">
            Nothing to revisit. You had every one of these.
          </p>
        ) : (
          <>
            <p className="quiz-revise-lead">Worth another look:</p>
            <ul className="quiz-revise-list">
              {missed.map((q) => (
                <li key={q.id}>
                  {q.revise ? (
                    <button
                      type="button"
                      className="quiz-revise"
                      onClick={() => onRevise(q.revise)}
                      data-cursor="Open"
                    >
                      {q.revise}
                    </button>
                  ) : (
                    <span className="quiz-revise-plain">{q.stem}</span>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}

        <button
          type="button"
          className="quiz-next"
          onClick={() => {
            setPicked({});
            setIndex(0);
            setDone(false);
          }}
          data-cursor="Again"
        >
          Take it again
        </button>
      </motion.div>
    );
  }

  if (!question) return null;

  return (
    <div className="quiz">
      <div className="quiz-progress" aria-hidden>
        {questions.map((q, i) => (
          <span
            key={q.id}
            className="quiz-pip"
            data-state={
              i === index ? "current" : picked[q.id] !== undefined ? "done" : "todo"
            }
          />
        ))}
      </div>

      <AnimatePresence mode="wait" initial={false}>
        <motion.div
          key={question.id}
          className="quiz-card"
          initial={still ? { opacity: 0 } : { opacity: 0, x: 24 }}
          animate={{ opacity: 1, x: 0 }}
          exit={still ? { opacity: 0 } : { opacity: 0, x: -20, transition: { duration: 0.12 } }}
          transition={
            still ? { duration: 0.14 } : { type: "spring", stiffness: 260, damping: 28 }
          }
        >
          <p className="quiz-count">
            {index + 1} of {questions.length}
            <span className="quiz-level">{level}</span>
          </p>

          <h3 className="quiz-stem">{question.stem}</h3>

          <ul className="quiz-options">
            {question.options.map((option) => {
              const isChosen = chosen === option.id;
              const state = !answered
                ? "open"
                : option.correct
                  ? "right"
                  : isChosen
                    ? "wrong"
                    : "muted";

              return (
                <li key={option.id}>
                  <button
                    type="button"
                    className="quiz-option"
                    data-state={state}
                    disabled={answered}
                    onClick={() =>
                      setPicked((p) => ({ ...p, [question.id]: option.id }))
                    }
                    data-cursor={answered ? undefined : "Choose"}
                  >
                    <span className="quiz-key">{option.id}</span>
                    <span className="quiz-text">{option.text}</span>
                  </button>

                  {/* The reason appears under the option they picked and under
                      the right one — the comparison is where the learning is.
                      Showing all four at once buries it. */}
                  <AnimatePresence>
                    {answered && (isChosen || option.correct) && (
                      <motion.p
                        className="quiz-why"
                        data-state={option.correct ? "right" : "wrong"}
                        initial={still ? { opacity: 0 } : { opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: "auto" }}
                        exit={{ opacity: 0, height: 0 }}
                        transition={
                          still
                            ? { duration: 0.12 }
                            : { type: "spring", stiffness: 300, damping: 30 }
                        }
                      >
                        {option.why}
                      </motion.p>
                    )}
                  </AnimatePresence>
                </li>
              );
            })}
          </ul>

          <AnimatePresence>
            {answered && (
              <motion.div
                className="quiz-after"
                initial={still ? { opacity: 0 } : { opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={
                  still ? { duration: 0.12 } : { type: "spring", stiffness: 260, damping: 28 }
                }
              >
                {question.explanation && (
                  <p className="quiz-explain">{question.explanation}</p>
                )}

                <div className="quiz-actions">
                  {question.revise && (
                    <button
                      type="button"
                      className="quiz-revise"
                      onClick={() => onRevise(question.revise)}
                      data-cursor="Open"
                    >
                      Revise {question.revise}
                    </button>
                  )}
                  <button
                    type="button"
                    className="quiz-next"
                    onClick={() =>
                      index + 1 < questions.length ? setIndex(index + 1) : setDone(true)
                    }
                    data-cursor={index + 1 < questions.length ? "Next" : "Finish"}
                  >
                    {index + 1 < questions.length ? "Next" : "See how you did"}
                  </button>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
