# BTC Ledger bot: "BTC Keeper" — capital preservation first, breadth-momentum trend
# insurance second. Python 3.13, standard library only, exact integer arithmetic throughout
# (no float ever touches a price, a balance or a signal), so two runs on the same candles
# give byte-identical decisions.
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way:
#   In : {"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...","close":"...","volume":"0"}
#        one closed 15-minute candle per line, prices decimal integer strings in pBTC
#        (10^-12 BTC) per whole unit, steps in the order ETH, SOL, RAY.
#   Out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}, N a whole
#        number 20..100 = percent of total holdings; fills at the asset's next candle open
#        with a 0.3% fee. Anything malformed counts as a hold.
# The score is final BTC x (1 - worst drawdown of the equity curve), and an entry needs at
# least one filled trade to be prize-eligible. STRATEGY.md at the repository root says how
# this bot decides; the short version: sit in BTC (equity pinned at 1.0, no drawdown) unless
# the whole alt complex is unambiguously rising against BTC, ride that with tight stops,
# and make one small late trade if nothing ever qualified, purely for eligibility.
#
# The bot mirrors the replay's accounting (BTC balance, quantities, pending fills, latest
# closes) so its equity estimate and order sizing track the engine's own numbers.

import json
import sys
from collections import deque

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
QTY = 10 ** 12

# --- parameters (all thresholds in basis points of a ratio, sizes in percent of equity) ---
LB = 96                 # momentum lookback: 96 steps = 24h
TRIG_MEDIAN_BPS = 300   # breadth trigger: median 24h momentum above +3.0%
TRIG_MIN_BPS = 150      # ... and the weakest asset above +1.5%
TRIG_PERSIST = 2        # trigger must hold on 2 consecutive steps before entering
SPIKE_LB = 16           # anti-chase: momentum over the last 16 steps (4h)
SPIKE_BPS = 250         # ... above +2.5% ...
SPIKE_FRAC = 45         # ... while making up >45% of the 24h move = a vertical spike: skip
ALLOC = 30              # percent of equity per ridden asset
MAX_POS = 2             # ride at most the two strongest assets
TRAIL_BPS = 300         # per-asset trailing stop: 3.0% below its peak close since entry
EXIT_MOM_BPS = -50      # exit an asset whose 24h momentum falls below -0.5%
DD_STOP_BPS = 125       # equity breaker: 1.25% below the equity peak flattens all and stops.
                        # The trigger sits below the drawdown the score can afford on purpose:
                        # the breaker decides on a close but fills at the next step's open, one
                        # asset line at a time, so at a 1.5% trigger the realised worst drawdown
                        # over 121 stress windows was 1.64%. At 1.25% it is 1.58% and the worst
                        # window's score rises (0.9709 -> 0.9735), while windows that never reach
                        # the trigger are untouched (the practice ride peaks at 1.06%). The whole
                        # 1.10-1.30% band measures the same; 1.0% is too tight (it fires inside
                        # the practice ride and cuts its final BTC), so 1.25% is the middle.
COOLDOWN = 16           # steps before an exited asset can be re-entered
LAST_ENTRY_STEP = 258   # no new entries after this step (the window has 288)
FLATTEN_STEP = 280      # everything is sold from this step
INSURANCE_STEP = 190    # if no trade has filled by here, make one small eligibility trade
INSURANCE_PCT = 20
INSURANCE_HOLD = 2      # steps to hold the insurance position

HOLD = {"action": "hold"}


def _value(q, p):
    return q * p // QTY


def _after_fee(x):
    return x * 9970 // 10000


class Bot:
    def __init__(self):
        self.closes = {}        # asset -> deque of closes (pBTC ints)
        self.latest = {}        # asset -> latest close
        self.qty = {}           # asset -> quantity held (replica)
        self.btc = PBTC         # BTC balance (replica)
        self.pending = {}       # asset -> (side, amount, decided_t); buy amount = spend, sell = qty
        self.entry_peak = {}    # asset -> peak close since entry
        self.last_exit_step = {}
        self.equity_peak = PBTC
        self.stopped = False
        self.step = -1
        self.last_t = None
        self.trades = 0
        self.trig_count = 0
        self.trig_step = -1
        self.insurance_state = 0    # 0 none, 1 in flight, 2 done
        self.insurance_asset = None
        self.insurance_exit_step = None

    # -- replica accounting ----------------------------------------------------
    def _equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += _value(q, self.latest[a])
        return e

    def _pending_buy_spend(self):
        return sum(amt for (side, amt, _t) in self.pending.values() if side == "buy")

    def _resolve_pending(self, asset, candle):
        pend = self.pending.pop(asset, None)
        if pend is None:
            return
        side, amount, t0 = pend
        if candle["t"] != t0 + STEP_MS:
            # The order was rejected (its asset had no candle at the next step). An
            # insurance buy that never filled is retried later; a filled insurance
            # position whose sell was rejected is simply sold again on a later line.
            if side == "buy" and self.insurance_state == 1 and asset == self.insurance_asset:
                self.insurance_state = 0
                self.insurance_asset = None
            return
        op = candle["o"]
        if side == "buy":
            q = _after_fee(amount) * QTY // op
            if q == 0:
                if self.insurance_state == 1 and asset == self.insurance_asset:
                    self.insurance_state = 0
                    self.insurance_asset = None
                return
            self.btc -= amount
            self.qty[asset] = self.qty.get(asset, 0) + q
            self.entry_peak[asset] = candle["c"]
            self.trades += 1
            if self.insurance_state == 1 and asset == self.insurance_asset:
                self.insurance_exit_step = self.step + INSURANCE_HOLD
        else:
            self.btc += _after_fee(_value(amount, op))
            self.qty[asset] -= amount
            if self.qty[asset] <= 0:
                self.qty[asset] = 0
                self.entry_peak.pop(asset, None)
                self.last_exit_step[asset] = self.step
            self.trades += 1
            if self.insurance_state == 1 and asset == self.insurance_asset:
                self.insurance_state = 2

    # -- orders (record the pending order exactly as the engine will book it) ---
    def _buy(self, asset, pct, equity):
        spend = equity * pct // 100
        if spend <= 0 or spend > self.btc - self._pending_buy_spend():
            return HOLD
        self.pending[asset] = ("buy", spend, self.last_t)
        return {"action": "buy", "pct": pct}

    def _sell(self, asset, pct, equity):
        left = self.qty.get(asset, 0)
        if left <= 0:
            return HOLD
        q = (equity * pct // 100) * QTY // self.latest[asset]
        if q == 0:
            return HOLD
        self.pending[asset] = ("sell", min(q, left), self.last_t)
        return {"action": "sell", "pct": pct}

    # -- signals -----------------------------------------------------------------
    def _mom_bps(self, asset):
        dq = self.closes.get(asset)
        if not dq or len(dq) <= LB:
            return None
        base = dq[-1 - LB]
        return (dq[-1] - base) * 10000 // base

    # -- one candle line in, one decision out -------------------------------------
    def on_candle(self, candle):
        asset = candle["asset"]
        t = candle["t"]
        if t != self.last_t:
            self.step += 1
            self.last_t = t
        self._resolve_pending(asset, candle)
        self.latest[asset] = candle["c"]
        dq = self.closes.setdefault(asset, deque(maxlen=320))
        dq.append(candle["c"])
        if self.qty.get(asset, 0) > 0:
            self.entry_peak[asset] = max(self.entry_peak.get(asset, candle["c"]), candle["c"])

        equity = self._equity()
        if equity > self.equity_peak:
            self.equity_peak = equity

        if asset in self.pending:
            return HOLD
        held = self.qty.get(asset, 0) > 0

        # Equity drawdown breaker: flatten everything (each position on its own asset's
        # line) and stop for the rest of the window.
        if held and not self.stopped:
            if equity * 10000 < self.equity_peak * (10000 - DD_STOP_BPS):
                self.stopped = True
                return self._sell(asset, 100, equity)
        if self.stopped:
            return self._sell(asset, 100, equity) if held else HOLD

        # Endgame: be flat before the last steps.
        if held and self.step >= FLATTEN_STEP:
            return self._sell(asset, 100, equity)

        if held:
            if self.insurance_state == 1 and asset == self.insurance_asset:
                if self.insurance_exit_step is not None and self.step >= self.insurance_exit_step:
                    return self._sell(asset, 100, equity)
                return HOLD
            peak = self.entry_peak.get(asset)
            if peak is not None and candle["c"] * 10000 < peak * (10000 - TRAIL_BPS):
                return self._sell(asset, 100, equity)
            m = self._mom_bps(asset)
            if m is not None and m < EXIT_MOM_BPS:
                return self._sell(asset, 100, equity)
            return HOLD

        # --- entries ---
        if self.step < LB or self.step >= LAST_ENTRY_STEP:
            return HOLD
        if self.step - self.last_exit_step.get(asset, -10 ** 9) < COOLDOWN:
            return HOLD

        # Eligibility insurance: late in a window where nothing ever qualified, buy the
        # minimum size on whichever asset's line comes first and sell it two steps later.
        if (self.insurance_state == 0 and self.trades == 0 and not self.pending
                and self.step >= INSURANCE_STEP):
            self.insurance_state = 1
            self.insurance_asset = asset
            return self._buy(asset, INSURANCE_PCT, equity)
        if self.insurance_state == 1:
            return HOLD  # never mix a kicker entry with the insurance round trip

        moms = {}
        for a in self.closes:
            m = self._mom_bps(a)
            if m is not None:
                moms[a] = m
        if len(moms) < 3:
            return HOLD
        vals = sorted(moms.values())
        if vals[1] <= TRIG_MEDIAN_BPS or vals[0] <= TRIG_MIN_BPS:
            self.trig_count = 0
            return HOLD
        if self.trig_step != self.step:
            self.trig_step = self.step
            self.trig_count += 1
        if self.trig_count < TRIG_PERSIST:
            return HOLD
        # Anti-chase: refuse entries into a vertical spike (most of the 24h move made in
        # the last 4h); broad grinds qualify, blow-offs do not.
        closes = list(dq)
        if len(closes) > SPIKE_LB:
            base_fast = closes[-1 - SPIKE_LB]
            m_fast = (closes[-1] - base_fast) * 10000 // base_fast
            if m_fast > SPIKE_BPS and m_fast * 100 > moms[asset] * SPIKE_FRAC:
                return HOLD
        n_pos = sum(1 for q in self.qty.values() if q > 0) + \
            sum(1 for (s, _a, _t) in self.pending.values() if s == "buy")
        if n_pos >= MAX_POS:
            return HOLD
        top = [a for a, _m in sorted(moms.items(), key=lambda kv: -kv[1])[:MAX_POS]]
        if asset not in top:
            return HOLD
        return self._buy(asset, ALLOC, equity)


def _parse_line(line):
    """One harness line -> a candle dict with int prices, or None (answered with a hold)."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    if not isinstance(asset, str) or type(t) is not int:
        return None
    out = {"asset": asset, "t": t}
    for k in ("open", "high", "low", "close"):
        v = c.get(k)
        if not (isinstance(v, str) and v.isascii() and v.isdigit()) or len(v) > 20:
            return None
        out["o" if k == "open" else k[0]] = int(v)
    out["v"] = 0
    return out


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        candle = _parse_line(line)
        decision = bot.on_candle(candle) if candle is not None else HOLD
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
