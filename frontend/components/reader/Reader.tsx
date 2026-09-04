"use client";

/**
 * READ.
 *
 * Everything cosmic is unmounted by the time this renders. What is left
 * is type, measure and leading — plus two controls that get out of the
 * way as soon as the reader starts moving down the page.
 */

import { motion } from "framer-motion";
import { useEffect, useRef, useState } from "react";
import type { Inline, ReadingBlock } from "@/lib/parse";
import type { ReaderMode } from "@/lib/store";

/* ------------------------------------------------------------- inline */

function Tokens({ tokens }: { tokens: Inline[] }) {
  return (
    <>
      {tokens.map((tok, i) => {
        if (tok.t === "strong") return <strong key={i}>{tok.v}</strong>;
        if (tok.t === "em") return <em key={i}>{tok.v}</em>;
        if (tok.t === "code") return <code key={i}>{tok.v}</code>;
        return <span key={i}>{tok.v}</span>;
      })}
    </>
  );
}

function Blocks({ blocks }: { blocks: ReadingBlock[] }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.t) {
          case "h2":
            return (
              <h2 key={i} id={b.id}>
                <Tokens tokens={b.text} />
              </h2>
            );
          case "h3":
            return (
              <h3 key={i} id={b.id}>
                <Tokens tokens={b.text} />
              </h3>
            );
          case "p":
            return (
              <p key={i}>
                <Tokens tokens={b.text} />
              </p>
            );
          case "list":
            return b.ordered ? (
              <ol key={i}>
                {b.items.map((it, j) => (
                  <li key={j}>
                    <Tokens tokens={it} />
                  </li>
                ))}
              </ol>
            ) : (
              <ul key={i}>
                {b.items.map((it, j) => (
                  <li key={j}>
                    <Tokens tokens={it} />
                  </li>
                ))}
              </ul>
            );
          case "code":
            return (
              <pre key={i}>
                <code>{b.code}</code>
              </pre>
            );
          case "quote":
            return (
              <blockquote key={i}>
                <Tokens tokens={b.text} />
              </blockquote>
            );
          case "rule":
            return <hr key={i} />;
          case "callout":
            return (
              <aside key={i} className="callout" data-kind={b.kind}>
                <span className="callout-label">{b.label}</span>
                <div className="callout-body">
                  <Blocks blocks={b.blocks} />
                </div>
              </aside>
            );
          default:
            return null;
        }
      })}
    </>
  );
}

/* ------------------------------------------------------------- reader */

export function Reader({
  title,
  blocks,
  mode,
  fontScale,
  canGoDeeper,
  onBack,
  onMode,
  onFont,
  onDeeper,
}: {
  title: string;
  blocks: ReadingBlock[];
  mode: ReaderMode;
  fontScale: number;
  canGoDeeper: boolean;
  onBack: () => void;
  onMode: (mode: ReaderMode) => void;
  onFont: (delta: number) => void;
  onDeeper: () => void;
}) {
  const [progress, setProgress] = useState(0);
  const [chromeHidden, setChromeHidden] = useState(false);
  const lastY = useRef(0);

  useEffect(() => {
    window.scrollTo(0, 0);
    lastY.current = 0;
    setProgress(0);
    setChromeHidden(false);
  }, [title]);

  useEffect(() => {
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const y = window.scrollY;
      setProgress(max > 0 ? Math.min(y / max, 1) : 0);

      // Reading downward hides the chrome; any upward intent brings it
      // back. The 90px grace stops it flickering at the top of the page.
      const dy = y - lastY.current;
      if (y < 90) setChromeHidden(false);
      else if (dy > 6) setChromeHidden(true);
      else if (dy < -6) setChromeHidden(false);
      lastY.current = y;
    };

    const onMove = (e: PointerEvent) => {
      if (e.clientY < 90) setChromeHidden(false);
    };

    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("pointermove", onMove);
    };
  }, []);

  return (
    <motion.div
      className="reader"
      data-reader={mode}
      style={{ ["--font-scale" as string]: fontScale }}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
    >
      <div className="reader-progress" aria-hidden="true">
        <span style={{ transform: `scaleX(${progress})` }} />
      </div>

      <div className="reader-bar" data-hidden={chromeHidden}>
        <button className="reader-back" type="button" onClick={onBack}>
          <span aria-hidden="true">←</span>
          <span>Knowledge tree</span>
        </button>

        <p className="reader-where">{title}</p>

        <div className="reader-controls">
          <div className="font-steps">
            <button type="button" aria-label="Smaller text" disabled={fontScale <= 0.9} onClick={() => onFont(-0.05)}>
              <span className="s">A</span>
            </button>
            <button type="button" aria-label="Larger text" disabled={fontScale >= 1.25} onClick={() => onFont(0.05)}>
              <span className="m">A</span>
            </button>
          </div>

          <div className="mode-switch" role="group" aria-label="Reading mode">
            <button type="button" aria-pressed={mode === "day"} onClick={() => onMode("day")}>
              <span aria-hidden="true">☀</span> Day
            </button>
            <button type="button" aria-pressed={mode === "kindle"} onClick={() => onMode("kindle")}>
              <span aria-hidden="true">◐</span> Kindle
            </button>
          </div>
        </div>
      </div>

      <article className="reader-article">
        <header className="reader-chapter">
          <p className="kicker">From your knowledge tree</p>
          <h1>{title}</h1>
          <div className="rule" />
        </header>

        <Blocks blocks={blocks} />
      </article>

      {canGoDeeper && (
        <section className="deeper">
          <div className="rule" />
          <p>Want to understand this deeper?</p>
          <button type="button" onClick={onDeeper}>
            <span>Explore deeper</span>
            <span aria-hidden="true">→</span>
          </button>
        </section>
      )}
    </motion.div>
  );
}
