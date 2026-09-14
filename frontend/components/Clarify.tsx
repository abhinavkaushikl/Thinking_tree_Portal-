"use client";

/**
 * A single question, asked the way a person would ask it.
 *
 * The level shapes the course, and the model's own question is offered once,
 * quietly, as an optional line.
 */

import { motion, useReducedMotion } from "framer-motion";
import type { LevelOption, Level } from "@/lib/api";

const group = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { staggerChildren: 0.08, delayChildren: 0.15 } },
};
const item = {
  hidden: { opacity: 0, y: 16, filter: "blur(8px)" },
  show: { opacity: 1, y: 0, filter: "blur(0px)", transition: { duration: 0.8, ease: [0.16, 1, 0.3, 1] } },
};

/* A filter is not a transform, so MotionConfig leaves the blur running. These
   questions are the whole screen — they arrive, they do not swim into focus. */
const groupStill = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { staggerChildren: 0 } },
};
const itemStill = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { duration: 0.2 } },
};

const FALLBACK_LEVELS: LevelOption[] = [
  { value: "beginner", label: "Beginner", description: "" },
  { value: "intermediate", label: "Intermediate", description: "" },
  { value: "pro", label: "Professional", description: "" },
];

export function Clarify({
  topic,
  questions,
  levels,
  level,
  freeText,
  busy,
  onLevel,
  onFreeText,
  onSubmit,
}: {
  topic: string;
  questions: string[];
  levels: LevelOption[];
  level: Level | null;
  freeText: string;
  busy: boolean;
  onLevel: (level: Level) => void;
  onFreeText: (text: string) => void;
  onSubmit: () => void;
}) {
  const still = useReducedMotion();
  const groupV = still ? groupStill : group;
  const itemV = still ? itemStill : item;
  const levelOptions = levels.length ? levels : FALLBACK_LEVELS;
  // Only the first generated question earns space; the rest are noise once the
  // level is already known.
  const question = questions[0];
  const ready = Boolean(level);

  return (
    <motion.div
      className="clarify"
      variants={groupV}
      initial="hidden"
      animate="show"
      exit={still ? { opacity: 0 } : { opacity: 0, filter: "blur(12px)" }}
    >
      <motion.p className="clarify-topic" variants={itemV}>
        {topic}
      </motion.p>

      <motion.section variants={itemV}>
        <h2 className="ask-label">How familiar are you?</h2>
        <div className="chips">
          {levelOptions.map((l) => (
            <button
              key={l.value}
              type="button"
              className="chip"
              aria-pressed={level === l.value}
              title={l.description}
              onClick={() => onLevel(l.value)}
            >
              {l.label}
            </button>
          ))}
        </div>
      </motion.section>

      {question && (
        <motion.section className="clarify-extra" variants={itemV}>
          <p className="question">{question}</p>
          <input
            className="clarify-note"
            type="text"
            maxLength={400}
            value={freeText}
            placeholder="Optional"
            onChange={(e) => onFreeText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && ready) onSubmit();
            }}
          />
        </motion.section>
      )}

      <motion.div className="clarify-go" variants={itemV}>
        <button className="portal-go" type="button" data-ready={ready} disabled={!ready || busy} onClick={onSubmit}>
          Grow the tree
        </button>
      </motion.div>
    </motion.div>
  );
}
