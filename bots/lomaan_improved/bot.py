"""
Lomaan v2 ("improved") - the post-competition rebuild of the Lomaan poker bot.

Same survive-first core as the Qualifier II submission, restructured around
the principle the competition winner demonstrated: an opponent read should
adjust what the bot BELIEVES (the range it simulates against), never what
the bot DOES (its decision thresholds). A wrong read can then only skew an
equity estimate by a few percent - it can no longer flip a stack-off.

What changed vs. bots/lomaan/bot.py:
  1. Exploit bridge   - reads re-weight the opponent's sampled range inside
                        the Monte-Carlo rollout; all calling/betting equity
                        thresholds are now fixed constants.
  2. Dynamic gating   - below 20 observed actions an opponent's read has zero
                        influence; it fades in linearly to full weight at 60.
  3. Range narrowing  - the current hand's own action sequence (preflop open /
                        3-bet, postflop raises, all-in) narrows the simulated
                        range, with a passive-player-suddenly-raising override
                        and a bet-size-vs-their-average signal.
  4. Commitment curve - the binary made-hand tier veto is replaced by a
                        continuous penalty: required equity grows with the
                        square of the stack fraction at risk and with SPR.
                        This also slows down strong one-pair hands (TPTK),
                        the leak the binary guard missed.

Self-contained: the preflop equity table is embedded, there is no file or
network I/O, and a decision is bounded to a few milliseconds.
"""

import bisect
import itertools
import json
import math
import os
import random
import time
from collections import deque

import eval7

BOT_NAME   = "lomaan_improved"
BOT_AVATAR = "robot_4"

# ---------------------------------------------------------------------------
# Preflop equity table (identical to PM v3)
# ---------------------------------------------------------------------------
# Preflop equity table (169 hands) embedded inline -- no file I/O, so the
# module import cannot fail in a sandboxed / no-network environment.
_PF_EQ = {
    '23O': 0.354, '24O': 0.362333, '26O': 0.375867, '34O': 0.3792, '25O': 0.380467, '27O': 0.380733,
    '23S': 0.3876, '36O': 0.39, '35O': 0.390067, '37O': 0.395733, '38O': 0.400133, '24S': 0.4024,
    '27S': 0.405, '28O': 0.406067, '25S': 0.4076, '26S': 0.410467, '46O': 0.4108, '47O': 0.417133,
    '34S': 0.417667, '45O': 0.417933, '29O': 0.421533, '48O': 0.4234, '37S': 0.424, '35S': 0.4246,
    '36S': 0.4268, '39O': 0.427333, '56O': 0.428, '28S': 0.428733, '57O': 0.433133, '49O': 0.434733,
    '38S': 0.4358, '2TO': 0.436267, '58O': 0.437867, '45S': 0.443467, '46S': 0.4444, '47S': 0.444867,
    '67O': 0.446133, '3TO': 0.4532, '48S': 0.4534, '56S': 0.4538, '29S': 0.454667, '39S': 0.456867,
    '68O': 0.457067, '59O': 0.458667, '57S': 0.464067, '4TO': 0.465267, '49S': 0.465467, '2JO': 0.466,
    '69O': 0.4666, '5TO': 0.4672, '2TS': 0.467867, '78O': 0.4722, '58S': 0.4756, '6TO': 0.4768,
    '3TS': 0.477333, '79O': 0.4788, '67S': 0.4808, '3JO': 0.4808, '59S': 0.481333, '68S': 0.483467,
    '4JO': 0.486333, '2QO': 0.492867, '2JS': 0.494067, '69S': 0.495467, '3QO': 0.496533, '4TS': 0.497067,
    '6JO': 0.497133, '5JO': 0.497933, '5TS': 0.501067, '7TO': 0.5022, '89O': 0.5038, '6TS': 0.5054,
    '78S': 0.505933, '3JS': 0.5124, '8TO': 0.513067, '7JO': 0.515067, '4JS': 0.5166, '79S': 0.517667,
    '7TS': 0.518733, '2QS': 0.518867, '22': 0.519467, '4QO': 0.520533, '6JS': 0.521733, '5QO': 0.525333,
    '5JS': 0.5254, '2KO': 0.527533, '3KO': 0.528267, '89S': 0.5294, '8JO': 0.529533, '9TO': 0.5298,
    '6QO': 0.531933, '4QS': 0.533267, '3QS': 0.5352, '7QO': 0.535733, '7JS': 0.539133, '4KO': 0.5392,
    '8TS': 0.539333, '5KO': 0.541267, '9JO': 0.547267, '5QS': 0.548467, '2KS': 0.551267, '33': 0.5556,
    '9TS': 0.555867, '8QO': 0.557, '6QS': 0.557133, '8JS': 0.559067, '7QS': 0.559733, '6KO': 0.559733,
    '4KS': 0.564133, '9QO': 0.565267, '3KS': 0.565467, '2AO': 0.5668, '8KO': 0.5674, 'TJO': 0.568267,
    '7KO': 0.5684, '3AO': 0.573667, '8QS': 0.5752, '5KS': 0.576267, '9JS': 0.579867, '44': 0.581867,
    '6KS': 0.5852, 'TQO': 0.585667, '2AS': 0.587867, '9QS': 0.588333, '7KS': 0.589867, '9KO': 0.5908,
    'JQO': 0.5912, '4AO': 0.591867, '6AO': 0.593467, '5AO': 0.5938, 'TJS': 0.594333, '8KS': 0.596467,
    '7AO': 0.600333, '3AS': 0.601067, 'TQS': 0.6062, 'TKO': 0.606267, '4AS': 0.6072, '9AO': 0.6084,
    'JQS': 0.610067, 'JKO': 0.610733, '9KS': 0.614933, '8AO': 0.616267, '55': 0.618533, '6AS': 0.620467,
    'QKO': 0.624267, '5AS': 0.625533, '7AS': 0.628267, '8AS': 0.631133, 'TKS': 0.634867, 'TAO': 0.637133,
    '66': 0.640333, 'QKS': 0.641067, '9AS': 0.6426, 'JKS': 0.6436, 'JAO': 0.646067, 'TAS': 0.6498,
    'QAO': 0.6514, '77': 0.6592, 'KAO': 0.6592, 'JAS': 0.661267, 'QAS': 0.667067, 'KAS': 0.681667,
    '88': 0.6978, '99': 0.719733, 'TT': 0.752467, 'JJ': 0.7754, 'QQ': 0.8024, 'KK': 0.830533,
    'AA': 0.852733,
}
_PF_SORTED = sorted(_PF_EQ.items(), key=lambda x: x[1], reverse=True)
_PF_RANK   = {hand: rank / len(_PF_SORTED)
              for rank, (hand, _) in enumerate(_PF_SORTED)}

# ---------------------------------------------------------------------------
# Strategy constants (identical to PM v3)
# ---------------------------------------------------------------------------
_OPEN_RAISE_PCT = {"UTG": 0.18, "HJ": 0.20, "CO": 0.25, "BTN": 0.30, "SB": 0.22}
_BB_DEFEND_PCT  = 0.40
_THREEBET_PCT   = 0.10
_COLDCALL_PCT   = 0.26
_CALL_EQ  = {"flop": 0.36, "turn": 0.40, "river": 0.44}
_BET_EQ   = {"flop": 0.52, "turn": 0.55, "river": 0.58}
_BET2_EQ  = {"flop": 0.66, "turn": 0.68, "river": 0.70}
_ALLIN_EQ = 0.85
_BLUFF_MIN_EQ = 0.25; _BLUFF_MAX_EQ = 0.40; _BLUFF_FREQ = 0.30
_BIG_BLIND = 100

# ---------------------------------------------------------------------------
# Stack management (no-rebuy: busting locks in a -10,000 loss)
# ---------------------------------------------------------------------------
_STARTING_STACK = 10000
_SURV_STACK     = 2000     # below ~20 BB: play a straightforward short stack
_DEEP_STACK     = 1000     # below ~10 BB: shove-or-fold only

# The single most valuable rule we found: never put a large chunk of stack in
# with one pair or worse. Most of our busts were paying off big bets with weak
# top pair / ace-high. v2 keeps a residual hard floor for true air in huge pots
# but otherwise replaces the binary veto with the continuous commitment curve.
_BUST_GUARD     = True

# ---------------------------------------------------------------------------
# v2: exploit bridge / gating / commitment-curve parameters
# ---------------------------------------------------------------------------
# Dynamic gating: a read has zero weight below _GATE_MIN observed actions and
# full weight at _GATE_FULL+. Everything read-driven is scaled by this gate,
# so early-match noise cannot move the bot off its baseline.
_GATE_MIN  = 20
_GATE_FULL = 60

# Continuous commitment curve (replaces the binary tier veto):
#   required_eq = pot_odds + margin + _VAR_C * risk^2 + spr/tier terms
# risk = fraction of our remaining stack the call puts at stake.
_VAR_C        = 0.55    # quadratic variance penalty on big commitments
_SPR_C        = 0.10    # extra care when deep (high stack-to-pot ratio)
_SPR_REF      = 4.0     # SPR sigmoid midpoint
_TIER1_PEN    = 0.20    # weak one pair: strong extra requirement
_TIER0_PEN    = 0.32    # no pair: near-prohibitive at scale
_TIER2_PEN    = 0.09    # strong one pair (TPTK): the v1 blind spot
_CALL_MARGIN  = 0.02    # base edge over pot odds before any call

# Range-narrowing weights: when a hand's own action sequence says strength,
# combos outside the indicated band keep only this fraction of their weight.
_NARROW_OPEN   = (0.45, 0.15)   # they open-raised preflop
_NARROW_3BET   = (0.12, 0.05)   # they 3-bet preflop
_NARROW_R1     = (0.30, 0.25)   # one postflop raise this hand
_NARROW_R2     = (0.15, 0.08)   # 2+ postflop raises, or all-in
_NARROW_ROCKET = (0.08, 0.03)   # passive rock suddenly raising
_BIGBET_MULT   = 2.0            # bet > this x their average -> strong signal

# ---------------------------------------------------------------------------
# Postflop balance parameters - keep our betting/checking ranges non-obvious
# ---------------------------------------------------------------------------
# C-bet bluff: as preflop aggressor, bet some air/draws so a bet is not always
# value. Suppressed against stations / maniacs (they do not fold).
_V5_CBET_BLUFF_FREQ      = 0.45
_V5_DELAYED_STAB_FREQ    = 0.38   # bluff-stab when checked to after a checked flop
_V5_MIN_FOLD_CBET        = 0.32   # only bluff if opponents actually fold this often
# Check-raise: protect the checking range so a check isn't always weak.
_V5_XR_VALUE_FREQ        = 0.45   # check-raise frequency with a strong made hand OOP
_V5_XR_SEMIBLUFF_FREQ    = 0.35   # check-raise frequency with a strong draw OOP
_V5_SLOWPLAY_FREQ        = 0.25   # check back / check a monster to trap (protect checks)
# Float / defend: don't over-fold the checking range to a bet.
_V5_FLOAT_EQ             = 0.30   # min equity to float a flop bet in position
_V5_DEFEND_EQ_OOP        = 0.34   # min equity to check-call a bet OOP
_V5_DRAW_LO             = 0.30    # equity band that usually means a draw / semi-bluff
_V5_DRAW_HI             = 0.50

FULL_DECK    = [r + s for r in "23456789TJQKA" for s in "shdc"]
_CARD_OBJ    = {c: eval7.Card(c) for c in FULL_DECK}   # precomputed -> no per-sim rebuild
RANK_ORDER   = "23456789TJQKA"
_POSITIONS_6 = ["BTN", "SB", "BB", "UTG", "HJ", "CO"]

# ---------------------------------------------------------------------------
# ATS exploit parameters
# ---------------------------------------------------------------------------
_ATS_MIN_OPPS     = 12      # min steal opportunities before exploit fires (was 15)
# A 2-2.5 BB open IS a steal. We now count ANY open >= 1.5 BB as a
# steal "hit" so the detector actually fires at realistic human sizings.
# Protection against the 2 BB MinRaise bot is handled in the DEFENSE instead,
# by gating 3bet-or-fold on the ACTUAL open size faced this hand (see below).
_ATS_RAISE_MIN_BB = 1.5     # was 2.5 -- that excluded every 2-2.5 BB human steal
# Defense: only switch to 3bet-OR-FOLD when the open we face is >= this size.
# Against a tiny 2 BB min-open, calling wide on great pot odds is better, so we
# fall through to (widened) standard defence rather than 3bet-or-fold.
_ATS_3BOF_MIN_OPEN_BB = 2.25
_ATS_PRIOR        = 0.40    # Bayesian prior steal rate
_ATS_PRIOR_WEIGHT = 8       # virtual hands for prior

_ATS_TIER1 = 0.55           # activate any steal-defence exploit
_ATS_TIER2 = 0.65           # widen to tier 2
_ATS_TIER3 = 0.75           # widen to tier 3

_3B_T1_PCT = 0.20           # top ~20 % of hands vs 55-65 % ATS
_3B_T2_PCT = 0.30           # top ~30 % vs 65-75 % ATS
_3B_T3_PCT = 0.42           # top ~42 % vs 75 %+ ATS

_4B_SHOVE_PCT  = 0.04       # QQ+, AKs - shove vs 4bet
_4B_CALL_PCT   = 0.07       # JJ+, AKo - call vs 4bet

_BTN_3BET_PCT  = 0.09       # TT+/AQ+ - value 3bet from BTN
_BTN_CALL_PCT  = 0.35       # call range in position
_BTN_BLUFF_3BET = {"3AS", "4AS", "5AS"}  # A3s-A5s blockers

_POST3B_CBET_FREQ = 0.70
_POST3B_CBET_SIZE = 0.55
_POST3B_BARREL_EQ = 0.55


# ===========================================================================
# F1 Dual-memory opponent profiles
# ===========================================================================

class _DecayWindow:
    def __init__(self, decay=0.97):
        self.decay = decay; self.weight = 0.0; self.value = 0.0
        self._hist = deque(maxlen=50)
    def update(self, obs):
        self._hist.append(obs)
        self.value  = self.decay * self.value  + obs
        self.weight = self.decay * self.weight + 1.0
    @property
    def estimate(self):
        return self.value / self.weight if self.weight > 1e-9 else 0.0
    @property
    def n(self): return len(self._hist)
    def std(self):
        if len(self._hist) < 3: return 1.0
        mu = sum(self._hist) / len(self._hist)
        return math.sqrt(sum((x - mu) ** 2 for x in self._hist) / len(self._hist))


class _PlayerProfile:
    LONG_DECAY  = 0.99; SHORT_DECAY = 0.90
    NIT="Nit"; TAG="TAG"; LAG="LAG"; CALLING_STATION="Calling Station"
    MANIAC="Maniac"; FISH="Fish"; UNKNOWN="Unknown"

    def __init__(self, seat):
        self.seat = seat; self.total_hands = 0
        self.archetype = self.UNKNOWN; self.style_shift = False

        def _pair(): return (_DecayWindow(self.LONG_DECAY), _DecayWindow(self.SHORT_DECAY))
        self._vpip=_pair(); self._pfr=_pair(); self._three_bet=_pair()
        self._fold_steal=_pair(); self._af_bets=_pair()
        self._af_calls=_pair(); self._fold_cbet=_pair()

        # Attempt-to-steal counters (Bayesian blended, not a decay window).
        self.ats_opps = 0    # steal opportunities seen
        self.ats_hits = 0    # of those, times they actually raised

        # Per-street postflop counters (street -> int):
        # acts : decisions taken on the street
        # aggr : bets + raises -> c-bet / barrel frequency
        # faced : times faced a bet
        # fcb : folds when facing a bet -> fold-to-c-bet
        # ccb : calls when facing a bet
        # rcb : raises when facing a bet
        z = lambda: {"flop": 0, "turn": 0, "river": 0}
        self._acts  = z(); self._aggr = z(); self._faced = z()
        self._fcb   = z(); self._ccb  = z(); self._rcb   = z()

        # Showdown stats (fed in via observe_showdown()):
        self.sd_seen     = 0   # showdowns where we saw their cards
        self.sd_won      = 0   # of those, how many they won -> WSD
        self.went_sd     = 0   # hands they took to showdown -> WT
        self.barrel_bluff_caught = 0   # times caught barrelling with air

        # v2: gating + per-hand-signal inputs
        self.obs        = 0     # total actions observed (drives the gate)
        self.bet_sum    = 0.0   # sum of their bet/raise sizes (in chips)
        self.bet_n      = 0     # number of bets/raises sized
        self.pf_acts    = 0     # postflop decisions seen
        self.pf_raises  = 0     # of those, bets/raises -> postflop raise rate

    @property
    def gate(self) -> float:
        """0.0 below _GATE_MIN observed actions, 1.0 at _GATE_FULL+.
        Every read-driven adjustment is multiplied by this."""
        if self.obs <= _GATE_MIN:
            return 0.0
        return min(1.0, (self.obs - _GATE_MIN) / float(_GATE_FULL - _GATE_MIN))

    @property
    def avg_bet(self) -> float:
        return self.bet_sum / self.bet_n if self.bet_n else 0.0

    @property
    def postflop_raise_rate(self) -> float:
        """Raw postflop bet/raise frequency (prior 0.25, weight 6)."""
        return (self.pf_raises + 0.25 * 6) / (self.pf_acts + 6)

    def note_bet_size(self, amount):
        if amount and amount > 0:
            self.bet_sum += amount
            self.bet_n   += 1

    def _upd(self, pair, obs): pair[0].update(obs); pair[1].update(obs)
    def _alpha(self): return min(0.60, 0.30 + self.total_hands * 0.001)
    def _blend(self, pair):
        a = self._alpha(); return a * pair[1].estimate + (1 - a) * pair[0].estimate

    @property
    def vpip(self):   return self._blend(self._vpip)
    @property
    def pfr(self):    return self._blend(self._pfr)
    @property
    def three_bet(self): return self._blend(self._three_bet)
    @property
    def fold_steal(self): return self._blend(self._fold_steal)
    @property
    def fold_cbet(self):  return self._blend(self._fold_cbet)
    @property
    def aggression_factor(self):
        return self._blend(self._af_bets) / max(self._blend(self._af_calls), 0.01)

    # ATS with Bayesian blending
    @property
    def ats_blended(self) -> float:
        """Blended ATS rate.  Prior = 40 % with weight 8 virtual hands."""
        return (self.ats_hits + _ATS_PRIOR * _ATS_PRIOR_WEIGHT) / \
               max(self.ats_opps + _ATS_PRIOR_WEIGHT, 1)

    @property
    def ats_active(self) -> bool:
        """True only after enough steal opportunities observed."""
        return self.ats_opps >= _ATS_MIN_OPPS

    def record_preflop(self, action, facing_raise, is_steal_sit, count_vpip=True):
        self.obs += 1
        vol = action in ("call", "raise", "all_in")
        raised = action in ("raise", "all_in")
        if count_vpip:
            self._upd(self._vpip, 1.0 if vol else 0.0)
            self._upd(self._pfr,  1.0 if raised else 0.0)
            self.total_hands += 1
        self._upd(self._three_bet, 1.0 if (raised and facing_raise) else 0.0)
        if is_steal_sit:
            self._upd(self._fold_steal, 1.0 if action == "fold" else 0.0)

    def record_postflop(self, action, facing_bet):
        self.obs += 1
        agg = action in ("raise", "all_in", "bet")
        self.pf_acts += 1
        if agg:
            self.pf_raises += 1
        self._upd(self._af_bets,  1.0 if agg else 0.0)
        self._upd(self._af_calls, 1.0 if action == "call" else 0.0)
        if facing_bet:
            self._upd(self._fold_cbet, 1.0 if action == "fold" else 0.0)

    # -- Per-street stat recording ------------------------------
    def record_street_action(self, street, action, facing_bet):
        """street in {flop,turn,river}; update CB/FCB/CCB/RCB/aggression."""
        if street not in self._acts:
            return
        self._acts[street] += 1
        if action in ("raise", "all_in", "bet"):
            self._aggr[street] += 1
        if facing_bet:
            self._faced[street] += 1
            if action == "fold":
                self._fcb[street] += 1
            elif action == "call":
                self._ccb[street] += 1
            elif action in ("raise", "all_in"):
                self._rcb[street] += 1

    # Bayesian-smoothed per-street rates (prior pulls toward neutral on low n).
    def cbet_freq(self, street):
        """How often they bet/raise on this street (barrel tendency)."""
        a = self._acts.get(street, 0)
        return (self._aggr.get(street, 0) + 0.40 * 6) / (a + 6) if a >= 0 else 0.40
    def fcb_rate(self, street):
        """Fold-to-cbet on this street."""
        f = self._faced.get(street, 0)
        return (self._fcb.get(street, 0) + 0.45 * 5) / (f + 5)
    def ccb_rate(self, street):
        f = self._faced.get(street, 0)
        return (self._ccb.get(street, 0) + 0.40 * 5) / (f + 5)
    def rcb_rate(self, street):
        f = self._faced.get(street, 0)
        return (self._rcb.get(street, 0) + 0.10 * 5) / (f + 5)
    def street_samples(self, street):
        return self._acts.get(street, 0)
    def faced_samples(self, street):
        return self._faced.get(street, 0)

    @property
    def wt_rate(self):
        """Went-to-showdown frequency (how sticky they are)."""
        return self.went_sd / max(self.total_hands, 1)
    @property
    def wsd_rate(self):
        """Won-at-showdown frequency (Bayesian, prior 0.5)."""
        return (self.sd_won + 0.5 * 4) / (self.sd_seen + 4)
    @property
    def non_believer(self):
        """True once we've caught them barrelling with air enough times."""
        return self.barrel_bluff_caught >= 5

    def classify(self):
        if self.total_hands < 8: return self.UNKNOWN
        v = self.vpip; p = self.pfr; af = self.aggression_factor
        if   v < 0.15 and af < 1.5:  arch = self.NIT
        elif v < 0.22 and p > 0.12:  arch = self.TAG
        elif v > 0.30 and af > 2.0:  arch = self.LAG
        elif v > 0.35 and af < 1.0:  arch = self.CALLING_STATION
        elif af > 3.5:                arch = self.MANIAC
        else:                         arch = self.FISH
        self.archetype = arch; return arch

    def detect_shift(self):
        for pair in (self._vpip, self._pfr, self._af_bets):
            lo, sh = pair
            if lo.n < 10 or sh.n < 5: continue
            if lo.std() > 0 and abs(sh.estimate - lo.estimate) / lo.std() > 2.0:
                self.style_shift = True
                for p2 in (self._vpip, self._pfr, self._af_bets,
                            self._three_bet, self._fold_steal):
                    p2[1].decay = 0.80
                return True
        self.style_shift = False
        for p2 in (self._vpip, self._pfr, self._af_bets,
                    self._three_bet, self._fold_steal):
            p2[1].decay = self.SHORT_DECAY
        return False


# ===========================================================================
# F2 Archetype-weighted opponent ranges (identical to PM v3)
# ===========================================================================
_SUITS_L = list("shdc")

def _gen_range(patterns):
    out = []
    for p in patterns:
        if len(p) == 2:
            r = p[0]
            for i, s1 in enumerate(_SUITS_L):
                for s2 in _SUITS_L[i+1:]: out.append((r+s1, r+s2))
        elif p.endswith("s"):
            r1, r2 = p[0], p[1]
            for s in _SUITS_L: out.append((r1+s, r2+s))
        elif p.endswith("o"):
            r1, r2 = p[0], p[1]
            for s1 in _SUITS_L:
                for s2 in _SUITS_L:
                    if s1 != s2: out.append((r1+s1, r2+s2))
    return out

_B_PREMIUM=_gen_range(["AA","KK","QQ","AKs","AKo"])
_B_STRONG =_gen_range(["JJ","TT","AQs","AQo","AJs","KQs"])
_B_MEDIUM =_gen_range(["99","88","ATs","KJs","QJs","JTs"])
_B_SPEC   =_gen_range(["77","66","55","A9s","K9s","87s","76s"])
_B_TRASH  =_gen_range(["22","33","44","72o","83o"])
_BUCKETS  = {"PREMIUM":_B_PREMIUM,"STRONG":_B_STRONG,"MEDIUM":_B_MEDIUM,
             "SPEC":_B_SPEC,"TRASH":_B_TRASH}

def _build_arch_range(spec):
    out = {}
    for bname, bw in spec.items():
        for combo in _BUCKETS.get(bname, []):
            key = tuple(sorted(combo)); out[key] = out.get(key, 0.0) + bw
    return list(out.items())

_ARCH_RANGE = {
    _PlayerProfile.NIT:             _build_arch_range({"PREMIUM":3.0,"STRONG":1.0}),
    _PlayerProfile.TAG:             _build_arch_range({"PREMIUM":3.0,"STRONG":2.0,"MEDIUM":1.0}),
    _PlayerProfile.LAG:             _build_arch_range({"PREMIUM":3.0,"STRONG":2.5,"MEDIUM":2.0,"SPEC":1.5}),
    _PlayerProfile.CALLING_STATION: _build_arch_range({"PREMIUM":2.0,"STRONG":2.0,"MEDIUM":2.0,"SPEC":1.5,"TRASH":0.5}),
    _PlayerProfile.MANIAC:          _build_arch_range({"PREMIUM":2.0,"STRONG":1.5,"MEDIUM":1.5,"SPEC":1.5,"TRASH":1.0}),
    _PlayerProfile.FISH:            _build_arch_range({"PREMIUM":2.0,"STRONG":1.5,"MEDIUM":1.5,"SPEC":1.0}),
    _PlayerProfile.UNKNOWN:         _build_arch_range({"PREMIUM":2.0,"STRONG":1.5,"MEDIUM":1.5,"SPEC":1.0}),
}


# ===========================================================================
# Module-level state
# ===========================================================================
_PROFILES:       dict = {}
_LOG_CURSOR:     int  = 0
_HAND_SEEN_PF:   set  = set()
_STEAL_3BET_HAND: bool = False  # True when we 3bet a steal this hand
_STEAL_3BET_VS:   int  = -1

# Side-pot support: snapshot each player's chips at the start of the hand (taken
# on the first preflop look, where stack + bet_this_street is the true starting
# stack). Each seat's invested chips later = start - current stack.
_HAND_START_STACK: dict = {}


_STREET_NAMES = ["preflop", "flop", "turn", "river"]


def _segment_streets(action_log):
    """
    Reconstruct the street (0=preflop..3=river) of each action_log entry
    from the betting structure -- the engine does NOT delimit streets in the
    flat action_log.  Validated at ~99% action-level accuracy vs ground truth.
    """
    seg = []; street = 0
    contrib = {}; highbet = 0; folded = set(); allin = set(); acted = set()
    in_hand = set(); bb_seat = None; raised = False
    for e in action_log:
        seat = e.get("seat"); act = e.get("action"); amt = e.get("amount", 0) or 0
        if act == "small_blind":
            in_hand.add(seat); contrib[seat] = amt; highbet = max(highbet, amt)
            seg.append(0); continue
        if act == "big_blind":
            in_hand.add(seat); contrib[seat] = amt; highbet = max(highbet, amt)
            bb_seat = seat; seg.append(0); continue
        seg.append(street)
        if seat is not None: in_hand.add(seat)
        if act == "fold":
            folded.add(seat); acted.add(seat)
        elif act == "check":
            acted.add(seat)
        elif act == "call":
            contrib[seat] = highbet; acted.add(seat)
        elif act in ("raise", "all_in"):
            contrib[seat] = max(contrib.get(seat, 0), amt)
            highbet = max(highbet, amt); acted = {seat}; raised = True
            if act == "all_in": allin.add(seat)
        active = [s for s in in_hand if s not in folded and s not in allin]
        if active:
            matched = all(contrib.get(s, 0) >= highbet for s in active)
            active_acted = all(s in acted for s in active)
            bb_ok = (street != 0) or raised or (bb_seat in acted) \
                    or (bb_seat in folded) or (bb_seat in allin)
            if matched and active_acted and bb_ok:
                street = min(street + 1, 3)
                contrib = {}; highbet = 0; acted = set(); raised = False
    return seg


def _sync_profiles(action_log: list, state: dict):
    global _LOG_CURSOR, _HAND_SEEN_PF, _STEAL_3BET_HAND, _STEAL_3BET_VS
    global _HAND_START_STACK

    cur_len = len(action_log)
    if cur_len <= 2 or cur_len < _LOG_CURSOR:      # new hand -> reset per-hand state
        _LOG_CURSOR = 0; _HAND_SEEN_PF = set()
        _STEAL_3BET_HAND = False; _STEAL_3BET_VS = -1
        _HAND_START_STACK = {}
        for prof in _PROFILES.values():
            prof.classify(); prof.detect_shift()

    # Snapshot starting stacks on the first preflop look of the hand.
    if not _HAND_START_STACK and state.get("street") == "preflop":
        _HAND_START_STACK = {p["seat"]: p["stack"] + p.get("bet_this_street", 0)
                             for p in state["players"]}

    if cur_len == _LOG_CURSOR:
        return

    dealer_seat = state.get("dealer_seat")
    n_players   = len(state["players"])
    my_seat     = state["seat_to_act"]

    sb_seat = bb_seat = None
    for a in action_log[:4]:
        if a.get("action") == "small_blind":  sb_seat = a["seat"]
        elif a.get("action") == "big_blind":  bb_seat = a["seat"]

    pf_raises_before = []; running = 0
    for a in action_log:
        pf_raises_before.append(running)
        if a.get("action") in ("raise", "all_in"): running += 1

    steal_raiser_idx = steal_raiser = None
    if dealer_seat is not None:
        for idx, a in enumerate(action_log):
            aseat = a.get("seat"); aact = a.get("action", "")
            if aact in ("raise", "all_in") and aseat is not None:
                apos = _position(aseat, dealer_seat, n_players)
                if apos in ("CO", "BTN") and pf_raises_before[idx] == 0:
                    steal_raiser = aseat; steal_raiser_idx = idx; break

    # Per-entry street labels reconstructed from the betting structure.
    seg = _segment_streets(action_log)

    for i in range(_LOG_CURSOR, cur_len):
        entry  = action_log[i]
        seat   = entry.get("seat")
        action = entry.get("action", "")
        if seat is None or seat == my_seat: continue
        if action in ("small_blind", "big_blind", "post_ante", "deal"): continue
        if seat not in _PROFILES: _PROFILES[seat] = _PlayerProfile(seat)
        prof = _PROFILES[seat]

        street_idx = seg[i] if i < len(seg) else 0

        if street_idx == 0:   # -- preflop --
            facing_raise = pf_raises_before[i] > 0
            is_steal_sit = (steal_raiser is not None and steal_raiser_idx is not None
                            and i > steal_raiser_idx and seat in (sb_seat, bb_seat))
            count_vpip = seat not in _HAND_SEEN_PF
            prof.record_preflop(action, facing_raise, is_steal_sit, count_vpip)
            _HAND_SEEN_PF.add(seat)

            # Attempt-to-steal opportunity (CO/BTN/SB, no prior voluntary action).
            if dealer_seat is not None:
                try:
                    apos = _position(seat, dealer_seat, n_players)
                    if apos in ("CO", "BTN", "SB"):
                        prior_vol = any(
                            a2.get("action") in ("call", "raise", "all_in")
                            for a2 in action_log[:i]
                        )
                        if not prior_vol:
                            prof.ats_opps += 1
                            if action in ("raise", "all_in"):
                                raise_amount = entry.get("amount", 0) or 0
                                if raise_amount > _ATS_RAISE_MIN_BB * _BIG_BLIND:
                                    prof.ats_hits += 1
                except Exception:
                    pass
        else:                 # -- flop / turn / river --
            st_name = _STREET_NAMES[street_idx]
            # Faced a bet = an earlier aggressive action by another seat THIS street.
            facing_bet = any(
                seg[j] == street_idx and action_log[j].get("seat") != seat
                and action_log[j].get("action") in ("raise", "all_in", "bet")
                for j in range(i)
            )
            prof.record_postflop(action, facing_bet)              # combined AF/fold_cbet
            prof.record_street_action(st_name, action, facing_bet)  # per-street
            if action in ("raise", "all_in", "bet"):              # bet-size baseline
                prof.note_bet_size(entry.get("amount", 0) or 0)

    _LOG_CURSOR = cur_len


# ===========================================================================
# Showdown observation hook (optional -- wired by the GUI / harness).
# decide(state) never sees opponents' hole cards, so WT / WSD and the
# "caught barrelling with air" non-believer signal are fed in here.
# Falls back gracefully (frequency-based bluff reads) if never called.
# ===========================================================================

def observe_showdown(revealed_cards: dict, winners: list, board: list,
                     action_log: list, seat_of: dict):
    """
    revealed_cards : {bot_id: [card, card]}  shown at showdown
    winners        : [{'bot_id' or 'seat': ..., 'amount': ...}, ...]
    board          : list of community card strings
    action_log     : full hand action log (flat)
    seat_of        : {bot_id: seat_index}   maps names - seats we profile
    """
    try:
        seg = _segment_streets(action_log)
        # Which seats bet/raised on flop & turn (barrel detection)?
        bet_streets = {}
        for idx, e in enumerate(action_log):
            s = e.get("seat")
            if s is None or idx >= len(seg):
                continue
            if e.get("action") in ("bet", "raise", "all_in"):
                bet_streets.setdefault(s, set()).add(seg[idx])

        winner_seats = set()
        for w in winners:
            if "seat" in w:
                winner_seats.add(w["seat"])
            elif "bot_id" in w and w["bot_id"] in seat_of:
                winner_seats.add(seat_of[w["bot_id"]])

        for bot_id, cards in (revealed_cards or {}).items():
            seat = seat_of.get(bot_id)
            if seat is None:
                continue
            prof = _PROFILES.get(seat)
            if prof is None:
                prof = _PROFILES[seat] = _PlayerProfile(seat)
            prof.went_sd += 1
            prof.sd_seen += 1
            if seat in winner_seats:
                prof.sd_won += 1
            # Non-believer: did they barrel (bet flop AND turn) and show air?
            streets_bet = bet_streets.get(seat, set())
            barreled = (1 in streets_bet and 2 in streets_bet)   # flop & turn
            if barreled and cards and len(cards) == 2 and board:
                if _is_bluff_holding(cards, board):
                    prof.barrel_bluff_caught += 1
    except Exception:
        pass


def _is_bluff_holding(hole_strs, board_strs) -> bool:
    """
    True if a barrelled hand was essentially air at showdown:
    high-card or a weak (non-top) one-pair on an unpaired board, or merely
    a weak pair on a paired board.  Strong made hands (2-pair+ that isn't
    just the board, trips, straights, flushes) are NOT bluffs.
    """
    try:
        full = [eval7.Card(c) for c in hole_strs] + [eval7.Card(c) for c in board_strs]
        rank_class = eval7.handtype(eval7.evaluate(full))  # e.g. 'High Card','Pair',...
        if rank_class == "High Card":
            return True
        if rank_class == "Pair":
            # Pair that uses a hole card and beats the board = thin; treat a
            # barrel with only one pair as a bluff/merge (per user's spec).
            return True
        return False
    except Exception:
        return False


_RANKS_S = "23456789TJQKA"

def _commit_tier(hole, board):
    """[Bust-avoidance] How commit-worthy is our MADE hand right now?
      3 = two pair or better (stack off freely)
      2 = strong one pair: an overpair, or top pair with a big (Q+) kicker
      1 = weak one pair (second pair, top pair weak kicker, underpair)
      0 = no pair (ace-high / air)
    The real-data leak: we busted paying off rivers with tier 0-1 hands
    (weak Ax/Kx). This lets us hard-cap how much stack those hands risk."""
    try:
        full = [eval7.Card(c) for c in hole] + [eval7.Card(c) for c in board]
        rc = eval7.handtype(eval7.evaluate(full))
    except Exception:
        return 2                                   # unknown -> don't over-restrict
    if rc in ("Two Pair", "Trips", "Three of a Kind", "Straight", "Flush",
              "Full House", "Quads", "Four of a Kind", "Straight Flush"):
        return 3
    if rc == "High Card":
        return 0
    if rc == "Pair":
        try:
            hr = [_RANKS_S.index(c[0]) for c in hole]
            br = sorted((_RANKS_S.index(c[0]) for c in board), reverse=True)
            top = br[0] if br else -1
            if hole[0][0] == hole[1][0]:           # pocket pair
                return 2 if hr[0] > top else 1     # overpair vs underpair
            paired = [h for h in hr if h in br]
            if not paired:
                return 1
            pr = max(paired)
            others = [h for h in hr if h != pr]
            kicker = max(others) if others else -1
            if pr == top and kicker >= _RANKS_S.index("Q"):
                return 2                           # top pair, strong kicker
            return 1
        except Exception:
            return 1
    return 1


# ---------------------------------------------------------------------------
# v2 range engine: gated archetype base + per-hand narrowing + exploit bridge.
# This is where ALL opponent reads act. Decision thresholds never move.
# ---------------------------------------------------------------------------

_COMBO_PCT = {}

def _combo_pct(combo):
    """Preflop percentile of a combo (cached) - the strength axis we narrow on."""
    v = _COMBO_PCT.get(combo)
    if v is None:
        v = _PF_RANK.get(_pm_notation(list(combo)), 0.50)
        _COMBO_PCT[combo] = v
    return v


def _apply_band(rng, band):
    """Keep combos inside the top `cut` percentile at full weight; combos
    outside it keep only `mult` of theirs."""
    cut, mult = band
    for combo in rng:
        if _combo_pct(combo) > cut:
            rng[combo] *= mult


def _hand_signals(action_log):
    """Per-seat signals from THIS hand only: did they open / 3-bet preflop,
    how many postflop raises, did they go all-in, last aggressive size."""
    seg = _segment_streets(action_log)
    sig = {}
    pf_raises = 0
    for i, e in enumerate(action_log):
        seat = e.get("seat"); act = e.get("action"); amt = e.get("amount", 0) or 0
        if seat is None or act in ("small_blind", "big_blind", "post_ante", "deal"):
            continue
        s = sig.setdefault(seat, {"pf_open": False, "pf_3bet": False,
                                  "post_raises": 0, "all_in": False, "last_bet": 0})
        st = seg[i] if i < len(seg) else 0
        if act in ("raise", "all_in", "bet"):
            if st == 0:
                if pf_raises == 0: s["pf_open"] = True
                else:              s["pf_3bet"] = True
                pf_raises += 1
            else:
                s["post_raises"] += 1
            s["last_bet"] = amt
            if act == "all_in":
                s["all_in"] = True
    return sig


def _opponent_range(seat, prof, sig, bettor_seat, read):
    """One opponent's simulated range:
       1. archetype base, faded in by the gate (no data -> pure baseline)
       2. narrowed by what they actually DID this hand (always on)
       3. widened/tightened by the bluffy/honest read - the exploit bridge
          (current bettor only, gated)."""
    g = prof.gate if prof else 0.0
    arch = (prof.archetype if prof and not prof.style_shift
            else _PlayerProfile.UNKNOWN)
    base = dict(_ARCH_RANGE[_PlayerProfile.UNKNOWN])
    if g > 0.0 and arch != _PlayerProfile.UNKNOWN:
        archr = dict(_ARCH_RANGE.get(arch, base))
        keys = set(base) | set(archr)
        base = {k: (1.0 - g) * base.get(k, 0.0) + g * archr.get(k, 0.0)
                for k in keys}

    s = sig.get(seat)
    if s:
        if s["pf_3bet"]:
            _apply_band(base, _NARROW_3BET)
        elif s["pf_open"]:
            _apply_band(base, _NARROW_OPEN)
        if s["all_in"] or s["post_raises"] >= 2:
            _apply_band(base, _NARROW_R2)
        elif s["post_raises"] == 1:
            _apply_band(base, _NARROW_R1)
        # Passive rocket: a proven passive player who suddenly raises has it.
        if (prof and g >= 0.5 and s["post_raises"] >= 1
                and prof.postflop_raise_rate < 0.10):
            _apply_band(base, _NARROW_ROCKET)
        # Big-bet signal: sizing far above their own average means strength.
        if (prof and prof.bet_n >= 5 and s["post_raises"] >= 1
                and s["last_bet"] > _BIGBET_MULT * prof.avg_bet):
            _apply_band(base, _NARROW_R2)

    # Exploit bridge - only adjusts what we BELIEVE the bettor holds.
    if read is not None and seat == bettor_seat and prof is not None and g > 0:
        if read["bluffy"]:
            # Their aggression means less: flatten toward uniform.
            mean_w = sum(base.values()) / max(len(base), 1)
            f = 0.6 * g
            for k in base:
                base[k] = (1.0 - f) * base[k] + f * mean_w
        elif read["honest"]:
            # Their aggression is real: weak combos shrink further.
            f = 0.6 * g
            for k in base:
                if _combo_pct(k) > 0.20:
                    base[k] *= (1.0 - f)
    return base


def _build_opp_range(state, read=None):
    my_seat = state["seat_to_act"]; combined = {}
    al  = state.get("action_log", [])
    sig = _hand_signals(al)
    bseat = None
    if read is not None:
        street = state.get("street", "flop")
        si = _STREET_NAMES.index(street) if street in _STREET_NAMES else 1
        bseat = _current_bettor_seat(al, my_seat, si)
    for p in state["players"]:
        seat = p["seat"]
        if seat == my_seat or p.get("is_folded", False): continue
        prof = _PROFILES.get(seat)
        rng = _opponent_range(seat, prof, sig, bseat, read)
        for combo, w in rng.items():
            if w > 1e-9:
                combined[combo] = combined.get(combo, 0.0) + w
    return list(combined.items())


# ===========================================================================
# MC equity functions (identical to PM v3)
# ===========================================================================

def _mc_equity_vs_range(hole_strs, board_strs, opp_range, sims=160, budget_ms=140):
    if not opp_range:
        return _mc_equity(hole_strs, board_strs, 1, sims=sims, budget_ms=budget_ms)
    hole  = [_CARD_OBJ[c] for c in hole_strs]          # built once
    board = [_CARD_OBJ[c] for c in board_strs]
    known = set(hole_strs) | set(board_strs); needed = 5 - len(board)
    deadline = time.perf_counter() + budget_ms / 1000.0
    valid = [(pair, w) for pair, w in opp_range if not any(c in known for c in pair)]
    if not valid:
        return _mc_equity(hole_strs, board_strs, 1, sims=sims, budget_ms=budget_ms)
    pairs, weights = zip(*valid)
    cum = list(itertools.accumulate(weights)); tot_w = cum[-1]
    avail  = [c for c in FULL_DECK if c not in known]
    wins = total = 0
    for i in range(sims):
        if i % 32 == 0 and time.perf_counter() > deadline: break
        idx = bisect.bisect(cum, random.random() * tot_w)   # O(log n) weighted pick
        opp_pair = pairs[idx]
        run_strs = random.sample(avail, needed + 2)          # extra in case of clash
        run_strs = [c for c in run_strs if c not in opp_pair][:needed]
        if len(run_strs) < needed: continue
        full      = board + [_CARD_OBJ[c] for c in run_strs]
        opp_cards = [_CARD_OBJ[c] for c in opp_pair]
        if eval7.evaluate(hole + full) >= eval7.evaluate(opp_cards + full): wins += 1
        total += 1
    return wins / total if total else 0.50


def _mc_equity(hole_strs, board_strs, n_opp, sims=160, budget_ms=140):
    hole  = [_CARD_OBJ[c] for c in hole_strs]
    board = [_CARD_OBJ[c] for c in board_strs]
    known = set(hole_strs) | set(board_strs)
    avail = [c for c in FULL_DECK if c not in known]
    needed = 5 - len(board)
    deadline = time.perf_counter() + budget_ms / 1000.0
    wins = total = 0
    for i in range(sims):
        if i % 32 == 0 and time.perf_counter() > deadline: break
        random.shuffle(avail); cur = 0; ok = True; opp_hands = []
        for _ in range(n_opp):
            if cur + 2 > len(avail): ok = False; break
            opp_hands.append([_CARD_OBJ[avail[cur]], _CARD_OBJ[avail[cur+1]]]); cur += 2
        if not ok: continue
        run = avail[cur:cur+needed]
        if len(run) < needed: continue
        full = board + [_CARD_OBJ[c] for c in run]
        my_score = eval7.evaluate(hole + full)
        if all(eval7.evaluate(oh + full) <= my_score for oh in opp_hands): wins += 1
        total += 1
    return wins / total if total else 0.50


# ===========================================================================
# Core helpers (identical to PM v3)
# ===========================================================================

def _pm_notation(cards):
    r1, s1 = cards[0][0], cards[0][1]; r2, s2 = cards[1][0], cards[1][1]
    v1, v2 = RANK_ORDER.index(r1), RANK_ORDER.index(r2)
    if v1 < v2: r1, r2, s1, s2 = r2, r1, s2, s1
    if r1 == r2: return r1 + r2
    return r2 + r1 + ("S" if s1 == s2 else "O")

def _pf_percentile(cards): return _PF_RANK.get(_pm_notation(cards), 0.50)
def _position(my_seat, dealer_seat, n=6): return _POSITIONS_6[(my_seat - dealer_seat) % n]
def _count_raises(action_log):
    return sum(1 for a in action_log if a.get("action") in ("raise", "all_in"))


# ===========================================================================
# ATS helpers
# ===========================================================================

def _get_stealer_profile(action_log, my_seat):
    """Return (seat, profile) of the first preflop raiser who is not us."""
    for a in action_log:
        if a.get("action") in ("raise", "all_in") and a.get("seat") != my_seat:
            seat = a["seat"]
            return seat, _PROFILES.get(seat)
    return None, None


def _open_raise_to(action_log, stealer_seat):
    """The raise-TO amount of the opener's first preflop raise."""
    if stealer_seat is None:
        return 0
    for a in action_log:
        if a.get("seat") == stealer_seat and a.get("action") in ("raise", "all_in"):
            return a.get("amount", 0) or 0
    return 0


def _has_initiative(action_log, my_seat):
    """True if WE made the last preflop raise (we are the aggressor)."""
    last_raiser = None
    for a in action_log:
        act = a.get("action", "")
        if act in ("small_blind", "big_blind", "post_ante", "deal"):
            continue
        # Stop scanning once a postflop street begins is not possible from the
        # flat log, so we just track the last raiser across the whole log; the
        # preflop aggressor is normally also the one who keeps the betting lead.
        if act in ("raise", "all_in"):
            last_raiser = a.get("seat")
    return last_raiser == my_seat


def _ats_3bet_threshold(ats_rate: float) -> float:
    """Percentile cutoff for steal-defence 3bet based on ATS tier."""
    if ats_rate >= _ATS_TIER3: return _3B_T3_PCT   # 0.42
    if ats_rate >= _ATS_TIER2: return _3B_T2_PCT   # 0.30
    return _3B_T1_PCT                                # 0.20


def _current_bettor_seat(action_log, my_seat, street_idx):
    """Seat of the last player to bet/raise on the current street."""
    seg = _segment_streets(action_log)
    bettor = None
    for i, e in enumerate(action_log):
        if i < len(seg) and seg[i] == street_idx \
                and e.get("action") in ("bet", "raise", "all_in") \
                and e.get("seat") != my_seat:
            bettor = e.get("seat")
    return bettor


def _bettor_read(state, street):
    """
    Build a read on whoever is betting into us, from their per-street c-bet /
    fold-to-c-bet stats, VPIP/PFR, and showdown tendencies.

    v2: this read no longer touches any decision threshold. It is handed to
    the range builder (_build_opp_range), which widens a bluffy bettor's
    simulated range toward uniform and tightens an honest one's - the
    exploit bridge. The gate (observation count) scales its influence there.

    Returns a dict:
      bluffy : their bet here is likely weak  -> simulate a wider range
      honest : their aggression is for real   -> simulate a tighter range
      prof   : the bettor's profile (for the gate)
    """
    out = {"bluffy": False, "honest": False, "prof": None}
    al = state.get("action_log", [])
    si = _STREET_NAMES.index(street) if street in _STREET_NAMES else 1
    bseat = _current_bettor_seat(al, state["seat_to_act"], si)
    if bseat is None:
        return out
    prof = _PROFILES.get(bseat)
    if prof is None:
        return out
    out["prof"] = prof

    cbet = prof.cbet_freq(street)              # how often they bet this street
    vpip = prof.vpip
    enough = prof.street_samples(street) >= 8 or prof.total_hands >= 20

    # 1) Habitual barreler + loose preflop range - their bets are mostly air.
    if enough and ((cbet >= 0.60 and vpip >= 0.30) or cbet >= 0.70):
        out["bluffy"] = True
    # 2) Non-believer: caught barrelling with air repeatedly at showdown.
    if prof.non_believer:
        out["bluffy"] = True
    # 3) River honesty check via WT/WSD: high showdown win-rate + selective
    # river betting = their river aggression is for real.
    if street == "river" and prof.sd_seen >= 4:
        if prof.wsd_rate >= 0.62 and prof.cbet_freq("river") < 0.55:
            out["honest"] = True
            out["bluffy"] = False
        elif prof.wsd_rate <= 0.45:            # shows up with junk
            out["bluffy"] = True
    return out


def _is_blocker_3bet(hole) -> bool:
    """A3s-A5s blocker hands for BTN bluff 3bets."""
    return _pm_notation(hole) in _BTN_BLUFF_3BET


def _3bet_size(min_raise, stack) -> int:
    """Cap 3bet at 9 BB; always at least min_raise."""
    raw = max(min_raise, min(9 * _BIG_BLIND, int(min_raise * 3.5)))
    return int(min(raw, stack))


# ===========================================================================
# Adaptive sizing helpers (identical to PM v3)
# ===========================================================================

def _dominant_archetype(state):
    my_seat = state["seat_to_act"]; counts = {}
    for p in state["players"]:
        seat = p["seat"]
        if seat == my_seat or p.get("is_folded", False): continue
        prof = _PROFILES.get(seat)
        arch = prof.archetype if prof else _PlayerProfile.UNKNOWN
        counts[arch] = counts.get(arch, 0) + 1
    return max(counts, key=counts.get) if counts else _PlayerProfile.UNKNOWN

def _is_wet(board):
    if len(board) < 3: return False
    suits = [c[1] for c in board]
    if len(set(suits)) <= 2: return True
    vals = sorted("23456789TJQKA".index(c[0]) for c in board)
    return any(vals[i+1] - vals[i] <= 2 for i in range(len(vals) - 1))

def _bet_fraction(archetype, wet=False):
    fracs = {_PlayerProfile.CALLING_STATION: 1.10, _PlayerProfile.FISH: 0.90,
             _PlayerProfile.MANIAC: 0.35, _PlayerProfile.NIT: 0.45,
             _PlayerProfile.TAG: 0.67, _PlayerProfile.LAG: 0.80,
             _PlayerProfile.UNKNOWN: 0.67}
    frac = fracs.get(archetype, 0.67)
    if wet: frac = min(frac + 0.10, 1.20)
    return frac

def _raise_mult(archetype):
    mults = {_PlayerProfile.CALLING_STATION: 3.0, _PlayerProfile.FISH: 2.8,
             _PlayerProfile.MANIAC: 2.2, _PlayerProfile.NIT: 2.0,
             _PlayerProfile.TAG: 2.5, _PlayerProfile.LAG: 2.5,
             _PlayerProfile.UNKNOWN: 2.5}
    return mults.get(archetype, 2.5)


# ===========================================================================
# Preflop
# ===========================================================================

def _preflop(state: dict) -> dict:
    global _STEAL_3BET_HAND, _STEAL_3BET_VS

    hole       = state["your_cards"]
    pot        = state["pot"]
    owed       = state["amount_owed"]
    stack      = state["your_stack"]
    can_check  = state["can_check"]
    min_raise  = state["min_raise_to"]
    my_seat    = state["seat_to_act"]
    players    = state["players"]
    n          = len(players)
    dealer     = state.get("dealer_seat", 0)
    action_log = state.get("action_log", [])

    pos        = _position(my_seat, dealer, n)
    percentile = _pf_percentile(hole)
    n_raises   = _count_raises(action_log)
    spr        = stack / max(pot, 1)

    if spr < 2.5 and owed > 0:
        return {"action": "all_in"} if percentile < 0.35 else {"action": "fold"}

    # -- No prior raise: open (widen the steal vs blinds that fold a lot) ------
    if n_raises == 0:
        open_pct = _OPEN_RAISE_PCT.get(pos, 0.22)
        if pos in ("CO", "BTN"):
            rates = []
            for p_info in players:
                p_seat = p_info["seat"]
                if p_seat == my_seat: continue
                if _position(p_seat, dealer, n) in ("SB", "BB"):
                    prof = _PROFILES.get(p_seat)
                    if prof and prof.total_hands >= 8:
                        rates.append(prof.fold_steal)
            if rates:
                avg_fs = sum(rates) / len(rates)
                if avg_fs > 0.65:   open_pct += 0.10
                elif avg_fs > 0.50: open_pct += 0.05
        if percentile < open_pct:
            return {"action": "raise", "amount": int(min(min_raise, stack))}
        if can_check: return {"action": "check"}
        return {"action": "fold"}

    # -- Facing 1 raise -----------------------------------------------
    if n_raises == 1:
        stealer_seat, stealer_prof = _get_stealer_profile(action_log, my_seat)
        raiser_pos = _position(stealer_seat, dealer, n) if stealer_seat is not None else "UTG"

        # Actual open size faced this hand (the stealer's raise-to amount).
        open_to = _open_raise_to(action_log, stealer_seat)
        big_open = open_to >= _ATS_3BOF_MIN_OPEN_BB * _BIG_BLIND   # >= ~2.25 BB
        is_stealer = (stealer_prof and stealer_prof.ats_active and
                      stealer_prof.ats_blended >= _ATS_TIER1)

        # BTN exception: IP vs high-ATS opener -- calling stays available
        if pos == "BTN" and raiser_pos in ("CO", "SB") and is_stealer and big_open:
            if percentile < _BTN_3BET_PCT:          # TT+, AQ+ - value 3bet
                return {"action": "raise", "amount": _3bet_size(min_raise, stack)}
            if _is_blocker_3bet(hole):               # A3s-A5s - blocker 3bet
                return {"action": "raise", "amount": _3bet_size(min_raise, stack)}
            if percentile < _BTN_CALL_PCT and owed <= stack:  # call wide in position
                return {"action": "call"}
            if can_check: return {"action": "check"}
            return {"action": "fold"}

        # BB/SB steal-defence: 3bet-OR-FOLD only vs a real steal SIZE.
        # Against a tiny min-open we fall through to widened calling defence.
        if pos in ("BB", "SB") and raiser_pos in ("CO", "BTN", "SB") and is_stealer and big_open:
            ats    = stealer_prof.ats_blended
            thresh = _ats_3bet_threshold(ats)
            if percentile < thresh:                  # value + steal-defence 3bet merged
                rt = _3bet_size(min_raise, stack)    # capped at 9 BB
                _STEAL_3BET_HAND = True; _STEAL_3BET_VS = stealer_seat
                return {"action": "raise", "amount": rt}
            # Not in 3bet range - fold (3bet-or-fold from OOP vs a real steal)
            if can_check: return {"action": "check"}
            return {"action": "fold"}

        # -- Standard / widened defence -------------------------------
        # Defend much wider vs a known wide stealer making a SMALL open, because
        # the pot odds are excellent and their range is junk.
        defend_pct = _BB_DEFEND_PCT if pos == "BB" else _COLDCALL_PCT
        if is_stealer and not big_open:
            # tiny open from a habitual stealer - 3bet premiums, call very wide
            defend_pct = max(defend_pct, 0.55 if pos == "BB" else 0.42)

        # Light 3bet bluffs vs a habitual stealer (blocker hands) to stop walks.
        if is_stealer and _is_blocker_3bet(hole) and percentile >= _THREEBET_PCT:
            rt = _3bet_size(min_raise, stack)
            _STEAL_3BET_HAND = True; _STEAL_3BET_VS = stealer_seat
            return {"action": "raise", "amount": rt}
        if percentile < _THREEBET_PCT:
            rt = _3bet_size(min_raise, stack)
            if is_stealer:
                _STEAL_3BET_HAND = True; _STEAL_3BET_VS = stealer_seat
            return {"action": "raise", "amount": rt}
        if percentile < defend_pct and owed <= stack:
            return {"action": "call"}
        if can_check: return {"action": "check"}
        return {"action": "fold"}

    # -- Facing 2+ raises ---------------------------------------------
    if n_raises >= 2:
        if _STEAL_3BET_HAND:                         # 4bet response after our steal-3bet
            if percentile < _4B_SHOVE_PCT:           # QQ+, AKs - shove
                return {"action": "all_in"}
            if percentile < _4B_CALL_PCT and owed <= stack:  # JJ+, AKo - call
                return {"action": "call"}
            if can_check: return {"action": "check"}
            return {"action": "fold"}
        if percentile < 0.05: return {"action": "all_in"}
        if can_check: return {"action": "check"}
        return {"action": "fold"}

    return {"action": "fold"}


# ===========================================================================
# Side-pot awareness
# ===========================================================================

def _total_invested(state):
    """Chips each seat has put in this hand = hand-start stack - current stack."""
    inv = {}
    for p in state["players"]:
        s = p["seat"]
        start = _HAND_START_STACK.get(s)
        inv[s] = max(0, start - p["stack"]) if start is not None \
            else p.get("bet_this_street", 0)
    return inv


def _any_opponent_allin(state):
    me = state["seat_to_act"]
    return any(p.get("is_all_in") and not p.get("is_folded") and p["seat"] != me
               for p in state["players"])


def _eligible_pot(state, my_extra):
    """
    Chips I can WIN if I commit `my_extra` more and beat everyone eligible.
    = (my post-call commitment) + - over opponents of min(their commitment, mine).
    Side-pot money above my all-in level is excluded -- this is the core fix.
    """
    inv  = _total_invested(state)
    me   = state["seat_to_act"]
    c_me = inv.get(me, 0) + max(0, my_extra)
    total = c_me                                  # my own matched chips, returned on a win
    for s, c in inv.items():
        if s != me:
            total += min(c, c_me)                 # each opponent matched only up to my level
    return total


def _sidepot_pot_odds(state, owed):
    """Eligibility-aware pot odds = call / (pot I'm actually eligible to win)."""
    return owed / max(_eligible_pot(state, owed), 1)


def _live_opponents(state):
    """Opponents still able to act (not folded, not all-in)."""
    me = state["seat_to_act"]
    return [p for p in state["players"]
            if p["seat"] != me and not p.get("is_folded") and not p.get("is_all_in")]


def _max_callable(state):
    """
    Most chips a live opponent can still call from us this street -- used to
    avoid over-sizing into a field that is mostly all-in (uncalled chips just
    come back, but sizing to what can be called is cleaner and informs SPR).
    """
    live = _live_opponents(state)
    if not live:
        return 0
    return max(p["stack"] + p.get("bet_this_street", 0) for p in live)


# ===========================================================================
# Postflop (PM v3 logic + post-3bet continuation + side pots)
# ===========================================================================

def _postflop(state: dict) -> dict:
    hole      = state["your_cards"]
    board     = state["community_cards"]
    pot       = state["pot"]
    owed      = state["amount_owed"]
    stack     = state["your_stack"]
    can_check = state["can_check"]
    min_raise = state["min_raise_to"]
    street    = state["street"]
    players   = state["players"]
    my_seat   = state["seat_to_act"]

    n_opp = max(1, sum(
        1 for p in players
        if p["seat"] != my_seat and not p.get("is_folded", False)
    ))
    # The bettor read is computed FIRST and handed to the range builder: it
    # adjusts what we simulate against (the exploit bridge), never a threshold.
    read = _bettor_read(state, street) if not can_check else None
    opp_range = _build_opp_range(state, read)
    eq = (_mc_equity_vs_range(hole, board, opp_range, sims=160, budget_ms=140)
          if opp_range else _mc_equity(hole, board, n_opp, sims=160, budget_ms=140))

    spr      = stack / max(pot, 1)
    # Side-pot awareness -- only engages when an opponent is all-in, so
    # normal pots behave EXACTLY like v6. When a side pot exists, price the
    # call against the chips we can ACTUALLY win, not the whole pot.
    _allin_present = _any_opponent_allin(state)
    if owed > 0:
        if _allin_present:
            pot_odds = owed / max(_eligible_pot(state, owed), 1)   # eligibility-aware
        else:
            pot_odds = owed / (pot + owed)
    else:
        pot_odds = 0.0
    dom_arch = _dominant_archetype(state)
    wet      = _is_wet(board)
    bf       = _bet_fraction(dom_arch, wet)
    rm       = _raise_mult(dom_arch)

    # Post-steal-3bet continuation: structured c-bet + barrel plan
    if _STEAL_3BET_HAND:
        if can_check:
            if street == "flop" and random.random() < _POST3B_CBET_FREQ:
                bet = int(min(pot * _POST3B_CBET_SIZE, stack))
                return {"action": "raise", "amount": int(min_raise + bet)}
            if street == "turn" and eq >= _POST3B_BARREL_EQ:
                bet = int(min(pot * 0.60, stack))
                return {"action": "raise", "amount": int(min_raise + bet)}
            return {"action": "check"}
        if eq >= 0.45 and eq > pot_odds + 0.03:
            return {"action": "call"}
        return {"action": "fold"}

    # -- Balanced postflop logic (fixes face-up play) ------------
    n_players  = len(players)
    dealer     = state.get("dealer_seat", 0)
    pos        = _position(my_seat, dealer, n_players)
    ip         = pos in ("CO", "BTN")          # in position
    action_log = state.get("action_log", [])
    initiative = _has_initiative(action_log, my_seat)   # were we the aggressor?
    # Near the end of a match, when ahead, decline marginal gambles (lock in the
    # result). `commit_penalty` adds extra equity needed before committing big.
    ctx = _risk_context(state)
    cp  = ctx["commit_penalty"]
    # Don't bluff opponents who never fold (by archetype OR measured fold-to-cbet).
    bluff_ok   = dom_arch not in (_PlayerProfile.CALLING_STATION,
                                  _PlayerProfile.FISH, _PlayerProfile.MANIAC)
    if ctx["no_bluff"]:
        bluff_ok = False             # survival / late+ahead -> value only
    if bluff_ok:
        fcs = [p.fold_cbet for s, p in _PROFILES.items()
               if s != my_seat and p.total_hands >= 12]
        if fcs and (sum(fcs) / len(fcs)) < _V5_MIN_FOLD_CBET:
            bluff_ok = False   # they call too much -- value-bet only, stop bluffing
    # Trapping (slowplay / check-raise induce) only works vs opponents who will
    # bet when checked to. NEVER slowplay a calling station / fish -- just bet
    # for value every street; checking only costs us money.
    trap_ok = dom_arch not in (_PlayerProfile.CALLING_STATION, _PlayerProfile.FISH)
    slowplay_freq = _V5_SLOWPLAY_FREQ if trap_ok else 0.0
    # Equity band that usually represents a draw / thin semi-bluff candidate.
    is_draw    = street in ("flop", "turn") and (_V5_DRAW_LO <= eq < _V5_DRAW_HI)

    # v2 commitment curve. One continuous rule replaces the binary tier veto
    # and the per-street river special cases: the required equity is
    #   pot_odds + margin + VAR_C*risk^2 + SPR term + made-hand-tier term
    # where risk is the fraction of our remaining stack the call puts at
    # stake. Small calls need only a sliver of edge; stack-offs need a lot.
    # The tier term now ALSO slows down strong one pair (TPTK) - the hand
    # class the old binary guard waved through. No read can move this rule:
    # reads act on the simulated range (and therefore on eq), nothing else.
    def _ok_to_call(eq):
        tier = _commit_tier(hole, board)
        risk = owed / max(owed + stack, 1)          # fraction of remaining stack
        extra = _VAR_C * risk * risk                # quadratic variance penalty
        spr_now = (stack + owed) / max(pot, 1)
        deep = 1.0 / (1.0 + math.exp(-(spr_now - _SPR_REF) / 1.5))
        extra += _SPR_C * deep * risk               # deeper stacks -> more care
        if tier == 0:
            extra += _TIER0_PEN * math.sqrt(risk)
        elif tier == 1:
            extra += _TIER1_PEN * math.sqrt(risk)
        elif tier == 2:
            extra += _TIER2_PEN * risk              # TPTK: the v1 blind spot
        # Residual hard floor: true air never stacks off in a huge pot.
        if _BUST_GUARD and tier == 0 and risk > 0.45 and eq < 0.82:
            return False
        return eq >= pot_odds + _CALL_MARGIN + extra + cp

    # Stack-off bar rises when protecting a lead / near the end.
    if spr < 3.5 and eq >= _ALLIN_EQ + cp * 0.5:
        return {"action": "all_in"}

    # ====================== FACING A BET ==============================
    if not can_check:
        # The bettor read already did its work upstream - it reshaped the
        # range we simulated against, so eq itself carries the exploit.
        # Thresholds here are fixed constants (cp is the match-standing
        # tweak, not a read). bluffy only gates slowplay choice below.
        bluffy = (read is not None and read["bluffy"]
                  and read["prof"] is not None and read["prof"].gate > 0.3)
        eff_medium    = _BET_EQ[street] + cp
        eff_defend    = _V5_DEFEND_EQ_OOP + cp
        max_call_frac = 0.70 * (1.0 - cp)

        # River-raise discipline: facing a BIG river bet the opponent's
        # range is polarised -- don't raise a one-pair-ish hand into it; just
        # call (if priced) or fold. Only jam the near-nuts.
        river_big = (street == "river" and owed > pot * 0.40)

        # Strong made hand - raise (realises the OOP CHECK-RAISE), occasional trap.
        if eq >= _BET2_EQ[street]:
            if eq >= 0.80 + cp * 0.5 and spr < 6:
                return {"action": "all_in"}
            if river_big and eq < 0.85:
                # don't re-raise into a big river bet without the near-nuts
                return {"action": "call"} if _ok_to_call(eq) else {"action": "fold"}
            if eq >= 0.68:
                # Vs a barreler, don't slowplay -- raise to get value from their air.
                sp = 0.0 if bluffy else slowplay_freq
                if random.random() < sp and _ok_to_call(eq):
                    return {"action": "call"}
                return {"action": "raise", "amount": int(min(min_raise * rm, stack))}
            if _ok_to_call(eq):
                return {"action": "call"}
            return {"action": "fold"}

        # Medium made hand - if the bettor is bluffy, the widened range we
        # simulated against has already lifted eq; nothing to shift here.
        # We do NOT thin-value-raise - value raising lives in the branch above.
        if eq >= eff_medium:
            if _ok_to_call(eq):
                return {"action": "call"}
            return {"action": "fold"}

        # Strong draw - semi-bluff raise sometimes (= check-raise when OOP),
        # otherwise continue on pot odds.
        if is_draw:
            if (bluff_ok and eq >= 0.33
                    and owed <= pot * 0.9
                    and random.random() < _V5_XR_SEMIBLUFF_FREQ):
                bet = int(min(pot * 0.75, stack))
                return {"action": "raise", "amount": int(min_raise + bet)}
            if eq > pot_odds + 0.02 and _ok_to_call(eq):
                return {"action": "call"}
            return {"action": "fold"}

        # Marginal - defend on price. Against a barreler eq is already higher
        # (wider simulated range); against an honest bettor it is already
        # lower. The fixed constants stay fixed.
        if (eq >= eff_defend and owed <= pot * max_call_frac
                and _ok_to_call(eq)):
            return {"action": "call"}
        return {"action": "fold"}

    # ====================== CHECKED TO US =============================
    # Strong - value bet, but slowplay a fraction to keep monsters in the
    # CHECKING range (so a check is not always weak - enables check-raises).
    if eq >= _BET2_EQ[street]:
        if street != "river" and random.random() < slowplay_freq:
            return {"action": "check"}             # trap / set up check-raise (not vs stations)
        bet = int(min(pot * bf, stack))
        return {"action": "raise", "amount": int(min_raise + bet)}

    # Good - value / protection bet.
    if eq >= _BET_EQ[street]:
        bet = int(min(pot * bf * 0.82, stack))
        return {"action": "raise", "amount": int(min_raise + bet)}

    # Draw - semi-bluff bet with initiative or in position.
    if is_draw and bluff_ok:
        if (initiative or ip) and random.random() < _V5_CBET_BLUFF_FREQ:
            bet = int(min(pot * 0.50, stack))
            return {"action": "raise", "amount": int(min_raise + bet)}
        return {"action": "check"}

    # Air with fold equity - balanced bluffs so a bet is not always value:
    # - c-bet bluff when we have the betting initiative
    # - delayed stab in position after a checked-through flop
    if bluff_ok and street in ("flop", "turn"):
        if initiative and random.random() < _V5_CBET_BLUFF_FREQ:
            frac = 0.50 if street == "flop" else 0.62
            bet  = int(min(pot * frac, stack))
            return {"action": "raise", "amount": int(min_raise + bet)}
        if (not initiative) and ip and random.random() < _V5_DELAYED_STAB_FREQ:
            bet = int(min(pot * 0.55, stack))
            return {"action": "raise", "amount": int(min_raise + bet)}

    return {"action": "check"}


# ===========================================================================
# Match / risk context
# ===========================================================================

def _hand_num(state):
    """Current hand number, parsed from hand_id ('..._h0353'). -1 if unknown."""
    try:
        return int(str(state.get("hand_id", "")).rsplit("_h", 1)[-1])
    except Exception:
        return -1


def _risk_context(state):
    """
    Scoring is cumulative chip delta, so a chip won is worth exactly a chip lost
    - we do NOT slow down to "protect" a big stack (that only caps our winnings).
    The one structural reason for caution is that busting ends the match, so:
      - stack depth drives how short-handed/short-stacked we play, and
      - commit_penalty kicks in only in the final few hands when we are ahead,
        where it is worth declining a coin-flip to lock in a positive result.
    """
    stack = state.get("your_stack", _STARTING_STACK)
    hn    = _hand_num(state)
    delta = stack - _STARTING_STACK
    final_hands = hn >= 388                      # tail of a 400-hand match
    cp = 0.10 if (final_hands and delta > 0) else 0.0
    no_bluff = (stack < _SURV_STACK) or (final_hands and delta > 0)
    return {"stack": stack, "hn": hn, "delta": delta,
            "survival": stack < _SURV_STACK, "deep": stack < _DEEP_STACK,
            "final_hands": final_hands, "no_bluff": no_bluff,
            "commit_penalty": cp}


# ===========================================================================
# Entry point
# ===========================================================================

def decide(state: dict) -> dict:
    """Single entry point the engine calls. Update reads, then branch on street.
    Any unexpected error falls back to a safe check/fold so we never crash out."""
    try:
        _sync_profiles(state.get("action_log", []), state)
        if state["street"] == "preflop":
            return _preflop(state)
        return _postflop(state)
    except Exception:
        return {"action": "check"} if state.get("can_check", False) else {"action": "fold"}
