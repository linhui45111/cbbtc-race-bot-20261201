"""Trend-riding cbBTC bot for the bars-replay/v1 harness.

Strategy (original design): stay invested in cbBTC while a slow trend
filter says the market is in an uptrend, and sit in cash otherwise.

Why this shape: a round trip through the pool costs roughly 26 bps in
fees, slippage and price impact, so the bot trades rarely and in full
size. The trend is read from a 6-hour exponential moving average of
one-minute closes plus that average's own slope over the last hour.
A switch of stance (cash -> invested or invested -> cash) needs the
new trend reading to persist for a run of consecutive bars, which
keeps sideways chop from whipsawing the bot in and out. A hard stop
leaves the position at once if it falls 7% under its cost, and a
lockout then keeps the bot out until the market has had hours to
settle, so a fast crash is not ridden down while the slow average
catches up. If a position is held below the target size when the
trend confirms (a partial fill, or the probe below grown into a real
position), the bot tops it up to size.

One small exception keeps the bot a participant on a day the trend
filter never blesses: if most of the window has passed with no trade
at all, it places one small probe trade (5% of equity) at the first
hour whose momentum is not negative, and then simply holds it under
the hard stop. The probe risks very little and keeps the entry
inside the race's guardrails (at least one trade, small drawdown)
instead of certainly ranking below every bot that traded.

New entries stop near the end of the window, where a fresh round
trip cannot pay for itself. Everything is decided from the bars
themselves: no clock, no network, no randomness, so two runs over
the same window answer byte for byte the same.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# Trend reading.
EMA_SPAN = 360            # 6 hours of one-minute closes
SLOPE_LAG = 60            # slopes and momentum are read over the last hour
MIN_HISTORY = 180         # bars of history before the first entry
CONFIRM_BARS = 30         # a new trend reading must persist this long

# Position management.
ENTRY_FRACTION_BPS = 9800  # invest 98% of equity on an entry
STOP_DROP_BPS = 700        # leave at once 7% under the position's cost
LOCKOUT_BARS = 240         # bars in cash after a hard stop
ENTRY_CUTOFF_BARS = 40     # no fresh entries in the window's last bars
WINDOW_BARS = 1440         # a scored window is 24 hours of minutes
MAX_SLIPPAGE_BPS = 150     # bound a fill's move from the latest close
MIN_NOTIONAL = 1_000_000   # a buy spends at least 1 USDC

# The participation probe.
PROBE_FROM_BARS = 1200         # arm the probe this deep into the window
PROBE_FRACTION_BPS = 500       # a probe risks 5% of equity


class TrendRider:
    """The bot's memory: the moving average, the stance, the counters."""

    def __init__(self):
        self.ema = None
        self.ema_trail = deque(maxlen=SLOPE_LAG + 1)
        self.close_trail = deque(maxlen=SLOPE_LAG + 1)
        self.bars_seen = 0        # scored bars carrying a CBBTC bar
        self.up_run = 0           # consecutive bars reading uptrend
        self.down_run = 0         # consecutive bars reading downtrend
        self.invested_stance = False
        self.lockout_left = 0
        self.traded = False       # a position has been observed held
        self.probe_armed = False  # a probe buy has been sent, not yet filled
        self.probe_position = False

    def note_close(self, close):
        """Fold one scored bar's close into the trend reading."""
        if self.ema is None:
            self.ema = float(close)
        else:
            k = 2.0 / (EMA_SPAN + 1)
            self.ema += k * (close - self.ema)
        self.ema_trail.append(self.ema)
        self.close_trail.append(close)
        self.bars_seen += 1
        trend_up = self._trend_up(close)
        if trend_up is True:
            self.up_run += 1
            self.down_run = 0
        elif trend_up is False:
            self.down_run += 1
            self.up_run = 0
        if self.lockout_left > 0:
            self.lockout_left -= 1

    def _trend_up(self, close):
        """True in an uptrend, False in a downtrend, None while undecided."""
        if self.bars_seen < MIN_HISTORY or len(self.ema_trail) <= SLOPE_LAG:
            return None
        above = close > self.ema
        rising = self.ema >= self.ema_trail[0]
        return above and rising

    def _hour_momentum_flat_or_up(self):
        """True when the last hour's close is no lower than it began."""
        return len(self.close_trail) > SLOPE_LAG and self.close_trail[-1] >= self.close_trail[0]

    def refresh_stance(self):
        """Let a persisted trend reading change the stance."""
        if not self.invested_stance and self.up_run >= CONFIRM_BARS:
            self.invested_stance = True
        elif self.invested_stance and self.down_run >= CONFIRM_BARS:
            self.invested_stance = False

    def orders(self, state):
        """The orders this batch calls for, read off the live account."""
        holding = state.positions.get(SYMBOL)
        close = state.close(SYMBOL)
        if holding is not None:
            self.traded = True
            if not self.invested_stance and self.probe_armed:
                self.probe_position = True
            if close is not None:
                value = state.value(SYMBOL, holding.qty)
                if value * 10000 <= holding.cost * (10000 - STOP_DROP_BPS):
                    # Hard stop: out now, and stay out while the lockout runs.
                    self.invested_stance = False
                    self.probe_armed = False
                    self.probe_position = False
                    self.up_run = 0
                    self.lockout_left = LOCKOUT_BARS
                    return [self._sell_all(holding.qty)]
        self.refresh_stance()
        if holding is not None:
            if not self.invested_stance:
                if self.probe_position:
                    return []  # the probe rides to the end under its stop
                return [self._sell_all(holding.qty)]
            self.probe_armed = False
            self.probe_position = False
            return [self._top_up(state, holding)]
        self.probe_position = False
        if self.lockout_left > 0:
            return []
        if self.bars_seen > WINDOW_BARS - ENTRY_CUTOFF_BARS:
            return []
        if self.invested_stance:
            self.probe_armed = False
            return [self._buy(state, ENTRY_FRACTION_BPS)]
        if (
            not self.traded
            and self.bars_seen >= PROBE_FROM_BARS
            and self._hour_momentum_flat_or_up()
        ):
            order = self._buy(state, PROBE_FRACTION_BPS)
            if order is not None:
                self.probe_armed = True
            return [order]
        return []

    def _buy(self, state, fraction_bps):
        target = state.equity * fraction_bps // 10000
        room = state.weight_room(SYMBOL)
        notional = min(state.cash, target, room)
        if notional < MIN_NOTIONAL:
            return None
        return {
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _top_up(self, state, holding):
        """Bring an undersized confirmed position up to the entry size."""
        target = state.equity * ENTRY_FRACTION_BPS // 10000
        value = state.value(SYMBOL, holding.qty)
        if value * 10 >= target * 9:
            return None
        room = state.weight_room(SYMBOL)
        notional = min(state.cash, target - value, room)
        if notional < MIN_NOTIONAL:
            return None
        return {
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    @staticmethod
    def _sell_all(qty):
        return {
            "side": "sell",
            "symbol": SYMBOL,
            "qty": qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


RIDER = TrendRider()


def on_batch(state, batch):
    """Answer one batch: learn its bar, then act on the account it shows."""
    bar = None
    for candidate in batch["bars"]:
        if candidate["symbol"] == SYMBOL:
            bar = candidate
    if bar is not None:
        RIDER.note_close(int(bar["c"]))
    if state.warming_up:
        return []
    decided = RIDER.orders(state)
    return [order for order in decided if order is not None]


makefun_bars.run(on_batch)
