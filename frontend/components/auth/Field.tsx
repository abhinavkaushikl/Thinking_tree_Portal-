"use client";

/**
 * One field, as a line of light.
 *
 * The reference this came from boxes each input in an outlined rectangle with
 * a notched floating label — the Material default. This app already has its
 * own answer for "a place to write": the topic portal, where the words sit on
 * a hairline that lights up when you step to it. Reusing that keeps the login
 * screen recognisably the same product, and avoids importing a second input
 * language into an interface that just had its chrome stripped out.
 *
 * The lighting is a spring rather than a CSS transition, so focus arrives with
 * a touch of overshoot and settles — the same weight as the cursor and the
 * cosmos behind it.
 */

import { useId, useState } from "react";
import { useSpringStyle } from "./useSpringStyle";

interface Props {
  label: string;
  type: "email" | "password" | "text";
  value: string;
  onChange: (v: string) => void;
  autoComplete: string;
  /** Shown under the field. Never blocks typing — only reported on blur. */
  error?: string | null;
  onBlur?: () => void;
}

export function Field({
  label,
  type,
  value,
  onChange,
  autoComplete,
  error,
  onBlur,
}: Props) {
  const id = useId();
  const [focused, setFocused] = useState(false);
  const [reveal, setReveal] = useState(false);

  // The line spreads from the middle out. Below-critical damping (2·√220 ≈ 30)
  // so it arrives with a little give rather than stopping dead.
  const lineRef = useSpringStyle<HTMLSpanElement>(
    focused ? 1 : 0,
    (node, v) => {
      node.style.transform = `scaleX(${v})`;
      node.style.opacity = String(Math.min(1, v * 1.4));
    },
    { stiffness: 220, damping: 24 },
  );

  const isPassword = type === "password";

  return (
    <div className="lg-field" data-invalid={error ? "true" : undefined}>
      <label className="lg-label" htmlFor={id}>
        {label}
      </label>

      <div className="lg-input-row">
        <input
          id={id}
          className="lg-input"
          type={isPassword && !reveal ? "password" : type === "email" ? "email" : "text"}
          value={value}
          autoComplete={autoComplete}
          spellCheck={false}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          onChange={(e) => onChange(e.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => {
            setFocused(false);
            onBlur?.();
          }}
        />

        {isPassword && (
          <button
            type="button"
            className="lg-reveal"
            // The state IS the label — "show"/"hide" as an icon alone leaves a
            // screen-reader user guessing which way round it currently is.
            aria-label={reveal ? "Hide password" : "Show password"}
            aria-pressed={reveal}
            onClick={() => setReveal((v) => !v)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M2.5 12s3.6-6 9.5-6 9.5 6 9.5 6-3.6 6-9.5 6-9.5-6-9.5-6z" />
              <circle cx="12" cy="12" r="2.6" />
              {!reveal && <path d="M4 20 L20 4" />}
            </svg>
          </button>
        )}
      </div>

      <div className="lg-rule">
        <span ref={lineRef} className="lg-rule-lit" aria-hidden="true" />
      </div>

      {error && (
        <p className="lg-error" id={`${id}-error`}>
          {error}
        </p>
      )}
    </div>
  );
}
