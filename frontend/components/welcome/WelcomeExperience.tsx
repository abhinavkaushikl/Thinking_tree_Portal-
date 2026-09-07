"use client";

/**
 * The portal between authentication and learning.
 *
 * A full-screen cinematic pause after sign-in. The reference image — night sky,
 * forest, golden book — becomes atmosphere rather than illustration: blurred
 * past recognition, layered into moving depth planes, and lit by the same
 * golden source that lives on the login screen.
 *
 * The exit is the point: clicking Continue begins a parallax zoom into the
 * golden book. Foreground rushes away, light expands, and a dark curtain
 * closes over the warmth — which is the void the learning page opens into.
 *
 * Layers, back to front:
 *   0  we-bg       reference image, heavy blur + dark treatment
 *   1  we-trees    same image, clipped to forest zone, different sway period
 *   2  we-sky      NightSky canvas (stars, meteors, comets)
 *   3  we-haze     painted atmospheric gradients
 *   4  we-veil     dark vignette for text contrast
 *   5  we-grain    film grain
 *   6  we-source   golden book glyph + three-radius halo
 *  10  we-content  greeting + tagline + continue
 *  20  we-portal   expanding golden light (transition only)
 *  25  we-curtain  dark match-cut into the learning void
 */

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useCallback, useEffect, useRef, useState } from "react";
import { NightSky } from "@/components/auth/NightSky";
import { spring } from "@/motion/springs";

type Phase = "arriving" | "present" | "departing";

interface Props {
  userName: string;
  onComplete: () => void;
}

export function WelcomeExperience({ userName, onComplete }: Props) {
  const still = useReducedMotion();
  const [phase, setPhase] = useState<Phase>("arriving");
  const called = useRef(false);

  useEffect(() => {
    const id = setTimeout(() => setPhase("present"), 80);
    return () => clearTimeout(id);
  }, []);

  const depart = useCallback(() => {
    if (phase !== "present" || called.current) return;
    called.current = true;

    if (still) {
      setPhase("departing");
      setTimeout(onComplete, 500);
      return;
    }

    setPhase("departing");
    setTimeout(onComplete, 2400);
  }, [phase, still, onComplete]);

  useEffect(() => {
    if (phase !== "present") return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        depart();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [phase, depart]);

  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  const departing = phase === "departing";

  return (
    <motion.div
      className="we"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: still ? 0.25 : 0.7 }}
      role="status"
      aria-label={`Welcome, ${userName}`}
    >
      {/* Background — the reference image, heavily blurred into atmosphere.
          The breathing scale keeps it from reading as a photograph. */}
      <motion.div
        className="we-bg"
        animate={
          departing
            ? { scale: 1.4, opacity: 0 }
            : still
              ? undefined
              : { scale: [1, 1.025, 1] }
        }
        transition={
          departing
            ? { duration: 2.2, ease: [0.16, 1, 0.3, 1] }
            : still
              ? undefined
              : { duration: 20, repeat: Infinity, ease: "easeInOut" }
        }
      />

      {/* Forest layer — clipped to the bottom, swaying at its own period.
          The different speed against the sky is the whole depth illusion. */}
      <motion.div
        className="we-trees"
        animate={
          departing
            ? { scale: 1.6, y: 80, opacity: 0 }
            : still
              ? undefined
              : { x: [0, 5, -3, 0], scale: [1, 1.014, 1.006, 1] }
        }
        transition={
          departing
            ? { duration: 1.8, ease: [0.16, 1, 0.3, 1] }
            : still
              ? undefined
              : { duration: 15, repeat: Infinity, ease: "easeInOut" }
        }
      />

      {/* Stars, meteors, comets — the same canvas as the login page. */}
      <motion.div
        className="we-sky"
        animate={
          departing
            ? { scale: 1.12, opacity: 0 }
            : undefined
        }
        transition={
          departing
            ? { duration: 2, ease: [0.16, 1, 0.3, 1] }
            : undefined
        }
      >
        <NightSky />
      </motion.div>

      <div className="we-haze" aria-hidden="true" />
      <div className="we-veil" aria-hidden="true" />
      <div className="we-grain" aria-hidden="true" />

      {/* The golden source — a book and three halos, matching the login page's
          language but centred in the frame. During departure the whole cluster
          fades as the portal light supersedes it. */}
      <motion.div
        className="we-source"
        animate={departing ? { opacity: 0 } : undefined}
        transition={departing ? { duration: 0.7, ease: "easeOut" } : undefined}
      >
        <div className="we-halo we-halo-far" />
        <div className="we-halo we-halo-mid" />
        <div className="we-book-wrap">
          <motion.div
            className="we-halo we-halo-near"
            animate={
              still
                ? undefined
                : {
                    opacity: [0.75, 1, 0.82, 1, 0.75],
                    scale: [1, 1.1, 1.03, 1.08, 1],
                  }
            }
            transition={
              still
                ? undefined
                : { duration: 9, repeat: Infinity, ease: "easeInOut" }
            }
          />
          <motion.div
            className="we-book-breathe"
            animate={
              still
                ? undefined
                : {
                    opacity: [0.88, 1, 0.92, 1, 0.88],
                    y: [0, -2.5, 0.8, -1.5, 0],
                  }
            }
            transition={
              still
                ? undefined
                : { duration: 6.5, repeat: Infinity, ease: "easeInOut" }
            }
          >
            <svg viewBox="0 0 40 30" className="we-book-glyph">
              <path
                d="M20 8.6 C 17 5.4, 11.5 4.2, 6 5.2 L6 22.4 C 11.5 21.4, 17 22.6, 20 25.6 Z"
                fill="url(#we-leaf)"
              />
              <path
                d="M20 8.6 C 23 5.4, 28.5 4.2, 34 5.2 L34 22.4 C 28.5 21.4, 23 22.6, 20 25.6 Z"
                fill="url(#we-leaf)"
              />
              <path
                d="M20 8.6 V25.6"
                stroke="#7a5a24"
                strokeWidth="0.5"
                opacity=".5"
              />
              <defs>
                <linearGradient id="we-leaf" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#fff3d6" />
                  <stop offset="100%" stopColor="#e0b978" />
                </linearGradient>
              </defs>
            </svg>
          </motion.div>
        </div>
      </motion.div>

      {/* Portal — the expanding golden light during the transition.
          Positioned over the book, it grows from a point to flood the viewport.
          The radial gradient naturally shifts from golden to warm white at the
          centre as it scales, so the camera-into-light effect is built in. */}
      <motion.div
        className="we-portal"
        initial={{ opacity: 0, scale: 0 }}
        animate={
          departing
            ? {
                opacity: [0, 0.55, 0.85, 1],
                scale: [0.05, 1.8, 7, 16],
              }
            : { opacity: 0, scale: 0 }
        }
        transition={
          departing
            ? {
                duration: 2.4,
                ease: [0.16, 1, 0.3, 1],
                times: [0, 0.18, 0.5, 1],
              }
            : undefined
        }
      />

      {/* Curtain — a dark fade that lands on the learning page's void.
          The golden portal fills the screen, then this rises over it, and
          the match between this colour and the cosmos background is what
          makes the two worlds feel like one continuous space. */}
      <motion.div
        className="we-curtain"
        initial={{ opacity: 0 }}
        animate={departing ? { opacity: 1 } : { opacity: 0 }}
        transition={
          departing
            ? { duration: 0.7, delay: 1.7, ease: "easeOut" }
            : undefined
        }
      />

      {/* Foreground — the greeting, the tagline, the way forward. */}
      <AnimatePresence>
        {!departing && (
          <motion.div
            key="welcome-fg"
            className="we-content"
            exit={{ opacity: 0, y: -18, scale: 0.97 }}
            transition={{ duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
          >
            <motion.h1
              className="we-greeting"
              initial={{ opacity: 0, y: 14, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              transition={{ ...spring.gentle, delay: 0.5 }}
            >
              Welcome, {userName}
            </motion.h1>
            <motion.p
              className="we-tagline"
              initial={{ opacity: 0, y: 14, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              transition={{ ...spring.gentle, delay: 0.9 }}
            >
              Be curious, stay a learner.
            </motion.p>
            <motion.button
              className="we-continue"
              type="button"
              onClick={depart}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ duration: 0.6, delay: 1.5 }}
              whileHover={{ scale: 1.04, x: 2 }}
              whileTap={{ scale: 0.96 }}
            >
              <span>Continue</span>
              <span className="we-arrow" aria-hidden="true">
                &#8594;
              </span>
            </motion.button>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
