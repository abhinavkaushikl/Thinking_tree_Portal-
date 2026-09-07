/**
 * Client-side form helpers.
 *
 * All that remains of this file. Authentication itself now lives on the
 * server — see services/auth and lib/authClient. What used to be here (a
 * hardcoded admin/admin comparison and a localStorage flag) has been deleted
 * rather than left disabled: a credential check that runs in the browser is
 * not a weaker lock, it is no lock, and one commented out is one that comes
 * back.
 *
 * These predicates exist only to decide when the submit button lights up.
 * Every rule they express is enforced again on the server, which is the only
 * place enforcement counts.
 */

/** Enough to catch a typo, not so much that it argues with a valid address. */
export function looksLikeEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(value.trim());
}

export type AuthMode = "signin" | "signup";
