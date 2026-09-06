"use client";

/**
 * The journey, as one state machine.
 *
 *   discover → seeding → clarify → growing → explore ⇄ reading
 *
 * Phase drives which of the three visual modes is on screen (DISCOVER,
 * EXPLORE, READ), so the cosmic environment can be torn down completely
 * before the reading surface appears.
 */

import { create } from "zustand";
import {
  api,
  ApiError,
  type CourseResponse,
  type Level,
  type LevelOption,
} from "./api";
import {
  buildTree,
  deeperCandidates,
  graftBranch,
  parseCourse,
  parseQuestions,
  parseReading,
  readingBody,
  readingOutline,
  type Course,
  type KnowledgeTree,
  type ReadingBlock,
} from "./parse";

export type Phase =
  | "discover"
  | "seeding"
  | "clarify"
  | "growing"
  | "explore"
  | "reading";

export type ReaderMode = "day" | "kindle";

/**
 * How the explanation panel presents itself.
 *
 * "prose" is the note: one term, set as a page. "bubble" turns the same content
 * into the thread it actually is — every word you clicked to get here, each in
 * its own balloon, so the descent is visible rather than compressed into a
 * breadcrumb. Same data either way; only the shape changes.
 */
export type PanelView = "prose" | "bubble";

export interface Objective {
  id: string;
  label: string;
  /** Sent to the model as the learner's stated goal. */
  intent: string;
}

export const OBJECTIVES: Objective[] = [
  { id: "fundamentals", label: "Understand fundamentals", intent: "I want to understand the fundamentals properly, from first principles." },
  { id: "interview", label: "Prepare for interview", intent: "I am preparing for interviews and need to explain this confidently under questioning." },
  { id: "build", label: "Build something", intent: "I want to build something real with this as soon as possible." },
  { id: "production", label: "Become production-ready", intent: "I need production-grade depth: trade-offs, failure modes, and operating this at scale." },
];

export const GROWTH_STAGES = [
  "Understanding topic",
  "Finding fundamentals",
  "Connecting concepts",
  "Building learning path",
  "Creating deep dives",
] as const;

export interface Lesson {
  nodeId: string;
  title: string;
  blocks: ReadingBlock[];
  outline: Array<{ id: string; label: string }>;
  /** Sub-concepts this lesson can grow into, for "Explore deeper". */
  deeper: string[];
}

interface State {
  phase: Phase;
  error: string | null;
  busy: boolean;

  sessionId: string | null;
  topic: string;
  questions: string[];
  levels: LevelOption[];

  objective: string | null;
  level: Level | null;
  freeText: string;

  course: Course | null;
  tree: KnowledgeTree | null;
  growthStage: number;

  /** The node the camera is focused on, and the one being read. */
  focusId: string | null;
  activeId: string | null;
  lesson: Lesson | null;
  lessons: Record<string, Lesson>;
  /** Nodes the learner has opened at least once. */
  visited: string[];

  readerMode: ReaderMode;
  fontScale: number;
  panelView: PanelView;
}

interface Actions {
  setTopic: (topic: string) => void;
  setObjective: (id: string) => void;
  setLevel: (level: Level) => void;
  setFreeText: (text: string) => void;
  setFocus: (id: string | null) => void;
  setReaderMode: (mode: ReaderMode) => void;
  setPanelView: (view: PanelView) => void;
  adjustFont: (delta: number) => void;
  dismissError: () => void;

  begin: (topic: string) => Promise<void>;
  generate: () => Promise<void>;
  open: (nodeId: string) => Promise<void>;
  deeper: () => Promise<void>;
  toTree: () => void;
  restart: () => void;
}

const initial: State = {
  phase: "discover",
  error: null,
  busy: false,
  sessionId: null,
  topic: "",
  questions: [],
  levels: [],
  objective: null,
  level: null,
  freeText: "",
  course: null,
  tree: null,
  growthStage: 0,
  focusId: null,
  activeId: null,
  lesson: null,
  lessons: {},
  visited: [],
  readerMode: "day",
  fontScale: 1,
  panelView: "prose",
};

/** Stage text advances on a timer while the request is in flight; the
 *  last stage holds rather than looping, so it never looks stuck. */
function runStages(set: (partial: Partial<State>) => void) {
  let stage = 0;
  set({ growthStage: 0 });
  const id = setInterval(() => {
    stage = Math.min(stage + 1, GROWTH_STAGES.length - 1);
    set({ growthStage: stage });
  }, 4200);
  return () => clearInterval(id);
}

function messageFor(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  return "Something went wrong. Try again.";
}

export const useJourney = create<State & Actions>((set, get) => ({
  ...initial,

  setTopic: (topic) => set({ topic }),
  setObjective: (objective) => set({ objective }),
  setLevel: (level) => set({ level }),
  setFreeText: (freeText) => set({ freeText }),
  setFocus: (focusId) => set({ focusId }),
  setReaderMode: (readerMode) => {
    set({ readerMode });
    try {
      localStorage.setItem("thinktree.reader", readerMode);
    } catch {
      /* private browsing — the choice just won't persist */
    }
  },

  setPanelView: (panelView) => {
    set({ panelView });
    try {
      localStorage.setItem("thinktree.panel", panelView);
    } catch {
      /* private mode — the preference just does not survive the session */
    }
  },
  adjustFont: (delta) =>
    set((s) => {
      const fontScale = Math.round(Math.min(1.25, Math.max(0.9, s.fontScale + delta)) * 100) / 100;
      try {
        localStorage.setItem("thinktree.font", String(fontScale));
      } catch {
        /* ignore */
      }
      return { fontScale };
    }),
  dismissError: () => set({ error: null }),

  /* --- topic → seed → clarification ---------------------------------- */

  begin: async (topic) => {
    const trimmed = topic.trim();
    if (!trimmed || get().busy) return;

    set({ busy: true, error: null, topic: trimmed, phase: "seeding" });

    try {
      // A fresh session each time: the API enforces step order, and a new
      // topic is a new journey through it.
      const session = await api.createSession();
      const res = await api.submitTopic(session.session_id, trimmed);

      set({
        sessionId: session.session_id,
        questions: parseQuestions(res.questions),
        levels: res.available_levels,
        phase: "clarify",
        busy: false,
      });
    } catch (err) {
      set({ error: messageFor(err), phase: "discover", busy: false });
    }
  },

  /* --- clarification → the course, and the tree it becomes ------------ */

  generate: async () => {
    const { sessionId, objective, level, freeText, questions, topic, busy } = get();
    if (!sessionId || !level || busy) return;

    const chosen = OBJECTIVES.find((o) => o.id === objective);
    const answers = [
      chosen?.intent ?? "I want a well-rounded understanding.",
      `My level: ${level}.`,
      freeText.trim(),
      questions.length ? `(Answering: ${questions.join(" ")})` : "",
    ]
      .filter(Boolean)
      .join(" ")
      .slice(0, 2000);

    set({ busy: true, error: null, phase: "growing" });
    const stopStages = runStages(set);

    try {
      const res: CourseResponse = await api.clarify(sessionId, answers, level);
      const course = parseCourse(res.content);
      const tree = buildTree(course, topic);

      set({
        course,
        tree,
        focusId: tree.rootId,
        phase: "explore",
        busy: false,
      });
    } catch (err) {
      set({ error: messageFor(err), phase: "clarify", busy: false });
    } finally {
      stopStages();
    }
  },

  /* --- a node → a lesson ---------------------------------------------- */

  open: async (nodeId) => {
    const { sessionId, tree, lessons, busy } = get();
    if (!sessionId || !tree || busy) return;
    const node = tree.nodes[nodeId];
    if (!node) return;

    const cached = lessons[nodeId];
    if (cached) {
      set({
        activeId: nodeId,
        focusId: nodeId,
        lesson: cached,
        phase: "reading",
        visited: get().visited.includes(nodeId) ? get().visited : [...get().visited, nodeId],
      });
      return;
    }

    set({ busy: true, error: null, activeId: nodeId, focusId: nodeId, phase: "growing" });
    const stopStages = runStages(set);

    try {
      const res = await api.drillDown(sessionId, node.query);
      const parsed = parseReading(res.content);
      const blocks = readingBody(parsed);
      const lesson: Lesson = {
        nodeId,
        title: node.label,
        blocks,
        outline: readingOutline(blocks),
        deeper: deeperCandidates(parsed),
      };

      set((s) => ({
        lesson,
        lessons: { ...s.lessons, [nodeId]: lesson },
        visited: s.visited.includes(nodeId) ? s.visited : [...s.visited, nodeId],
        phase: "reading",
        busy: false,
      }));
    } catch (err) {
      set({ error: messageFor(err), phase: "explore", busy: false });
    } finally {
      stopStages();
    }
  },

  /* --- explore deeper: the lesson's own sections become new branches --- */

  deeper: async () => {
    const { tree, lesson, activeId } = get();
    if (!tree || !lesson || !activeId) return;

    const grown = graftBranch(tree, activeId, lesson.deeper);

    set({ tree: grown, phase: "explore", focusId: activeId, lesson: null, activeId: null });
  },

  toTree: () => set({ phase: "explore", lesson: null, activeId: null }),

  restart: () =>
    set({
      ...initial,
      readerMode: get().readerMode,
      fontScale: get().fontScale,
      panelView: get().panelView,
    }),
}));

/** Restores the reader's saved preferences once, on the client. */
export function hydratePreferences() {
  try {
    const mode = localStorage.getItem("thinktree.reader");
    const font = Number(localStorage.getItem("thinktree.font"));
    const view = localStorage.getItem("thinktree.panel");
    useJourney.setState({
      readerMode: mode === "kindle" || mode === "day" ? mode : "day",
      fontScale: Number.isFinite(font) && font >= 0.9 && font <= 1.25 ? font : 1,
      panelView: view === "bubble" ? "bubble" : "prose",
    });
  } catch {
    /* storage unavailable — defaults are fine */
  }
}
