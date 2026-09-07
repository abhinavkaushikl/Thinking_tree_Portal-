"use client";

/**
 * The night.
 *
 * A 2D canvas, deliberately, not the app's WebGL cosmos. That scene is a
 * vortex with a particle current running through it — energetic, and correct
 * for a landing page that is about to launch you somewhere. This screen is
 * about standing still and looking up, so it needs a sky that is almost not
 * moving at all.
 *
 * Four depth layers, and the depth comes from parallax rate, not from size
 * alone: the far stars barely move, the near dust drifts. That difference is
 * the whole illusion.
 *
 *   1. far stars     — effectively static, faintest, most numerous
 *   2. mid stars     — a little brighter, a few twinkle
 *   3. near dust     — slow drift, largest parallax response
 *   4. haze          — a painted gradient, no particles at all
 *
 * Star COUNT is low on purpose. The reference has a vast sky that reads as
 * empty; a dense field reads as a screensaver.
 */

import { useEffect, useRef } from "react";
import { hash1, onTick, prefersReducedMotion } from "@/lib/physics";
import { Spring2 } from "@/lib/physics";

interface Star {
  x: number;      // 0..1 of width
  y: number;      // 0..1 of height
  r: number;      // radius in css px
  a: number;      // base alpha
  layer: 0 | 1 | 2;
  /** Twinkle rate. 0 = steady. */
  tw: number;
  /** Twinkle phase offset, so they do not pulse in unison. */
  tp: number;
}

/** Parallax response per layer, in px at full pointer deflection. */
const DRIFT = [2, 6, 16];

/**
 * Autonomous drift, px per second, per layer.
 *
 * This is the sky turning, and it is the difference between an atmosphere and
 * a wallpaper. The first version had a 3px sine on a 157-second period, which
 * is a static image with extra steps — restraint tuned past subtlety into
 * nothing at all.
 *
 * These rates are still slow: the nearest layer takes about two minutes to
 * cross a laptop screen. But over three seconds it travels ~17px, which is
 * plainly moving if you look, and never distracting if you are reading.
 */
const VX = [0.8, 2.2, 5.5];
/** A slight settle on the near motes only. Dust falls; stars do not. */
const VY = [0, 0.15, 0.5];

/**
 * A world.
 *
 * Placed by hand, not seeded — two of them, in the negative space the form and
 * the book do not use. Deterministic position is the point: a planet that
 * moved or reshuffled between visits would read as a decoration rather than as
 * somewhere that exists.
 *
 * Each is lit FROM THE BOOK. That is the detail that ties the composition
 * together: there is exactly one light source in this scene, so the terminator
 * on every world has to agree with it. Get that wrong and the eye notices
 * without being able to say why.
 */
interface Planet {
  /** Fractions of viewport, so they hold their place on any screen. */
  fx: number;
  fy: number;
  /** Radius as a fraction of the smaller viewport axis. */
  fr: number;
  /** Base disc colour — cold rock or dim gas, never saturated. */
  body: string;
  /** Ring tilt in radians. Zero means no rings. */
  ring: number;
  /** Parallax layer, so a world sits at a believable distance. */
  layer: 0 | 1 | 2;
}

const PLANETS: Planet[] = [
  // A ringed giant, low and right. Big enough to read as a world, dim enough
  // that it never competes with the book.
  { fx: 0.855, fy: 0.72, fr: 0.058, body: "#0a0c12", ring: -0.38, layer: 0 },
  // A small companion. At fy 0.90 it sat inside the horizon fade and was
  // invisible; this is below the form's last line but clear of the mist, in
  // the gap between the type and the right edge.
  { fx: 0.34, fy: 0.60, fr: 0.020, body: "#0b0a0d", ring: 0, layer: 1 },
];

/** Where the light lives, in viewport fractions. Mirrors .au-source in CSS. */
const LIGHT = { x: 0.62, y: 0.15 };

/**
 * A meteor.
 *
 * The reference has four of them. They are the reason that sky reads as alive
 * rather than painted — a rare, brief event that you half-catch out of the
 * corner of your eye. Rare is the whole design: one every 7-14s, gone in under
 * a second, never two at once.
 */
interface Meteor {
  x: number; y: number;   // css px
  vx: number; vy: number; // px per second
  life: number;           // seconds remaining
  full: number;           // seconds it started with
  len: number;            // tail length in px
  /**
   * A comet is not a fast meteor. It is a different object: slower by an order
   * of magnitude, with a visible head and a tail that spreads rather than
   * tapers. Kept in the same list because the integration is identical — only
   * the drawing and the numbers differ.
   */
  comet: boolean;
}

function build(count: number): Star[] {
  const out: Star[] = [];
  for (let i = 0; i < count; i++) {
    // Deterministic: the same sky every load, so it reads as a place rather
    // than as noise regenerated on each visit.
    const h1 = hash1(i * 1.37);
    const h2 = hash1(i * 3.11 + 7);
    const h3 = hash1(i * 5.77 + 19);
    const h4 = hash1(i * 9.13 + 41);

    // Layer distribution skews far — depth comes from most things being distant.
    const layer: 0 | 1 | 2 = h3 < 0.62 ? 0 : h3 < 0.9 ? 1 : 2;

    // A soft diagonal band, echoing the Milky Way in the reference. Stars are
    // more likely near it, but the sky is never empty away from it.
    const band = Math.abs(h2 - (0.18 + h1 * 0.52));
    // Away from the band the sky thins out sharply — the reference's emptiness
    // is most of its scale, and an evenly-seeded field reads as a screensaver.
    if (band > 0.34 && h4 > 0.45) continue;

    out.push({
      x: h1,
      y: h2,
      r: layer === 0 ? 0.6 + h4 * 0.35 : layer === 1 ? 0.8 + h4 * 0.6 : 1.1 + h4 * 0.9,
      a: layer === 0 ? 0.18 + h4 * 0.22 : layer === 1 ? 0.3 + h4 * 0.3 : 0.4 + h4 * 0.35,
      layer,
      // About a third twinkle now, at properly varied rates. One in seven at
      // a near-imperceptible amplitude was indistinguishable from none.
      tw: h4 > 0.66 ? 0.5 + h1 * 1.6 : 0,
      tp: h2 * 6.283,
    });
  }
  return out;
}

export function NightSky() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    const still = prefersReducedMotion();
    // Capped at 2: a 3x buffer on a large display costs real fill rate and
    // nobody can see the difference on a 1px star.
    const dpr = Math.min(window.devicePixelRatio || 1, 2);

    let w = 0;
    let h = 0;
    let stars: Star[] = [];

    const resize = () => {
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      // Density by area, so a wide monitor does not get a sparser sky than a
      // laptop. Halved on small screens — §21.
      const density = w < 800 ? 3600 : 2300;
      stars = build(Math.round((w * h) / density));
    };
    resize();

    const pointer = new Spring2(0, 0, { stiffness: 40, damping: 16 });
    const onMove = (e: PointerEvent) => {
      pointer.set(
        (e.clientX / window.innerWidth) * 2 - 1,
        (e.clientY / window.innerHeight) * 2 - 1,
      );
    };

    const fine = window.matchMedia("(pointer: fine)").matches;
    if (!still && fine) {
      window.addEventListener("pointermove", onMove, { passive: true });
    }
    window.addEventListener("resize", resize, { passive: true });

    let meteors: Meteor[] = [];
    let nextMeteor = 3 + Math.random() * 4;
    let nextComet = 14 + Math.random() * 16;

    /**
     * A streak, on the reference's diagonal — down and to the left, roughly
     * following the band. Spawned in the upper right so it has room to travel
     * before it leaves the frame.
     */
    const spawnMeteor = () => {
      const speed = 340 + Math.random() * 260;
      const angle = 2.55 + Math.random() * 0.25; // ~146-160 degrees
      const full = 0.5 + Math.random() * 0.4;
      meteors.push({
        x: w * (0.35 + Math.random() * 0.75),
        y: h * (Math.random() * 0.45),
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed,
        life: full,
        full,
        len: 60 + Math.random() * 70,
        comet: false,
      });
    };

    /**
     * A comet. Roughly a tenth the speed and five times the life, so it
     * crosses slowly enough to watch rather than to catch.
     */
    const spawnComet = () => {
      const speed = 34 + Math.random() * 26;
      const angle = 2.5 + Math.random() * 0.3;
      const full = 9 + Math.random() * 6;
      meteors.push({
        x: w * (0.6 + Math.random() * 0.55),
        y: h * (0.04 + Math.random() * 0.3),
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed,
        life: full,
        full,
        len: 130 + Math.random() * 90,
        comet: true,
      });
    };

    /**
     * One world.
     *
     * Built from three passes: the unlit body, a crescent of light offset
     * toward the book, and a thin rim on the lit limb. The offset gradient is
     * what makes it a sphere rather than a circle — a disc lit evenly reads as
     * a hole punched in the sky.
     */
    const drawPlanet = (p: Planet, px: number, py: number) => {
      const vmin = Math.min(w, h);
      const r = vmin * p.fr;
      const d = DRIFT[p.layer];
      const cx = p.fx * w - px * d;
      const cy = p.fy * h - py * d;

      // Unit vector from the world toward the light.
      const lx = LIGHT.x * w - cx;
      const ly = LIGHT.y * h - cy;
      const ll = Math.hypot(lx, ly) || 1;
      const ux = lx / ll;
      const uy = ly / ll;

      if (p.ring) {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(p.ring);
        ctx.strokeStyle = "rgba(190, 178, 160, .035)";
        ctx.lineWidth = Math.max(1, r * 0.06);
        ctx.beginPath();
        ctx.ellipse(0, 0, r * 1.9, r * 0.44, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.strokeStyle = "rgba(190, 178, 160, .018)";
        ctx.lineWidth = Math.max(1, r * 0.035);
        ctx.beginPath();
        ctx.ellipse(0, 0, r * 2.3, r * 0.54, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      // Body. Near the ground colour on purpose: a world at this distance is
      // mostly a hole in the starfield, and reads as one because the stars
      // stop at its edge.
      ctx.globalAlpha = 1;
      ctx.fillStyle = p.body;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.fill();

      // A crescent, not a wash. The gradient is pushed almost to the limb and
      // falls off inside the radius, so light clings to one edge instead of
      // filling the disc — the first version lit the whole sphere and turned a
      // distant world into a grey ball competing with the book.
      const g = ctx.createRadialGradient(
        cx + ux * r * 0.95, cy + uy * r * 0.95, r * 0.02,
        cx + ux * r * 0.55, cy + uy * r * 0.55, r * 0.95,
      );
      g.addColorStop(0, "rgba(226, 198, 158, .16)");
      g.addColorStop(0.28, "rgba(190, 166, 134, .055)");
      g.addColorStop(0.62, "rgba(140, 126, 110, .012)");
      g.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.fill();

      // The lit limb. A narrower arc than before — a terminator, not a halo.
      const a = Math.atan2(uy, ux);
      ctx.globalAlpha = 1;
      ctx.strokeStyle = "rgba(238, 214, 174, .20)";
      ctx.lineWidth = Math.max(0.7, r * 0.028);
      ctx.beginPath();
      ctx.arc(cx, cy, r * 0.99, a - 0.8, a + 0.8);
      ctx.stroke();
    };

    const draw = (dt: number, elapsed: number, px: number, py: number) => {
      ctx.clearRect(0, 0, w, h);

      // Worlds first: stars pass in front of them, which is wrong
      // astronomically and right compositionally — it keeps the planet sitting
      // in the sky rather than pasted over it.
      for (const p of PLANETS) drawPlanet(p, px, py);

      for (const s of stars) {
        const d = DRIFT[s.layer];
        // Autonomous travel, wrapped. `elapsed` drives it, so the sky keeps
        // turning whether or not the pointer ever moves — which was the whole
        // failure of the first version.
        const travelled = still ? 0 : elapsed * VX[s.layer];
        const fall = still ? 0 : elapsed * VY[s.layer];

        // +2r of margin either side so a star fades out off-frame rather than
        // popping at the exact edge.
        const span = w + 4;
        let x = (((s.x * w + travelled) % span) + span) % span - 2;
        const vspan = h + 4;
        let y = (((s.y * h + fall) % vspan) + vspan) % vspan - 2;
        x -= px * d;
        y -= py * d;

        let alpha = s.a;
        if (s.tw && !still) {
          // ±35% of base, at varied rates and phases.
          alpha *= 0.65 + 0.35 * Math.sin(elapsed * s.tw + s.tp);
        }

        ctx.globalAlpha = alpha;
        // Warm-neutral, never pure white — a white star on a warm-lit scene
        // reads as a dead pixel.
        ctx.fillStyle = s.layer === 2 ? "#fff6e2" : "#e6ecf7";
        ctx.beginPath();
        ctx.arc(x, y, s.r, 0, Math.PI * 2);
        ctx.fill();
      }

      if (!still) {
        for (const m of meteors) {
          m.x += m.vx * dt;
          m.y += m.vy * dt;
          m.life -= dt;
          // Fade in over the first fifth, out across the rest, so it never
          // appears or vanishes at full brightness.
          const t = m.life / m.full;
          // In fast over the first fifth, out across the rest, so nothing ever
          // appears or vanishes at full brightness.
          const a = Math.min(1, (1 - t) * 5) * t;
          const speed = Math.hypot(m.vx, m.vy) || 1;
          const tx = m.x - (m.vx / speed) * m.len;
          const ty = m.y - (m.vy / speed) * m.len;

          const grad = ctx.createLinearGradient(m.x, m.y, tx, ty);
          grad.addColorStop(0, `rgba(255,246,226,${(a * 0.85).toFixed(3)})`);
          grad.addColorStop(1, "rgba(255,246,226,0)");
          ctx.strokeStyle = grad;
          // A comet's tail spreads and is softer; a meteor's is a hairline.
          ctx.lineWidth = m.comet ? 3.2 : 1.4;
          ctx.lineCap = "round";
          ctx.globalAlpha = m.comet ? 0.55 : 1;
          ctx.beginPath();
          ctx.moveTo(m.x, m.y);
          ctx.lineTo(tx, ty);
          ctx.stroke();

          if (m.comet) {
            // The head: a small bright coma, which is what separates a comet
            // from a smear of light.
            const cg = ctx.createRadialGradient(m.x, m.y, 0, m.x, m.y, 7);
            cg.addColorStop(0, `rgba(255,250,236,${(a * 0.95).toFixed(3)})`);
            cg.addColorStop(0.4, `rgba(246,228,196,${(a * 0.35).toFixed(3)})`);
            cg.addColorStop(1, "rgba(246,228,196,0)");
            ctx.globalAlpha = 1;
            ctx.fillStyle = cg;
            ctx.beginPath();
            ctx.arc(m.x, m.y, 7, 0, Math.PI * 2);
            ctx.fill();
          }
        }
        meteors = meteors.filter(
          (m) => m.life > 0 && m.x > -320 && m.y < h + 320,
        );
      }

      ctx.globalAlpha = 1;
    };

    if (still) {
      // One frame, no loop. The sky exists; it just is not moving.
      draw(0, 0, 0, 0);
      window.removeEventListener("pointermove", onMove);
      return () => window.removeEventListener("resize", resize);
    }

    const stop = onTick((dt, elapsed) => {
      pointer.step(dt);
      // One at a time, and never on a fixed beat — a metronome reads as a
      // loading indicator rather than as weather.
      // Never on a fixed beat — a metronome reads as a loading indicator
      // rather than as weather. Two streaks may overlap; more than that starts
      // to look like a shower.
      nextMeteor -= dt;
      if (nextMeteor <= 0) {
        if (meteors.filter((m) => !m.comet).length < 2) spawnMeteor();
        nextMeteor = 3.5 + Math.random() * 5;
      }
      nextComet -= dt;
      if (nextComet <= 0) {
        if (!meteors.some((m) => m.comet)) spawnComet();
        nextComet = 26 + Math.random() * 22;
      }
      draw(dt, elapsed, pointer.x.value, pointer.y.value);
    });

    return () => {
      stop();
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("resize", resize);
    };
  }, []);

  return <canvas ref={canvasRef} className="ns-canvas" aria-hidden="true" />;
}
