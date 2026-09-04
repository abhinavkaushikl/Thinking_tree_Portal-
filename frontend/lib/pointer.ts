"use client";

/**
 * One pointer for the whole app.
 *
 * The particle field, the camera, the book's lean and the custom cursor
 * all read the same smoothed position and speed, so they can never
 * disagree about where the hand is or how fast it is moving.
 */

import { useEffect, useRef } from "react";
import { createPointer, onTick, type PointerState } from "./physics";

let shared: ReturnType<typeof createPointer> | null = null;
let stop: (() => void) | null = null;
let refCount = 0;

function acquire() {
  if (!shared) {
    shared = createPointer();
    const p = shared;
    stop = onTick((dt) => p.step(dt));
  }
  refCount += 1;
  return shared.state;
}

function release() {
  refCount -= 1;
  if (refCount <= 0 && shared) {
    stop?.();
    shared.dispose();
    shared = null;
    stop = null;
    refCount = 0;
  }
}

const IDLE: PointerState = { nx: 0, ny: 0, px: 0, py: 0, speed: 0, inside: false };

export function usePointer() {
  const ref = useRef<PointerState>(IDLE);
  useEffect(() => {
    ref.current = acquire();
    return () => {
      ref.current = IDLE;
      release();
    };
  }, []);
  return ref;
}
