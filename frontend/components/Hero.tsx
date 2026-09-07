"use client";

/**
 * DISCOVER — the wordmark and the topic portal.
 *
 * The input is deliberately not a composer: no bubble, no rounded box, no
 * send glyph. It is a line of light you write above and then step through.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useCallback, useRef, useState } from "react";
import { MicButton } from "@/components/voice/MicButton";
import { useVoiceInput } from "@/components/voice/useVoiceInput";

const EXAMPLES = [
  "How does an LLM work?",
  "How a compiler turns text into machine code",
  "What actually happens in a distributed transaction",
];

const rise = {
  hidden: { opacity: 0, y: 22, filter: "blur(10px)" },
  show: { opacity: 1, y: 0, filter: "blur(0px)" },
  gone: { opacity: 0, y: -18, filter: "blur(12px)" },
};

/* MotionConfig strips the `y`, but a filter is not a transform and survives it.
   Animating into and out of a blur is one of the specific things reduced motion
   is asked for, so the whole variant drops to a plain fade. */
const riseStill = {
  hidden: { opacity: 0 },
  show: { opacity: 1 },
  gone: { opacity: 0 },
};

export function Hero({
  value,
  onChange,
  onSubmit,
  disabled,
}: {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  disabled: boolean;
}) {
  const [focused, setFocused] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const ready = value.trim().length > 1;
  const still = useReducedMotion();
  const variants = still ? riseStill : rise;

  /**
   * A spoken topic lands in the field rather than submitting itself.
   *
   * Transcription is very good but not perfect, and a proper noun heard wrong
   * would send the reader off building a course on the wrong subject with no
   * chance to look at it first. They read it, fix it if needed, then step
   * through the threshold themselves.
   */
  const onHeard = useCallback(
    (text: string) => {
      onChange(text);
      input.current?.focus();
    },
    [onChange],
  );
  const voice = useVoiceInput(onHeard);

  return (
    <>
      <motion.header
        className="hero"
        initial="hidden"
        animate="show"
        exit="gone"
        variants={variants}
        transition={{ duration: still ? 0.2 : 1.1, ease: [0.16, 1, 0.3, 1], staggerChildren: still ? 0 : 0.09 }}
      >
        <motion.h1 className="hero-title" variants={variants}>
          Learn deep.
        </motion.h1>
        <motion.p className="hero-lede" variants={variants}>
          Turn any question into a world of understanding.
        </motion.p>
      </motion.header>

      <motion.form
        className="portal"
        data-active={focused || ready}
        data-ready={ready}
        initial={{ opacity: 0, y: 26 }}
        animate={{ opacity: 1, y: 0 }}
        exit={still ? { opacity: 0 } : { opacity: 0, y: 20, filter: "blur(10px)" }}
        transition={{ duration: still ? 0.2 : 1.2, delay: still ? 0 : 0.35, ease: [0.16, 1, 0.3, 1] }}
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit();
        }}
      >
        <div className="portal-field">
          <label className="sr-only" htmlFor="topic">
            What do you want to understand?
          </label>
          <input
            id="topic"
            ref={input}
            className="portal-input"
            type="text"
            maxLength={500}
            autoComplete="off"
            spellCheck={false}
            placeholder={
              voice.state === "recording"
                ? "Listening…"
                : voice.state === "transcribing"
                  ? "Writing that down…"
                  : "What do you want to understand?"
            }
            value={value}
            disabled={disabled}
            onChange={(e) => onChange(e.target.value)}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
          />
          <MicButton
            state={voice.state}
            error={voice.error}
            supported={voice.supported}
            onToggle={voice.toggle}
            disabled={disabled}
          />
        </div>

        <div className="portal-rule" />
        <div className="portal-glow" />

        <button className="portal-go" type="submit" data-ready={ready} disabled={!ready || disabled}>
          Begin
        </button>

        <AnimatePresence>
          {!ready && (
            <motion.p
              className="portal-hint"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.5 }}
            >
              Try{" "}
              <button
                type="button"
                onClick={() => {
                  onChange(EXAMPLES[0]);
                  input.current?.focus();
                }}
              >
                {EXAMPLES[0]}
              </button>
            </motion.p>
          )}
        </AnimatePresence>
      </motion.form>
    </>
  );
}
