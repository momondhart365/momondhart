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

import copy
import json
import os
import random
import threading
import time
import urllib.request
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import grasskeeper_page  # page renderer (Inspection Sheet + 3D yard), Gemini-built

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
# chain name -> (short label for the fallen sign, explorer address URL prefix)
CHAIN_META = {
    "GIWA Sepolia": ("GIWA", "https://sepolia-explorer.giwa.io/address/"),
    "Ethereum": ("ETH", "https://etherscan.io/address/"),
    "BSC": ("BSC", "https://bscscan.com/address/"),
}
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
        "last_chain": None,  # chain name of the most recent trample
        "tx_by_chain": {},   # chain name -> lifetime trample count
        "active_mud_by_chain": {},  # chain name -> mud not yet cleaned by a reseed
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
        else:                     # backfill keys added by newer versions
            merged = default_state()
            merged.update(state)
            state = merged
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
                delta = nonce - prev
                trampled += delta
                hits.append(f"{delta} on {chain_name}")
                state["last_chain"] = chain_name
                state["tx_by_chain"][chain_name] = \
                    state["tx_by_chain"].get(chain_name, 0) + delta
                state["active_mud_by_chain"][chain_name] = \
                    state["active_mud_by_chain"].get(chain_name, 0) + 3 * delta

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
            state["active_mud_by_chain"] = {}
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


def _lerp_hex(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def _turf_color(health, moisture):
    if health <= 50:
        base = _lerp_hex("#8F7E56", "#6E8A4D", health / 50.0)
    else:
        base = _lerp_hex("#6E8A4D", "#3B6B46", (health - 50) / 50.0)
    if moisture < 40:
        base = _lerp_hex(base, "#B09A58", (40 - moisture) / 40.0 * 0.45)
    return base


def lawn_svg():
    """FIG. 1 — top-down turf survey plate, drawn from current state.
    All geometry is deterministically seeded: the plate only changes
    when the lawn's state changes, never between refreshes."""
    import math
    h, hp, dmg, moist = (state["height"], state["health"],
                         state["damage"], state["moisture"])
    tx = state["totals"]["tramples"]
    X0, Y0, X1, Y1 = 28, 28, 572, 352   # turf rectangle inside the stones
    parts = []

    # --- drafting margin: ruler ticks + corner registration marks
    ticks = []
    for x in range(25, 600, 25):
        ticks.append(f"M{x} 6v4")
    for y in range(25, 380, 25):
        ticks.append(f"M6 {y}h4")
    parts.append(f'<path d="{"".join(ticks)}" stroke="#9A9282" stroke-width="1"/>')
    for cx, cy in ((14, 14), (586, 14), (14, 366), (586, 366)):
        parts.append(f'<path d="M{cx - 5} {cy}h10M{cx} {cy - 5}v10" '
                     f'stroke="#5C6356" stroke-width="1"/>')

    # --- flagstone border (static seed)
    rng = random.Random(1337)
    stones = []
    x = X0 - 12
    while x < X1 + 12:
        w = rng.uniform(26, 42)
        stones.append(f'<rect x="{x:.0f}" y="{Y0 - 12}" width="{min(w, X1 + 12 - x):.0f}" height="12"/>')
        stones.append(f'<rect x="{x:.0f}" y="{Y1}" width="{min(w, X1 + 12 - x):.0f}" height="12"/>')
        x += w + 2
    y = Y0
    while y < Y1:
        w = rng.uniform(26, 42)
        stones.append(f'<rect x="{X0 - 12}" y="{y:.0f}" width="12" height="{min(w, Y1 - y):.0f}"/>')
        stones.append(f'<rect x="{X1}" y="{y:.0f}" width="12" height="{min(w, Y1 - y):.0f}"/>')
        y += w + 2
    parts.append(f'<g fill="#DCD5C6" stroke="#9A9282" stroke-width="0.75">'
                 f'{"".join(stones)}</g>')

    # --- base turf + mower stripes (opacity fades as grass grows)
    base = _turf_color(hp, moist)
    parts.append(f'<rect x="{X0}" y="{Y0}" width="{X1 - X0}" height="{Y1 - Y0}" fill="{base}"/>')
    stripe_o = max(0.0, (70 - h) / 70.0) * 0.14
    if stripe_o > 0.005:
        stripes = []
        sw = (X1 - X0) / 10.0
        for i in range(10):
            fill = "#FFFFFF" if i % 2 == 0 else "#000000"
            op = stripe_o if i % 2 == 0 else stripe_o * 0.55
            stripes.append(f'<rect x="{X0 + i * sw:.1f}" y="{Y0}" width="{sw:.1f}" '
                           f'height="{Y1 - Y0}" fill="{fill}" opacity="{op:.3f}"/>')
        parts.append("".join(stripes))

    # --- moisture: soil cracks when dry, sprinkler arcs when soaked
    if moist < 35:
        rng_c = random.Random(1337)
        segs = []
        n_crack = int(12 + (35 - moist) / 35.0 * 13)
        for _ in range(n_crack):
            cx = rng_c.uniform(X0 + 18, X1 - 18)
            cy = rng_c.uniform(Y0 + 18, Y1 - 18)
            d = [f"M{cx:.0f} {cy:.0f}"]
            for _ in range(3):
                cx += rng_c.uniform(-13, 13)
                cy += rng_c.uniform(-9, 9)
                d.append(f"L{cx:.0f} {cy:.0f}")
            segs.append("".join(d))
        op = (35 - moist) / 35.0 * 0.65
        parts.append(f'<path d="{"".join(segs)}" stroke="#6E5A3D" fill="none" '
                     f'stroke-width="1" opacity="{op:.2f}"/>')
    if moist > 75:
        arcs = []
        for cx, cy in ((X0 + 26, Y0 + 26), (X1 - 26, Y1 - 26)):
            for r in (13, 25, 37):
                arcs.append(f'<circle cx="{cx}" cy="{cy}" r="{r}"/>')
            arcs.append(f'<circle cx="{cx}" cy="{cy}" r="3.2" fill="#8a6d2f" stroke="none"/>')
        parts.append(f'<g fill="none" stroke="#2B6478" stroke-width="1.4" '
                     f'stroke-dasharray="4 6" opacity="0.30">{"".join(arcs)}</g>')

    # --- turf texture: crow's-foot tufts (static positions, state-driven size)
    rng_t = random.Random(2024)
    tuft_pts = [(rng_t.uniform(X0 + 8, X1 - 8), rng_t.uniform(Y0 + 8, Y1 - 8))
                for _ in range(200)]
    n_tuft = int(40 + h * 1.6)
    tlen = 4 + max(0, h - 60) / 40.0 * 6
    tsegs = []
    for (cx, cy) in tuft_pts[:n_tuft]:
        tsegs.append(f"M{cx - 2.6:.0f} {cy + 1:.0f}L{cx:.0f} {cy:.0f}"
                     f"L{cx + 2.6:.0f} {cy + 1:.0f}M{cx:.0f} {cy:.0f}"
                     f"L{cx:.0f} {cy - tlen:.0f}")
    parts.append(f'<path d="{"".join(tsegs)}" stroke="#24402A" fill="none" '
                 f'stroke-width="1.1" opacity="0.55"/>')

    # --- overgrowth weeds
    if h > 65:
        rng_w = random.Random(555)
        weeds = []
        for _ in range(int((h - 60) / 4)):
            cx = rng_w.uniform(X0 + 14, X1 - 14)
            cy = rng_w.uniform(Y0 + 14, Y1 - 14)
            weeds.append(f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="3.4"/>'
                         f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="1.3" fill="#8a6d2f"/>')
        parts.append(f'<g fill="#C69728">{"".join(weeds)}</g>')

    # --- the desire path: compacted mud + bootprints (the signature mechanic)
    P0, P1, P2 = (70, 318), (310, 292), (528, 66)

    def bez(t):
        return ((1 - t) ** 2 * P0[0] + 2 * (1 - t) * t * P1[0] + t ** 2 * P2[0],
                (1 - t) ** 2 * P0[1] + 2 * (1 - t) * t * P1[1] + t ** 2 * P2[1])

    def bez_ang(t):
        dx = 2 * (1 - t) * (P1[0] - P0[0]) + 2 * t * (P2[0] - P1[0])
        dy = 2 * (1 - t) * (P1[1] - P0[1]) + 2 * t * (P2[1] - P1[1])
        return math.degrees(math.atan2(dy, dx))

    if dmg > 5:
        mud = []
        k = int(3 + dmg / 12)
        for i in range(k):
            t = 0.08 + 0.84 * (i + 0.5) / k
            cx, cy = bez(t)
            rx = 15 + dmg * 0.38
            mud.append(f'<ellipse cx="{cx:.0f}" cy="{cy:.0f}" rx="{rx:.0f}" '
                       f'ry="{rx * 0.45:.0f}"/>')
        parts.append(f'<g fill="#765638" opacity="{0.22 + dmg / 220.0:.2f}">'
                     f'{"".join(mud)}</g>')
    n_boots = min(28, int(dmg * 0.35))
    if n_boots:
        uses = []
        for i in range(n_boots):
            t = (i + 0.5) / 28.0
            cx, cy = bez(t)
            ang = bez_ang(t)
            side = 1 if i % 2 == 0 else -1
            ox = math.cos(math.radians(ang + 90)) * 5.5 * side
            oy = math.sin(math.radians(ang + 90)) * 5.5 * side
            uses.append(f'<use href="#boot" transform="translate({cx + ox:.0f} '
                        f'{cy + oy:.0f}) rotate({ang + 90:.0f}) scale({side} 1)"/>')
        parts.append(f'<g fill="#4F3822" opacity="0.88">{"".join(uses)}</g>')
    if dmg >= 60:
        cx, cy = bez(0.5)
        parts.append(
            f'<rect x="{cx - 82:.0f}" y="{cy - 48:.0f}" width="164" height="96" '
            f'fill="none" stroke="#B83A2D" stroke-width="1.6" stroke-dasharray="4 3"/>'
            f'<line x1="{cx + 82:.0f}" y1="{cy - 48:.0f}" x2="{cx + 128:.0f}" y2="{cy - 84:.0f}" '
            f'stroke="#B83A2D" stroke-width="1"/>'
            f'<text x="{cx + 130:.0f}" y="{cy - 86:.0f}" font-family="IBM Plex Mono, monospace" '
            f'font-size="10" fill="#B83A2D" letter-spacing="1">TRAMPLE ZONE</text>')

    # --- reward for a prime lawn
    if hp >= 80 and dmg <= 15:
        rng_f = random.Random(777)
        dots = []
        for _ in range(14):
            cx = rng_f.uniform(X0 + 12, X1 - 12)
            cy = rng_f.uniform(Y0 + 12, Y1 - 12)
            dots.append(f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="2.1" fill="#FAF7F0"/>'
                        f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="0.8" fill="#C69728"/>')
        parts.append("".join(dots))
        parts.append(f'<text x="{X0 + 8}" y="{Y1 - 10}" font-family="IBM Plex Mono, monospace" '
                     f'font-size="10" fill="#FAF7F0" letter-spacing="1">&#10003; PRIME TURF</text>')

    # --- the KEEP OFF THE GRASS sign: stands until the trampling knocks it flat
    last = state.get("last_chain")
    short = CHAIN_META.get(last, ("GIWA", ""))[0] if last else "GIWA"
    if dmg >= 45:
        parts.append(
            '<ellipse cx="118" cy="331" rx="34" ry="5" fill="#765638" opacity="0.75"/>'
            '<g transform="rotate(38 104 330)">'
            '<rect x="101.5" y="300" width="5" height="30" fill="#8a6a42" stroke="#5C4632" stroke-width="0.75"/>'
            '<rect x="82" y="272" width="44" height="29" fill="#FAF7F0" stroke="#1C231B" stroke-width="1.4"/>'
            '<text x="104" y="285" font-family="IBM Plex Mono, monospace" font-size="7.5" '
            'fill="#1C231B" text-anchor="middle" letter-spacing="0.5">KEEP OFF</text>'
            '<text x="104" y="295" font-family="IBM Plex Mono, monospace" font-size="7.5" '
            'fill="#1C231B" text-anchor="middle" letter-spacing="0.5">THE GRASS</text></g>'
            f'<text x="140" y="322" font-family="IBM Plex Mono, monospace" font-size="8.5" '
            f'fill="#B83A2D" letter-spacing="1">KNOCKED FLAT &#183; {short}</text>')
    else:
        parts.append(
            '<ellipse cx="104" cy="330" rx="17" ry="3" fill="#000000" opacity="0.18"/>'
            '<rect x="101.5" y="300" width="5" height="30" fill="#8a6a42" stroke="#5C4632" stroke-width="0.75"/>'
            '<rect x="82" y="272" width="44" height="29" fill="#FAF7F0" stroke="#1C231B" stroke-width="1.4"/>'
            '<text x="104" y="285" font-family="IBM Plex Mono, monospace" font-size="7.5" '
            'fill="#1C231B" text-anchor="middle" letter-spacing="0.5">KEEP OFF</text>'
            '<text x="104" y="295" font-family="IBM Plex Mono, monospace" font-size="7.5" '
            'fill="#1C231B" text-anchor="middle" letter-spacing="0.5">THE GRASS</text>')

    # --- plate cartouche
    parts.append(
        '<rect x="478" y="330" width="106" height="38" fill="#FAF7F0" stroke="#1C231B"/>'
        '<text x="490" y="346" font-family="IBM Plex Mono, monospace" font-size="10" '
        'fill="#1C231B">N &#8593;</text>'
        '<text x="490" y="360" font-family="IBM Plex Mono, monospace" font-size="10" '
        'fill="#1C231B" letter-spacing="1">PLOT 01</text>')

    return f'''<svg viewBox="0 0 600 380" width="100%" role="img"
aria-label="Top-down survey of the lawn: health {hp}, height {h}, moisture {moist}, trample damage {dmg}">
<defs><g id="boot"><ellipse cx="0" cy="-3.4" rx="3.1" ry="5.4"/>
<rect x="-3" y="3.2" width="6" height="4.2" rx="1"/></g></defs>
<rect width="600" height="380" fill="#FAF7F0"/>
{''.join(parts)}
</svg>'''


KIND_STYLE = {  # diary kind -> (tag, ink colour)
    "trample": ("TRAMPLE", "#B83A2D"),
    "water": ("WATER", "#2B6478"),
    "mow": ("MOW", "#3B6B46"),
    "reseed": ("RESEED", "#C69728"),
    "boot": ("FIRST ENTRY", "#5C6356"),
    "quiet": ("QUIET", "#5C6356"),
}


def _stamp():
    """The groundsman's rubber stamp, computed from state."""
    hp, h, dmg, moist = (state["health"], state["height"],
                         state["damage"], state["moisture"])
    if dmg >= 75:
        return "CRITICAL", "#B83A2D", True
    if dmg >= 30:
        return "TRAMPLED", "#B83A2D", False
    if moist <= 25:
        return "PARCHED", "#C69728", False
    if h >= 85:
        return "OVERGROWN", "#6E8A4D", False
    if hp >= 60:
        return "PRISTINE", "#3B6B46", False
    return "TRAMPLED", "#B83A2D", False


def _temperament():
    hp, h, dmg, moist = (state["health"], state["height"],
                         state["damage"], state["moisture"])
    if dmg >= 60:
        return "FUMING", "#B83A2D"
    if moist <= 25:
        return "PARCHED &amp; TESTY", "#C69728"
    if h >= 75:
        return "OVERWHELMED", "#6E8A4D"
    if hp >= 80 and dmg < 15:
        return "GRUDGINGLY CONTENT", "#3B6B46"
    return "SUSPICIOUS", "#1C231B"


def _caption():
    hp, h, dmg, moist = (state["health"], state["height"],
                         state["damage"], state["moisture"])
    if dmg >= 60:
        return "Surveyor has taped off a crime scene."
    if moist <= 22:
        return "Ground cracked. Rain dances required."
    if h >= 85:
        return "Due a mow since Tuesday."
    if hp >= 85:
        return "Turf in prime condition."
    return "Turf holding. Barely."


def _meter(label, value, color, note):
    ticks = ("background-image:linear-gradient(to right,transparent 0,"
             "transparent calc(25% - 1px),#FAF7F0 25%,transparent calc(25% + 1px),"
             "transparent calc(50% - 1px),#FAF7F0 50%,transparent calc(50% + 1px),"
             "transparent calc(75% - 1px),#FAF7F0 75%,transparent calc(75% + 1px));")
    return f"""<div class="cell">
<div class="cell-top"><span>{label}</span><span class="fig">{value}/100</span></div>
<div class="meter"><div class="fill" style="width:{value}%;background:{color};{ticks}"></div></div>
<div class="note">{note}</div></div>"""


def _vital_notes():
    hp, h, dmg, moist = (state["health"], state["height"],
                         state["damage"], state["moisture"])
    health = ("Don&rsquo;t touch it." if hp >= 90 else "Sound. Mostly." if hp >= 70
              else "Worse for wear." if hp >= 45 else "On the sick list."
              if hp >= 25 else "Call a priest.")
    height = ("Freshly shorn." if h < 25 else "Respectable length." if h < 55
              else "Getting shaggy." if h < 75 else "Knee-high." if h < 90
              else "Jungle. Send help.")
    moisture = ("Dust. Actual dust." if moist <= 15 else "Parched." if moist <= 30
                else "Adequate." if moist <= 60 else "Well watered."
                if moist <= 85 else "Bog conditions.")
    damage = ("Untrodden. Suspicious." if dmg == 0 else "Light foot traffic."
              if dmg < 20 else "Bootprints everywhere." if dmg < 45
              else "A public footpath." if dmg < 70 else "Total devastation.")
    return health, height, moisture, damage


def render_citation():
    """A trespass ticket, issued per chain, above the diary's newest entry."""
    tx = state["totals"]["tramples"]
    if tx <= 0 and state["damage"] <= 0:
        return ""
    by = state.get("tx_by_chain") or {}
    rows = []
    for name, _rpc in CHAINS:
        count = by.get(name, 0)
        if not count:
            continue
        url = CHAIN_META[name][1] + WALLET
        rows.append(f'<div class="cite-row"><span>{name.upper()}</span>'
                    f'<span>{count} count(s)</span>'
                    f'<span><a href="{url}" target="_blank" rel="noopener">'
                    f'view on explorer</a></span></div>')
    if not rows and tx > 0:
        rows.append(f'<div class="cite-row"><span>ALL CHAINS</span>'
                    f'<span>{tx} count(s)</span><span></span></div>')
    last = state.get("last_chain") or "&mdash;"
    short = WALLET[:6] + "&hellip;" + WALLET[-4:]
    return f"""<section class="citation">
<div class="cite-head"><span>&#9873; Trespass Citation</span><span>No. {tx:03d}</span></div>
<div class="cite-body">Issued to wallet <b>{short}</b> for repeated trespass
upon the plot. Latest offence recorded on <b>{last}</b>. Counts by chain:</div>
{"".join(rows)}</section>"""


def _render_page_inner():
    t = state["totals"]
    hp, h, dmg, moist = (state["health"], state["height"],
                         state["damage"], state["moisture"])
    stamp_word, stamp_color, stamp_solid = _stamp()
    stamp_bg = stamp_color if stamp_solid else "transparent"
    stamp_fg = "#FAF7F0" if stamp_solid else stamp_color
    temp_word, temp_color = _temperament()
    n_health, n_height, n_moisture, n_damage = _vital_notes()
    updated = (state["last_tick"] or state["started_at"]).replace(
        "2026-", "").replace(" UTC", " UTC")

    entries = state["diary"][:14]
    if entries:
        lead = entries[0]
        ltag, lcolor = KIND_STYLE.get(lead["kind"], ("ENTRY", "#5C6356"))
        lead_html = f"""<div class="lead" style="border-left-color:{lcolor}">
<div class="lead-meta">LATEST &middot; {lead['t']} &middot; [{ltag}]</div>
<div class="lead-text">{lead['text']}</div></div>"""
        rows = []
        for d in entries[1:]:
            tag, color = KIND_STYLE.get(d["kind"], ("ENTRY", "#5C6356"))
            hhmm = d["t"][-8:-4] if len(d["t"]) >= 13 else d["t"]
            rows.append(f"""<div class="row"><div class="row-time">{hhmm}
<span class="dot" style="background:{color}"></span></div>
<div class="row-text">{d['text']}</div></div>""")
        log_rows = "\n".join(rows)
    else:
        lead_html = '<div class="lead"><div class="lead-text">The log is blank. Suspicious.</div></div>'
        log_rows = ""

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>GrassKeeper — Municipal Turf &amp; On-Chain Trespass Survey</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&amp;family=Newsreader:ital,wght@0,400;0,600;1,400&amp;display=swap" rel="stylesheet">
<style>
 :root{{--paper:#F2ECE0;--sheet:#FAF7F0;--ink:#1C231B;--muted:#5C6356;
       --rule:#D5CCB8;--alert:#B83A2D;--water:#2B6478;--turf:#3B6B46;--ochre:#C69728}}
 *{{box-sizing:border-box}}
 body{{background:var(--paper);color:var(--ink);margin:0;padding:18px 10px 40px;
      font-family:'Newsreader',Georgia,'Times New Roman',serif}}
 .sheet{{max-width:680px;margin:0 auto;background:var(--sheet);
        border:2px solid var(--ink);outline:1px solid var(--ink);
        outline-offset:3px;padding:20px 18px 16px}}
 .mono{{font-family:'IBM Plex Mono',ui-monospace,Menlo,monospace}}
 .microbar{{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;
        font-family:'IBM Plex Mono',monospace;font-size:11px;letter-spacing:.08em;
        text-transform:uppercase;color:var(--muted);
        border-bottom:1px solid var(--rule);padding-bottom:8px}}
 .dotlive{{display:inline-block;width:7px;height:7px;border-radius:50%;
        background:var(--turf);margin-right:5px;vertical-align:1px}}
 .mast{{position:relative;padding:14px 0 12px;border-bottom:2px solid var(--ink)}}
 h1{{font-size:clamp(1.75rem,5vw,2.4rem);font-weight:600;letter-spacing:-.02em;
     line-height:1.05;margin:0}}
 .deck{{font-style:italic;color:var(--muted);margin:5px 0 0;font-size:1.02rem}}
 .stamp{{position:absolute;top:10px;right:0;transform:rotate(-4deg);
        border:2px solid {stamp_color};color:{stamp_fg};background:{stamp_bg};
        font-family:'IBM Plex Mono',monospace;font-weight:600;font-size:13px;
        letter-spacing:.14em;padding:5px 10px;text-transform:uppercase}}
 @media (max-width:520px){{.stamp{{position:static;display:inline-block;margin-top:10px}}}}
 figure{{margin:14px 0 0}}
 .plate{{border:1px solid var(--ink);line-height:0}}
 .plate svg{{width:100%;height:auto}}
 figcaption{{font-family:'IBM Plex Mono',monospace;font-size:10.5px;
        letter-spacing:.06em;text-transform:uppercase;color:var(--muted);
        border-bottom:1px solid var(--rule);padding:7px 0}}
 .ledger{{display:grid;grid-template-columns:1fr 1fr;margin-top:14px;
        border-top:1px solid var(--ink);border-left:1px solid var(--ink)}}
 .cell{{border-right:1px solid var(--ink);border-bottom:1px solid var(--ink);
       padding:10px 12px 11px}}
 .cell-top{{display:flex;justify-content:space-between;align-items:baseline;
       font-family:'IBM Plex Mono',monospace;font-size:11px;letter-spacing:.08em;
       text-transform:uppercase}}
 .fig{{font-size:15px;font-weight:600;font-variant-numeric:tabular-nums}}
 .meter{{height:5px;background:#E9E2D0;margin:8px 0 7px;position:relative}}
 .meter .fill{{height:100%}}
 .note{{font-style:italic;font-size:.92rem;color:var(--ink)}}
 @media (max-width:360px){{.ledger{{grid-template-columns:1fr}}}}
 .tally{{display:grid;grid-template-columns:repeat(5,1fr);margin-top:14px;
        border:1px solid var(--ink)}}
 .tally div{{padding:9px 4px 8px;text-align:center;border-right:1px solid var(--rule)}}
 .tally div:last-child{{border-right:none}}
 .tally b{{display:block;font-family:'IBM Plex Mono',monospace;font-size:19px;
       font-weight:600;font-variant-numeric:tabular-nums}}
 .tally span{{font-family:'IBM Plex Mono',monospace;font-size:9.5px;
       letter-spacing:.07em;text-transform:uppercase;color:var(--muted)}}
 @media (max-width:520px){{.tally{{grid-template-columns:repeat(3,1fr)}}
   .tally div{{border-bottom:1px solid var(--rule)}}}}
 .loghead{{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;
       margin-top:22px;border-bottom:2px solid var(--ink);padding-bottom:6px;
       font-family:'IBM Plex Mono',monospace;font-size:11px;letter-spacing:.08em;
       text-transform:uppercase}}
 .lead{{border-left:3px solid var(--muted);padding:2px 0 2px 13px;margin:13px 0 4px}}
 .lead-meta{{font-family:'IBM Plex Mono',monospace;font-size:10.5px;
       letter-spacing:.07em;color:var(--muted);text-transform:uppercase}}
 .lead-text{{font-style:italic;font-size:1.125rem;line-height:1.45;margin-top:4px}}
 .row{{display:grid;grid-template-columns:76px 1fr;gap:12px;
      border-bottom:1px solid var(--rule);padding:9px 0}}
 .row-time{{font-family:'IBM Plex Mono',monospace;font-size:12px;color:var(--muted);
       font-variant-numeric:tabular-nums}}
 .dot{{display:inline-block;width:6px;height:6px;margin-left:6px;vertical-align:2px}}
 .row-text{{font-size:.95rem;line-height:1.4}}
 @media (max-width:439px){{.row{{grid-template-columns:1fr;gap:3px}}}}
 .signoff{{text-align:right;font-style:italic;color:var(--muted);
       font-size:.9rem;margin-top:12px}}
 .citation{{border:1.5px dashed var(--alert);background:#FDF6F2;
       padding:10px 12px;margin:13px 0 2px;
       font-family:'IBM Plex Mono',monospace}}
 .cite-head{{display:flex;justify-content:space-between;font-weight:600;
       font-size:12px;letter-spacing:.06em;color:var(--alert);
       text-transform:uppercase}}
 .cite-body{{font-size:11px;line-height:1.55;margin-top:6px}}
 .cite-row{{display:flex;justify-content:space-between;gap:8px;font-size:11px;
       border-top:1px solid #EAD9CF;padding-top:5px;margin-top:5px}}
 .cite-row a{{color:var(--water)}}
 .pv-banner{{max-width:680px;margin:0 auto 10px;background:var(--alert);
       color:var(--sheet);font-family:'IBM Plex Mono',monospace;font-weight:600;
       font-size:11px;letter-spacing:.06em;text-align:center;padding:6px 10px}}
 .pv-banner a{{color:var(--sheet)}}
 .pv-bar{{display:flex;flex-wrap:wrap;gap:4px;align-items:center;
       font-family:'IBM Plex Mono',monospace;font-size:10.5px;font-weight:500;
       color:var(--muted);letter-spacing:.06em;padding:9px 0 0}}
 .pv-link{{color:var(--ink);text-decoration:none;padding:3px 7px;
       border:1px solid var(--rule)}}
 .pv-link.active{{background:var(--ink);color:var(--sheet);border-color:var(--ink)}}
 footer{{border-top:3px double var(--ink);margin-top:16px;padding-top:12px;
       display:grid;grid-template-columns:1.2fr 1fr;gap:16px;font-size:.92rem;
       line-height:1.5}}
 footer .tech{{font-family:'IBM Plex Mono',monospace;font-size:11px;
       color:var(--muted);line-height:1.7;word-break:break-all}}
 footer a{{color:var(--water)}}
 @media (max-width:520px){{footer{{grid-template-columns:1fr}}}}
</style></head><body><div class="sheet">
<div class="microbar"><span>Form GK-01 // Fly.io Sprite</span>
<span><span class="dotlive"></span>Live &middot; Refresh 30s &middot; {updated}</span></div>
<div class="mast"><h1>GRASSKEEPER</h1>
<p class="deck">Municipal Turf &amp; On-Chain Trespass Survey.</p>
<div class="stamp">{stamp_word}</div></div>
<figure><div class="plate">{lawn_svg()}</div>
<figcaption>Fig. 1 — Plot Survey (Plan View) &middot; Scale 1:25 &middot; Status: {_caption()}</figcaption></figure>
<div class="ledger">
{_meter("Health", hp, "#3B6B46", n_health)}
{_meter("Height", h, "#C69728" if h >= 75 else "#3B6B46", n_height)}
{_meter("Moisture", moist, "#2B6478", n_moisture)}
{_meter("Trample Damage", dmg, "#B83A2D" if dmg >= 45 else "#765638", n_damage)}
</div>
<div class="tally">
<div><b>{t['tramples']}</b><span>Tx Tramples</span></div>
<div><b>{t['waters']}</b><span>Waterings</span></div>
<div><b>{t['mows']}</b><span>Mowings</span></div>
<div><b>{t['reseeds']}</b><span>Reseeds</span></div>
<div><b>{state['ticks']}</b><span>Min on Duty</span></div>
</div>
<div class="loghead"><span>Groundsman&rsquo;s Log</span>
<span>Temperament: <span style="color:{temp_color}">{temp_word}</span></span></div>
{render_citation()}
{lead_html}
{log_rows}
<div class="signoff">— Logged automatically after {state['ticks']}m on duty. Do not step on the edging.</div>
<footer>
<div>Every minute, this agent inspects its owner&rsquo;s public wallet and tends
the plot accordingly — watering, mowing, reseeding, and complaining in writing.
Its diary is composed through the <b>Sprites OpenRouter Connector</b>, so this
machine holds no API key of any kind. State is kept on the Sprite&rsquo;s own
persistent disk. Raw return: <a href="/state.json">/state.json</a></div>
<div class="tech">WALLET UNDER SURVEY<br>{WALLET}<br>
CHAINS: GIWA SEPOLIA &middot; ETHEREUM &middot; BSC<br>
READ-ONLY. NO KEYS. NO SIGNING.<br>
TENDING SINCE {state['started_at']}</div>
</footer></div></body></html>"""


# --- Inspection previews: ?preview=trampled|parched|overgrown renders the
# sheet from a simulated state, so every condition can be shown on demand.
PREVIEW_PRESETS = {
    "trampled": {
        "fields": {"health": 42, "height": 34, "moisture": 58, "damage": 74},
        "totals": {"tramples": 9, "waters": 3, "mows": 1, "reseeds": 1},
        "last_chain": "GIWA Sepolia",
        "tx_by_chain": {"GIWA Sepolia": 6, "Ethereum": 2, "BSC": 1},
        "diary": {"t": "PREVIEW", "kind": "trample",
                  "text": "Three transactions on GIWA Sepolia before noon. "
                          "My turf is not your personal crosswalk."},
    },
    "parched": {
        "fields": {"health": 51, "height": 28, "moisture": 14, "damage": 10},
        "totals": {"tramples": 2, "waters": 5, "mows": 2, "reseeds": 0},
        "last_chain": "GIWA Sepolia",
        "tx_by_chain": {"GIWA Sepolia": 2},
        "diary": {"t": "PREVIEW", "kind": "water",
                  "text": "Soil cracking like cheap pottery. Opening the "
                          "valves before the whole plot turns to hay."},
    },
    "overgrown": {
        "fields": {"health": 84, "height": 91, "moisture": 66, "damage": 0},
        "totals": {"tramples": 0, "waters": 1, "mows": 0, "reseeds": 0},
        "last_chain": None,
        "tx_by_chain": {},
        "diary": {"t": "PREVIEW", "kind": "mow",
                  "text": "Suspiciously quiet wallet. The dandelions are "
                          "staging a coup; fetching the mower."},
    },
}


def apply_preview(path):
    """Return (simulated_state, key) for a valid ?preview=, else (None, None)."""
    key = (parse_qs(urlparse(path).query).get("preview") or [None])[0]
    if key not in PREVIEW_PRESETS:
        return None, None
    p = PREVIEW_PRESETS[key]
    st = copy.deepcopy(state)
    st.update(p["fields"])
    st["totals"].update(p["totals"])
    st["last_chain"] = p["last_chain"]
    st["tx_by_chain"] = dict(p["tx_by_chain"])
    st["diary"] = [p["diary"]] + st["diary"]
    return st, key


def render_page(preview_state=None, preview_key=None):
    global state
    if preview_state is None:
        return _render_page_inner()
    live = state
    state = preview_state
    try:
        html = _render_page_inner()
    finally:
        state = live
    html = html.replace('<meta http-equiv="refresh" content="30">', "")
    links = []
    for key, label in ((None, "LIVE"), ("trampled", "TRAMPLED"),
                       ("parched", "PARCHED"), ("overgrown", "OVERGROWN")):
        href = "/" if key is None else f"/?preview={key}"
        cls = "pv-link active" if key == preview_key else "pv-link"
        links.append(f'<a class="{cls}" href="{href}">{label}</a>')
    bar = ('<nav class="pv-bar"><span>INSPECT MODE:</span>' +
           "".join(links) + "</nav>")
    banner = ('<div class="pv-banner">SIMULATION PREVIEW &middot; NOT LIVE '
              'STATE &middot; <a href="/">RETURN TO LIVE</a></div>')
    html = html.replace('<div class="sheet">', banner + '<div class="sheet">', 1)
    html = html.replace('<div class="mast">', bar + '<div class="mast">', 1)
    return html


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            if self.path.startswith("/state.json"):
                body = json.dumps(state, indent=1).encode()
                ctype = "application/json"
            else:
                pmode = (parse_qs(urlparse(self.path).query)
                         .get("preview") or [None])[0]
                body = grasskeeper_page.render_page(
                    state, wallet=WALLET, preview_mode=pmode).encode()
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
