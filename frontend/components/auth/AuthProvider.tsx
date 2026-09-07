"use client";

/**
 * Authentication state.
 *
 * One source of truth for "who is signed in", resolved from the server rather
 * than from anything the client stores. On mount it asks /api/auth/me; the
 * cookie the browser sends is what answers. That is what makes the session
 * survive a refresh without a single credential living in localStorage.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import * as authApi from "@/lib/authClient";
import type { AuthUser } from "@/lib/authClient";

interface AuthState {
  user: AuthUser | null;
  /** True until the first /me resolves. Distinct from "signed out". */
  isLoading: boolean;
  isAuthenticated: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string, name?: string) => Promise<void>;
  signOut: () => Promise<void>;
  refresh: () => Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isLoading, setLoading] = useState(true);
  // Guards the async gap: a provider unmounted mid-request must not setState.
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const found = await authApi.me();
      if (alive.current) setUser(found);
    } catch {
      // A failed /me means "not signed in as far as we can tell". Never throw
      // from here — this runs on every mount, and an unreachable server should
      // render the login screen, not an error boundary.
      if (alive.current) setUser(null);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    void refresh();
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  const signIn = useCallback(async (email: string, password: string) => {
    // Errors propagate on purpose: the form is what knows how to display them,
    // and swallowing them here would leave the user pressing a dead button.
    const { user: signedIn } = await authApi.login({ email, password });
    setUser(signedIn);
  }, []);

  const signUp = useCallback(
    async (email: string, password: string, name?: string) => {
      const { user: created } = await authApi.register({ email, password, name });
      setUser(created);
    },
    [],
  );

  const signOut = useCallback(async () => {
    try {
      await authApi.logout();
    } finally {
      // Cleared even if the request failed. The server may still hold the
      // session, but leaving the UI showing a signed-in state after someone
      // pressed sign out is the worse of the two failures.
      setUser(null);
    }
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      isLoading,
      isAuthenticated: user !== null,
      signIn,
      signUp,
      signOut,
      refresh,
    }),
    [user, isLoading, signIn, signUp, signOut, refresh],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
