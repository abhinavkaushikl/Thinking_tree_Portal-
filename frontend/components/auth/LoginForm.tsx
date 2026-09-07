"use client";

/**
 * The form half of the login screen.
 *
 * Structure follows the reference — heading, provider button, divider, email,
 * password, remember/forgot row, submit, footer link — because that order is
 * what people expect and there is nothing to gain by rearranging it. The
 * materials are this app's: the reading serif for the display line, the line
 * of light for fields, and one warm gold for the single thing on this
 * screen that matters.
 */

import { motion, useReducedMotion } from "framer-motion";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { pressable, rise, riseStill, stagger } from "@/motion/springs";
import { Field } from "./Field";
import { useMagnetic } from "./useSpringStyle";
import { useAuth } from "./AuthProvider";
import { AuthError, googleLoginUrl } from "@/lib/authClient";
import { looksLikeEmail, type AuthMode } from "./auth";

export function LoginForm() {
  const router = useRouter();
  const still = useReducedMotion();
  const { signIn, signUp } = useAuth();
  const item = still ? riseStill : rise;
  const [mode, setMode] = useState<AuthMode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(false);
  const [name, setName] = useState("");
  const [touched, setTouched] = useState({ email: false, password: false });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    const error = new URLSearchParams(window.location.search).get("auth_error");
    if (!error) return;
    const messages: Record<string, string> = {
      google_cancelled: "Google sign-in was cancelled.",
      google_invalid_state: "Google sign-in expired. Please try again.",
      google_linking_required: "This email already uses password sign-in. Sign in with your password.",
      google_failed: "Google sign-in could not be completed. Please try again.",
    };
    setNotice(messages[error] ?? "Google sign-in could not be completed. Please try again.");
  }, []);

  const signingUp = mode === "signup";

  /**
   * Sign-in is permissive, sign-up is not.
   *
   * A returning user types whatever they registered with, and a form that
   * argues with it before the server has even looked is just in the way. An
   * account being CREATED is different: the address is what it will be keyed
   * on, so it has to be an address, and the password has to be long enough to
   * be worth hashing.
   */
  const emailError =
    touched.email && email && !looksLikeEmail(email)
      ? "That doesn't look like an email address."
      : null;
  // Mirrors MIN_PASSWORD_CHARS in services/auth/passwords.py. Enforced here
  // for the feel of it and there for real — the server re-checks every rule,
  // because this one runs on a machine the attacker owns.
  const passwordError =
    touched.password && signingUp && password.length > 0 && password.length < 10
      ? "Use at least 10 characters."
      : null;

  const ready =
    looksLikeEmail(email) &&
    (signingUp ? password.length >= 10 : password.length > 0) &&
    !busy;

  /**
   * The submit leans toward the cursor, and compresses when pressed.
   *
   * Two transforms on two different elements ON PURPOSE. useMagnetic writes
   * style.transform every frame from lib/physics; framer's whileTap writes its
   * own transform for the press. On a single node the last writer each frame
   * wins and the button jitters. The wrapper carries the lean, the button
   * carries the press, and the two compose cleanly.
   */
  const magnetRef = useMagnetic<HTMLDivElement>(110, 0.22);

  const submit = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      setTouched({ email: true, password: true });
      if (!ready) return;
      setBusy(true);
      setNotice(null);
      try {
        if (signingUp) await signUp(email, password, name.trim() || undefined);
        else await signIn(email, password);
        // The welcome experience reads this on the other side and clears it.
        sessionStorage.setItem("tt-fresh-login", "1");
        // Stay busy through the navigation: dropping back to "Sign in" for the
        // frame before the route changes reads as the press having failed.
        router.replace("/");
      } catch (e) {
        setBusy(false);
        // The server writes these sentences; see services/auth/errors.py. The
        // fallback exists only for a network failure with no response at all.
        setNotice(
          e instanceof AuthError
            ? e.message
            : "Something went wrong. Please try again.",
        );
      }
    },
    [ready, signingUp, email, password, name, signIn, signUp, router],
  );

  const withGoogle = useCallback(() => {
    window.location.assign(googleLoginUrl());
  }, []);

  return (
    <motion.form
      className="lg-form"
      onSubmit={submit}
      noValidate
      variants={stagger(0.15, 0.06)}
      initial="hidden"
      animate="shown"
    >
      <motion.h1 className="lg-title" variants={item}>
        {mode === "signin" ? "Welcome back." : "Start reading."}
      </motion.h1>
      <motion.p className="lg-lede" variants={item}>
        {mode === "signin"
          ? "Pick up where your tree left off."
          : "Every question you ask becomes a branch."}
      </motion.p>

      <motion.button
        type="button"
        className="lg-provider"
        onClick={withGoogle}
        disabled={busy}
        variants={item}
        {...(still ? {} : pressable)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true" className="lg-provider-mark">
          <path
            fill="#4285F4"
            d="M21.6 12.23c0-.67-.06-1.32-.17-1.94H12v3.67h5.38a4.6 4.6 0 0 1-2 3.02v2.5h3.24c1.9-1.74 2.98-4.3 2.98-7.25z"
          />
          <path
            fill="#34A853"
            d="M12 22c2.7 0 4.96-.9 6.62-2.42l-3.24-2.5c-.9.6-2.05.96-3.38.96-2.6 0-4.8-1.76-5.59-4.12H3.06v2.58A10 10 0 0 0 12 22z"
          />
          <path
            fill="#FBBC05"
            d="M6.41 13.92a5.98 5.98 0 0 1 0-3.84V7.5H3.06a10 10 0 0 0 0 9l3.35-2.58z"
          />
          <path
            fill="#EA4335"
            d="M12 5.94c1.47 0 2.78.5 3.82 1.5l2.86-2.86C16.95 2.98 14.7 2 12 2A10 10 0 0 0 3.06 7.5l3.35 2.58C7.2 7.72 9.4 5.94 12 5.94z"
          />
        </svg>
        Continue with Google
      </motion.button>

      <motion.div className="lg-or" role="separator" variants={item}>
        <span>or</span>
      </motion.div>

      {/* Only when creating an account. Optional server-side, so the form
          does not gate on it either. */}
      {signingUp && (
        <motion.div variants={item}>
          <Field
            label="Name"
            type="text"
            value={name}
            onChange={setName}
            autoComplete="name"
          />
        </motion.div>
      )}

      <motion.div variants={item}>
      <Field
        label="Email"
        type="email"
        value={email}
        onChange={setEmail}
        autoComplete="email"
        error={emailError}
        onBlur={() => setTouched((t) => ({ ...t, email: true }))}
      />

      <Field
        label="Password"
        type="password"
        value={password}
        onChange={setPassword}
        autoComplete={mode === "signin" ? "current-password" : "new-password"}
        error={passwordError}
        onBlur={() => setTouched((t) => ({ ...t, password: true }))}
      />
      </motion.div>

      <motion.div className="lg-row" variants={item}>
        <label className="lg-remember">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
          />
          <span className="lg-box" aria-hidden="true" />
          Remember me
        </label>
        <button type="button" className="lg-quiet-link">
          Forgot password?
        </button>
      </motion.div>

      {/* Dense rubber: press compresses and nudges down, release springs back
          with a small overshoot and settles. See motion/springs.ts. */}
      <motion.div className="lg-go-magnet" variants={item}>
        <div ref={magnetRef}>
          <motion.button
            type="submit"
            className="lg-go"
            data-ready={ready ? "true" : undefined}
            disabled={!ready}
            {...(still || !ready ? {} : pressable)}
          >
            <span className="lg-go-text">
              {busy
                ? "One moment…"
                : mode === "signin"
                  ? "Sign in"
                  : "Create account"}
            </span>
          </motion.button>
        </div>
      </motion.div>

      {/* Honest about the state of the world: this screen is the interface,
          and the lock behind it does not exist yet. */}
      {notice && (
        <p className="lg-notice" role="status">
          {notice}
        </p>
      )}

      <motion.p className="lg-foot" variants={item}>
        {mode === "signin" ? "New here?" : "Already have an account?"}{" "}
        <button
          type="button"
          className="lg-swap"
          onClick={() => {
            setMode((m) => (m === "signin" ? "signup" : "signin"));
            setNotice(null);
            setTouched({ email: false, password: false });
          }}
        >
          {mode === "signin" ? "Create an account" : "Sign in"}
        </button>
      </motion.p>
    </motion.form>
  );
}
