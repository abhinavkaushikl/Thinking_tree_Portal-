# Thinking_tree_Portal-
This is a portal for deep drill knowledge 

## Authentication deployment

The frontend and FastAPI backend use the existing PostgreSQL-backed,
HttpOnly-cookie session. Local URLs are `http://localhost:3000` for the
frontend and `http://localhost:8000` for the API.

Backend variables are `GROQ_API_KEY`, `ALLOWED_ORIGINS`, `SECURE_COOKIES`,
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, and
`FRONTEND_URL`. `GROQ_API_KEY` is used for both LLM requests and Whisper
transcription; set it in the backend deployment environment. For local
development use the values in `.env.example`. The frontend deployment needs
`THINK_TREE_API` set to the public FastAPI origin so its `/api/*` rewrite can
preserve the first-party HttpOnly session cookie.

`GOOGLE_REDIRECT_URI` must sit on the **same origin as `FRONTEND_URL`**, not on
the backend's own hostname. The browser only ever talks to the frontend origin
through the rewrite, so that is where the OAuth state cookie and the session
cookie are stored; a callback delivered anywhere else arrives without them and
the sign-in fails the state check every time. Leave the variable unset and it is
derived from `FRONTEND_URL`; set it to a foreign origin and the API refuses to
start the flow rather than fail silently. Register the same URI under
*Authorised redirect URIs* for the OAuth client in the Google Cloud console —
the value there, in `GOOGLE_REDIRECT_URI`, and in the token exchange must match
byte for byte.

Apply `db/006_google_auth.sql` after `db/005_auth.sql` before deploying the API.
