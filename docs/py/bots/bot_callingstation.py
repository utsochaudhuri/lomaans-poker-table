"""
bots/calling_station/bot.py — Calling Station Bot
Preflop: calls everything except absolute trash (bottom 20 % by PM equity rank).
Postflop: calls any bet with top-pair+; calls up to 60 % pot with any pair/draw;
          min-raises with two pair or better; folds only with complete air.
Tests PM v3's value-extraction and overbet sizing vs passive opponents.
"""
import json
import os
from collections import Counter

BOT_NAME   = "CallingStation"
BOT_AVATAR = "robot_2"

RANK_ORDER = "23456789TJQKA"

# ── PM equity table for preflop trash detection ───────────────────────

_PM_ROOT = os.path.join(os.path.dirname(__file__), "preflop_equity.json")
with open(_PM_ROOT) as _fh:
    _PF_EQ = json.load(_fh)

_PF_SORTED = sorted(_PF_EQ.items(), key=lambda x: x[1], reverse=True)
_PF_RANK   = {hand: rank / len(_PF_SORTED)
              for rank, (hand, _) in enumerate(_PF_SORTED)}


def _pm_notation(hole):
    r1, s1 = hole[0][0], hole[0][1]
    r2, s2 = hole[1][0], hole[1][1]
    v1, v2 = RANK_ORDER.index(r1), RANK_ORDER.index(r2)
    if v1 < v2:
        r1, r2, s1, s2 = r2, r1, s2, s1
    if r1 == r2:
        return r1 + r2
    return r2 + r1 + ("S" if s1 == s2 else "O")


def _is_trash(hole):
    """Bottom 20 % of 169 hands — fold preflop only these."""
    return _PF_RANK.get(_pm_notation(hole), 0.5) > 0.80


# ── Postflop hand classification ──────────────────────────────────────

def _hand_category(hole, board):
    """
    Returns: 0 = air (no pair)
             1 = any pair (but not top pair)
             2 = top pair or better
             3 = two pair or better
    """
    if not board:
        if hole[0][0] == hole[1][0]:
            return 2   # pocket pair
        return 0

    hole_r  = [c[0] for c in hole]
    board_r = [c[0] for c in board]
    all_r   = hole_r + board_r
    cnt     = Counter(all_r)
    max_bv  = max(RANK_ORDER.index(r) for r in board_r)

    pairs  = sum(1 for v in cnt.values() if v >= 2)
    trips  = any(v >= 3 for v in cnt.values())

    # Two pair or better (both hole cards involved or at least one trips)
    if trips:
        return 3
    if pairs >= 2:
        return 3

    # Any pair involving a hole card?
    if any(cnt[r] >= 2 for r in hole_r) or hole[0][0] == hole[1][0]:
        # Is it top pair?
        for r in hole_r:
            if r in board_r and RANK_ORDER.index(r) >= max_bv:
                return 2
        # Pocket pair over board
        if hole[0][0] == hole[1][0]:
            if RANK_ORDER.index(hole[0][0]) > max_bv:
                return 2
        return 1  # bottom/middle pair

    return 0   # complete air


# ── Decision logic ────────────────────────────────────────────────────

def decide(state: dict) -> dict:
    try:
        street    = state["street"]
        hole      = state["your_cards"]
        board     = state["community_cards"]
        pot       = state["pot"]
        owed      = state["amount_owed"]
        stack     = state["your_stack"]
        can_check = state["can_check"]
        min_raise = state["min_raise_to"]

        # ── Preflop ───────────────────────────────────────────────────
        if street == "preflop":
            if _is_trash(hole) and owed > 0:
                return {"action": "fold"}
            if owed > 0:
                return {"action": "call"}
            return {"action": "check"}   # in BB, no raise to face

        # ── Postflop ─────────────────────────────────────────────────
        cat = _hand_category(hole, board)

        if can_check:
            # Min-raise with two pair or better
            if cat >= 3:
                return {"action": "raise", "amount": min_raise}
            return {"action": "check"}

        # Facing a bet
        if cat >= 2:
            # Top pair or better: call any size
            return {"action": "call"}
        elif cat == 1:
            # Any pair: call up to 60 % pot
            if owed <= pot * 0.60:
                return {"action": "call"}
            return {"action": "fold"}
        else:
            # Air: fold
            return {"action": "fold"}

    except Exception:
        return {"action": "check"} if state.get("can_check") else {"action": "fold"}
