"use client";

/**
 * EXPLORE — the knowledge tree.
 *
 * Edges are drawn on a canvas (curves, plus motes travelling along them);
 * nodes are real DOM buttons whose transforms the simulation writes each
 * frame. That keeps the physics cheap and the tree keyboard-navigable.
 *
 * The camera is three springs — x, y, zoom — so focusing a node, fitting
 * the whole tree, and diving into a lesson are all the same operation at
 * different targets, and any of them can interrupt any other.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Spring, clamp, onTick, prefersReducedMotion } from "@/lib/physics";
import type { KnowledgeTree as TreeData } from "@/lib/parse";
import { TreeSim, type SimNode } from "@/lib/treeSim";

interface Props {
  tree: TreeData;
  visited: string[];
  onOpen: (nodeId: string) => void;
}

export function KnowledgeTree({ tree, visited, onOpen }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const nodeRefs = useRef(new Map<string, HTMLButtonElement>());

  const sim = useMemo(() => new TreeSim(), []);
  const [ids, setIds] = useState<string[]>([]);
  const [hot, setHot] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [diving, setDiving] = useState<string | null>(null);

  const visitedSet = useMemo(() => new Set(visited), [visited]);

  // Camera. Under-damped a touch so arriving somewhere has a little
  // settle to it, the way a real camera move does.
  const cam = useRef({
    x: new Spring(0, { stiffness: 26, damping: 10 }),
    y: new Spring(0, { stiffness: 26, damping: 10 }),
    z: new Spring(1, { stiffness: 22, damping: 9.5 }),
  });

  const drag = useRef<{
    kind: "node" | "pan";
    id?: string;
    startX: number;
    startY: number;
    camX: number;
    camY: number;
    moved: boolean;
  } | null>(null);

  /* --- structure in, simulation out ---------------------------------- */

  useEffect(() => {
    const fresh = sim.nodes.size === 0;
    sim.sync(tree);
    if (fresh) {
      sim.warm();
      const b = sim.bounds();
      const el = wrap.current;
      if (el) {
        const fit = Math.min(
          (el.clientWidth - 220) / Math.max(b.w, 1),
          (el.clientHeight - 220) / Math.max(b.h, 1),
        );
        cam.current.z.snap(clamp(fit, 0.42, 1.05));
      }
      cam.current.x.snap(0);
      cam.current.y.snap(0);
    }
    setIds(Array.from(sim.nodes.keys()));
  }, [tree, sim]);

  /* Read once per frame from the wrapper, so a theme change applies without
     remounting the simulation. */
  const readPalette = useCallback(() => {
    const el = wrap.current;
    const cs = el ? getComputedStyle(el) : null;
    const pick = (name: string, fallback: string) =>
      (cs?.getPropertyValue(name) || "").trim() || fallback;
    return {
      edge: pick("--tree-edge", "140, 168, 208"),
      lit: pick("--tree-edge-lit", "111, 227, 214"),
      mote: pick("--tree-mote", "160, 240, 230"),
    };
  }, []);

  /* --- the frame ------------------------------------------------------ */

  useEffect(() => {
    const reduced = prefersReducedMotion();
    const el = wrap.current;
    const cvs = canvas.current;
    if (!el || !cvs) return;

    const ctx = cvs.getContext("2d");
    if (!ctx) return;

    let dpr = 1;
    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      cvs.width = Math.floor(el.clientWidth * dpr);
      cvs.height = Math.floor(el.clientHeight * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(el);

    let elapsed = 0;

    const stop = onTick((dt) => {
      elapsed += dt;
      if (!reduced) sim.step(dt);

      const zoom = cam.current.z.step(dt);
      const cx = cam.current.x.step(dt);
      const cy = cam.current.y.step(dt);
      const w = el.clientWidth;
      const h = el.clientHeight;
      const ox = w / 2 - cx * zoom;
      const oy = h / 2 - cy * zoom;

      const palette = readPalette();

      /* --- edges ---
         Colours come from CSS custom properties on the wrapper, falling back
         to the cosmic palette. That lets tree mode restyle the same
         simulation to beige-on-black without forking the component — one
         layout to maintain, two skins. */
      ctx.clearRect(0, 0, w, h);
      const hotNode = hot ? sim.nodes.get(hot) : null;
      const hotLimb = hotNode ? limbOf(sim, hotNode) : null;

      for (const e of sim.edges) {
        const a = sim.nodes.get(e.from);
        const b = sim.nodes.get(e.to);
        if (!a || !b) continue;

        const ax = a.x * zoom + ox;
        const ay = a.y * zoom + oy;
        const bx = b.x * zoom + ox;
        const by = b.y * zoom + oy;

        // Bow each branch perpendicular to its run. A straight line
        // between two dots is a diagram; a curve is a branch.
        const mx = (ax + bx) / 2;
        const my = (ay + by) / 2;
        const dx = bx - ax;
        const dy = by - ay;
        const len = Math.hypot(dx, dy) || 1;
        const bow = clamp(len * 0.12, 4, 30);
        const qx = mx - (dy / len) * bow;
        const qy = my + (dx / len) * bow;

        const lit = hotLimb && (limbOf(sim, b) === hotLimb || b.id === hot || a.id === hot);
        const base = b.depth === 1 ? 0.30 : 0.16;

        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.quadraticCurveTo(qx, qy, bx, by);
        ctx.strokeStyle = lit
          ? `rgba(${palette.lit}, ${0.55 * b.born})`
          : `rgba(${palette.edge}, ${base * b.born})`;
        ctx.lineWidth = (b.depth === 1 ? 1.5 : 0.9) * Math.min(zoom + 0.35, 1.5);
        ctx.stroke();

        // A mote runs the branch — the tree is carrying something.
        if (!reduced && b.born > 0.6) {
          const t = ((elapsed * 0.19 + hash(b.id)) % 1);
          const px = quad(ax, qx, bx, t);
          const py = quad(ay, qy, by, t);
          const fade = Math.sin(t * Math.PI);
          ctx.beginPath();
          ctx.arc(px, py, (lit ? 2.1 : 1.4) * Math.min(zoom + 0.4, 1.4), 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${palette.mote}, ${(lit ? 0.75 : 0.32) * fade * b.born})`;
          ctx.fill();
        }
      }

      /* --- nodes --- */
      for (const [id, node] of sim.nodes) {
        const dom = nodeRefs.current.get(id);
        if (!dom) continue;
        const x = node.x * zoom + ox;
        const y = node.y * zoom + oy;
        const s = (0.55 + 0.45 * node.born) * clamp(zoom * 0.55 + 0.5, 0.7, 1.25);
        dom.style.transform = `translate3d(${x}px, ${y}px, 0) translate(-50%, -50%) scale(${s})`;
        dom.style.opacity = String(node.born);
      }
    });

    return () => {
      stop();
      ro.disconnect();
    };
  }, [sim, hot]);

  /* --- camera intents -------------------------------------------------- */

  const focus = useCallback(
    (id: string, zoom?: number) => {
      const n = sim.nodes.get(id);
      if (!n) return;
      cam.current.x.set(n.x);
      cam.current.y.set(n.y);
      if (zoom != null) cam.current.z.set(zoom);
    },
    [sim],
  );

  const fit = useCallback(() => {
    const el = wrap.current;
    if (!el) return;
    const b = sim.bounds();
    const z = Math.min(
      (el.clientWidth - 220) / Math.max(b.w, 1),
      (el.clientHeight - 220) / Math.max(b.h, 1),
    );
    cam.current.x.set((b.minX + b.maxX) / 2);
    cam.current.y.set((b.minY + b.maxY) / 2);
    cam.current.z.set(clamp(z, 0.35, 1.05));
  }, [sim]);

  /** Click a node: travel to it, then hand off to the lesson. The move
   *  starts before the request does, so the dive never feels queued. */
  const dive = useCallback(
    (id: string) => {
      if (diving) return;
      setDiving(id);
      focus(id, 2.7);
      window.setTimeout(() => onOpen(id), 460);
    },
    [diving, focus, onOpen],
  );

  /* --- pointer --------------------------------------------------------- */

  const toWorld = useCallback((clientX: number, clientY: number) => {
    const el = wrap.current!;
    const r = el.getBoundingClientRect();
    const zoom = cam.current.z.value;
    return {
      x: (clientX - r.left - r.width / 2) / zoom + cam.current.x.value,
      y: (clientY - r.top - r.height / 2) / zoom + cam.current.y.value,
    };
  }, []);

  const onPointerDown = (e: React.PointerEvent) => {
    const target = (e.target as HTMLElement).closest<HTMLElement>("[data-node-id]");
    const id = target?.dataset.nodeId;
    drag.current = {
      kind: id ? "node" : "pan",
      id,
      startX: e.clientX,
      startY: e.clientY,
      camX: cam.current.x.value,
      camY: cam.current.y.value,
      moved: false,
    };
    if (id) {
      const n = sim.nodes.get(id);
      if (n) n.pinned = true;
    }
    setDragging(true);
    wrap.current?.setPointerCapture(e.pointerId);
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.startX;
    const dy = e.clientY - d.startY;
    if (!d.moved && Math.hypot(dx, dy) > 4) d.moved = true;
    if (!d.moved) return;

    if (d.kind === "node" && d.id) {
      const n = sim.nodes.get(d.id);
      if (!n) return;
      const w = toWorld(e.clientX, e.clientY);
      // Position is set directly; the springs on every attached branch
      // do the rest, which is what makes the limb visibly stretch.
      n.x = w.x;
      n.y = w.y;
    } else {
      const zoom = cam.current.z.value;
      cam.current.x.snap(d.camX - dx / zoom);
      cam.current.y.snap(d.camY - dy / zoom);
    }
  };

  const endPointer = (e: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    setDragging(false);
    if (!d) return;
    try {
      wrap.current?.releasePointerCapture(e.pointerId);
    } catch {
      /* the capture may already be gone */
    }

    if (d.kind === "node" && d.id) {
      const n = sim.nodes.get(d.id);
      if (n) {
        n.pinned = false;
        // Hand the node the velocity it was released with, so a flung
        // branch keeps going and swings back.
        n.vx = 0;
        n.vy = 0;
      }
      if (!d.moved) dive(d.id);
    }
  };

  const onWheel = (e: React.WheelEvent) => {
    const z = cam.current.z;
    const next = clamp(z.target * (e.deltaY > 0 ? 0.88 : 1.14), 0.3, 3.2);
    z.set(next);
  };

  /* --- render ---------------------------------------------------------- */

  const hotLimb = hot ? limbOf(sim, sim.nodes.get(hot)!) : null;

  return (
    <div
      ref={wrap}
      className="tree"
      data-dragging={dragging}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endPointer}
      onPointerCancel={endPointer}
      onWheel={onWheel}
    >
      <canvas ref={canvas} className="tree-canvas" aria-hidden="true" />

      <div className="tree-nodes">
        {ids.map((id) => {
          const node = sim.nodes.get(id);
          if (!node) return null;
          const kind = node.depth === 0 ? "root" : node.depth === 1 ? "branch" : "leaf";
          return (
            <button
              key={id}
              type="button"
              data-node-id={id}
              className="tnode"
              data-kind={kind}
              data-hot={hot === id}
              data-near={hotLimb != null && limbOf(sim, node) === hotLimb}
              data-visited={visitedSet.has(id)}
              ref={(el) => {
                if (el) nodeRefs.current.set(id, el);
                else nodeRefs.current.delete(id);
              }}
              onPointerEnter={() => setHot(id)}
              onPointerLeave={() => setHot((h) => (h === id ? null : h))}
              onFocus={() => {
                setHot(id);
                focus(id);
              }}
              onBlur={() => setHot((h) => (h === id ? null : h))}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  dive(id);
                }
              }}
            >
              <span className="tnode-dot" aria-hidden="true" />
              <span className="tnode-label">{node.label}</span>
              <span className="tnode-explore" aria-hidden="true">
                Explore
              </span>
            </button>
          );
        })}
      </div>

      <div className="tree-tools">
        <button className="tool" type="button" aria-label="Zoom out" onClick={() => cam.current.z.set(clamp(cam.current.z.target * 0.8, 0.3, 3.2))}>
          −
        </button>
        <button className="tool tool-wide" type="button" onClick={fit}>
          Fit
        </button>
        <button className="tool" type="button" aria-label="Zoom in" onClick={() => cam.current.z.set(clamp(cam.current.z.target * 1.25, 0.3, 3.2))}>
          +
        </button>
      </div>
    </div>
  );
}

/** The depth-1 ancestor a node hangs from — its limb. */
function limbOf(sim: TreeSim, node: SimNode): string | null {
  let n: SimNode | undefined = node;
  while (n && n.depth > 1) n = n.parentId ? sim.nodes.get(n.parentId) : undefined;
  return n && n.depth === 1 ? n.id : null;
}

const quad = (a: number, b: number, c: number, t: number) => {
  const it = 1 - t;
  return it * it * a + 2 * it * t * b + t * t * c;
};

/** Stable per-edge phase offset so motes don't march in lockstep. */
function hash(id: string) {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) % 997;
  return h / 997;
}
