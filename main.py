"""Sandbox entrypoint for predicted-perps-week-01 (Harbor Perp Drift).

The make.fun sandbox runs this offline twice and expects a byte-identical
/output/PREDICTED.json. The live bot (bot.py) runs outside the sandbox on
our own infrastructure against predicted.gg crypto perpetuals.

Strategy in one paragraph: MPPM(gamma=10) punishes variance far more than
it rewards raw profit, so the bot trades only tiny trend-aligned slices
of BTC/ETH/SOL perps (about 3% of equity each, 9% gross at most), with
hard price stops, take-profits, cooldowns and a daily drawdown guard.
Steady small green days beat one heroic swing; liquidation is impossible
at this sizing.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CANDIDATES = [Path("/bot/PREDICTED.json"), ROOT / "PREDICTED.json"]
OUTPUT = Path("/output/PREDICTED.json")


def find_bind_file() -> Path:
    for candidate in CANDIDATES:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("PREDICTED.json not found next to main.py or in /bot")


def validate_bind_file(path: Path) -> dict:
    """Fail loudly on a malformed bind file instead of shipping it.

    Intake wants UTF-8 JSON within 16,384 bytes holding a handle, an
    order whose client_order_id is the mf1:<40-char base32> nonce, and
    a signed receipt. Checking here turns a silent invalid entry into
    an obvious local error.
    """
    raw = path.read_bytes()
    if len(raw) > 16_384:
        raise ValueError(f"PREDICTED.json is {len(raw)} bytes, over the 16384 cap")
    doc = json.loads(raw.decode("utf-8"))
    nonce = str(doc.get("order", {}).get("client_order_id", ""))
    if not nonce.startswith("mf1:") or len(nonce) != 44:
        raise ValueError(f"bind nonce malformed: {nonce!r}")
    if not doc.get("handle"):
        raise ValueError("PREDICTED.json has no handle")
    if not doc.get("receipt", {}).get("signature"):
        raise ValueError("PREDICTED.json receipt is unsigned")
    return doc


def main() -> int:
    source = find_bind_file()
    doc = validate_bind_file(source)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, OUTPUT)
    print(f"copied {source} -> {OUTPUT} ({OUTPUT.stat().st_size} bytes, "
          f"handle={doc['handle']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
