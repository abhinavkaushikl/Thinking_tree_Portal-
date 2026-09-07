/**
 * The authentication client.
 *
 * Every auth call in the app goes through here — no component calls fetch for
 * this. Centralising it is what makes "always send the cookie" and "always
 * translate errors the same way" true by construction rather than by everyone
 * remembering.
 *
 * Note what is NOT here: any token handling. The session lives in an HttpOnly
 * cookie the browser attaches automatically and JavaScript cannot read. There
 * is deliberately nothing to store, refresh, or accidentally log.
 */

// The browser intentionally talks to the frontend origin. Next rewrites this
// path to THINK_TREE_API, keeping the HttpOnly session cookie first-party.
const BASE = "/api/auth";

export interface AuthUser {
  id: string;
  email: string;
  name: string | null;
  emailVerified: boolean;
}

export class AuthError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "AuthError";
    this.status = status;
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      // Same-origin through the Next rewrite, so the cookie rides along on its
      // own — stated explicitly anyway, because the day this moves to a
      // separate domain the omission would be a silent logout for everyone.
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new AuthError("Can't reach the server. Check your connection.", 0);
  }

  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    /* 204s and empty bodies are fine; the status check below decides */
  }

  if (!res.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    // The server sends a sentence written for a person. Only fall back to a
    // generic line when it did not — never surface a status code as a message.
    throw new AuthError(
      typeof detail === "string" ? detail : "Something went wrong. Please try again.",
      res.status,
    );
  }
  return data as T;
}

export function googleLoginUrl(): string {
  return `${BASE}/google`;
}

export function register(input: {
  email: string;
  password: string;
  name?: string | null;
}): Promise<{ user: AuthUser }> {
  return call("/register", { method: "POST", body: JSON.stringify(input) });
}

export function login(input: {
  email: string;
  password: string;
}): Promise<{ user: AuthUser }> {
  return call("/login", { method: "POST", body: JSON.stringify(input) });
}

export function logout(): Promise<{ ok: boolean }> {
  return call("/logout", { method: "POST" });
}

/**
 * Who is signed in.
 *
 * Resolves to null for a visitor rather than throwing — the server answers 200
 * with `user: null` for exactly this reason. Being signed out is the normal
 * case on a public page, not an exception.
 */
export async function me(): Promise<AuthUser | null> {
  const res = await call<{ user: AuthUser | null }>("/me", { method: "GET" });
  return res.user ?? null;
}
