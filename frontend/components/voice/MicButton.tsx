"use client";

/**
 * Speak the topic.
 *
 * Sits at the end of the portal's line of light, not as a control bolted onto
 * a text box. At rest it is a faint glyph; it only becomes present once it is
 * doing something. The portal is a threshold, and a loud microphone button
 * would turn it into a composer.
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import type { VoiceState } from "./useVoiceInput";

interface Props {
  state: VoiceState;
  error: string | null;
  supported: boolean;
  onToggle: () => void;
  disabled?: boolean;
}

const LABEL: Record<VoiceState, string> = {
  idle: "Speak your topic",
  recording: "Stop recording",
  transcribing: "Writing down what you said",
};

export function MicButton({ state, error, supported, onToggle, disabled }: Props) {
  const still = useReducedMotion();

  // No getUserMedia, or no container the browser can record — an inert button
  // teaches the reader the feature is broken, so it simply is not offered.
  if (!supported) return null;

  return (
    <>
      <button
        type="button"
        className="portal-mic"
        data-state={state}
        // Toggle semantics, not a momentary press: hold-to-talk cannot be done
        // from a keyboard and is hard with limited dexterity.
        aria-pressed={state === "recording"}
        aria-label={LABEL[state]}
        disabled={disabled || state === "transcribing"}
        onClick={onToggle}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true" className="portal-mic-glyph">
          {state === "transcribing" ? (
            /* A pen stroke while the words are being written down — a
               different shape, so the state does not rest on colour. */
            <path d="M5 18 C 9 18, 9 10, 12 10 S 15 18, 19 18" />
          ) : (
            <>
              <path d="M12 4.5 a2.6 2.6 0 0 1 2.6 2.6 v4.2 a2.6 2.6 0 0 1 -5.2 0 V7.1 A2.6 2.6 0 0 1 12 4.5 z" />
              <path d="M6.6 11.2 a5.4 5.4 0 0 0 10.8 0 M12 16.6 V19" />
            </>
          )}
        </svg>

        {/* The one moving thing: a ring that breathes while the mic is live,
            so it is obvious the browser is listening. */}
        {state === "recording" && !still && (
          <motion.span
            className="portal-mic-live"
            aria-hidden="true"
            animate={{ opacity: [0.45, 0.9, 0.45], scale: [1, 1.35, 1] }}
            transition={{ duration: 1.6, repeat: Infinity, ease: "easeInOut" }}
          />
        )}
        {state === "recording" && still && (
          <span className="portal-mic-live" aria-hidden="true" />
        )}
      </button>

      {/* Announced as well as shown: a reader who cannot see the glyph change
          still learns that the microphone is live. */}
      <span className="sr-only" role="status">
        {state === "recording"
          ? "Recording. Press again to stop."
          : state === "transcribing"
            ? "Writing down what you said."
            : ""}
      </span>

      <AnimatePresence>
        {error && (
          <motion.p
            className="portal-mic-error"
            role="alert"
            initial={still ? { opacity: 0 } : { opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, transition: { duration: 0.12 } }}
            transition={{ duration: still ? 0.12 : 0.2 }}
          >
            {error}
          </motion.p>
        )}
      </AnimatePresence>
    </>
  );
}
