# Think Tree — web

The interface for the Think Tree API. Next.js 14 (App Router), TypeScript,
React Three Fiber for the cosmic environment, and a hand-rolled spring
physics layer for everything that moves.

## Running

From the repo root, with Redis up:

```bash
./run-dev.sh          # API on :8000, web on :3000 — open :3000
```

Or separately:

```bash
uvicorn main:app --port 8000        # in the repo root
cd frontend && npm run dev          # proxies /api/* to :8000
```

`next.config.mjs` rewrites `/api/*` onto the API, so the browser only ever
talks to one origin and there is no CORS to maintain. Point it elsewhere
with `THINK_TREE_API=https://api.example.com npm run dev`.

For separate production deployments, set `THINK_TREE_API` at frontend build
time to the public FastAPI origin. The browser continues to call `/api/*` on
the frontend deployment, whose rewrite reaches the backend while preserving
the first-party HttpOnly session cookie. Configure that frontend origin in the
backend's `ALLOWED_ORIGINS`.

## The three environments

The product is one route with six phases, and the brief's separation
between modes is enforced structurally, not with CSS:

| Phase | Mode | What is mounted |
| --- | --- | --- |
| `discover` | DISCOVER | WebGL: starfield, vortex, particle current, the book |
| `seeding` | DISCOVER | the same, heated — the topic becomes a seed |
| `clarify` | DISCOVER | book withdraws, two questions on top |
| `growing` | DISCOVER | a tree grows while the model writes |
| `explore` | EXPLORE | force-simulated knowledge tree over the starfield |
| `reading` | READ | **the entire WebGL layer is unmounted** |

A long reading session costs nothing in GPU or battery, because there is
nothing running behind it.

## Layout

```
app/
  layout.tsx        fonts (Literata for reading, Archivo for system voice)
  page.tsx          the six phases, and which environment each mounts
components/
  cosmos/           R3F scene — Book, Vortex, Starfield, ParticleField
  tree/             KnowledgeTree (desktop), Journey (narrow screens)
  reader/           the reading surface
  Hero / Clarify / Growth / Cursor
lib/
  api.ts            typed client, mirrors models/schemas.py
  parse.ts          model output → knowledge tree + editorial blocks
  physics.ts        Spring, ticker, pointer field
  treeSim.ts        the tree's force simulation
  store.ts          the journey state machine (zustand)
styles/             tokens, base, discover, tree, reader, cursor
```

## Physics

Nothing here is a keyframe. `lib/physics.ts` provides critically-damped
springs that carry velocity through a retarget, so an interrupted
transition never snaps. They drive the camera, the book's lean, the tree's
viewport, and the cursor.

`lib/treeSim.ts` integrates the tree itself: branches are springs, every
node repels every other, and the repulsion padding is sized for the
*label* each node carries rather than its dot — which is what keeps the
captions from colliding. Dragging a node pins it and lets the springs
propagate; the limb stretches and the neighbours follow.

`ParticleField` integrates ~1900 particles under attraction, tangential
swirl, turbulence, friction, and pointer repulsion scaled by how fast the
hand is moving.

`prefers-reduced-motion` collapses the springs, drops the particle count,
and disables post-processing.

## Content contract

`prompts/templates.py` asks the model for a fixed lesson structure. The
recognised headings ("The core idea", "Think of it this way", "Common
mistake", "Key takeaway", …) become the reader's callout treatments, and
the `## Go deeper` list becomes the branches that **Explore deeper** grafts
onto the tree. That section is parsed out and never rendered as prose.

Every matcher in `lib/parse.ts` is tolerant of drift — markdown emphasis,
heading hashes, non-breaking hyphens — and no model output is ever turned
into HTML: inline formatting is tokenised and rendered as real elements.
