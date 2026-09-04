/**
 * Turning model output into structures the UI can render.
 *
 * Two jobs:
 *   parseCourse()  — the outline from /clarify becomes a knowledge tree.
 *   parseReading() — the prose from /drill-down becomes editorial blocks.
 *
 * Nothing here produces HTML. Inline formatting is tokenised into a small
 * union that React renders as real elements, so model output can never
 * inject markup.
 */

/* ------------------------------------------------------------------ inline */

export type Inline =
  | { t: "text"; v: string }
  | { t: "strong"; v: string }
  | { t: "em"; v: string }
  | { t: "code"; v: string };

const INLINE_RE = /(`[^`]+`|\*\*[^*]+\*\*|(?<![*\w])\*[^*\n]+\*(?![*\w])|(?<![_\w])_[^_\n]+_(?![_\w]))/g;

export function inline(source: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const match of source.matchAll(INLINE_RE)) {
    const at = match.index ?? 0;
    if (at > last) out.push({ t: "text", v: source.slice(last, at) });
    const tok = match[0];
    if (tok.startsWith("`")) out.push({ t: "code", v: tok.slice(1, -1) });
    else if (tok.startsWith("**")) out.push({ t: "strong", v: tok.slice(2, -2) });
    else out.push({ t: "em", v: tok.slice(1, -1) });
    last = at + tok.length;
  }
  if (last < source.length) out.push({ t: "text", v: source.slice(last) });
  return out.length ? out : [{ t: "text", v: source }];
}

export const plain = (tokens: Inline[]) => tokens.map((t) => t.v).join("");

/* ------------------------------------------------------------- normalising */

/** Strip the decoration models wrap around structural labels. */
const bare = (line: string) =>
  line
    .replace(/^\s*#{1,6}\s*/, "")
    .replace(/\*\*/g, "")
    .replace(/^\s*[-–—•]\s*/, "")
    .trim();

const isRule = (line: string) => /^\s*([-*_=~])\1{2,}\s*$/.test(line);
const isBullet = (line: string) => /^\s*([-*•+]|\d+[.)])\s+/.test(line);
const bulletText = (line: string) => line.replace(/^\s*([-*•+]|\d+[.)])\s+/, "");

/* Models reach for non-breaking hyphens and en dashes inside all-caps
   labels ("HANDS‑ON PROJECTS"), so the whole U+2010..U+2015 range counts. */
const SECTION_LABEL = /^[A-Z][A-Z0-9 &'’/,.()\u2010-\u2015-]{3,}\s*:?\s*$/;

/* ------------------------------------------------------------------ course */

export interface CourseModule {
  id: string;
  index: number;
  title: string;
  description: string;
  duration: string;
  topics: string[];
}

export interface CourseSection {
  title: string;
  items: string[];
}

export interface Course {
  title: string;
  overview: string;
  prerequisites: string[];
  modules: CourseModule[];
  sections: CourseSection[];
}

/**
 * The prompts in prompts/templates.py ask for a fixed shape, but models
 * drift, so every matcher is tolerant of markdown emphasis, heading
 * hashes and stray colons.
 */
export function parseCourse(raw: string): Course {
  const lines = (raw ?? "").split(/\r?\n/);
  const course: Course = {
    title: "",
    overview: "",
    prerequisites: [],
    modules: [],
    sections: [],
  };

  let mode: string | null = null;
  let current: CourseModule | null = null;
  let extra: CourseSection | null = null;
  let buffer: string[] = [];

  for (const rawLine of lines) {
    if (isRule(rawLine)) continue;
    const line = bare(rawLine);

    if (!line) {
      if (mode === "overview" && buffer.length) {
        course.overview = buffer.join(" ").trim();
        buffer = [];
        mode = null;
      }
      continue;
    }

    let m: RegExpMatchArray | null;

    if ((m = line.match(/^COURSE\s*TITLE\s*:?\s*(.*)$/i))) {
      course.title = m[1].trim();
      mode = course.title ? null : "title";
      continue;
    }
    if (mode === "title") {
      course.title = line;
      mode = null;
      continue;
    }

    if (/^OVERVIEW\s*:?\s*$/i.test(line)) { mode = "overview"; continue; }
    if ((m = line.match(/^OVERVIEW\s*:\s*(.+)$/i))) {
      course.overview = m[1].trim();
      mode = "overview";
      continue;
    }
    if (/^PRE-?REQUISITES?\s*:?\s*$/i.test(line)) { mode = "prereq"; continue; }

    if ((m = line.match(/^MODULE\s*(\d+)\s*:?\s*(.*)$/i))) {
      const index = parseInt(m[1], 10);
      current = {
        id: `m${index}`,
        index,
        title: m[2].trim() || `Module ${index}`,
        description: "",
        duration: "",
        topics: [],
      };
      course.modules.push(current);
      mode = "module";
      extra = null;
      continue;
    }

    if (current && (m = line.match(/^Description\s*:\s*(.*)$/i))) {
      current.description = m[1].trim();
      mode = "description";
      continue;
    }
    if (current && (m = line.match(/^Duration\s*:\s*(.*)$/i))) {
      current.duration = m[1].trim();
      mode = "module";
      continue;
    }
    if (current && /^Topics\s*:?\s*$/i.test(line)) { mode = "topics"; continue; }

    /* Any remaining all-caps label opens a list section — PROJECTS,
       RESOURCES, KEY PAPERS all get handled by this one branch. */
    if (SECTION_LABEL.test(line) && line.length < 64) {
      extra = { title: titleCase(line.replace(/:$/, "")), items: [] };
      course.sections.push(extra);
      mode = "extra";
      current = null;
      continue;
    }

    if (isBullet(rawLine)) {
      const text = bulletText(bare(rawLine));
      if (!text) continue;
      if (mode === "prereq") course.prerequisites.push(text);
      else if (mode === "topics" && current) current.topics.push(text);
      else if (mode === "extra" && extra) extra.items.push(text);
      else if (mode === "description" && current)
        current.description += (current.description ? " " : "") + text;
      else if (current) current.topics.push(text);
      else course.prerequisites.push(text);
      continue;
    }

    if (mode === "overview") { buffer.push(line); continue; }
    if (mode === "description" && current) {
      current.description += (current.description ? " " : "") + line;
      continue;
    }
    if (mode === "extra" && extra) { extra.items.push(line); continue; }
    if (!course.overview && !course.modules.length) buffer.push(line);
  }

  if (buffer.length && !course.overview) course.overview = buffer.join(" ").trim();
  return course;
}

function titleCase(s: string) {
  return s
    .toLowerCase()
    .replace(/(^|[\s&/\u2010-\u2015-])([a-z])/g, (_, a: string, b: string) => a + b.toUpperCase());
}

/* -------------------------------------------------------------- knowledge tree */

export type NodeKind = "root" | "branch" | "leaf";

export interface TreeNode {
  id: string;
  parentId: string | null;
  kind: NodeKind;
  depth: number;
  label: string;
  detail: string;
  /** What gets sent to /drill-down when this node is opened. */
  query: string;
  childIds: string[];
}

export interface KnowledgeTree {
  rootId: string;
  nodes: Record<string, TreeNode>;
  order: string[];
}

/** Subtopics run long; the tree needs a label, not a sentence. */
function shorten(text: string, max = 42): string {
  const clean = plain(inline(text)).replace(/\s+/g, " ").trim();
  const cut = clean.split(/[:–—(]/)[0].trim() || clean;
  if (cut.length <= max) return cut;
  const words = cut.split(" ");
  let out = "";
  for (const w of words) {
    if ((out + " " + w).trim().length > max) break;
    out = (out + " " + w).trim();
  }
  return (out || cut.slice(0, max)).replace(/[,;.]$/, "") + "…";
}

export function buildTree(course: Course, topic: string): KnowledgeTree {
  const nodes: Record<string, TreeNode> = {};
  const order: string[] = [];

  const add = (node: TreeNode) => {
    nodes[node.id] = node;
    order.push(node.id);
    if (node.parentId) nodes[node.parentId].childIds.push(node.id);
  };

  const rootId = "root";
  add({
    id: rootId,
    parentId: null,
    kind: "root",
    depth: 0,
    label: shorten(course.title || topic, 34),
    detail: course.overview,
    query: course.title || topic,
    childIds: [],
  });

  // Twelve branches is the ceiling in config.yaml; beyond about eight the
  // constellation stops being readable, so the tail is folded away.
  const modules = course.modules.slice(0, 10);

  for (const mod of modules) {
    add({
      id: mod.id,
      parentId: rootId,
      kind: "branch",
      depth: 1,
      label: shorten(mod.title, 38),
      detail: mod.description || mod.duration,
      query: `MODULE ${mod.index}: ${mod.title}`,
      childIds: [],
    });

    mod.topics.slice(0, 5).forEach((topicText, i) => {
      add({
        id: `${mod.id}.t${i}`,
        parentId: mod.id,
        kind: "leaf",
        depth: 2,
        label: shorten(topicText, 34),
        detail: plain(inline(topicText)),
        query: `${plain(inline(topicText))} — within ${mod.title}`,
        childIds: [],
      });
    });
  }

  return { rootId, nodes, order };
}

/** Drilling down grows a new branch off the node the reader came from. */
export function graftBranch(
  tree: KnowledgeTree,
  parentId: string,
  labels: string[],
): KnowledgeTree {
  const parent = tree.nodes[parentId];
  if (!parent || !labels.length) return tree;

  const nodes = { ...tree.nodes };
  const order = [...tree.order];
  const existing = new Set(parent.childIds.map((id) => nodes[id].label.toLowerCase()));
  const childIds = [...parent.childIds];

  labels.forEach((label, i) => {
    const short = shorten(label, 32);
    if (existing.has(short.toLowerCase())) return;
    const id = `${parentId}.d${order.length}${i}`;
    nodes[id] = {
      id,
      parentId,
      kind: "leaf",
      depth: parent.depth + 1,
      label: short,
      detail: plain(inline(label)),
      query: `${plain(inline(label))} — within ${parent.query}`,
      childIds: [],
    };
    childIds.push(id);
    order.push(id);
  });

  nodes[parentId] = { ...parent, childIds };
  return { rootId: tree.rootId, nodes, order };
}

/* ----------------------------------------------------------------- reading */

export type CalloutKind =
  | "core"
  | "think"
  | "example"
  | "how"
  | "why"
  | "mistake"
  | "real"
  | "takeaway"
  | "deeper";

export type ReadingBlock =
  | { t: "h2"; id: string; text: Inline[] }
  | { t: "h3"; id: string; text: Inline[] }
  | { t: "p"; text: Inline[] }
  | { t: "list"; ordered: boolean; items: Inline[][] }
  | { t: "code"; lang: string; code: string }
  | { t: "quote"; text: Inline[] }
  | { t: "rule" }
  | { t: "callout"; kind: CalloutKind; label: string; blocks: ReadingBlock[] };

/* The labels the drill-down prompt asks for, and the near-misses models
   produce instead. Order matters: longer keys are tested first. */
const CALLOUTS: Array<[RegExp, CalloutKind, string]> = [
  [/^(go|explore|dig|dive) deeper$/i, "deeper", "Go deeper"],
  [/^real[\s\u2010-\u2015-]*world( application| example)?s?$/i, "real", "In the world"],
  [/^(common )?(mistake|misconception|pitfall)s?$/i, "mistake", "Common mistake"],
  [/^think of it (this way|like this)$/i, "think", "Think of it this way"],
  [/^(key )?(takeaway|summary)s?$/i, "takeaway", "Key takeaway"],
  [/^(the )?core idea$/i, "core", "The core idea"],
  [/^why (it|this) matters$/i, "why", "Why it matters"],
  [/^how (it|this) works$/i, "how", "How it works"],
  [/^examples?$/i, "example", "Example"],
  [/^(key )?ideas?$/i, "core", "Key idea"],
];

function calloutFor(heading: string): [CalloutKind, string] | null {
  const clean = heading.replace(/[:.]$/, "").trim();
  for (const [re, kind, label] of CALLOUTS) {
    if (re.test(clean)) return [kind, label];
  }
  return null;
}

const slug = (s: string) =>
  s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 48);

/**
 * Reads the drill-down prose into editorial blocks. Headings the prompt
 * asks for ("Key takeaway", "Common mistake", …) become callouts that own
 * the content beneath them; everything else stays plain body copy.
 */
export function parseReading(raw: string): ReadingBlock[] {
  const lines = (raw ?? "").split(/\r?\n/);
  const flat: ReadingBlock[] = [];

  let para: string[] = [];
  let list: { ordered: boolean; items: Inline[][] } | null = null;
  let fence: { lang: string; body: string[] } | null = null;
  const seen = new Map<string, number>();

  const uniqueId = (text: string) => {
    const base = slug(text) || "section";
    const n = (seen.get(base) ?? 0) + 1;
    seen.set(base, n);
    return n === 1 ? base : `${base}-${n}`;
  };

  const closePara = () => {
    if (!para.length) return;
    flat.push({ t: "p", text: inline(para.join(" ")) });
    para = [];
  };
  const closeList = () => {
    if (!list) return;
    flat.push({ t: "list", ordered: list.ordered, items: list.items });
    list = null;
  };

  for (const raw2 of lines) {
    const fenceMatch = raw2.match(/^\s*```(\w*)/);
    if (fenceMatch) {
      if (!fence) {
        closePara();
        closeList();
        fence = { lang: fenceMatch[1] || "", body: [] };
      } else {
        flat.push({ t: "code", lang: fence.lang, code: fence.body.join("\n") });
        fence = null;
      }
      continue;
    }
    if (fence) { fence.body.push(raw2); continue; }

    if (!raw2.trim()) { closePara(); closeList(); continue; }

    if (isRule(raw2)) { closePara(); closeList(); flat.push({ t: "rule" }); continue; }

    const hash = raw2.match(/^\s*(#{1,6})\s+(.+?)\s*#*\s*$/);
    if (hash) {
      closePara();
      closeList();
      const text = bare(hash[2]);
      flat.push({
        t: hash[1].length <= 2 ? "h2" : "h3",
        id: uniqueId(text),
        text: inline(text),
      });
      continue;
    }

    const quote = raw2.match(/^\s*>\s?(.*)$/);
    if (quote) {
      closePara();
      closeList();
      flat.push({ t: "quote", text: inline(quote[1]) });
      continue;
    }

    if (isBullet(raw2)) {
      closePara();
      const ordered = /^\s*\d+[.)]\s/.test(raw2);
      if (list && list.ordered !== ordered) closeList();
      if (!list) list = { ordered, items: [] };
      list.items.push(inline(bulletText(raw2).replace(/\*\*/g, "**")));
      continue;
    }

    /* A short bolded or trailing-colon line on its own is a heading in
       practice, whatever the model's markdown said. */
    const stripped = raw2.trim();
    const emphasised = stripped.match(/^\*\*(.{2,70}?)\*\*:?$/);
    const colonLead = !para.length && /^[^\s].{1,70}:$/.test(stripped);
    if (emphasised || colonLead) {
      closePara();
      closeList();
      const text = bare(emphasised ? emphasised[1] : stripped.replace(/:$/, ""));
      flat.push({ t: "h3", id: uniqueId(text), text: inline(text) });
      continue;
    }

    closeList();
    para.push(stripped);
  }
  closePara();
  closeList();
  if (fence) flat.push({ t: "code", lang: fence.lang, code: fence.body.join("\n") });

  return groupCallouts(flat);
}

/** Fold each recognised heading and its body into a single callout block. */
function groupCallouts(flat: ReadingBlock[]): ReadingBlock[] {
  const out: ReadingBlock[] = [];
  let open: Extract<ReadingBlock, { t: "callout" }> | null = null;

  for (const block of flat) {
    const isHeading = block.t === "h2" || block.t === "h3";
    if (isHeading) {
      const heading = plain((block as { text: Inline[] }).text);
      const hit = calloutFor(heading);
      if (hit) {
        open = { t: "callout", kind: hit[0], label: hit[1], blocks: [] };
        out.push(open);
        continue;
      }
      open = null;
      out.push(block);
      continue;
    }
    if (block.t === "rule" && open) { open = null; continue; }
    if (open) open.blocks.push(block);
    else out.push(block);
  }

  // A callout that caught nothing is just a heading that led nowhere.
  return out.filter((b) => b.t !== "callout" || b.blocks.length > 0);
}

/** Headings become the reader's progress markers. */
export function readingOutline(blocks: ReadingBlock[]): Array<{ id: string; label: string }> {
  const out: Array<{ id: string; label: string }> = [];
  for (const b of blocks) {
    if (b.t === "h2" || b.t === "h3") out.push({ id: b.id, label: plain(b.text) });
  }
  return out;
}

/* Headings and terms that name a rubric or a piece of scaffolding rather
   than a concept. None of these would make a useful branch. */
const NOT_A_CONCEPT =
  /^(a |an |the )?(tiny|small|quick|short|simple|brief|full|complete|worked|reproducible|minimal)?\s*(snippet|example|note|summary|recap|aside|caveat|figure|diagram|table|code|walkthrough|exercise|takeaway|takeaways|conclusion|introduction|overview|caveats|pitfall|pitfalls)s?$/i;

/**
 * The sub-concepts a lesson could branch into.
 *
 * Not the lesson's own headings alone: the drill-down prompt asks for a
 * fixed rubric, so a lesson can consist entirely of "Example" and "Key
 * takeaway", which would make useless tree nodes. Three sources are
 * gathered in priority order and merged — whichever the model happened
 * to produce, something usable comes out.
 */
export function deeperCandidates(blocks: ReadingBlock[]): string[] {
  const found: string[] = [];
  const seen = new Set<string>();

  const add = (raw: string) => {
    const label = raw
      .replace(/\s+/g, " ")
      .replace(/^[^\p{L}\p{N}]+/u, "")
      .replace(/[.,;:!?]+$/, "")
      .trim();
    if (label.length < 4 || label.length > 60) return;
    if (NOT_A_CONCEPT.test(label)) return;
    // A whole sentence is an explanation, not a node.
    if (label.split(" ").length > 7) return;
    const key = label.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    found.push(label);
  };

  const walk = (list: ReadingBlock[], inCallout: boolean) => {
    for (const b of list) {
      switch (b.t) {
        case "h2":
        case "h3":
          // A heading the rubric did not absorb already names a concept.
          add(plain(b.text));
          break;
        case "list":
          for (const item of b.items) {
            // List items read "Term — explanation"; the term is the node.
            add(plain(item).split(/[\u2014\u2013:.(]/)[0]);
          }
          break;
        case "p":
          if (!inCallout) break;
          // Inside the mechanism sections, what the prose emphasises is
          // almost always the vocabulary worth expanding.
          for (const tok of b.text) {
            if (tok.t === "strong" || tok.t === "code") add(tok.v);
          }
          break;
        case "callout":
          walk(b.blocks, true);
          break;
        default:
          break;
      }
    }
  };

  // The model's own list wins outright when it wrote one.
  const stated = blocks.find((b) => b.t === "callout" && b.kind === "deeper");
  if (stated && stated.t === "callout") {
    walk(stated.blocks, true);
    if (found.length > 1) return found.slice(0, 5);
  }

  walk(blocks.filter((b) => !(b.t === "callout" && b.kind === "deeper")), false);
  return found.slice(0, 5);
}

/** The article as the reader sees it, minus the machine-readable section. */
export function readingBody(blocks: ReadingBlock[]): ReadingBlock[] {
  return blocks.filter((b) => !(b.t === "callout" && b.kind === "deeper"));
}

/** Clarifying questions come back numbered; the UI wants them one by one. */
export function parseQuestions(raw: string): string[] {
  const out: string[] = [];
  for (const line of (raw ?? "").split(/\r?\n/)) {
    const t = line.trim();
    if (!t) continue;
    if (/^\d+[.)]\s+/.test(t)) out.push(t.replace(/^\d+[.)]\s+/, "").trim());
    else if (isBullet(t)) out.push(bulletText(t).trim());
  }
  return out
    // Rendered as one plain sentence, so the emphasis markers have to go.
    .map((q) => plain(inline(q)).replace(/\s+/g, " ").trim())
    .filter((q) => q.length > 8 && !/^please answer/i.test(q));
}
