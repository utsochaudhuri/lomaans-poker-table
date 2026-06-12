# Lomaan — a poker bot for the Fullhouse Hackathon

> An autonomous No-Limit Texas Hold'em agent that finished **Top 80 of 500+ entries** in the
> Fullhouse 2026 Quant Poker Bot Hackathon, earning a **shortlist invitation to the finals event**.

![Finals shortlist invitation](assets/finals_invite.png)

**▶ Play against it:** [Lomaan's Table](https://utsochaudhuri.github.io/lomaans-poker-table/) — a 6-max
table running the *actual* competition bots in your browser. No installs, no sign-up.

---

## 1. The competition

The **Fullhouse Hackathon** is a quant-style coding competition: every entrant submits a single
Python file, `bot.py`, exposing one function — `decide(game_state)` — which returns the action to
take (`fold` / `check` / `call` / `raise` / `all_in`) given the current state of a poker hand.

The bots then play thousands of hands against each other in a **no-rebuy Sit-and-Go** format:

- Everyone starts each match with **10,000 chips**.
- Tables are 6–9 handed; a match runs **400–800 hands**.
- **If you lose your whole stack, you are eliminated for the rest of that match** — and that
  −10,000 is locked into your score. There is no buying back in.
- Bots are ranked by **chip delta per 100 hands** across all their matches.

Hard constraints (all enforced by the sandbox): **≤ 2 seconds per decision**, no network, no file
writes, no threads, 0.5 CPU, 768 MB RAM, standard library + `eval7`/`numpy` only.

## 2. The result

Out of **500+ entries**, Lomaan finished in the **Top 80** across the two qualifying rounds and
was shortlisted to the in-person finals at UCL East — improving its placement from **rank #43**
in the first qualifier to **rank #38** in the second.

**Qualifier I — rank #43** · 24 matches · 11,816 hands · **+1,690 chip Δ/100 hands** · 54.2% bust:

![Qualifier I leaderboard card — rank #43, +1,690 chip Δ per 100 hands](assets/leaderboard_q1_rank43.png)

**Qualifier II — rank #38** · 35 matches · 13,633 hands · **+283 chip Δ/100 hands** · 71.4% bust:

![Qualifier II leaderboard card — rank #38, +283 chip Δ per 100 hands](assets/leaderboard_q2_rank38.png)

The two rounds ran against different fields, so the headline chip rates aren't directly
comparable round-to-round — what carried across both was the same survive-first core, and a
placement that climbed to **#38**, inside the cut that earned the finals invite.

---

## 3. The core idea, in one sentence

> **In a format where going broke is the worst thing that can happen, the cheapest edge is simply
> not going broke.**

Most of the field tried to out-play opponents with aggression. The data showed that **most bots
beat themselves** — 60–100% of them busted out of the average match. So Lomaan is built the other
way around: **survive first, extract value second.** Let the reckless bots detonate, stay
disciplined, and collect the chips they spill.

Why this matters so much comes straight from the scoring formula (Section 8).

---

## 4. How a decision is made

Every time the engine asks Lomaan to act, it runs the same four-stage pipeline:

```
            game_state
                │
   ┌────────────▼─────────────┐
   │ 1. Update opponent reads │   VPIP, PFR, aggression, fold-to-c-bet,
   │    (live, per opponent)  │   showdown tendencies → archetype
   └────────────┬─────────────┘
   ┌────────────▼─────────────┐
   │ 2. Estimate hand equity  │   Monte-Carlo rollout (eval7), weighted
   │    vs. the live range     │   by who is still in the pot
   └────────────┬─────────────┘
   ┌────────────▼─────────────┐
   │ 3. Apply the policy      │   position-aware preflop ranges +
   │    (equity + reads)       │   equity/read-driven postflop rules
   └────────────┬─────────────┘
   ┌────────────▼─────────────┐
   │ 4. Stack-off discipline  │   hard rules that veto spewing a big
   │    (the safety net)       │   stack with a weak hand
   └────────────┬─────────────┘
                ▼
              action
```

---

## 5. Key features (explained simply, with the maths made explicit)

### 5.1 Hand strength via Monte-Carlo equity

We rarely know exactly what an opponent holds, so instead of trying to, we **simulate**. We deal out
the unknown cards thousands of times and count how often our hand wins.

If we run $N$ simulated showdowns and win $w$ of them, our estimated **equity** (probability of
winning the pot) is:

$$\hat{p} = \frac{w}{N}$$

This is just a sample average, so its uncertainty (standard error) shrinks with more simulations:

$$\text{SE}(\hat{p}) = \sqrt{\frac{\hat{p}\,(1-\hat{p})}{N}}$$

That square-root relationship is the whole reason the bot can be fast **and** accurate: going from
160 to 640 simulations only halves the error, so a small number of rollouts is "good enough" for a
decision. Lomaan uses ~160 rollouts with a hard **140 ms time budget**, giving an equity estimate
accurate to roughly ±4% in a couple of milliseconds. (Bounding this was critical — see Section 9.)

Crucially, the simulation isn't against *random* hands. It is **weighted by each opponent's likely
range** based on how they've been playing (Section 5.3).

### 5.2 Preflop hand ranking

Before any community cards, each of the 169 distinct starting hands has a precomputed all-in equity
(e.g. AA ≈ 0.85, 72-offsuit ≈ 0.38). We convert these to a **percentile** — "this hand is in the
top X% of all hands" — so the strategy can talk in terms of *range width* rather than raw cards:

$$\text{percentile}(h) = \frac{\text{rank of } h \text{ among all 169 hands}}{169}$$

A rule like "open the top 30% from the button" then becomes a single comparison. This table is
**embedded directly in the code** so there is no file I/O at runtime.

### 5.3 Live opponent modelling

For every opponent, the bot tracks the standard poker statistics, each a simple frequency:

| Stat | Meaning | Definition |
|---|---|---|
| **VPIP** | how loose they are | $\dfrac{\text{hands they voluntarily put money in}}{\text{hands dealt}}$ |
| **PFR** | how aggressive preflop | $\dfrac{\text{hands they raised preflop}}{\text{hands dealt}}$ |
| **AF** (Aggression Factor) | bet/raise vs. call tendency | $\dfrac{\text{bets} + \text{raises}}{\text{calls}}$ |
| **Fold-to-c-bet** | do their bets fold to pressure | $\dfrac{\text{folds facing a bet}}{\text{times facing a bet}}$ |

Two refinements make these reads usable quickly and robustly:

- **Bayesian smoothing.** With only a few hands observed, a raw frequency is noisy (one steal out of
  two looks like a "50% stealer"). We blend the observed count with a prior so estimates start
  sensible and sharpen with evidence:

  $$\hat{r} = \frac{\text{observed} + p_0 \cdot k}{\text{trials} + k}$$

  where $p_0$ is the prior rate and $k$ is a "virtual sample size" (how much we trust the prior).

- **Dual-memory (two timescales).** Each stat is tracked with both a **long** memory (decay 0.99,
  the player's baseline) and a **short** memory (decay 0.90, their recent behaviour). If the two
  diverge sharply — a tight player suddenly spewing — the bot flags a **style shift** and leans on
  the recent read. The blended estimate is:

  $$\hat{r} = \alpha\,\hat{r}_{\text{short}} + (1-\alpha)\,\hat{r}_{\text{long}}$$

Each opponent is then bucketed into an **archetype** — Nit, TAG, LAG, Calling Station, Maniac, Fish
— which sets default ranges and bet sizing against them (you bluff a Nit, you value-bet a Station,
you never bluff a Maniac).

### 5.4 The stack-off discipline — the headline feature

This is the rule that actually moved the needle — the single change that most cut our bust rate
in testing. Analysis of our own busted hands showed a single recurring leak: **paying off big
bets / getting all-in with one pair or worse** — weak top pair, ace-high — and running into sets
and two-pair.

So on top of the equity logic sits a hard **made-hand tier** check. We grade our current hand:

| Tier | Hand | Allowed to commit a big stack? |
|---|---|---|
| 3 | two pair or better | yes |
| 2 | strong one pair (overpair / top pair, top kicker) | with care |
| 1 | weak one pair (second pair, weak kicker) | **no** |
| 0 | no pair (ace-high / air) | **no** |

The key insight: **the Monte-Carlo estimate systematically over-rates a hand like ace-high against a
loose range**, because most random hands are weak — but the moment someone fires a big bet, their
range is *not* random. So the tier acts as a **hard floor the equity number cannot override**: a
tier-0 or tier-1 hand simply does not stack off, regardless of what the simulation says. The one
exception is a *proven* over-bluffer (see 5.5), where we relax it.

### 5.5 Read-aware river calling

Facing a bet, the baseline decision is **pot odds** — call if your equity beats the price:

$$\text{call if}\quad \hat{p} \;>\; \frac{\text{amount to call}}{\text{pot} + \text{amount to call}}$$

But a static threshold is exploitable. Lomaan shifts the required equity by a **read discount**
$d$ derived from the bettor's profile:

$$\hat{p} \;>\; \theta_{\text{street}} \;-\; d$$

- Against a **habitual barreler** (bets every street, shows up with air at showdown), $d > 0$:
  we *lower* the bar and call lighter — their bets are mostly bluffs.
- Against a player who only bets when strong (high showdown win-rate), $d < 0$: we *raise* the bar
  and fold more — their aggression is for real.

The required equity also rises with the **fraction of stack at risk** — the more of our stack a call
costs, the surer we need to be — which is the formal version of "don't stack off marginal hands."

### 5.6 Position, sizing, and balance

- **Position-aware ranges:** we open wider from late position (Button 30%) than early (UTG 18%), and
  *widen the steal further* against blinds we've observed folding a lot.
- **Opponent-aware bet sizing:** bet bigger into calling stations (they pay), smaller into maniacs
  (let them bluff into us), polarised on the river.
- **Range balance:** we mix a small fraction of bluffs into value bets, and slow-play a fraction of
  monsters, so that "Lomaan bet" isn't a tell. Against opponents who never fold, these bluffs are
  switched off automatically — there's no point bluffing someone who always calls.

---

## 6. What Lomaan looks like at the table (its own stats)

Qualifier I numbers (rank #43), measured over **11,816 hands across 24 matches**:

| Metric | Value | Read |
|---|---|---|
| Chip Δ / 100 hands | **+1,690** | the ranking metric for the round |
| Total chip Δ | +199,660 | |
| Match win rate | 41.7% | finished a match with a positive stack delta |
| Bust rate | 54.2% | vs a field median of 68% — the edge |
| Fold / Call / Raise | 65.0% / 12.7% / 22.2% | tight-aggressive — folds trash, plays its hands for a raise |
| Aggression Factor | 1.75 | raises ~1.75× as often as it calls — disciplined, not passive |
| Avg / max raise size | 589 / 31,743 | small probes, big stacks only with big hands |
| Decision time | ~2 ms (140 ms hard cap) | never times out |

For context, the **field** it played against was wild: across 200+ opponents the **median
Aggression Factor was ~1.85**, and a large share of bots **busted in 60–100% of their matches**.
Lomaan's edge was being one of the few that *didn't*.

![Distribution of bust rates across the field, with Lomaan well below the median](assets/field_bust_rates.png)

*The field's median bust rate is 68%; 149 of 202 bots lose their whole stack in 60%+ of their
matches. Lomaan (green line) busts only 54% of the time — and that gap is most of the edge.*

---

## 7. Reading the opponents — a research-driven edge

Beyond live reads, a chunk of the work was **offline analysis**: parsing thousands of recorded hand
histories to profile the specific bots in the pool — their aggression, bust rates, and what they
showed down. This is the kind of plot that informed strategy:

- **Aggressive-but-losing** bots (high AF, high bust%): treat their aggression as spew — call lighter,
  never bluff them, let them barrel into a made hand.
- **Passive** bots (AF < 1): their bets mean value — fold to them, but steal and value-bet relentlessly.
- **Disciplined winners** (controlled aggression, low bust%): the genuine threats — play straight.

![Scatter of every opponent: Aggression Factor vs. bust rate, coloured by whether they win or lose](assets/opponent_scatter.png)

*Every bot in the pool by aggression (x) and bust rate (y), green = net-winning, red = net-losing.
Lomaan (★) sits in the winning cluster at a moderate aggression of 1.75 — disciplined, not passive.*

---

## 8. The scoring metric, and why survival is everything

Bots are ranked by **chip delta per 100 hands**:

$$\text{score} = \frac{\text{total chips won or lost}}{\text{hands played}} \times 100$$

This formula is the reason the whole bot is built around *not busting*. Look at what an early bust
does to it. Suppose we bust having played only 50 hands:

$$\text{score} = \frac{-10{,}000}{50} \times 100 = -20{,}000 \text{ per 100 hands}$$

A single early elimination is a catastrophe for the average — it's a huge negative number divided by
a *tiny* denominator. Surviving even a break-even match, by contrast, contributes a number near zero
over hundreds of hands. **The asymmetry is enormous**, and it's exactly why a −10,000 bust is worth
avoiding far more than a few missed thin-value bets are worth chasing.

---

## 9. Engineering notes

- **Hard real-time budget.** Every decision must return in under 2 seconds on a throttled half-CPU.
  The Monte-Carlo equity is wall-clock-bounded to **140 ms**, card objects are precomputed once
  (not rebuilt every simulation), and a weighted opponent hand is sampled in $O(\log n)$. Worst-case
  decision time is a couple of milliseconds — a ~10× safety margin under the limit. *(An earlier
  version of the equity routine occasionally crossed the limit on the slow sandbox; fixing that —
  going from dozens of forfeited "timeout" decisions per match to zero — was the single biggest
  performance jump.)*
- **Self-contained & side-effect free.** The 169-hand equity table is embedded inline; there is no
  file or network access; the module imports cleanly in an isolated environment; the file is
  pure ASCII.
- **Fails safe.** Any unexpected error inside `decide` is caught and falls back to a check/fold, so a
  bug can never crash the bot out of a match.

---

## 10. Honest post-mortem: what Lomaan got wrong

Two leaks survived to the end of the competition:

1. **Top pair, top kicker.** Hands like AQs that flop a strong-looking one pair *feel* great and
   got stacked off into the sets and two-pairs that a value-heavy field continues with. The
   stack-off guard caught the *weak* one-pair hands; the strong ones sailed through it.
2. **Exploits that modified decisions directly.** Several "clever" per-opponent exploit ideas
   looked good in a weak test environment and had to be **rejected** once validated properly —
   a per-opponent river exploit table turned out to be a coin-flip (46% correct) on held-out
   data. The shipped bot contains only what survived honest, out-of-sample testing.

Both leaks turn out to have the same root cause — and the bot that **won** the competition
shows exactly what the fix looks like.

---

## 11. What the winner did differently — and Lomaan v2

The finals winner, *Hyperion* (a GTO-adaptive bot), published its architecture after the event.
Lomaan and Hyperion share most of their DNA — Monte-Carlo equity, Bayesian opponent profiles,
archetype classification, position-aware ranges — but Hyperion made a handful of architectural
choices that solve precisely the problems Lomaan hit:

| Design decision | Hyperion (winner) | Lomaan (top 80) |
|---|---|---|
| How exploits act | Adjust the opponent's **range**; equity shifts naturally; decision thresholds **never change** | Adjusted decision **thresholds** directly from reads |
| Bad-read damage | Bounded — a wrong read only skews an equity estimate a few % | Unbounded — a wrong read can flip a stack-off decision |
| Small samples | Hard **gate**: < 20 observed actions → pure baseline, exploits fade in to full weight at 60+ | Bayesian smoothing only — reads influence play from hand 1 |
| Opponent range | Rebuilt **per hand** from this hand's actions (open / 3-bet / postflop raises narrow the range) | Weighted by aggregate looseness (VPIP) only |
| Big-pot discipline | **Continuous** penalty: required equity grows with risk² , plus SPR-aware commitment | **Binary** tier check (catches weak pairs, misses TPTK) |

The deepest of these is the first one. The principle — *"the exploit layer adjusts what the bot
believes, never what the bot does"* — means a wrong read can never cause a theoretically unsound
action. Lomaan's coin-flip exploit table (post-mortem #2) and its TPTK stack-offs (post-mortem #1)
are both symptoms of violating that principle: reads and raw equity were allowed to push decisions
directly.

**[`bots/lomaan_improved/bot.py`](bots/lomaan_improved/bot.py)** is Lomaan rebuilt on those
principles — same survive-first core, same opponent profiler, same timeout-safe Monte-Carlo, plus:

1. **An exploit bridge** — reads now *re-weight the opponent's sampled range* inside the
   Monte-Carlo simulation instead of moving call/fold thresholds.
2. **Dynamic gating** — below 20 observed actions an opponent's read has zero influence; full
   influence only at 60+.
3. **Per-hand range narrowing** — the current hand's action sequence (preflop open/3-bet, number
   of postflop raises, all-in) narrows the simulated range, with a "passive rock suddenly raising"
   override and a bet-size-vs-their-average signal.
4. **A continuous commitment curve** — required equity rises with the square of the stack
   fraction at risk, and with stack-to-pot ratio, replacing the binary tier veto. This is the
   structural fix for the TPTK leak.

In a local bake-off over **400 matches of 400 hands** against a mixed
postflop-playing field (a tight reg, a min-raiser, a triple-barreler, a
check-raiser and a calling station), v2 scored **+6,194 chip Δ/100h vs v1's
+4,785 — a 29% lift**, with the larger gain coming exactly where the theory
predicts: deeper, postflop pots where there is a range to read. Against a
field of pure pre-flop shovers the two are statistically identical — correctly,
because a bot that only jams has no postflop range to exploit. The improvement
is real where reads matter and harmless where they don't, which is the whole
point of moving the exploit into the range instead of the decision.

You can play both versions side by side at [Lomaan's Table](https://utsochaudhuri.github.io/lomaans-poker-table/)
and feel the difference.

---

## 12. Repository layout

```
├── README.md                  ← you are here
├── assets/                    ← charts + competition screenshots
├── bots/
│   ├── lomaan/bot.py          ← the exact Qualifier II submission (top 80)
│   └── lomaan_improved/bot.py ← Lomaan v2 — post-competition rebuild (Section 11)
├── engine/
│   ├── game.py                ← the competition's NLHE engine (side pots, all-in run-outs)
│   └── tournament.py          ← Swiss pairing / standings reference
└── docs/                      ← "Lomaan's Table" — the playable site (GitHub Pages)
```

## 13. Tech stack

`Python` · `eval7` (hand evaluation) · Monte-Carlo simulation · Bayesian estimation ·
online opponent modelling · offline hand-history analysis · `Pyodide` (the bots run
unmodified, in your browser, via WebAssembly).
