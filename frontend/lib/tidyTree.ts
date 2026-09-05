/**
 * Tidy hierarchical layout — root on top, children below.
 *
 * A variant of Reingold–Tilford: leaves take the next free slot, and a parent
 * is centred over its children. Deterministic, so the same tree draws the same
 * way every time and a reader can build a mental picture of it.
 *
 * WHY NOT THE FORCE SIMULATION
 * ----------------------------
 * lib/treeSim.ts is a repulsion/spring layout and looks alive, which suits the
 * cosmic course map. But a force layout puts a node wherever the forces settle,
 * so depth reads as distance-from-centre rather than as a row, siblings drift
 * out of line, and the same data lands differently each run. For "what did I
 * explore, and what came from what", legibility beats organic — you want to see
 * the levels.
 *
 * Physics still does the motion: nodes spring into these positions rather than
 * appearing at them.
 */

export interface TidyNode {
  id: string;
  parentId: string | null;
  label: string;
  kind: "page" | "term";
  depth: number;
  explored: boolean;
  x: number;
  y: number;
}

export interface TidyLayout {
  nodes: TidyNode[];
  edges: { from: TidyNode; to: TidyNode }[];
  width: number;
  height: number;
}

export interface LayoutInput {
  id: string;
  parentId: string | null;
  label: string;
  kind: "page" | "term";
  explored: boolean;
}

/** Horizontal gap between adjacent leaves, and vertical gap between rows. */
const COL = 168;
const ROW = 104;

export function tidyLayout(items: LayoutInput[]): TidyLayout | null {
  if (!items.length) return null;

  const byId = new Map(items.map((i) => [i.id, i]));
  const children = new Map<string, string[]>();
  for (const i of items) {
    const parent = i.parentId && byId.has(i.parentId) ? i.parentId : null;
    if (parent) {
      children.set(parent, [...(children.get(parent) ?? []), i.id]);
    }
  }

  const roots = items.filter((i) => !i.parentId || !byId.has(i.parentId));
  if (!roots.length) return null;

  const placed = new Map<string, TidyNode>();
  let cursor = 0;

  /**
   * Post-order walk. A leaf claims the next column; a parent is centred over
   * the span its children occupy, which is what keeps the trunk straight and
   * the branches balanced.
   */
  const walk = (id: string, depth: number): number => {
    const item = byId.get(id)!;
    const kids = children.get(id) ?? [];

    let x: number;
    if (!kids.length) {
      x = cursor;
      cursor += COL;
    } else {
      const xs = kids.map((k) => walk(k, depth + 1));
      x = (xs[0] + xs[xs.length - 1]) / 2;
    }

    placed.set(id, {
      id,
      parentId: item.parentId,
      label: item.label,
      kind: item.kind,
      depth,
      explored: item.explored,
      x,
      y: depth * ROW,
    });
    return x;
  };

  for (const r of roots) walk(r.id, 0);

  const nodes = [...placed.values()];
  const edges = nodes
    .filter((n) => n.parentId && placed.has(n.parentId))
    .map((n) => ({ from: placed.get(n.parentId!)!, to: n }));

  // Normalise so the tree starts at the origin, then the view can just fit it.
  const minX = Math.min(...nodes.map((n) => n.x));
  const maxX = Math.max(...nodes.map((n) => n.x));
  const maxY = Math.max(...nodes.map((n) => n.y));
  for (const n of nodes) n.x -= minX;

  return { nodes, edges, width: maxX - minX, height: maxY };
}
