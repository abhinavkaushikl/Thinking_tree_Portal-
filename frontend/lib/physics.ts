/**
 * Motion primitives.
 *
 * Everything that moves in DISCOVER and EXPLORE runs through these. They
 * are all interruptible: retarget a spring mid-flight and it carries its
 * velocity into the new goal rather than restarting. That is the whole
 * difference between "animated" and "physical".
 */

export const clamp = (v: number, a: number, b: number) => (v < a ? a : v > b ? b : v);
export const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

export function smoothstep(edge0: number, edge1: number, x: number) {
  const t = clamp((x - edge0) / (edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

/** Deterministic hash noise — same input, same output, no allocation. */
export function hash1(n: number) {
  const s = Math.sin(n) * 43758.5453123;
  return s - Math.floor(s);
}

export interface SpringConfig {
  /** Pull toward the target. Higher = snappier. */
  stiffness?: number;
  /** Resistance. 2*sqrt(stiffness) is critical; below that it overshoots. */
  damping?: number;
  mass?: number;
  precision?: number;
}

/**
 * Semi-implicit Euler. Stable at the frame rates a browser actually
 * delivers, and cheap enough to run hundreds of instances per frame.
 */
export class Spring {
  value: number;
  target: number;
  velocity = 0;
  settled = true;

  private stiffness: number;
  private damping: number;
  private mass: number;
  private precision: number;

  constructor(value: number, config: SpringConfig = {}) {
    this.value = value;
    this.target = value;
    this.stiffness = config.stiffness ?? 170;
    this.damping = config.damping ?? 26;
    this.mass = config.mass ?? 1;
    this.precision = config.precision ?? 0.0006;
  }

  set(target: number) {
    if (target !== this.target) {
      this.target = target;
      this.settled = false;
    }
    return this;
  }

  /** Jump with no animation — used on resize and first layout. */
  snap(value: number) {
    this.value = this.target = value;
    this.velocity = 0;
    this.settled = true;
    return this;
  }

  nudge(velocity: number) {
    this.velocity += velocity;
    this.settled = false;
    return this;
  }

  step(dt: number) {
    if (this.settled) return this.value;
    // Clamp dt so a backgrounded tab can't blow up the integrator.
    const h = Math.min(dt, 1 / 30);
    const d = this.value - this.target;
    const a = (-this.stiffness * d - this.damping * this.velocity) / this.mass;
    this.velocity += a * h;
    this.value += this.velocity * h;

    if (
      Math.abs(this.value - this.target) < this.precision &&
      Math.abs(this.velocity) < this.precision * 60
    ) {
      this.value = this.target;
      this.velocity = 0;
      this.settled = true;
    }
    return this.value;
  }
}

export class Spring2 {
  readonly x: Spring;
  readonly y: Spring;

  constructor(x: number, y: number, config?: SpringConfig) {
    this.x = new Spring(x, config);
    this.y = new Spring(y, config);
  }

  get settled() {
    return this.x.settled && this.y.settled;
  }

  set(x: number, y: number) {
    this.x.set(x);
    this.y.set(y);
    return this;
  }

  snap(x: number, y: number) {
    this.x.snap(x);
    this.y.snap(y);
    return this;
  }

  step(dt: number) {
    this.x.step(dt);
    this.y.step(dt);
    return this;
  }
}

/* -------------------------------------------------------------------- ticker
   One rAF for the whole app. Subscribers get (dt, elapsed) in seconds.   */

type TickFn = (dt: number, elapsed: number) => void;

const subscribers = new Set<TickFn>();
let rafId = 0;
let last = 0;
let elapsed = 0;

function frame(now: number) {
  const dt = last ? Math.min((now - last) / 1000, 1 / 20) : 1 / 60;
  last = now;
  elapsed += dt;
  for (const fn of subscribers) fn(dt, elapsed);
  rafId = requestAnimationFrame(frame);
}

export function onTick(fn: TickFn): () => void {
  subscribers.add(fn);
  if (!rafId && typeof window !== "undefined") {
    last = 0;
    rafId = requestAnimationFrame(frame);
  }
  return () => {
    subscribers.delete(fn);
    if (!subscribers.size && rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  };
}

/* ------------------------------------------------------------------ pointer
   Velocity matters as much as position: a fast flick should disturb the
   particle field harder than a slow drift.                              */

export interface PointerState {
  /** Normalised -1..1, spring-smoothed. */
  nx: number;
  ny: number;
  /** Viewport pixels. */
  px: number;
  py: number;
  /** Pixels per second, smoothed. */
  speed: number;
  inside: boolean;
}

export function createPointer() {
  const state: PointerState = { nx: 0, ny: 0, px: 0, py: 0, speed: 0, inside: false };
  const sx = new Spring(0, { stiffness: 70, damping: 17 });
  const sy = new Spring(0, { stiffness: 70, damping: 17 });
  let rawX = 0;
  let rawY = 0;
  let lastX = 0;
  let lastY = 0;
  let lastT = 0;
  let rawSpeed = 0;

  const move = (e: PointerEvent) => {
    const now = performance.now();
    if (lastT) {
      const dt = Math.max(now - lastT, 8) / 1000;
      const d = Math.hypot(e.clientX - lastX, e.clientY - lastY);
      // Exponential smoothing: a single stuttered sample shouldn't read
      // as a flick, but a sustained sweep should build.
      rawSpeed = rawSpeed * 0.82 + (d / dt) * 0.18;
    }
    lastX = e.clientX;
    lastY = e.clientY;
    lastT = now;
    rawX = e.clientX;
    rawY = e.clientY;
    state.inside = true;
    sx.set(clamp((e.clientX / window.innerWidth) * 2 - 1, -1, 1));
    sy.set(clamp((e.clientY / window.innerHeight) * 2 - 1, -1, 1));
  };

  const leave = () => {
    state.inside = false;
    sx.set(0);
    sy.set(0);
  };

  window.addEventListener("pointermove", move, { passive: true });
  window.addEventListener("pointerleave", leave, { passive: true });
  window.addEventListener("blur", leave);

  const step = (dt: number) => {
    state.nx = sx.step(dt);
    state.ny = sy.step(dt);
    state.px = rawX;
    state.py = rawY;
    // Decay toward rest so the field settles when the hand stops.
    rawSpeed *= Math.exp(-dt * 3.2);
    state.speed = rawSpeed;
    return state;
  };

  const dispose = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerleave", leave);
    window.removeEventListener("blur", leave);
  };

  return { state, step, dispose };
}

export function prefersReducedMotion() {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
