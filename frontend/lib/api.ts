/**
 * Typed client for the Think Tree API.
 *
 * Mirrors models/schemas.py exactly. Every call goes through /api/v1, which
 * next.config.mjs rewrites onto the FastAPI service, so there is one origin
 * in the browser and no CORS to maintain.
 */

export type Level = "beginner" | "intermediate" | "pro";

export interface LevelOption {
  value: Level;
  label: string;
  description: string;
}

export interface SessionResponse {
  session_id: string;
  step: string;
  message: string;
}

export interface ClarifyResponse {
  session_id: string;
  step: string;
  topic: string;
  questions: string;
  available_levels: LevelOption[];
}

export interface CourseResponse {
  session_id: string;
  step: string;
  topic: string;
  level: string;
  content: string;
  error: string;
}

/**
 * A term the reader MAY ask about.
 *
 * Carries no definition on purpose. The reading page must stay clean, and the
 * server withholds definitions here so rendering one inline is impossible by
 * construction — not merely discouraged.
 */
export interface TermMarker {
  term_id: string;
  term: string;
  difficulty: "low" | "medium" | "high";
  position: number | null;
  has_explanation: boolean;
  /**
   * Depth of the node this term RESOLVES to — not where it was found.
   *
   * A term inside a deep explanation that already lives on the page comes back
   * as 0. That is the "shallowest home wins" link: clicking it is instant and
   * costs no LLM call, and the panel marks it more faintly so the page quietly
   * says "you have seen this".
   */
  depth: number;
}

export interface TermsResponse {
  generation_id: string | null;
  count: number;
  terms: TermMarker[];
}

export interface TrailStep {
  term_id: string;
  term: string;
  depth: number;
}

export interface ExplainTermResponse {
  term_id: string | null;
  term: string;
  explanation: string;
  cached: boolean;
  depth: number;
  /** True when children would exceed the depth ceiling — no terms are offered. */
  at_ceiling: boolean;
  /** Path from the page down to this term, shallowest first. */
  trail: TrailStep[];
  /** Terms inside THIS explanation — the recursion. */
  terms: TermMarker[];
}

export interface HealthResponse {
  status: string;
  redis: boolean;
  version: string;
}

export interface LearningConceptProgress {
  name: string;
  status: string;
  mastery_score: number;
  last_seen_at: string;
}

export interface LearningSummary {
  recent: LearningConceptProgress[];
  needs_review: LearningConceptProgress[];
  session_count: number;
}

export interface LearningHistoryItem {
  session_id: string;
  title: string | null;
  status: string;
  created_at: string;
  updated_at: string;
  generation_count: number;
}

export interface LearningRecommendation {
  concept: string;
  reason: string;
}

const BASE = "/api/v1";

export class ApiError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const UNREACHABLE = "Can't reach Think Tree. Is the API running?";

/** Generation is still running server-side — the connection gave up, not the
 *  work. Telling the reader to refresh gets them the finished result. */
const STILL_WORKING = "On it — just refresh.";

/** A dropped connection this far into a request means the request was in
 *  flight and outlived its gateway, not that nothing answered. Below it, the
 *  connection never got off the ground and the API really is unreachable. */
const IN_FLIGHT_MS = 5000;

/** Only a gateway sends these — the API itself never does, so they always
 *  mean the request outlived its hop rather than failing on its merits. */
const TIMEOUT_STATUSES = new Set([408, 504, 524]);

/** The API *does* send 502/503 itself, for a real LLM or config failure, and
 *  always with a `detail` explaining it. A 502 with no detail came from a
 *  gateway instead, so only that one is a timeout in disguise. */
const AMBIGUOUS_STATUSES = new Set([502, 503]);

function isStillWorking(status: number, detail: unknown): boolean {
  if (TIMEOUT_STATUSES.has(status)) return true;
  return AMBIGUOUS_STATUSES.has(status) && typeof detail !== "string";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  const startedAt = Date.now();
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch (err) {
    // A caller that cancelled deliberately gets its AbortError back — it is
    // not a failure to report, and the caller is the one that knows that.
    if (init?.signal?.aborted) throw err;
    throw Date.now() - startedAt >= IN_FLIGHT_MS
      ? new ApiError(STILL_WORKING, 504)
      : new ApiError(UNREACHABLE, 0);
  }

  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    /* an empty or non-JSON body is handled by the status check below */
  }

  if (!res.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    if (isStillWorking(res.status, detail)) {
      throw new ApiError(STILL_WORKING, res.status);
    }
    const message =
      typeof detail === "string" ? detail : `Request failed (${res.status})`;
    throw new ApiError(message, res.status);
  }
  return data as T;
}

/**
 * A bare fetch for the endpoints that want neither request()'s JSON headers
 * nor its envelope, but do want the same story when a call outlives its
 * gateway. These are the slow agentic calls, so that story matters most here.
 */
async function fetchOrThrow(
  url: string,
  init: RequestInit,
  fallback: string | ((status: number) => string),
): Promise<Response> {
  let res: Response;
  const startedAt = Date.now();
  try {
    res = await fetch(url, init);
  } catch (err) {
    if (init.signal?.aborted) throw err;
    throw Date.now() - startedAt >= IN_FLIGHT_MS
      ? new ApiError(STILL_WORKING, 504)
      : new ApiError(UNREACHABLE, 0);
  }
  if (!res.ok) {
    const detail = await res
      .json()
      .then((d) => d?.detail)
      .catch(() => null);
    if (isStillWorking(res.status, detail)) {
      throw new ApiError(STILL_WORKING, res.status);
    }
    const message = typeof fallback === "string" ? fallback : fallback(res.status);
    throw new ApiError(detail || message, res.status);
  }
  return res;
}

export const api = {
  health: () => request<HealthResponse>("/health", { method: "GET" }),

  createSession: () => request<SessionResponse>("/sessions", { method: "POST" }),

  /** Step 1 — a raw topic comes back as clarifying questions. */
  submitTopic: (sessionId: string, topic: string) =>
    request<ClarifyResponse>(`/sessions/${sessionId}/topic`, {
      method: "POST",
      body: JSON.stringify({ topic }),
    }),

  /** Step 2 — answers plus a level produce the whole course outline. */
  clarify: (sessionId: string, answers: string, level: Level) =>
    request<CourseResponse>(`/sessions/${sessionId}/clarify`, {
      method: "POST",
      body: JSON.stringify({ answers, level }),
    }),

  /** Step 3+ — expand one branch into full reading material. */
  drillDown: (sessionId: string, section: string) =>
    request<CourseResponse>(`/sessions/${sessionId}/drill-down`, {
      method: "POST",
      body: JSON.stringify({ section }),
    }),

  learningSummary: () => request<LearningSummary>("/learning/summary", { method: "GET" }),

  learningHistory: () =>
    request<LearningHistoryItem[]>("/learning/history", { method: "GET" }),

  learningRecommendations: () =>
    request<LearningRecommendation[]>("/learning/recommendations", { method: "GET" }),
};

/**
 * Terminology markers for the session's current response.
 *
 * Fetched separately from the course, and deliberately allowed to fail: the
 * page has already rendered by the time this resolves, so an error here costs
 * the affordances and nothing else.
 */
export async function fetchTerms(sessionId: string): Promise<TermMarker[]> {
  try {
    const res = await fetch(`${BASE}/sessions/${sessionId}/terms`);
    if (!res.ok) return [];
    const data: TermsResponse = await res.json();
    return data.terms ?? [];
  } catch {
    return [];
  }
}

/**
 * Second agentic call — runs only when the reader asks about a term.
 *
 * Throws on failure so the panel can show a retry; the surrounding reading
 * experience is untouched either way.
 */
export async function explainTerm(
  sessionId: string,
  term: string,
  termId?: string | null,
): Promise<ExplainTermResponse> {
  // termId names exactly WHICH node was clicked. Every marker this API returns
  // carries its own id, so the client always has one — and the same word can
  // legitimately exist at several places in the tree, so resolving by name
  // alone picks an arbitrary node. Sending the id is what makes clicking a
  // nested term open THAT term rather than re-opening the panel you are in.
  const query = termId ? `?term_id=${encodeURIComponent(termId)}` : "";
  const res = await fetchOrThrow(
    `${BASE}/sessions/${sessionId}/terms/${encodeURIComponent(term)}/explain${query}`,
    { method: "POST" },
    "Could not explain this term right now",
  );
  return res.json();
}

export interface TermTreeNode {
  id: string;
  parent_id: string | null;
  /** Pages are the spine; terms hang off the page they were clicked on. */
  kind: "page" | "term";
  label: string;
  depth: number;
  difficulty: "low" | "medium" | "high";
  /** For a term: true once its explanation exists. */
  explored: boolean;
}

export interface TermTreeResponse {
  topic: string;
  count: number;
  nodes: TermTreeNode[];
}

/**
 * The reader's exploration map. Degrades to an empty tree rather than throwing:
 * tree mode showing "nothing yet" is a fine state, an error is not.
 */
export async function fetchTermTree(sessionId: string): Promise<TermTreeResponse> {
  try {
    const res = await fetch(`${BASE}/sessions/${sessionId}/term-tree`);
    if (!res.ok) return { topic: "", count: 0, nodes: [] };
    return await res.json();
  } catch {
    return { topic: "", count: 0, nodes: [] };
  }
}

export interface SessionSummaryResponse {
  topic: string;
  term_count: number;
  summary: string;
}

/**
 * Recap of everything opened this session. Throws so tree mode can offer a
 * retry — unlike the map itself, an empty recap is not a useful fallback.
 */
export async function summarizeSession(
  sessionId: string,
): Promise<SessionSummaryResponse> {
  const res = await fetchOrThrow(
    `/api/v1/sessions/${sessionId}/summary`,
    { method: "POST" },
    "Could not write your recap right now",
  );
  return res.json();
}

/** One choice. `why` is present on every option, right and wrong, so a
 *  selection can be explained without another round trip. */
export interface QuestionOption {
  id: string;
  text: string;
  correct: boolean;
  why: string;
}

export interface Question {
  id: string;
  stem: string;
  options: QuestionOption[];
  explanation: string;
  /** A term from the reader's own tree, or "" when there is nothing to link. */
  revise: string;
}

export interface QuestionnaireResponse {
  topic: string;
  level: string;
  focus: string;
  questions: Question[];
}

/**
 * A paper on what the reader explored.
 *
 * The level is deliberately not a parameter: it comes from the session, set
 * when they chose it at the start. A client that could ask for an easier paper
 * would be letting them grade their own understanding.
 */
export async function buildQuestionnaire(
  sessionId: string,
  focus = "",
): Promise<QuestionnaireResponse> {
  const res = await fetchOrThrow(
    `/api/v1/sessions/${sessionId}/questionnaire`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ focus, count: 10 }),
    },
    "Could not set your questions right now",
  );
  return res.json();
}

/* ------------------------------------------------------------- selector */

/** The four movements the explanation panel lays out. Mirrors ExplanationPayload. */
export interface ExplanationPayload {
  title: string;
  core_idea: string;
  story: string;
  connection: string;
  takeaway: string;
}

export interface ExplainSelectionResponse {
  success: boolean;
  explanation: ExplanationPayload | null;
  error: string | null;
  selected_text: string | null;
}

/**
 * Explain a highlighted passage as a story.
 *
 * Sessionless: a selection is explainable on its own terms, and tying it to a
 * course would break the moment a reader highlights something outside one.
 *
 * `context` is the block the selection sits in. It is what lets the model
 * resolve a "this" or an "it" inside the selection, and the server is explicit
 * that it must never become the subject of the explanation.
 */
export async function explainSelection(
  selectedText: string,
  context: string | null,
  documentId: string | null,
  signal?: AbortSignal,
): Promise<ExplainSelectionResponse> {
  return request<ExplainSelectionResponse>("/explain-selection", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      selected_text: selectedText,
      context,
      document_id: documentId,
    }),
    signal,
  });
}

/* ---------------------------------------------------------------- voice */

export interface TranscribeResponse {
  success: boolean;
  text: string | null;
  error: string | null;
}

/**
 * Speech to text.
 *
 * Runs on the server's own CPU — no key, no cost, no rate limit — so this is
 * a plain multipart upload with no auth to arrange.
 *
 * Deliberately not routed through `request()`: that helper sets a JSON content
 * type, and setting any Content-Type by hand on a FormData body drops the
 * multipart boundary the server needs to parse it.
 */
export async function transcribe(audio: Blob): Promise<TranscribeResponse> {
  const form = new FormData();
  // The extension matters: the decoder infers the container from it, and a
  // webm blob announced as .wav fails to decode.
  const ext = audio.type.includes("mp4") ? "m4a" : audio.type.includes("ogg") ? "ogg" : "webm";
  form.append("audio", audio, `speech.${ext}`);

  const res = await fetchOrThrow(
    `${BASE}/transcribe`,
    { method: "POST", body: form },
    (status) => `Transcription failed (${status})`,
  );
  return res.json();
}
