"""
Browser-side match runner for Lomaan's Table.

Wraps the real competition engine (engine/game.py) in a no-rebuy Sit-and-Go:
bust = eliminated for the rest of the match, exactly like Fullhouse. One seat
is the human; the rest are bots whose decide(state) is called unmodified.

Pyodide is synchronous, so the JS UI drives everything one step at a time:

    t = Table(bot_specs, human_seat, hand_limit, seed)
    t.start_hand()                  -> deals, posts blinds
    ev = t.pump()                   -> advances ONE actor:
          ev.kind == "await_human"  -> render buttons, then call t.human_action(a)
          ev.kind == "bot_action"   -> animate it, pump() again
          ev.kind == "hand_over"    -> show result, then t.next_hand()
    t.next_hand()                   -> knocks out busted seats, rotates button
          -> returns match standings if the match is over

All amounts are plain ints; all snapshots are plain dicts/lists so they cross
the JS<->Python bridge cleanly.
"""

import json as _json
import random

import game as _engine
from game import PokerEngine, STARTING_STACK, SMALL_BLIND, BIG_BLIND

# Bots are imported lazily by id so a syntax error in one can't sink the page.
_BOT_MODULES = {}

_BOT_FILE = {
    "lomaan_improved": "bots.bot_lomaan_improved",
    "lomaan":          "bots.bot_lomaan",
    "shark":           "bots.bot_shark",
    "posexploiter":    "bots.bot_posexploiter",
    "triplebarrel":    "bots.bot_triplebarrel",
    "callingstation":  "bots.bot_callingstation",
    "maniac":          "bots.bot_maniac",
    "minraise":        "bots.bot_minraise",
}

# Reset hooks for stateful bots so reads don't bleed across matches.
_RESET_ATTRS = {
    "_PROFILES": dict, "_LOG_CURSOR": int, "_HAND_SEEN_PF": set,
    "_STEAL_3BET_HAND": bool, "_STEAL_3BET_VS": (lambda: -1),
    "_HAND_START_STACK": dict, "_RESTEAL_BLUFF": bool,
    "_COMBO_PCT": dict,
}


def _load_bot(bot_id):
    if bot_id not in _BOT_MODULES:
        import importlib
        _BOT_MODULES[bot_id] = importlib.import_module(_BOT_FILE[bot_id])
    return _BOT_MODULES[bot_id]


def _reset_bot(mod):
    for name, factory in _RESET_ATTRS.items():
        if hasattr(mod, name):
            try:
                if name == "_STEAL_3BET_VS":
                    setattr(mod, name, -1)
                else:
                    setattr(mod, name, factory())
            except Exception:
                pass


class _Ev(dict):
    """A tiny attr-accessible dict so JS sees plain keys."""
    pass


class Table:
    def __init__(self, bot_specs, human_seat, hand_limit, seed=None):
        """
        bot_specs : list of dicts, one per seat in seat order, e.g.
                    {"kind":"human","name":"You","avatar":"you"} or
                    {"kind":"bot","id":"lomaan","name":"Lomaan","avatar":"robot_3"}
        human_seat: seat index of the human (or -1 for all-bots spectate)
        hand_limit: int number of hands, or 0 for last-man-standing
        """
        self.specs = list(bot_specs)
        self.n_seats = len(self.specs)
        self.human_seat = human_seat
        self.hand_limit = hand_limit
        self.rng = random.Random(seed)

        self.stacks = [STARTING_STACK] * self.n_seats
        self.alive = [True] * self.n_seats
        self.dealer = 0
        self.hand_no = 0

        # per-hand engine state
        self.eng = None
        self.req = None                 # current pending action_request
        self.hand_seats = []            # engine-seat -> table-seat map
        self.hand_result = None
        self.last_actions = {}          # table-seat -> last action label this hand
        self.revealed = {}              # table-seat -> [cards] at showdown
        self.contributions = {}         # table-seat -> chips in this hand (for UI)

        # reset stateful bots at match start
        for sp in self.specs:
            if sp.get("kind") == "bot":
                _reset_bot(_load_bot(sp["id"]))

    # -------------------------------------------------------------- helpers
    def _alive_seats(self):
        return [s for s in range(self.n_seats) if self.alive[s]]

    def _bot_id_for(self, table_seat):
        return "T%d" % table_seat        # stable engine bot_id per table seat

    def _seat_from_botid(self, bid):
        return int(bid[1:])

    def match_over(self):
        if len(self._alive_seats()) <= 1:
            return True
        if self.hand_limit and self.hand_no >= self.hand_limit:
            return True
        return False

    # -------------------------------------------------------------- per hand
    def start_hand(self):
        seats = self._alive_seats()
        if len(seats) < 2:
            return _Ev(kind="match_over", standings=self.standings())

        # dealer must be an alive seat; rotate forward to next alive
        if not self.alive[self.dealer]:
            self.dealer = self._next_alive(self.dealer)

        # engine plays with a compact seat list; map engine-seat -> table-seat
        # ordered starting just after the dealer so positions are natural.
        self.hand_seats = seats[:]      # engine seat i == self.hand_seats[i] table seat
        dealer_engine = self.hand_seats.index(self.dealer)

        bot_ids = [self._bot_id_for(ts) for ts in self.hand_seats]
        stacks = {self._bot_id_for(ts): self.stacks[ts] for ts in self.hand_seats}

        self.hand_no += 1
        self.eng = PokerEngine(
            "web_h%04d" % self.hand_no, bot_ids, dealer_engine,
            starting_stacks=stacks, seed=self.rng.randrange(1 << 30),
        )
        self.last_actions = {}
        self.revealed = {}
        self.hand_result = None
        self.req = self.eng.start_hand()
        self._refresh_contrib()
        return _Ev(kind="hand_started", hand_no=self.hand_no)

    def _next_alive(self, seat):
        for off in range(1, self.n_seats + 1):
            s = (seat + off) % self.n_seats
            if self.alive[s]:
                return s
        return seat

    def _refresh_contrib(self):
        self.contributions = {}
        for p in self.eng.players:
            ts = self.hand_seats[p.seat]
            self.contributions[ts] = p.total_invested

    # ------------------------------------------------------ engine-seat view
    def _engine_seat_of_request(self):
        return self.req["seat_to_act"]

    def _table_seat_of_request(self):
        return self.hand_seats[self.req["seat_to_act"]]

    def _decorate_request(self, eng_state):
        """Add dealer_seat (engine omits it) so position-aware bots work."""
        st = dict(eng_state)
        st["dealer_seat"] = self.eng.dealer_seat
        return st

    # -------------------------------------------------------------- stepping
    def pump(self):
        """Advance exactly one actor, or report a boundary."""
        if self.req is None:
            return _Ev(kind="idle")

        if self.req.get("type") == "hand_complete":
            return self._finish_hand()

        ts = self._table_seat_of_request()

        if ts == self.human_seat:
            return _Ev(kind="await_human", request=self._human_view())

        # bot turn
        mod = _load_bot(self.specs[ts]["id"])
        state = self._decorate_request(self.req)
        try:
            action = mod.decide(state)
        except Exception:
            action = {"action": "check"} if state.get("can_check") else {"action": "fold"}
        return self._apply(ts, action)

    def human_action(self, action):
        ts = self._table_seat_of_request()
        if ts != self.human_seat:
            return _Ev(kind="idle")
        return self._apply(ts, dict(action))

    def _apply(self, table_seat, action):
        eng_seat = self.req["seat_to_act"]
        owed = self.req.get("amount_owed", 0)
        pot_before = self.eng.pot
        label, amt = self._label(action, owed)
        self.req = self.eng.apply_action(eng_seat, action)
        self._refresh_contrib()
        self.last_actions[table_seat] = label
        ev = _Ev(
            kind="bot_action" if table_seat != self.human_seat else "human_done",
            seat=table_seat, action=label, amount=amt,
            pot=self.eng.pot, stack=self.stacks_now(table_seat),
        )
        if self.req.get("type") == "hand_complete":
            ev["hand_ending"] = True
        return ev

    def _label(self, action, owed):
        a = action.get("action", "fold")
        amt = int(action.get("amount", 0) or 0)
        if a == "all_in":
            return "all-in", amt
        if a == "raise":
            return "raise", amt
        if a == "call":
            return "call", owed
        if a == "check":
            return "check", 0
        return "fold", 0

    def stacks_now(self, table_seat):
        eng_seat = self.hand_seats.index(table_seat)
        return self.eng.players[eng_seat].stack

    # -------------------------------------------------------------- finishing
    def _finish_hand(self):
        res = self.req
        # sync stacks back to the table
        for bid, s in res.get("final_stacks", {}).items():
            self.stacks[self._seat_from_botid(bid)] = s
        # reveal at showdown
        rev = {}
        for bid, cards in (res.get("revealed_cards") or {}).items():
            rev[self._seat_from_botid(bid)] = cards
        self.revealed = rev
        winners = []
        for w in res.get("winners", []):
            ts = self._seat_from_botid(w["bot_id"])
            winners.append({"seat": ts, "amount": w["amount"],
                            "pot_type": w.get("pot_type", "main")})
        self.hand_result = {
            "winners": winners,
            "revealed": rev,
            "board": res.get("community_cards", []),
            "showdown": res.get("showdown", False),
            "hand_strengths": {self._seat_from_botid(k): v
                               for k, v in (res.get("hand_strengths") or {}).items()},
        }
        self.req = None
        return _Ev(kind="hand_over", result=self.hand_result)

    def next_hand(self):
        """Knock out busts, rotate the button, report match state."""
        for s in range(self.n_seats):
            if self.alive[s] and self.stacks[s] <= 0:
                self.alive[s] = False
        if self.match_over():
            return _Ev(kind="match_over", standings=self.standings())
        self.dealer = self._next_alive(self.dealer)
        return _Ev(kind="ready", hands_left=self._hands_left())

    def _hands_left(self):
        if not self.hand_limit:
            return -1
        return max(0, self.hand_limit - self.hand_no)

    def _live_stack(self, s):
        """Engine stack while a hand is in progress (so committed chips show
        immediately), otherwise the settled table stack."""
        if (self.eng is not None and s in self.hand_seats and self.alive[s]):
            return self.eng.players[self.hand_seats.index(s)].stack
        return self.stacks[s]

    def standings(self):
        rows = []
        for s in range(self.n_seats):
            st = self._live_stack(s)
            rows.append({
                "seat": s,
                "name": self.specs[s]["name"],
                "stack": st,
                "alive": self.alive[s],
                "delta": st - STARTING_STACK,
                "is_human": s == self.human_seat,
            })
        rows.sort(key=lambda r: (r["alive"], r["stack"]), reverse=True)
        for i, r in enumerate(rows):
            r["rank"] = i + 1
        return rows

    # -------------------------------------------------------------- UI views
    def _human_view(self):
        st = self.req
        owed = st.get("amount_owed", 0)
        stack = st.get("your_stack", 0)
        min_to = st.get("min_raise_to", BIG_BLIND)
        return {
            "street": st["street"],
            "your_cards": st["your_cards"],
            "board": st["community_cards"],
            "pot": st["pot"],
            "owed": owed,
            "stack": stack,
            "can_check": st["can_check"],
            "min_raise_to": min_to,
            "max_raise_to": stack + st.get("your_bet_this_street", 0),
            "current_bet": st.get("current_bet", 0),
            "bet_this_street": st.get("your_bet_this_street", 0),
        }

    def snapshot(self):
        """Full table state for rendering between/within hands."""
        seats = []
        for s in range(self.n_seats):
            in_hand = (self.eng is not None and s in self.hand_seats
                       and self.alive[s])
            folded = False
            all_in = False
            bet = 0
            # During a hand, show the engine's LIVE stack so chips committed
            # this hand are subtracted immediately (bet 700 -> stack drops 700
            # at once, and stays down across streets until the hand settles).
            stack_shown = self.stacks[s]
            if in_hand:
                es = self.hand_seats.index(s)
                p = self.eng.players[es]
                folded = p.is_folded
                all_in = p.is_all_in
                bet = p.bet_this_street
                stack_shown = p.stack
            cards = None
            if s == self.human_seat and self.eng is not None and in_hand:
                es = self.hand_seats.index(s)
                cards = [str(c) for c in self.eng.players[es].hole_cards]
            elif s in self.revealed:
                cards = self.revealed[s]
            seats.append({
                "seat": s,
                "name": self.specs[s]["name"],
                "avatar": self.specs[s].get("avatar", "robot_1"),
                "kind": self.specs[s]["kind"],
                "is_human": s == self.human_seat,
                "stack": stack_shown,
                "alive": self.alive[s],
                "in_hand": in_hand,
                "folded": folded,
                "all_in": all_in,
                "bet": bet,
                "cards": cards,
                "last_action": self.last_actions.get(s),
                "is_dealer": s == self.dealer,
            })
        active_seat = -1
        if self.req is not None and self.req.get("type") != "hand_complete":
            active_seat = self._table_seat_of_request()
        return {
            "seats": seats,
            "board": ([str(c) for c in self.eng.community_cards]
                      if self.eng is not None else []),
            "pot": self.eng.pot if self.eng is not None else 0,
            "street": self.eng.street if self.eng is not None else "preflop",
            "dealer": self.dealer,
            "active_seat": active_seat,
            "hand_no": self.hand_no,
            "hand_limit": self.hand_limit,
            "small_blind": SMALL_BLIND,
            "big_blind": BIG_BLIND,
        }


# A module-level handle the JS side pokes at (single active table).
TABLE = None


def new_match(specs_json, human_seat, hand_limit, seed):
    global TABLE
    specs = _json.loads(specs_json)
    TABLE = Table(specs, human_seat, hand_limit, seed if seed else None)
    return True


def roster():
    """Static metadata for the pre-game bot picker."""
    return _json.dumps([
        {"id": "lomaan_improved", "name": "Lomaan v2",
         "tag": "Hardest", "avatar": "robot_4",
         "blurb": "The post-competition rebuild: range-based exploits, dynamic gating, SPR-aware commitment."},
        {"id": "lomaan", "name": "Lomaan",
         "tag": "Top 80", "avatar": "robot_3",
         "blurb": "The exact Qualifier II submission. Survive first, extract value second."},
        {"id": "shark", "name": "The Shark",
         "tag": "Tight-aggressive", "avatar": "robot_5",
         "blurb": "Plays a tight range, value-bets in position. A disciplined regular."},
        {"id": "posexploiter", "name": "PosExploiter",
         "tag": "Positional", "avatar": "robot_6",
         "blurb": "Raises any two in position and barrels hard; nitty out of position."},
        {"id": "triplebarrel", "name": "TripleBarrel",
         "tag": "Maniac bluffer", "avatar": "robot_2",
         "blurb": "Fires 66% pot on every street, every hand. Punish it by calling down."},
        {"id": "callingstation", "name": "CallingStation",
         "tag": "Passive", "avatar": "robot_7",
         "blurb": "Calls almost anything, never folds a pair. Value-bet relentlessly, never bluff."},
        {"id": "maniac", "name": "Maniac",
         "tag": "All-in", "avatar": "robot_2",
         "blurb": "Jams any top-55% hand preflop. A coin-flip merchant."},
        {"id": "minraise", "name": "MinRaise",
         "tag": "Simple", "avatar": "robot_1",
         "blurb": "Always min-raises preflop, half-pots postflop. A predictable baseline."},
    ])
