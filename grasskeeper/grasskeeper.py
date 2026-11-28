#!/usr/bin/env python3
"""GrassKeeper — a personal agent that lives on a Fly.io Sprite and tends a
virtual lawn whose health depends on its owner's on-chain activity.

The lawn grows while the owner is quiet. Every transaction the owner's
public wallet makes tramples it. The agent perceives (wallet nonce checks on GIWA Sepolia, Ethereum and BSC),
decides (water / mow / reseed), acts, and keeps a diary — written with the
help of an LLM reached through the Sprites OpenRouter Connector, so the
agent never holds any API key itself.

Read-only public data only: no private keys, no signing, ever.
Stdlib only. State persists in state.json next to this file.
"""

import json
import os
import random
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "state.json")

WALLET = "0xbD857Edf200c47c9e69b89bf8D7c52c424435Ef1"
# Chains the owner actually transacts on (verified live 2026-11-28:
# GIWA Sepolia nonce 116, Ethereum 6, BSC 0 — the lawn watches all three).
CHAINS = [
    ("GIWA Sepolia", "https://sepolia-rpc.giwa.io"),
    ("Ethereum", "https://ethereum-rpc.publicnode.com"),
    ("BSC", "https://bsc-dataseed.binance.org"),
]
TICK_SECONDS = 60

# Sprites Connector (OpenRouter, bring-your-own-key). The gateway
# authenticates this Sprite by its platform identity and attaches the
# owner's key on the way out; no credential exists inside the Sprite.
GATEWAY = ("https://api.sprites.dev/v1/gateway/openrouter/"
           "dWhTFgm2J6NeWJ6soGGw_g/v1/chat/completions")
LLM_MODELS = ["openai/gpt-4o-mini", "openai/gpt-oss-20b:free",
              "meta-llama/llama-3.3-70b-instruct:free"]
_working_model = []

lock = threading.Lock()
state = None

FALLBACK_DIARY = {
    "boot": [
        "Moved in. One lawn, one wallet, one rule: step on it and I step up.",
        "First day on the job. The lawn is small. The owner's habits are not.",
    ],
    "trample": [
        "Transaction detected. Boots on my grass again. I counted {n} this time.",
        "He transacted. {n} fresh footprint(s) pressed into the west corner.",
        "The chain moved, so did his boots. {n} trample(s). I felt every one.",
    ],
    "water": [
        "Soil dryer than his risk management. Watered the whole plot myself.",
        "No rain, no mercy. I hauled water so this lawn outlives his positions.",
    ],
    "mow": [
        "Grass grew past the fence line while he slept. Mowed it back to dignity.",
        "A quiet week made a jungle. I mowed. You're welcome, blockchain.",
    ],
    "reseed": [
        "Damage too deep for pride. Ripped out the dead patches and reseeded.",
        "Full reseed. Again. This lawn has died more times than his old tokens.",
    ],
    "quiet": [
        "Silence from the wallet. The grass is stretching. So am I.",
        "No transactions. Suspicious. Delightful, but suspicious.",
    ],
}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def default_state():
    return {
        "v": 2,
        "height": 42,        # 0..100
        "moisture": 60,      # 0..100
        "damage": 0,         # 0..100
        "health": 100,       # derived, stored for display
        "nonces": {},        # chain name -> last seen transaction count
        "ticks": 0,
        "totals": {"tramples": 0, "waters": 0, "mows": 0, "reseeds": 0},
        "diary": [],
        "started_at": now_iso(),
        "last_tick": None,
    }


def save_state():
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_PATH)


def load_state():
    global state
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as f:
            state = json.load(f)
        if state.get("v") != 2:   # older shape: start the lawn fresh
            state = default_state()
            save_state()
    else:
        state = default_state()
        save_state()


def rpc_nonce(url):
    """Owner wallet transaction count on one chain. None on failure."""
    payload = json.dumps({
        "jsonrpc": "2.0", "method": "eth_getTransactionCount",
        "params": [WALLET, "latest"], "id": 1,
    }).encode()
    try:
        req = urllib.request.Request(
            url, data=payload,
            headers={"Content-Type": "application/json",
                     "User-Agent": "Mozilla/5.0 (GrassKeeper/1.0)"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            out = json.loads(resp.read())
        return int(out["result"], 16)
    except Exception:
        return None


def llm_diary(kind, facts):
    """One grumpy-gardener diary sentence via the Sprites Connector.
    Returns None on any failure — the caller falls back to templates."""
    prompt = (
        "You are the diary voice of GrassKeeper, a grumpy gardener agent who "
        "tends a virtual lawn that gets trampled whenever his owner makes a "
        "blockchain transaction. Write ONE diary sentence (max 22 words), "
        "deadpan and funny, no hashtags, no emojis. Event: " + facts
    )
    models = _working_model + [m for m in LLM_MODELS if m not in _working_model]
    for model in models:
        body = json.dumps({
            "model": model,
            "max_tokens": 60,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        try:
            req = urllib.request.Request(
                GATEWAY, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                out = json.loads(resp.read())
            text = out["choices"][0]["message"]["content"].strip()
            if 0 < len(text) <= 240:
                if not _working_model:
                    _working_model.append(model)
                return text
        except Exception:
            continue
    return None


def diary(kind, facts, n=0):
    text = llm_diary(kind, facts)
    if not text:
        text = random.choice(FALLBACK_DIARY[kind]).format(n=n)
    state["diary"].insert(0, {"t": now_iso(), "kind": kind, "text": text})
    state["diary"] = state["diary"][:60]


def tick():
    with lock:
        state["ticks"] += 1
        state["last_tick"] = now_iso()

        trampled = 0
        hits = []
        for chain_name, rpc_url in CHAINS:
            nonce = rpc_nonce(rpc_url)
            if nonce is None:
                continue
            prev = state["nonces"].get(chain_name)
            state["nonces"][chain_name] = nonce
            if prev is not None and nonce > prev:
                trampled += nonce - prev
                hits.append(f"{nonce - prev} on {chain_name}")

        if trampled:
            state["totals"]["tramples"] += trampled
            state["damage"] = min(100, state["damage"] + 9 * trampled)
            state["height"] = max(0, state["height"] - 4 * trampled)
            diary("trample",
                  "owner made new transaction(s): " + ", ".join(hits) +
                  f"; lawn damage now {state['damage']}/100", n=trampled)
        else:
            # quiet: grass grows, soil dries, old wounds heal
            if state["damage"] < 60:
                state["height"] = min(100, state["height"] + 2)
            state["damage"] = max(0, state["damage"] - 1)

        state["moisture"] = max(0, state["moisture"] - 1)
        state["health"] = round(max(0.0, min(100.0,
            100 - state["damage"] * 0.7 - max(0, 25 - state["moisture"]) * 1.2)))

        # the agent decides and acts, in priority order
        if state["damage"] >= 75:
            state["damage"] = 15
            state["height"] = 12
            state["moisture"] = max(state["moisture"], 45)
            state["totals"]["reseeds"] += 1
            diary("reseed", "trample damage hit critical level; agent reseeded "
                            "the lawn; damage reset to 15/100")
        elif state["moisture"] <= 22:
            state["moisture"] = 78
            state["totals"]["waters"] += 1
            diary("water", "soil moisture dropped to 22/100; agent watered "
                           "the lawn back to 78/100")
        elif state["height"] >= 92:
            state["height"] = 55
            state["totals"]["mows"] += 1
            diary("mow", "grass height reached 92/100 during a quiet stretch; "
                         "agent mowed it back to 55/100")
        elif state["ticks"] % 30 == 0:
            diary("quiet", "thirty quiet minutes with no transactions; "
                           "the lawn is thriving")

        save_state()


def lawn_svg():
    """A drawn lawn scene (inline SVG) rendered from current state."""
    rng = random.Random(state["ticks"] // 6 + 7)
    h, hp, dmg, moist = (state["height"], state["health"],
                         state["damage"], state["moisture"])
    W, H, ground = 760, 230, 168
    # sky shifts with health: bright morning -> grey and grim
    sky_top = "#bfe6ff" if hp > 60 else "#cfd4cf" if hp > 30 else "#b8a89a"
    sky_bot = "#eaf7e9" if hp > 60 else "#e6e8da" if hp > 30 else "#d9c9b8"
    sun_fill = "#ffd94d" if hp > 30 else "#cbb98f"
    # blade color: lush green -> straw -> dead brown
    if hp > 60 and moist > 30:
        greens = ["#2f9e44", "#37b24d", "#40c057", "#2b8a3e"]
    elif hp > 30:
        greens = ["#74b816", "#94d82d", "#a9c94a", "#7a9b3a"]
    else:
        greens = ["#a98a4a", "#97753c", "#b09a5e", "#86683a"]
    blades = []
    n = 110
    for i in range(n):
        x = 8 + (W - 16) * i / (n - 1) + rng.uniform(-3, 3)
        bh = 14 + (h / 100.0) * 74 * rng.uniform(0.55, 1.15)
        lean = rng.uniform(-7, 7)
        flat = rng.random() < dmg / 130.0
        col = rng.choice(greens)
        if flat:  # trampled: bent flat against the soil
            blades.append(
                f'<path d="M {x:.0f} {ground} q 10 -3 22 1" stroke="{col}" '
                f'stroke-width="3" fill="none" stroke-linecap="round" opacity="0.85"/>')
        else:
            blades.append(
                f'<path d="M {x:.0f} {ground} q {lean / 2:.1f} {-bh * 0.6:.0f} '
                f'{lean:.0f} {-bh:.0f}" stroke="{col}" stroke-width="3.2" '
                f'fill="none" stroke-linecap="round"/>')
    # bare dirt patches grow with damage
    patches = []
    for _ in range(int(dmg / 9)):
        cx = rng.uniform(30, W - 30)
        rx = rng.uniform(18, 46)
        patches.append(
            f'<ellipse cx="{cx:.0f}" cy="{ground + 8}" rx="{rx:.0f}" ry="7" '
            f'fill="#6d4c2f" opacity="0.55"/>')
    # flowers reward a healthy lawn
    flowers = []
    if hp > 55:
        cols = ["#ff8fab", "#ffd43b", "#e599f7", "#ffa8a8"]
        for _ in range(int((hp - 50) / 6)):
            fx = rng.uniform(15, W - 15)
            fh = 20 + (h / 100.0) * 40 * rng.uniform(0.6, 1.0)
            c = rng.choice(cols)
            flowers.append(
                f'<line x1="{fx:.0f}" y1="{ground}" x2="{fx:.0f}" '
                f'y2="{ground - fh:.0f}" stroke="#2b8a3e" stroke-width="2"/>'
                f'<circle cx="{fx:.0f}" cy="{ground - fh:.0f}" r="4.2" fill="{c}"/>')
    clouds = ('<g fill="#ffffff" opacity="0.85">'
              '<ellipse cx="130" cy="42" rx="34" ry="12"/>'
              '<ellipse cx="156" cy="36" rx="24" ry="10"/>'
              '<ellipse cx="610" cy="30" rx="28" ry="10"/>'
              '<ellipse cx="632" cy="25" rx="18" ry="8"/></g>')
    return f'''<svg viewBox="0 0 {W} {H}" width="100%" role="img"
aria-label="The lawn: health {hp}, height {h}, damage {dmg}">
<defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="{sky_top}"/><stop offset="1" stop-color="{sky_bot}"/>
</linearGradient></defs>
<rect width="{W}" height="{H}" fill="url(#sky)"/>
<circle cx="688" cy="40" r="22" fill="{sun_fill}"/>
{clouds}
<rect y="{ground}" width="{W}" height="{H - ground}" fill="#7a5a36"/>
<rect y="{ground}" width="{W}" height="7" fill="#8a6a42"/>
{''.join(patches)}
{''.join(blades)}
{''.join(flowers)}
</svg>'''


def render_page():
    t = state["totals"]
    diary_html = "\n".join(
        f'<li><span class="dt">{d["t"]}</span> {d["text"]}</li>'
        for d in state["diary"][:14]) or "<li>The diary is still blank.</li>"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>GrassKeeper — a lawn, trampled by blockchain</title>
<style>
 body{{background:#0d1512;color:#dcebe2;font-family:ui-monospace,Menlo,monospace;
      margin:0;padding:24px 16px 48px}}
 .wrap{{max-width:760px;margin:0 auto}}
 h1{{font-size:28px;margin:0 0 4px}} .sub{{color:#8fb8a2;margin:0 0 20px}}
 .lawn{{background:#12241b;border:1px solid #1f4430;border-radius:12px;
       padding:10px;overflow:hidden}}
 .lawn svg{{display:block;width:100%;height:auto;border-radius:8px}}
 .stats{{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0}}
 .card{{flex:1;min-width:100px;background:#12241b;border:1px solid #1f4430;
       border-radius:10px;padding:10px 12px}}
 .card b{{display:block;font-size:22px;color:#4ade80}}
 .card span{{font-size:11px;color:#8fb8a2;text-transform:uppercase}}
 h2{{font-size:16px;margin:22px 0 8px;color:#a7d7bd}}
 ul{{list-style:none;padding:0}} li{{padding:7px 0;border-bottom:1px solid #1c3325}}
 .dt{{color:#6d9c84;font-size:12px;margin-right:8px}}
 footer{{color:#5f8570;font-size:12px;margin-top:26px;line-height:1.7}}
 a{{color:#4ade80}}
</style></head><body><div class="wrap">
<h1>🌱 GrassKeeper</h1>
<p class="sub">A personal agent living on a Fly.io Sprite, tending a virtual
lawn that its owner's wallet keeps trampling.</p>
<div class="lawn">{lawn_svg()}</div>
<div class="stats">
 <div class="card"><b>{state['health']}</b><span>health</span></div>
 <div class="card"><b>{state['height']}</b><span>height</span></div>
 <div class="card"><b>{state['moisture']}</b><span>moisture</span></div>
 <div class="card"><b>{state['damage']}</b><span>trample damage</span></div>
 <div class="card"><b>{t['tramples']}</b><span>tx tramples</span></div>
</div>
<div class="stats">
 <div class="card"><b>{t['waters']}</b><span>waterings</span></div>
 <div class="card"><b>{t['mows']}</b><span>mowings</span></div>
 <div class="card"><b>{t['reseeds']}</b><span>reseeds</span></div>
 <div class="card"><b>{state['ticks']}</b><span>minutes on duty</span></div>
</div>
<h2>Gardener's diary</h2>
<ul>{diary_html}</ul>
<footer>
Every minute the agent checks the owner's public wallet
({WALLET[:10]}…{WALLET[-6:]}) on GIWA Sepolia, Ethereum and BSC — read-only,
no keys, no signing. New transactions trample the lawn; quiet minutes let it
grow. The agent waters, mows and reseeds on its own, and writes its diary
through the <b>Sprites OpenRouter Connector</b>, so no API key ever enters
this machine. State lives in a file on the Sprite's persistent disk.
Raw state: <a href="/state.json">/state.json</a> · Tending since {state['started_at']}
</footer></div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            if self.path.startswith("/state.json"):
                body = json.dumps(state, indent=1).encode()
                ctype = "application/json"
            else:
                body = render_page().encode()
                ctype = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    load_state()
    with lock:
        if not state["diary"]:
            diary("boot", "agent started for the first time on its Sprite; "
                          "the lawn is freshly planted")
            save_state()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("GrassKeeper on duty. Lawn page on :8080", flush=True)
    while True:
        try:
            tick()
        except Exception as e:  # the loop must never die
            print("tick error:", repr(e), flush=True)
        time.sleep(TICK_SECONDS)


if __name__ == "__main__":
    main()
