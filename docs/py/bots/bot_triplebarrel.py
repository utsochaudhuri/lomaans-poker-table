"""
bots/triple_barrel/bot.py — Triple Barrel Bot
Bets 66 % pot every postflop street regardless of hand strength.
Tests PM v3's fold-to-cbet frequency and river call-down discipline.
"""
import random

BOT_NAME   = "TripleBarrel"
BOT_AVATAR = "robot_2"

RANK_ORDER = "23456789TJQKA"


# ── Preflop scoring (Chen approximation) ─────────────────────────────

def _score(hole):
    r1, r2 = hole[0][0], hole[1][0]
    s1, s2 = hole[0][1], hole[1][1]
    v1, v2 = RANK_ORDER.index(r1), RANK_ORDER.index(r2)
    if v1 < v2:
        v1, v2, r1, r2 = v2, v1, r2, r1
    sc = float(v1) / 2
    if r1 == r2:
        sc = max(5.0, float(v1))
    if s1 == s2:
        sc += 2
    gap = v1 - v2
    if   gap == 1: sc += 1
    elif gap == 2: sc -= 1
    elif gap == 3: sc -= 2
    elif gap  > 3: sc -= min(4, gap - 1)
    return min(20.0, max(0.0, sc))


# ── Postflop hand detection ───────────────────────────────────────────

def _has_top_pair_or_better(hole, board):
    """True if hole cards make at least top pair on the board."""
    if not board:
        return False
    hole_r = {c[0] for c in hole}
    board_r = [c[0] for c in board]
    max_bv = max(RANK_ORDER.index(r) for r in board_r)
    # Overpair / top pair via hole card
    for h in hole:
        hv = RANK_ORDER.index(h[0])
        if h[0] in board_r and hv >= max_bv:
            return True
    # Pocket pair above the board
    if hole[0][0] == hole[1][0]:
        pv = RANK_ORDER.index(hole[0][0])
        if pv > max_bv:
            return True
    # Two pair or better: any hole card appears >= 2 times in combined ranks
    from collections import Counter
    cnt = Counter(c[0] for c in hole + board)
    pairs = sum(1 for v in cnt.values() if v >= 2)
    if pairs >= 2:
        return True
    if any(v >= 3 for v in cnt.values()):
        return True
    return False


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

        # ── Preflop: play top 30 % (score >= 6) ──────────────────────
        if street == "preflop":
            sc = _score(hole)
            n_raises = sum(1 for a in state.get("action_log", [])
                           if a.get("action") in ("raise", "all_in"))
            if sc >= 6:
                if can_check:
                    bet = min(int(min_raise + pot * 0.66), stack)
                    return {"action": "raise", "amount": max(min_raise, bet)}
                if n_raises == 0 or owed <= stack:
                    return {"action": "call"} if owed > 0 else {"action": "raise", "amount": min(min_raise, stack)}
            if can_check:
                return {"action": "check"}
            return {"action": "fold"}

        # ── Postflop: always bet 66 % pot ────────────────────────────
        if can_check:
            bet    = int(pot * 0.66)
            amount = min(int(min_raise + bet), stack)
            return {"action": "raise", "amount": max(min_raise, amount)}

        # Facing a raise: call with top pair+, fold otherwise
        if _has_top_pair_or_better(hole, board):
            return {"action": "call"}
        return {"action": "fold"}

    except Exception:
        return {"action": "check"} if state.get("can_check") else {"action": "fold"}
