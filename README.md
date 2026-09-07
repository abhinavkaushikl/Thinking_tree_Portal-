# Thinking_tree_Portal-
This is a portal for deep drill knowledge 

## Authentication deployment

The frontend and FastAPI backend use the existing PostgreSQL-backed,
HttpOnly-cookie session. Local URLs are `http://localhost:3000` for the
frontend and `http://localhost:8000` for the API.

Backend variables are `ALLOWED_ORIGINS`, `SECURE_COOKIES`, `GOOGLE_CLIENT_ID`,
`GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, and `FRONTEND_URL`. For local
development use the values in `.env.example`. The frontend deployment needs
`THINK_TREE_API` set to the public FastAPI origin so its `/api/*` rewrite can
preserve the first-party HttpOnly session cookie.

Apply `db/006_google_auth.sql` after `db/005_auth.sql` before deploying the API.
