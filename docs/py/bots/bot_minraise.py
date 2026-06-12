"""
bots/min_raise/bot.py — Min-Raise Bot
Always min-raises preflop; bets exactly half-pot postflop.
Tests PM v3's blind defence width and response to weak sizing.
"""

BOT_NAME   = "MinRaise"
BOT_AVATAR = "robot_2"


def decide(state: dict) -> dict:
    try:
        street    = state["street"]
        pot       = state["pot"]
        owed      = state["amount_owed"]
        stack     = state["your_stack"]
        can_check = state["can_check"]
        min_raise = state["min_raise_to"]

        # ── Preflop: always min-raise ─────────────────────────────────
        if street == "preflop":
            if min_raise <= stack:
                return {"action": "raise", "amount": min_raise}
            if owed < stack:
                return {"action": "call"}
            return {"action": "all_in"}

        # ── Postflop: bet half-pot; call if pot odds >= 3:1 ───────────
        if can_check:
            bet    = max(1, int(pot * 0.50))
            amount = min(int(min_raise + bet), stack)
            return {"action": "raise", "amount": max(min_raise, amount)}

        # Facing a bet: call when pot:call >= 3:1 (call amount <= pot/3)
        if owed > 0 and pot / owed >= 3.0:
            return {"action": "call"}
        return {"action": "fold"}

    except Exception:
        return {"action": "check"} if state.get("can_check") else {"action": "fold"}
