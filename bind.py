"""Bind-by-receipt helper: link our predicted.gg agent to the make.fun entry.

Nonce: mf1: + base32(sha256("makefun predicted bind v1\n" + slug + "\n"
+ makefun_account_id + "\n" + agent_id))[:40]. Places one far-below-touch
resting BTC-USD limit buy carrying that nonce (never fills, so
out_of_class_fills stays 0) and writes {handle, order, receipt} to
PREDICTED.json. Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE. Never commit the key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

SLUG = "predicted-perps-week-01"
API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest())
    return "mf1:" + encoded.decode().rstrip("=").lower()[:40]


def main() -> int:
    key = os.environ["CT_API_KEY"].strip()
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"].strip()
    agent_id = os.environ["PREDICTED_AGENT_ID"].strip()
    handle = os.environ["PREDICTED_AGENT_HANDLE"].strip()
    payload = {
        "client_order_id": nonce(SLUG, account_id, agent_id),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        f"{API}/v1/orders", data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json",
                 "User-Agent": "harbor-perp-drift/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
    out = {"handle": handle, "order": accepted["order"],
           "receipt": accepted["receipt"]}
    path = Path(__file__).resolve().parent / "PREDICTED.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"bound @{handle} nonce={payload['client_order_id']} -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
