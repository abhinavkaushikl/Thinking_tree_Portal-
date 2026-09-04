/**
 * Force simulation for the knowledge tree.
 *
 * Nodes are masses. Branches are springs. Everything repels everything
 * else at short range. There is no layout pass and no fixed coordinate:
 * where a node ends up is wherever the forces put it, which is why the
 * tree looks like a constellation rather than an org chart.
 *
 * Small enough (tens of nodes) that the O(n²) repulsion is cheaper than
 * the spatial index that would replace it.
 */

import type { KnowledgeTree } from "./parse";

export interface SimNode {
  id: string;
  parentId: string | null;
  depth: number;
  label: string;
  x: number;
  y: number;
  vx: number;
  vy: number;
  mass: number;
  radius: number;
  /** Held by the pointer — forces still propagate, position doesn't. */
  pinned: boolean;
  /** 0→1 as a newly grafted branch settles in. */
  born: number;
}

export interface SimEdge {
  from: string;
  to: string;
  rest: number;
}

/** Rest length falls off with depth so the tree reads as hierarchy. */
const REST = [0, 320, 205, 158, 138];
const restFor = (depth: number) => REST[Math.min(depth, REST.length - 1)];

const MASS = [6, 2.4, 1.1, 0.9, 0.8];
const RADIUS = [30, 17, 9, 8, 7];

export class TreeSim {
  nodes = new Map<string, SimNode>();
  edges: SimEdge[] = [];
  private order: string[] = [];

  /** Merge a tree structure in, keeping the positions of nodes that
   *  already exist so a graft grows out of the branch it belongs to. */
  sync(tree: KnowledgeTree) {
    const seen = new Set<string>();

    for (const id of tree.order) {
      const node = tree.nodes[id];
      seen.add(id);
      const existing = this.nodes.get(id);
      if (existing) {
        existing.label = node.label;
        existing.depth = node.depth;
        continue;
      }

      const parent = node.parentId ? this.nodes.get(node.parentId) : null;
      // New nodes are born just off their parent with a small outward
      // kick, so they visibly grow rather than pop into place.
      const siblings = parent ? tree.nodes[node.parentId!].childIds.length : 1;
      const index = parent ? tree.nodes[node.parentId!].childIds.indexOf(id) : 0;

      let angle: number;
      if (!parent) {
        angle = 0;
      } else if (node.depth === 1) {
        // First ring: spread over the full circle, offset so nothing
        // lands dead-vertical under the root.
        angle = (index / Math.max(siblings, 1)) * Math.PI * 2 - Math.PI / 2 + 0.35;
      } else {
        const away = Math.atan2(parent.y, parent.x);
        const fan = 1.35;
        angle = away + (siblings > 1 ? (index / (siblings - 1) - 0.5) * fan : 0);
      }

      const rest = restFor(node.depth);
      this.nodes.set(id, {
        id,
        parentId: node.parentId,
        depth: node.depth,
        label: node.label,
        x: (parent?.x ?? 0) + Math.cos(angle) * (parent ? 12 : 0),
        y: (parent?.y ?? 0) + Math.sin(angle) * (parent ? 12 : 0),
        vx: Math.cos(angle) * rest * 1.4,
        vy: Math.sin(angle) * rest * 1.4,
        mass: MASS[Math.min(node.depth, MASS.length - 1)],
        radius: RADIUS[Math.min(node.depth, RADIUS.length - 1)],
        pinned: false,
        born: 0,
      });
    }

    for (const id of Array.from(this.nodes.keys())) {
      if (!seen.has(id)) this.nodes.delete(id);
    }

    this.edges = [];
    for (const id of tree.order) {
      const node = tree.nodes[id];
      if (!node.parentId) continue;
      this.edges.push({ from: node.parentId, to: id, rest: restFor(node.depth) });
    }
    this.order = tree.order.filter((id) => this.nodes.has(id));
  }

  /** One integration step. `dt` in seconds, clamped by the caller. */
  step(dt: number) {
    const h = Math.min(dt, 1 / 30);
    const list = this.order;

    for (const id of list) {
      const n = this.nodes.get(id)!;
      if (n.born < 1) n.born = Math.min(1, n.born + h * 1.5);
    }

    // --- spring along each branch
    for (const e of this.edges) {
      const a = this.nodes.get(e.from);
      const b = this.nodes.get(e.to);
      if (!a || !b) continue;

      let dx = b.x - a.x;
      let dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 0.001;
      dx /= d;
      dy /= d;

      // Stiff enough to hold shape, soft enough that a drag visibly
      // stretches the branch before the rest of the tree follows.
      const f = (d - e.rest) * 5.4;
      if (!a.pinned) {
        a.vx += (dx * f * h) / a.mass;
        a.vy += (dy * f * h) / a.mass;
      }
      if (!b.pinned) {
        b.vx -= (dx * f * h) / b.mass;
        b.vy -= (dy * f * h) / b.mass;
      }
    }

    // --- everything pushes everything else apart at short range
    for (let i = 0; i < list.length; i++) {
      const a = this.nodes.get(list[i])!;
      for (let j = i + 1; j < list.length; j++) {
        const b = this.nodes.get(list[j])!;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const d2 = dx * dx + dy * dy;
        if (d2 > 210000) continue;
        const d = Math.sqrt(d2) || 0.001;

        // Siblings push harder than strangers: that is what opens the
        // fan out of each branch instead of letting them bunch.
        const kin = a.parentId && a.parentId === b.parentId ? 2.3 : 1;
        // The padding term stands in for the label each node carries; two
        // dots 40px apart are fine, two captions 40px apart are not.
        const pad = a.depth === 1 || b.depth === 1 ? 150 : 96;
        const push = ((a.radius + b.radius + pad) / d) * kin * 900;
        const f = Math.min(push / d, 1800) * h;

        const ux = dx / d;
        const uy = dy / d;
        if (!a.pinned) { a.vx -= (ux * f) / a.mass; a.vy -= (uy * f) / a.mass; }
        if (!b.pinned) { b.vx += (ux * f) / b.mass; b.vy += (uy * f) / b.mass; }
      }
    }

    // --- the root is anchored, everything else drifts around it
    const root = this.nodes.get(list[0]);
    if (root && !root.pinned) {
      root.vx += (0 - root.x) * 9 * h;
      root.vy += (0 - root.y) * 9 * h;
    }

    // --- integrate with drag
    const drag = Math.exp(-h * 3.1);
    for (const id of list) {
      const n = this.nodes.get(id)!;
      if (n.pinned) { n.vx = 0; n.vy = 0; continue; }
      n.vx *= drag;
      n.vy *= drag;
      // Terminal velocity keeps a violent drag from slingshotting a leaf
      // off screen before the springs can catch it.
      const s = Math.hypot(n.vx, n.vy);
      if (s > 1400) { n.vx = (n.vx / s) * 1400; n.vy = (n.vy / s) * 1400; }
      n.x += n.vx * h;
      n.y += n.vy * h;
    }
  }

  /** Settle the layout before first paint so nothing visibly untangles. */
  warm(steps = 220) {
    for (let i = 0; i < steps; i++) this.step(1 / 60);
    for (const n of this.nodes.values()) { n.vx = 0; n.vy = 0; n.born = 1; }
  }

  /** Bounds of the settled tree, for fitting it to the viewport. */
  bounds() {
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of this.nodes.values()) {
      minX = Math.min(minX, n.x - n.radius);
      minY = Math.min(minY, n.y - n.radius);
      maxX = Math.max(maxX, n.x + n.radius);
      maxY = Math.max(maxY, n.y + n.radius);
    }
    if (!Number.isFinite(minX)) return { minX: 0, minY: 0, maxX: 0, maxY: 0, w: 1, h: 1 };
    return { minX, minY, maxX, maxY, w: maxX - minX, h: maxY - minY };
  }

  nodeAt(x: number, y: number, slack = 14): SimNode | null {
    let best: SimNode | null = null;
    let bestD = Infinity;
    for (const n of this.nodes.values()) {
      const d = Math.hypot(n.x - x, n.y - y);
      if (d < n.radius + slack && d < bestD) { best = n; bestD = d; }
    }
    return best;
  }
}
