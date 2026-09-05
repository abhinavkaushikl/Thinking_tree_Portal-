/**
 * Adapts the terminology tree into the shape the existing knowledge tree
 * already draws.
 *
 * lib/treeSim.ts and components/tree/KnowledgeTree.tsx are a working
 * force-directed layout with pan, zoom, hover and click, tuned over the course
 * tree. Rebuilding that for tree mode would mean maintaining two simulations
 * that must feel identical — so the adapter is 40 lines and the physics is
 * reused whole.
 */

import type { TermTreeNode } from "./api";
import type { KnowledgeTree, TreeNode } from "./parse";

/** Kept for callers that still import it; the root is now a real page. */
export const TREE_ROOT = "__topic__";

/** A synthetic root so the reader's original question anchors the map. */
export function toKnowledgeTree(
  topic: string,
  nodes: TermTreeNode[],
): KnowledgeTree | null {
  if (!nodes.length) return null;

  // The root page IS the topic — no synthetic node needed. A page with no
  // parent in the payload is the session's first generation.
  const ids = new Set(nodes.map((n) => n.id));
  const rootNode =
    nodes.find((n) => n.kind === "page" && (!n.parent_id || !ids.has(n.parent_id))) ??
    nodes[0];

  const byId: Record<string, TreeNode> = {};

  // Layout depth is measured from the root of THIS map, not from the term's
  // own depth field — the simulation reads it for rest length, mass and
  // radius, and a term on page 3 must sit further out than one on page 1.
  const layoutDepth = new Map<string, number>([[rootNode.id, 0]]);
  const remaining = nodes.filter((n) => n.id !== rootNode.id);
  let changed = true;
  while (changed) {
    changed = false;
    for (const n of remaining) {
      if (layoutDepth.has(n.id)) continue;
      const parent = n.parent_id && layoutDepth.has(n.parent_id) ? n.parent_id : null;
      if (parent !== null) {
        layoutDepth.set(n.id, (layoutDepth.get(parent) ?? 0) + 1);
        changed = true;
      }
    }
  }

  for (const n of nodes) {
    byId[n.id] = {
      id: n.id,
      parentId: n.id === rootNode.id ? null : (n.parent_id ?? rootNode.id),
      kind: n.id === rootNode.id ? "root" : "branch",
      depth: layoutDepth.get(n.id) ?? 1,
      label: n.label,
      detail: n.kind === "page" ? "page" : n.explored ? "opened" : "",
      query: n.label,
      childIds: [],
    };
  }

  for (const n of nodes) {
    if (n.id === rootNode.id) continue;
    // A node whose parent was filtered out would float unattached; reparenting
    // to the root keeps the map connected.
    const parent = byId[n.parent_id ?? ""] ?? byId[rootNode.id];
    parent.childIds.push(n.id);
  }

  // Breadth-first: TreeSim seeds a new node from its parent's position, so a
  // parent must always be placed before its children or the branch grows from
  // the origin instead of from where it belongs.
  const order: string[] = [rootNode.id];
  const queue = [rootNode.id];
  while (queue.length) {
    const id = queue.shift()!;
    for (const child of byId[id].childIds) {
      order.push(child);
      queue.push(child);
    }
  }

  return { rootId: rootNode.id, nodes: byId, order };
}

/** Ids of nodes the reader has actually opened — drawn as visited. */
export function exploredIds(nodes: TermTreeNode[]): string[] {
  return nodes.filter((n) => n.explored).map((n) => n.id);
}
