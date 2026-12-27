"""Harbor Perp Drift — conservative live crypto-perps bot for predicted.gg.

Race: make.fun predicted-perps-week-01, scored by annualized MPPM(gamma=10)
over UTC calendar-day splits. Gamma 10 applies roughly a (gamma/2)*sigma^2
variance penalty, so the objective is *never having a bad day*, not raw PnL.

Design (all sizes are fractions of account equity):
- Universe: BTC/ETH/SOL perpetuals only (<BASE>-PERP.HYPERLIQUID,
  asset_class="crypto"). No spot orders ever (the resting bind order aside).
- Signal: 15-minute Hyperliquid candles; EMA(8) vs EMA(32) trend plus
  4-hour momentum. Direction follows the trend sign, scaled by strength.
- Sizing: target 1.2%-3.0% of equity per symbol, 9% gross cap, one order
  at most 3.5% of equity (race cap is 25%). Effective leverage stays far
  below 1x of equity, so liquidation is not a realistic outcome.
- Exits: hard stop at -1.1% adverse price move from average entry,
  take-profit at +2.2%, then a 6-hour cooldown for that symbol.
- Rebalance: only when the target differs from the current position by
  at least 0.9% of equity, at most one order per symbol per 3 hours
  (stops/flips bypass the clock), so fees and hourly funding stay small.
- Daily guard: if equity falls 0.6% below the UTC day's starting equity,
  flatten everything and open nothing new until the next UTC day.
- Every race order is tagged client_order_id="mf1.<commit8>.<n>" with a
  persistent monotonic counter (state file), restart-safe.

Environment: CT_API_KEY, RACE_COMMIT8, optional STATE_PATH, POLL_SEC,
ONCE=1 for a single cycle. Never commit the key.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HL = "https://api.hyperliquid.xyz/info"
UA = "harbor-perp-drift/1.0"
COINS = ["BTC", "ETH", "SOL"]
SYMBOLS = {c: f"{c}-PERP.HYPERLIQUID" for c in COINS}

TARGET_MIN = 0.012       # weakest trend slice, fraction of equity
TARGET_MAX = 0.030       # strongest trend slice per symbol
GROSS_CAP = 0.09         # total gross exposure cap
ORDER_CAP = 0.035        # max single order, fraction of equity
REBALANCE_BAND = 0.009   # min |target-current| to trade
STOP_PCT = 0.011         # adverse price move that forces an exit
TAKE_PCT = 0.022         # favourable price move that banks profit
COOLDOWN_SEC = 6 * 3600
MIN_ORDER_GAP_SEC = 3 * 3600
DAILY_GUARD = 0.006      # flatten + sit out after -0.6% day


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(url: str, payload=None, key: str | None = None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": UA,
               "Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {body[:300]}") from exc


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def trend_strength(closes: list[float]) -> float:
    """Signed strength in [-1, 1]: EMA gap + 4h momentum, squashed."""
    if len(closes) < 40:
        return 0.0
    fast, slow = ema(closes[-48:], 8), ema(closes[-48:], 32)
    gap = (fast - slow) / slow if slow else 0.0
    mom = closes[-1] / closes[-17] - 1.0 if closes[-17] else 0.0  # 16x15m = 4h
    raw = gap * 60.0 + mom * 25.0
    return math.tanh(raw)


def fetch_candles(coin: str) -> list[float]:
    now_ms = int(time.time() * 1000)
    payload = {"type": "candleSnapshot",
               "req": {"coin": coin, "interval": "15m",
                       "startTime": now_ms - 16 * 3600 * 1000, "endTime": now_ms}}
    rows = http_json(HL, payload, timeout=20)
    closes = [float(r["c"]) for r in rows if float(r.get("c", 0)) > 0]
    return closes


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"].strip()
        self.commit8 = os.environ["RACE_COMMIT8"].strip().lower()
        if len(self.commit8) != 8 or any(c not in "0123456789abcdef" for c in self.commit8):
            raise RuntimeError("RACE_COMMIT8 must be 8 hex chars")
        self.state_path = Path(os.environ.get(
            "STATE_PATH", str(Path(__file__).with_name("harbor-state.json"))))
        self.state = self._load_state()

    def _load_state(self) -> dict:
        if self.state_path.is_file():
            try:
                return json.loads(self.state_path.read_text())
            except Exception:
                pass
        return {"seq": int(time.time()), "cooldown_until": {},
                "last_order_at": {}, "day": "", "day_start_equity": 0.0,
                "guard_tripped_day": ""}

    def save_state(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        tmp.replace(self.state_path)

    def place(self, symbol: str, side: str, notional: float, why: str) -> bool:
        self.state["seq"] += 1
        self.save_state()  # persist before HTTP: a crash never reuses an id
        cid = f"mf1.{self.commit8}.{self.state['seq']}"
        payload = {"client_order_id": cid, "symbol": symbol,
                   "asset_class": "crypto", "side": side, "type": "market",
                   "notional": f"{notional:.2f}", "time_in_force": "gtc"}
        try:
            accepted = http_json(f"{API}/v1/orders", payload, key=self.key)
        except Exception as exc:
            log(f"ORDER REFUSED {side} ${notional:.2f} {symbol} ({why}): {exc}")
            self.save_state()
            return False
        order = accepted.get("order", {})
        log(f"ORDER {side} ${notional:.2f} {symbol} id={cid} "
            f"status={order.get('status')} filled_qty={order.get('filled_qty')} ({why})")
        self.state["last_order_at"][symbol] = time.time()
        self.state["orders_placed"] = int(self.state.get("orders_placed", 0)) + 1
        self.save_state()
        return True

    def cycle(self) -> None:
        account = http_json(f"{API}/v1/account", key=self.key)
        equity = float(account.get("equity") or 0)
        if equity <= 0:
            log("equity unavailable, skipping cycle")
            return
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state["day"] = today
            self.state["day_start_equity"] = equity
            self.save_state()
        day_start = float(self.state.get("day_start_equity") or equity)
        guard = (self.state.get("guard_tripped_day") == today
                 or equity < day_start * (1 - DAILY_GUARD))
        if guard and self.state.get("guard_tripped_day") != today:
            self.state["guard_tripped_day"] = today
            self.save_state()
            log(f"DAILY GUARD tripped equity={equity:.2f} day_start={day_start:.2f}")

        pos_doc = http_json(f"{API}/v1/positions", key=self.key)
        positions = {p["symbol"]: p for p in pos_doc.get("items", [])}
        now = time.time()
        gross = 0.0
        summary = []

        for coin in COINS:
            symbol = SYMBOLS[coin]
            pos = positions.get(symbol, {})
            qty = float(pos.get("qty") or 0)
            avg_cost = float(pos.get("avg_cost") or 0)
            mark = float(pos.get("mark_price") or 0)
            current_notional = qty * mark if mark else qty * avg_cost
            gross += abs(current_notional)

            closes = []
            try:
                closes = fetch_candles(coin)
            except Exception as exc:
                log(f"{coin} candle fetch failed: {exc}")
            # Exits run on the venue mark even when candles are down.
            price = mark or (closes[-1] if closes else 0)
            strength = trend_strength(closes) if len(closes) >= 40 else None
            summary.append(f"{coin} px={price:.2f} "
                           f"str={strength if strength is None else round(strength, 2)} "
                           f"pos=${current_notional:.0f}")

            # --- exits first: stop / take-profit / guard flatten ---
            if qty != 0 and avg_cost > 0 and price > 0:
                move = (price / avg_cost - 1.0) * (1 if qty > 0 else -1)
                reason = None
                if move <= -STOP_PCT:
                    reason = f"stop move={move:+.3%}"
                elif move >= TAKE_PCT:
                    reason = f"take-profit move={move:+.3%}"
                elif guard:
                    reason = "daily guard flatten"
                if reason:
                    side = "sell" if qty > 0 else "buy"
                    if self.place(symbol, side, abs(qty) * price, reason):
                        self.state["cooldown_until"][symbol] = now + COOLDOWN_SEC
                        self.save_state()
                    continue

            if guard or strength is None:
                continue
            if now < float(self.state["cooldown_until"].get(symbol, 0)):
                continue

            # --- target from trend strength ---
            frac = TARGET_MIN + (TARGET_MAX - TARGET_MIN) * abs(strength)
            target = math.copysign(frac * equity, strength) if strength else 0.0
            # Hysteresis: a weak opposite signal flattens, it does not flip.
            if current_notional and target and (target > 0) != (current_notional > 0) \
                    and abs(strength) < 0.15:
                target = 0.0
            # respect gross cap across symbols (approximate, sequential)
            others = gross - abs(current_notional)
            if abs(target) + others > GROSS_CAP * equity:
                target = math.copysign(max(0.0, GROSS_CAP * equity - others), target)
            delta = target - current_notional
            # Fills pacing: late in the race with few orders placed, use a
            # tighter band so the >=10 fills gate is never in doubt.
            placed = int(self.state.get("orders_placed", 0))
            late = today >= "2026-12-30"
            band = 0.004 if (late and placed < 12) else REBALANCE_BAND
            if abs(delta) < band * equity:
                continue
            flip = current_notional != 0 and (delta > 0) != (current_notional > 0) \
                and abs(target) > 0 and (target > 0) != (current_notional > 0)
            last = float(self.state["last_order_at"].get(symbol, 0))
            if now - last < MIN_ORDER_GAP_SEC and not flip:
                continue
            # A flip crosses flat in one order (still far under the 25%
            # race cap); ordinary adds stay under ORDER_CAP.
            cap = 0.065 * equity if flip else ORDER_CAP * equity
            notional = min(abs(delta), cap)
            side = "buy" if delta > 0 else "sell"
            self.place(symbol, side, notional,
                       f"trend str={strength:+.2f} target=${target:.0f} "
                       f"current=${current_notional:.0f}")

        log(f"cycle equity={equity:.2f} gross=${gross:.0f} "
            f"({gross / equity:.2%}) guard={guard} | " + " ".join(summary))

    def run(self) -> int:
        poll = max(60, int(os.environ.get("POLL_SEC", "300")))
        once = os.environ.get("ONCE") == "1"
        log(f"Harbor Perp Drift starting commit8={self.commit8} poll={poll}s")
        while True:
            try:
                self.cycle()
            except Exception as exc:
                log(f"cycle error: {exc}")
            if once:
                return 0
            time.sleep(poll)


if __name__ == "__main__":
    sys.exit(Bot().run())
