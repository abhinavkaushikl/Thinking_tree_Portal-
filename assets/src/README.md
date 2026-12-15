# Regenerating the banner and footer

Generated, not hand-drawn, from the same shape as `agents/graph.py` (topic →
clarify → level → course → modules → drill-down) and the palette in
`frontend/styles/tokens.css` — the cosmic "void" tokens, not an invented one.

```bash
npm install          # fetches the two webfonts into node_modules/@fontsource
python3 make_banner.py ../      # writes ../banner-dark.svg and ../banner-light.svg
python3 make_footer.py ../      # writes ../footer-dark.svg and ../footer-light.svg
```

To change the tree's shape (add a module, rename a node), edit `NODES`-equivalent
constants at the top of `make_banner.py` — `MODULES`, `DRILL_FROM`, `DRILL`,
`DEEPER` — then rerun both scripts (`make_footer.py` imports the same layout).
The growth timeline (`T_TRUNK` … `T_FADE`) and the palette dicts (`DARK` /
`LIGHT`) are in the same file.

Badges in `../badges/` are static SVGs made with `badge-maker`
(`npx badge-maker label message '#hex' > badge.svg`), not shields.io, so they
render with no network access and never go stale or rate-limit.
