"""Core-and-ladder BTC bot with a crash brake (agent-fun/bars-replay/v1).

The dev window is 1,440 one-minute cbBTC bars that drift up about
+0.2 bps per bar with 7 bps of noise per bar. A full-size round trip
costs roughly 13-26 bps in fees, slippage and impact, so short
mean-reversion scalps barely pay for themselves, while simply being
long captures the drift. The bot is therefore long-biased, with a
ladder that adds a little mean-reversion alpha on top and a brake
that gets it out of a sharp fall.

How it decides, per bar (all prices are the harness's integer raw
closes; returns are integer basis points, so the same bars always
produce the same orders):

  * Core: 80% of equity in CBBTC. It is bought on the first tradable
    batch and then topped up whenever its value falls at least $25
    short of 80% of equity (a dip top-up). It is never sold except
    by the brake.
  * Ladder: up to four $100 slices. A slice is bought when a slot is
    free, at least two bars have passed since the last buy, the close
    sits at least 5 bps under its 30-bar mean (a dip, not a top),
    and the 120-bar return is no worse than -50 bps (not a falling
    market). A slice is sold after 480 bars, or once it is 150 bps
    above its fill price, or once it is 200 bps below it. Slices due
    for sale go out as one combined order; if that sale would be
    under the $100 minimum notional, the oldest not-yet-due slice is
    added, then core quantity, so a sale is never rejected for being
    too small.
  * Brake: if the 360-bar return reaches -300 bps, everything is
    sold at once and the bot stays flat until the 60-bar return
    reaches +150 bps, a genuine recovery rather than noise; then the
    core is bought back to 80% of equity and the ladder resumes.
    The brake never fired on the dev window (worst 360-bar return
    there was -125 bps); on a mirrored falling copy of the window it
    cut the loss from -$28.89 to -$19.90.

Everything is deterministic: every decision comes from the bars and
fills the harness sends plus the fixed parameters below. No clock,
environment, or randomness is read.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- fixed parameters (tuned on the kit's dev window, see README) ---
CORE_BPS = 8000               # core size: 80% of equity
CORE_TOPUP_MIN_UNITS = 25_000_000   # top the core up only when $25+ short
SLICE_QUOTE_UNITS = 100_000_000    # one ladder slice: $100 (quote scale 6)
MAX_SLICES = 4                # ladder slots
HOLD_BARS = 480               # bars a slice is held before it is sold
TAKE_BPS = 150                # sell a slice once it is this far above its fill
STOP_BPS = 200                # sell a slice once it is this far below its fill
DIP_BPS = 5                   # buy a slice only this far under the 30-bar mean
MEAN_BARS = 30                # bars in the dip mean
LADDER_TREND_BARS = 120       # bars in the ladder's falling-market filter
LADDER_TREND_FLOOR_BPS = -50  # buy a slice only while this return is above this
BUY_SPACING_BARS = 2          # minimum bars between ladder buys
BRAKE_BARS = 360              # bars in the brake's return
BRAKE_BPS = -300              # sell everything once this return is this deep
REENTER_BARS = 60             # bars in the brake's re-entry return
REENTER_BPS = 150             # buy the core back once this return is this high
MAX_SLIPPAGE_BPS = 200        # per-order cap vs the latest close
MIN_NOTIONAL_UNITS = 100_000_000   # $100: the smallest sell the replay accepts


class Slice:
    """One ladder buy: its filled quantity, fill price and fill batch."""

    __slots__ = ("qty", "price", "seq")

    def __init__(self, qty, price, seq):
        self.qty = qty
        self.price = price
        self.seq = seq


class CoreLadderBot:
    def __init__(self):
        self.history = []       # raw closes, oldest first
        self.core_qty = 0       # quantity bought as the core position
        self.core_pending = None  # client_id of the core buy, while unfilled
        self.slices = []        # open ladder slices, oldest first
        self.pending_buys = {}  # client_id -> "slice" (ladder buys awaiting fill)
        self.pending_sell = None  # (client_id, [slices], core_qty_taken)
        self.braked = False     # True after the brake fired, until re-entry
        self.last_buy_seq = -10 ** 9
        self.next_id = 1

    def _new_id(self, prefix):
        cid = "%s%d" % (prefix, self.next_id)
        self.next_id += 1
        return cid

    def _ret_bps(self, bars_back):
        """Return over the last bars_back bars, in bps, or None."""
        if len(self.history) <= bars_back:
            return None
        now = self.history[-1]
        then = self.history[-1 - bars_back]
        return now * 10000 // then - 10000

    def _mean(self, bars):
        if len(self.history) < bars:
            return None
        return sum(self.history[-bars:]) // bars

    def _apply_fills(self, state, batch):
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL:
                continue
            cid = fill.get("client_id")
            status = fill.get("status")
            if status == "filled":
                qty = int(fill["qty"])
                price = int(fill["price"])
                if cid == self.core_pending:
                    self.core_qty += qty
                    self.core_pending = None
                elif cid in self.pending_buys:
                    del self.pending_buys[cid]
                    self.slices.append(Slice(qty, price, batch["seq"]))
                elif self.pending_sell is not None and cid == self.pending_sell[0]:
                    self.pending_sell = None
            elif status == "rejected":
                # A rejected buy simply never happened; a rejected sell
                # leaves its slices (and core top-up) in place to retry.
                if cid == self.core_pending:
                    self.core_pending = None
                elif cid in self.pending_buys:
                    del self.pending_buys[cid]
                elif self.pending_sell is not None and cid == self.pending_sell[0]:
                    sold_slices, core_taken = self.pending_sell[1], self.pending_sell[2]
                    self.slices.extend(sold_slices)
                    self.slices.sort(key=lambda s: s.seq)
                    self.core_qty += core_taken
                    self.pending_sell = None
                    # A rejected brake sell means the brake never took
                    # effect: stay in the market.
                    self.braked = False

    def on_batch(self, state, batch):
        self._apply_fills(state, batch)
        if not any(bar["symbol"] == SYMBOL for bar in batch["bars"]):
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.history.append(close)
        if len(self.history) > max(MEAN_BARS, LADDER_TREND_BARS,
                                   BRAKE_BARS, REENTER_BARS) + 1:
            self.history.pop(0)
        if state.warming_up:
            return []
        if self.pending_sell is not None:
            return []

        # --- crash brake: a deep 6-hour fall sells everything ---
        brake_ret = self._ret_bps(BRAKE_BARS)
        if not self.braked and brake_ret is not None and brake_ret <= BRAKE_BPS:
            held = state.positions.get(SYMBOL)
            if held is not None and held.qty > 0:
                cid = self._new_id("brake")
                self.pending_sell = (cid, list(self.slices), self.core_qty)
                self.slices = []
                self.core_qty = 0
                self.braked = True
                return [{
                    "side": "sell", "client_id": cid, "symbol": SYMBOL,
                    "qty": held.qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
        if self.braked:
            reenter_ret = self._ret_bps(REENTER_BARS)
            if reenter_ret is None or reenter_ret < REENTER_BPS:
                return []
            self.braked = False

        # --- core: hold 80% of equity, topping up after dips ---
        core_value = state.value(SYMBOL, self.core_qty, close)
        target = state.equity * CORE_BPS // 10000
        need = target - core_value
        if (need >= CORE_TOPUP_MIN_UNITS and self.core_pending is None
                and state.cash >= need):
            cid = self._new_id("core")
            self.core_pending = cid
            return [{
                "side": "buy", "client_id": cid, "symbol": SYMBOL,
                "notional_quote_units": need,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]

        # --- ladder sells: slices held HOLD_BARS, taken profit, or stopped ---
        due = []
        for s in self.slices:
            aged = state.seq - s.seq >= HOLD_BARS
            ret = close * 10000 // s.price - 10000
            if aged or ret >= TAKE_BPS or ret <= -STOP_BPS:
                due.append(s)
        if due:
            sell_qty = sum(s.qty for s in due)
            rest = [s for s in self.slices if s not in due]
            # Top up until the sale clears the $100 minimum notional.
            while state.value(SYMBOL, sell_qty, close) < MIN_NOTIONAL_UNITS and rest:
                extra = rest.pop(0)
                sell_qty += extra.qty
                due.append(extra)
            core_taken = 0
            if state.value(SYMBOL, sell_qty, close) < MIN_NOTIONAL_UNITS and self.core_qty > 0:
                held_qty = state.positions.get(SYMBOL).qty if state.positions.get(SYMBOL) else 0
                need_value = MIN_NOTIONAL_UNITS - state.value(SYMBOL, sell_qty, close)
                # value = qty * price * 10^6 // 10^(8+5), so qty = value * 10^7 // price
                need_qty = need_value * 10 ** 7 // close if close else 0
                take = min(need_qty, self.core_qty, held_qty - sell_qty)
                if take > 0:
                    sell_qty += take
                    core_taken = take
            if sell_qty > 0 and state.value(SYMBOL, sell_qty, close) >= MIN_NOTIONAL_UNITS:
                cid = self._new_id("sell")
                self.pending_sell = (cid, list(due), core_taken)
                for s in due:
                    self.slices.remove(s)
                self.core_qty -= core_taken
                return [{
                    "side": "sell", "client_id": cid, "symbol": SYMBOL,
                    "qty": sell_qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]

        # --- ladder buys: one $100 dip slice per open slot, spaced out ---
        mean = self._mean(MEAN_BARS)
        trend = self._ret_bps(LADDER_TREND_BARS)
        open_slots = MAX_SLICES - len(self.slices) - len(self.pending_buys)
        if (open_slots > 0
                and state.seq - self.last_buy_seq >= BUY_SPACING_BARS
                and state.cash >= SLICE_QUOTE_UNITS
                and mean is not None
                and close * 10000 <= mean * (10000 - DIP_BPS)
                and (trend is None or trend >= LADDER_TREND_FLOOR_BPS)):
            cid = self._new_id("buy")
            self.pending_buys[cid] = "slice"
            self.last_buy_seq = state.seq
            return [{
                "side": "buy", "client_id": cid, "symbol": SYMBOL,
                "notional_quote_units": SLICE_QUOTE_UNITS,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]

        return []


BOT = CoreLadderBot()
makefun_bars.run(BOT.on_batch)
