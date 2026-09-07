"use client";

/**
 * The login screen.
 *
 * One continuous night, after the reference: a vast sparse sky, a small
 * golden book high and right as the only light in the frame, and the form low
 * and left in the negative space where the figure sits. Not a split screen —
 * the two halves of the previous version read as two panels, and the whole
 * point of the reference is that it is one place.
 *
 * Depth is built in layers, back to front:
 *   0  NightSky      parallax starfield on canvas
 *   1  haze/horizon  painted gradients, never animated
 *   2  grain + book  the source and its reach
 *   3  the form
 */

import { useEffect } from "react";

import { GoldenSource } from "@/components/auth/GoldenSource";
import { LoginForm } from "@/components/auth/LoginForm";
import { NightSky } from "@/components/auth/NightSky";
import { usePointerDrift } from "@/components/auth/useSpringStyle";

export default function LoginPage() {
  // The form drifts against the sky, and by less than it — the near thing
  // moving less than the far thing is what puts it in front.
  const formRef = usePointerDrift<HTMLDivElement>(6);

  // This route is outside the app shell's phase machine, so it sets its own
  // ground and puts it back on the way out.
  useEffect(() => {
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = overflow;
    };
  }, []);

  return (
    <main className="lg">
      <NightSky />
      <div className="lg-haze" aria-hidden="true" />
      <div className="lg-horizon" aria-hidden="true" />
      <div className="lg-grain" aria-hidden="true" />
      <GoldenSource />

      <section className="lg-panel">
        <div ref={formRef} className="lg-panel-inner">
          <a className="lg-mark" href="/">
            <span className="glyph" aria-hidden="true" />
            <span className="wordmark">Think Tree</span>
          </a>
          <LoginForm />
        </div>
      </section>
    </main>
  );
}
