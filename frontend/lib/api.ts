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

export interface HealthResponse {
  status: string;
  redis: boolean;
  version: string;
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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError("Can't reach Think Tree. Is the API running?", 0);
  }

  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    /* an empty or non-JSON body is handled by the status check below */
  }

  if (!res.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    const message =
      typeof detail === "string" ? detail : `Request failed (${res.status})`;
    throw new ApiError(message, res.status);
  }
  return data as T;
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
};
