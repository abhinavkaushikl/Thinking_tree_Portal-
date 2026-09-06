"use client";

/**
 * Two questions, asked the way a person would ask them.
 *
 * The API generates its own clarifying questions; rather than dumping
 * them as a form, the two that matter for shaping a course (goal and
 * level) become chips, and the model's own question is offered once,
 * quietly, as an optional line.
 */

import { motion, useReducedMotion } from "framer-motion";
import type { LevelOption, Level } from "@/lib/api";
import { OBJECTIVES } from "@/lib/store";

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
  objective,
  level,
  freeText,
  busy,
  onObjective,
  onLevel,
  onFreeText,
  onSubmit,
}: {
  topic: string;
  questions: string[];
  levels: LevelOption[];
  objective: string | null;
  level: Level | null;
  freeText: string;
  busy: boolean;
  onObjective: (id: string) => void;
  onLevel: (level: Level) => void;
  onFreeText: (text: string) => void;
  onSubmit: () => void;
}) {
  const still = useReducedMotion();
  const groupV = still ? groupStill : group;
  const itemV = still ? itemStill : item;
  const levelOptions = levels.length ? levels : FALLBACK_LEVELS;
  // Only the first generated question earns space; the rest are noise
  // once the goal and level are already known.
  const question = questions[0];
  const ready = Boolean(objective && level);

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
        <h2 className="ask-label">What are you trying to achieve?</h2>
        <div className="chips">
          {OBJECTIVES.map((o) => (
            <button
              key={o.id}
              type="button"
              className="chip"
              aria-pressed={objective === o.id}
              onClick={() => onObjective(o.id)}
            >
              {o.label}
            </button>
          ))}
        </div>
      </motion.section>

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
