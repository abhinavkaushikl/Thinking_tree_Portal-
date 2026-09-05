"use client";

/**
 * The exploration cursor: a dot on a fast spring, a ring on a slow one.
 *
 * The label comes from whatever `data-cursor` value is under the pointer,
 * so components declare their own affordance ("Open", "Explore") rather
 * than this file knowing about them.
 */

import { useEffect, useRef, useState } from "react";
import { Spring, onTick, prefersReducedMotion } from "@/lib/physics";

export function Cursor({ enabled, override }: { enabled: boolean; override?: string | null }) {
  const dot = useRef<HTMLDivElement>(null);
  const ring = useRef<HTMLDivElement>(null);
  const [label, setLabel] = useState<string | null>(null);

  useEffect(() => {
    document.body.dataset.cursorOn = enabled ? "true" : "false";
    if (!enabled) setLabel(null);

    // Restore the native cursor when this component goes away.
    //
    // Without it, unmounting leaves data-cursor-on="true" on the body, so
    // `body[data-cursor-on="true"] * { cursor: none !important }` keeps hiding
    // the real cursor while nothing is left to draw the custom one — the page
    // ends up with no pointer at all. That is exactly what happens entering
    // the reading view, where `cosmic` is false and Cursor is not rendered.
    return () => {
      document.body.dataset.cursorOn = "false";
    };
  }, [enabled]);

  useEffect(() => {
    if (!enabled || prefersReducedMotion()) return;
    if (!window.matchMedia("(pointer: fine)").matches) return;

    const dx = new Spring(-100, { stiffness: 640, damping: 42 });
    const dy = new Spring(-100, { stiffness: 640, damping: 42 });
    const rx = new Spring(-100, { stiffness: 130, damping: 20 });
    const ry = new Spring(-100, { stiffness: 130, damping: 20 });

    const move = (e: PointerEvent) => {
      dx.set(e.clientX);
      dy.set(e.clientY);
      rx.set(e.clientX);
      ry.set(e.clientY);
    };

    const over = (e: PointerEvent) => {
      const target = (e.target as HTMLElement | null)?.closest?.("[data-cursor]");
      setLabel(target instanceof HTMLElement ? target.dataset.cursor ?? null : null);
    };

    window.addEventListener("pointermove", move, { passive: true });
    window.addEventListener("pointerover", over, { passive: true });

    const stop = onTick((dt) => {
      const x1 = dx.step(dt);
      const y1 = dy.step(dt);
      const x2 = rx.step(dt);
      const y2 = ry.step(dt);
      if (dot.current) dot.current.style.transform = `translate3d(${x1}px, ${y1}px, 0)`;
      if (ring.current) ring.current.style.transform = `translate3d(${x2}px, ${y2}px, 0)`;
    });

    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerover", over);
      stop();
    };
  }, [enabled]);

  if (!enabled) return null;

  // A 3D hit has no DOM node to carry data-cursor, so the scene reports
  // its own affordance through this prop.
  const shown = override ?? label;

  return (
    <div className="cursor" data-active={Boolean(shown)} aria-hidden="true">
      <div className="cursor-ring" ref={ring}>
        <span className="cursor-label">{shown}</span>
      </div>
      <div className="cursor-dot" ref={dot} />
    </div>
  );
}
