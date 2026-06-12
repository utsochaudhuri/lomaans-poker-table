# Publishing Lomaan's Table

This repo is a portfolio piece **and** a playable website in one. The site
(`docs/`) is a static page — it boots Python in the browser via Pyodide, so
there is **no server to run and nothing to install** for visitors.

## 1. Add your three screenshots

Drop these into `assets/` with these exact names (see `assets/README.txt`):

- `finals_invite.png` — the finals shortlist email
- `leaderboard_q1_rank38.png` — Qualifier I leaderboard card
- `leaderboard_q2_rank43.png` — Qualifier II leaderboard card

The two charts (`field_bust_rates.png`, `opponent_scatter.png`) are already there.

## 2. Create the GitHub repo and push

```bash
cd lomaans-poker-table
git init
git add .
git commit -m "Lomaan: Fullhouse poker bot + playable Lomaan's Table"
git branch -M main
git remote add origin https://github.com/utsochaudhuri/lomaans-poker-table.git
git push -u origin main
```

(Create the empty `lomaans-poker-table` repo on GitHub first, without a README.)

## 3. Turn on GitHub Pages

On GitHub: **Settings → Pages →** under *Build and deployment*, set
**Source = Deploy from a branch**, **Branch = `main`**, **Folder = `/docs`**,
then **Save**.

After ~1 minute the site is live at:

```
https://utsochaudhuri.github.io/lomaans-poker-table/
```

That URL is already wired into the README's "Play against it" link and the
in-page buttons. If you use a different repo name, update those links.

## 4. (Optional) Test locally first

```bash
cd docs
python -m http.server 8765
# open http://127.0.0.1:8765/
```

You must use a local server (not open `index.html` directly) because the page
fetches the Python files — `file://` blocks that.

## How the site works (one paragraph)

`docs/index.html` loads Pyodide from a CDN, writes the real engine
(`docs/py/game.py`), the bots (`docs/py/bots/`), and the match runner
(`docs/py/runner.py`) into Pyodide's in-browser filesystem, and runs them.
`docs/py/eval7.py` is a pure-Python re-implementation of the `eval7` hand
evaluator (the real one is a C extension that can't load in WebAssembly); it
was verified to match the real library exactly on 60,000 randomized hands. The
two Lomaan bots are byte-for-byte the same files as in `bots/` — they really
are the competition code, just resolving `import eval7` to the shim at runtime.

## Repo map

```
README.md                    portfolio write-up (GitHub renders this as the landing page)
DEPLOY.md                    this file
assets/                      charts + your screenshots
bots/lomaan/bot.py           the exact Qualifier II submission
bots/lomaan_improved/bot.py  Lomaan v2 (post-competition rebuild)
engine/                      reference copy of the competition engine
docs/                        the playable site (served by GitHub Pages)
  index.html · style.css · app.js
  audio/check|call|raise|fold.mp3   action sound effects
  py/eval7.py · py/game.py · py/runner.py · py/bots/*
```

> Note: the action sounds may be silent under the bare `python -m http.server`
> dev server (it streams `.mp3` poorly). They work correctly once the site is on
> GitHub Pages (or any real static host). Everything else works locally.
