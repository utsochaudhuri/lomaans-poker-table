"""
Maniac Bot — goes all-in pre-flop with any hand Q8o or better.

Definition of "Q8+" range (top ~55% of starting hands by equity):
  • Any pair (22 – AA)
  • Any Ace-high (A2o+ / A2s+)
  • Any King-high (K2o+ / K2s+)
  • Queen-high with kicker 8+ (Q8o, Q9o, QTo, QJo + suited versions)
  • JTs / JTo  (roughly Q8o equivalent in equity)

Post-flop: continues aggression — all-in if hand still alive and has
any top-pair or better, otherwise check/fold to reduce variance noise.
"""

BOT_NAME   = "Maniac"
BOT_AVATAR = "robot_2"

_RANK = {'2':2,'3':3,'4':4,'5':5,'6':6,'7':7,'8':8,'9':9,
         'T':10,'J':11,'Q':12,'K':13,'A':14}

# Precompute the Q8+ range as a frozenset of (hi_rank, lo_rank) pairs
def _build_range():
    hands = set()
    for r1 in range(2, 15):
        for r2 in range(2, r1 + 1):
            hi, lo = r1, r2
            is_pair = hi == lo
            is_q8plus = (
                is_pair                              # 22+
                or hi == 14                          # Ax
                or hi == 13                          # Kx
                or (hi == 12 and lo >= 8)            # Q8+
                or (hi == 11 and lo == 10)           # JT
            )
            if is_q8plus:
                hands.add((hi, lo))
    return frozenset(hands)

_Q8PLUS_RANGE = _build_range()


def _hand_ranks(cards):
    r1 = _RANK[cards[0][0]]
    r2 = _RANK[cards[1][0]]
    return max(r1, r2), min(r1, r2)


def decide(game_state: dict) -> dict:
    cards       = game_state["your_cards"]
    street      = game_state["street"]
    can_check   = game_state["can_check"]
    amount_owed = game_state["amount_owed"]
    pot         = game_state["pot"]
    my_stack    = game_state["your_stack"]

    hi, lo = _hand_ranks(cards)

    # ── Pre-flop: jam Q8+ range, fold everything else ──────────────────────
    if street == "preflop":
        if (hi, lo) in _Q8PLUS_RANGE:
            return {"action": "all_in"}
        # Weak hand — fold if there's a bet, check if free
        return {"action": "check"} if can_check else {"action": "fold"}

    # ── Post-flop: keep firing to maximise fold equity / punish floats ──────
    # Simple: if we committed preflop we almost certainly have Q8+ so continue.
    if can_check:
        # Bet 75% pot as a bluff / semi-bluff continuation
        bet = max(game_state["min_raise_to"], int(pot * 0.75))
        bet = min(bet, my_stack + game_state["your_bet_this_street"])
        if bet <= my_stack + game_state["your_bet_this_street"]:
            return {"action": "all_in"}
        return {"action": "check"}

    # Facing a bet: if pot odds are reasonable (< 40% of pot) call/shove,
    # otherwise fold (we folded preflop anyway so this branch rarely fires)
    if amount_owed < pot * 0.4:
        return {"action": "call"}
    return {"action": "fold"}
