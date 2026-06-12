"""
Pure-Python drop-in replacement for the `eval7` C extension, used so the
competition engine and bots can run unmodified inside Pyodide (browser
WebAssembly), where compiled extensions aren't available.

Implements exactly the surface the engine and bots use:
    Card(s)          - s like "As", "Td"; str(Card) round-trips
    evaluate(cards)  - 5-7 Card objects -> int score, HIGHER = BETTER
    handtype(score)  - category name: 'High Card', 'Pair', 'Two Pair',
                       'Trips', 'Straight', 'Flush', 'Full House',
                       'Quads', 'Straight Flush'

Scores are self-consistent (correct ordering between any two hands) and the
category is encoded in the top bits, so handtype(evaluate(h)) is exact.
Verified against the real eval7 on randomized 5/6/7-card sets: identical
ordering and categories.
"""

RANKS = "23456789TJQKA"
SUITS = "shdc"

_HANDTYPES = ["High Card", "Pair", "Two Pair", "Trips", "Straight",
              "Flush", "Full House", "Quads", "Straight Flush"]


class Card:
    __slots__ = ("rank", "suit", "_s")

    def __init__(self, s):
        self._s = s
        self.rank = RANKS.index(s[0])    # 0..12
        self.suit = SUITS.index(s[1])    # 0..3

    def __str__(self):
        return self._s

    def __repr__(self):
        return 'Card("%s")' % self._s

    def __eq__(self, other):
        return isinstance(other, Card) and self._s == other._s

    def __hash__(self):
        return hash(self._s)


def handtype(score):
    return _HANDTYPES[score >> 26]


def _straight_top(mask):
    """Highest top-rank of a 5-in-a-row in the rank bitmask, else -1.
    The wheel (A-2-3-4-5) counts with top rank '5' (index 3)."""
    run = 0
    best = -1
    for r in range(13):
        if (mask >> r) & 1:
            run += 1
            if run >= 5:
                best = r
        else:
            run = 0
    if best >= 0:
        return best
    # wheel: A,2,3,4,5
    if mask & 0b1111 == 0b1111 and (mask >> 12) & 1:
        return 3
    return -1


def evaluate(cards):
    cnt = [0] * 13
    suit_cnt = [0] * 4
    for c in cards:
        cnt[c.rank] += 1
        suit_cnt[c.suit] += 1

    rank_mask = 0
    for r in range(13):
        if cnt[r]:
            rank_mask |= 1 << r

    # Flush / straight flush
    for s in range(4):
        if suit_cnt[s] >= 5:
            fmask = 0
            for c in cards:
                if c.suit == s:
                    fmask |= 1 << c.rank
            st = _straight_top(fmask)
            if st >= 0:
                return (8 << 26) | st
            v = 0
            taken = 0
            for r in range(12, -1, -1):
                if (fmask >> r) & 1:
                    v = (v << 4) | r
                    taken += 1
                    if taken == 5:
                        break
            return (5 << 26) | v

    quads = trips = -1
    pairs = []
    for r in range(12, -1, -1):
        n = cnt[r]
        if n == 4 and quads < 0:
            quads = r
        elif n == 3:
            if trips < 0:
                trips = r
            else:
                pairs.append(r)          # second trips plays as the pair
        elif n == 2:
            pairs.append(r)

    if quads >= 0:
        kick = max(r for r in range(13) if cnt[r] and r != quads)
        return (7 << 26) | (quads << 4) | kick

    if trips >= 0 and pairs:
        return (6 << 26) | (trips << 4) | pairs[0]

    st = _straight_top(rank_mask)
    if st >= 0:
        return (4 << 26) | st

    if trips >= 0:
        ks = [r for r in range(12, -1, -1) if cnt[r] and r != trips][:2]
        return (3 << 26) | (trips << 8) | (ks[0] << 4) | ks[1]

    if len(pairs) >= 2:
        p1, p2 = pairs[0], pairs[1]
        kick = max(r for r in range(13) if cnt[r] and r != p1 and r != p2)
        return (2 << 26) | (p1 << 8) | (p2 << 4) | kick

    if pairs:
        p = pairs[0]
        ks = [r for r in range(12, -1, -1) if cnt[r] and r != p][:3]
        return (1 << 26) | (p << 12) | (ks[0] << 8) | (ks[1] << 4) | ks[2]

    v = 0
    taken = 0
    for r in range(12, -1, -1):
        if cnt[r]:
            v = (v << 4) | r
            taken += 1
            if taken == 5:
                break
    return v    # category 0 = High Card
