#!/usr/bin/env python3
"""
GrassKeeper — Complete stdlib-only Python drop-in server & renderer.
Integrates "The Groundsman's Inspection Sheet" (archival cream paper, Newsreader +
IBM Plex Mono, top-down 600x380 SVG survey, ?preview= modes, knockdown KEEP OFF
sign, Trespass Citation) with a zero-dependency vanilla JS 3D Front Yard canvas,
3 session-randomized chain trails (GIWA Sepolia, Base Sepolia, ETH Sepolia), and procedural
Web Audio nature ambience.

Zero external Python packages. Zero external JS libraries. Only Google Fonts.
"""

from __future__ import annotations

import copy
import html
import json
import math
import os
import random
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

# =============================================================================
# CHAIN CONFIGURATION (GIWA Sepolia, Base Sepolia, ETH Sepolia)
# =============================================================================
WALLET_ADDRESS = os.environ.get(
    "GRASSKEEPER_WALLET",
    "0xbD857Edf200c47c9e69b89bf8D7c52c424435Ef1",
)
STATE_FILE = os.environ.get("GRASSKEEPER_STATE", "state.json")

CHAINS = [
    {
        "key": "GIWA Sepolia",
        "short": "GIWA",
        "explorer": "https://sepolia-explorer.giwa.io/address/",
        "aliases": ("giwa sepolia", "giwa_sepolia", "giwa"),
    },
    {
        "key": "Base Sepolia",
        "short": "BASE",
        "explorer": "https://sepolia.basescan.org/address/",
        "aliases": ("base sepolia", "base_sepolia", "base"),
    },
    {
        "key": "ETH Sepolia",
        "short": "ETH",
        "explorer": "https://sepolia.etherscan.io/address/",
        "aliases": ("eth sepolia", "eth_sepolia", "ethereum sepolia", "sepolia", "eth"),
    },
]

CHAIN_BY_KEY = {c["key"]: c for c in CHAINS}


def normalize_chain_name(raw: str | None) -> str | None:
    if not raw:
        return None
    low = str(raw).strip().lower()
    for c in CHAINS:
        if low == c["key"].lower() or low in c["aliases"]:
            return c["key"]
    return str(raw).strip()


def normalize_chain_map(raw_map: dict | None) -> dict[str, int]:
    out = {c["key"]: 0 for c in CHAINS}
    if not isinstance(raw_map, dict):
        return out
    for k, v in raw_map.items():
        canon = normalize_chain_name(k)
        if canon in out:
            try:
                out[canon] += int(v)
            except (TypeError, ValueError):
                pass
    return out


# =============================================================================
# PREVIEW PRESETS (?preview=trampled | parched | overgrown)
# =============================================================================
PREVIEW_PRESETS = {
    "trampled": {
        "health": 44,
        "height": 36,
        "moisture": 56,
        "damage": 74,
        "last_chain": "Base Sepolia",
        "tx_by_chain": {"GIWA Sepolia": 3, "Base Sepolia": 3, "ETH Sepolia": 1},
        "active_mud_by_chain": {"GIWA Sepolia": 8, "Base Sepolia": 9, "ETH Sepolia": 4},
        "totals": {"tramples": 7, "waters": 2, "mows": 1, "reseeds": 0},
        "diary": [
            {
                "t": "PREVIEW",
                "kind": "trample",
                "text": "Three transactions on Base Sepolia before noon. My front yard is not your personal crosswalk—sign knocked flat into the mud.",
            },
            {
                "t": "PREVIEW",
                "kind": "trample",
                "text": "GIWA Sepolia and ETH Sepolia both left fresh bootprints. Three separate testnet trails ruining an honest morning's mow.",
            },
        ],
    },
    "parched": {
        "health": 52,
        "height": 28,
        "moisture": 15,
        "damage": 12,
        "last_chain": "GIWA Sepolia",
        "tx_by_chain": {"GIWA Sepolia": 1, "Base Sepolia": 0, "ETH Sepolia": 0},
        "active_mud_by_chain": {"GIWA Sepolia": 3, "Base Sepolia": 0, "ETH Sepolia": 0},
        "totals": {"tramples": 1, "waters": 1, "mows": 1, "reseeds": 0},
        "diary": [
            {
                "t": "PREVIEW",
                "kind": "water",
                "text": "Soil cracking like dry pottery under the sun. Opening the sprinkler valves before the whole yard turns to hay.",
            }
        ],
    },
    "overgrown": {
        "health": 82,
        "height": 91,
        "moisture": 64,
        "damage": 0,
        "last_chain": None,
        "tx_by_chain": {"GIWA Sepolia": 0, "Base Sepolia": 0, "ETH Sepolia": 0},
        "active_mud_by_chain": {"GIWA Sepolia": 0, "Base Sepolia": 0, "ETH Sepolia": 0},
        "totals": {"tramples": 0, "waters": 3, "mows": 0, "reseeds": 0},
        "diary": [
            {
                "t": "PREVIEW",
                "kind": "mow",
                "text": "Suspiciously quiet across GIWA, Base, and ETH Sepolia. The dandelions are staging a coup—fetching the mower.",
            }
        ],
    },
}


def clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> int:
    try:
        return int(max(lo, min(hi, round(float(val)))))
    except (TypeError, ValueError):
        return 0


def normalize_state(raw: dict | None) -> dict:
    s = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    totals = s.get("totals") if isinstance(s.get("totals"), dict) else {}
    tx_by_chain = normalize_chain_map(s.get("tx_by_chain"))
    raw_active = s.get("active_mud_by_chain")
    damage = clamp(s.get("damage", 0))

    # If polling loop doesn't store active_mud_by_chain yet, derive proportionally from tx_by_chain & damage
    if isinstance(raw_active, dict):
        active_mud = normalize_chain_map(raw_active)
    else:
        active_mud = {c["key"]: 0 for c in CHAINS}
        if damage > 0:
            total_tx = sum(tx_by_chain.values())
            if total_tx > 0:
                scale = max(0.25, damage / 100.0)
                for k, cnt in tx_by_chain.items():
                    if cnt > 0:
                        active_mud[k] = min(16, max(2, round(cnt * 3 * scale)))
            else:
                lc = normalize_chain_name(s.get("last_chain")) or "GIWA Sepolia"
                if lc in active_mud:
                    active_mud[lc] = min(16, max(3, round(damage * 0.18)))

    diary_clean = []
    for item in (s.get("diary") or [])[:25]:
        if isinstance(item, dict):
            diary_clean.append(
                {
                    "t": str(item.get("t", "")),
                    "kind": str(item.get("kind", "quiet")).lower(),
                    "text": str(item.get("text", "")),
                }
            )

    return {
        "health": clamp(s.get("health", 100)),
        "height": clamp(s.get("height", 30)),
        "moisture": clamp(s.get("moisture", 70)),
        "damage": damage,
        "nonces": s.get("nonces") if isinstance(s.get("nonces"), dict) else {},
        "last_chain": normalize_chain_name(s.get("last_chain")),
        "tx_by_chain": tx_by_chain,
        "active_mud_by_chain": active_mud,
        "totals": {
            "tramples": int(totals.get("tramples", sum(tx_by_chain.values())) or 0),
            "waters": int(totals.get("waters", 0) or 0),
            "mows": int(totals.get("mows", 0) or 0),
            "reseeds": int(totals.get("reseeds", 0) or 0),
        },
        "diary": diary_clean,
        "ticks": int(s.get("ticks", 0) or 0),
        "started_at": str(s.get("started_at", "")),
    }


def apply_preview(live_state: dict, preview_mode: str | None) -> tuple[dict, str | None]:
    if preview_mode not in PREVIEW_PRESETS:
        return live_state, None
    sim = copy.deepcopy(live_state)
    sim.update(copy.deepcopy(PREVIEW_PRESETS[preview_mode]))
    return normalize_state(sim), preview_mode


# =============================================================================
# 2D TOP-DOWN ARCHIVAL SVG SURVEY PLATE (viewBox 600x380, fallback & toggle)
# =============================================================================
def _lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> str:
    t = max(0.0, min(1.0, t))
    r = int(round(c1[0] + (c2[0] - c1[0]) * t))
    g = int(round(c1[1] + (c2[1] - c1[1]) * t))
    b = int(round(c1[2] + (c2[2] - c1[2]) * t))
    return f"#{r:02x}{g:02x}{b:02x}"


def render_topdown_svg(state: dict) -> str:
    health = state["health"]
    height = state["height"]
    moisture = state["moisture"]
    damage = state["damage"]
    last_chain = state["last_chain"] or "GIWA Sepolia"

    # Turf base color from health + moisture
    base_rgb = (
        int(143 + (59 - 143) * (health / 100.0)),
        int(126 + (107 - 126) * (health / 100.0)),
        int(86 + (70 - 86) * (health / 100.0)),
    )
    if moisture < 40:
        dry_t = ((40 - moisture) / 40.0) * 0.52
        turf_hex = _lerp_rgb(base_rgb, (176, 154, 88), dry_t)
    else:
        turf_hex = f"#{base_rgb[0]:02x}{base_rgb[1]:02x}{base_rgb[2]:02x}"

    parts: list[str] = [
        '<svg viewBox="0 0 600 380" width="100%" role="img" aria-label="Top-down architectural turf survey">',
        '<defs><g id="boot"><ellipse cx="0" cy="-3" rx="3.4" ry="5.2"/><rect x="-2.4" y="3.2" width="4.8" height="3.2" rx="1.2"/></g></defs>',
        '<rect width="600" height="380" fill="#FAF7F0"/>',
    ]

    # Drafting ticks & corner crosshairs
    for x in range(25, 580, 25):
        parts.append(f'<line x1="{x}" y1="0" x2="{x}" y2="6" stroke="#8F8A7B" stroke-width="0.8"/>')
    for y in range(25, 360, 25):
        parts.append(f'<line x1="0" y1="{y}" x2="6" y2="{y}" stroke="#8F8A7B" stroke-width="0.8"/>')
    for cx, cy in ((14, 14), (586, 14), (14, 366), (586, 366)):
        parts.append(
            f'<path d="M{cx-4},{cy}h8M{cx},{cy-4}v8" stroke="#5C6356" stroke-width="0.9"/>'
        )

    # Flagstone curbing around turf (28..572 x 28..352)
    parts.append('<rect x="20" y="20" width="560" height="340" fill="#DCD5C6" stroke="#8C8474" stroke-width="1"/>')
    parts.append(f'<rect x="30" y="30" width="540" height="320" fill="{turf_hex}" stroke="#5C6356" stroke-width="0.8"/>')

    # Mower stripes (fade out as height grows)
    stripe_op = max(0.0, (72 - height) / 72.0) * 0.14
    if stripe_op > 0.01:
        sw = 540 / 10
        for i in range(0, 10, 2):
            parts.append(
                f'<rect x="{30 + i * sw:.1f}" y="30" width="{sw:.1f}" height="320" fill="#FFFFFF" opacity="{stripe_op:.3f}"/>'
            )

    # Moisture effects (dry cracks or sprinkler arcs)
    rng = random.Random(1337)
    if moisture < 35:
        op = ((35 - moisture) / 35.0) * 0.62
        for _ in range(18):
            x0, y0 = rng.randint(45, 555), rng.randint(45, 335)
            d = f"M{x0},{y0}"
            for _ in range(3):
                x0 += rng.randint(-18, 18)
                y0 += rng.randint(-18, 18)
                d += f" L{x0},{y0}"
            parts.append(f'<path d="{d}" fill="none" stroke="#6E5A3D" stroke-width="1" opacity="{op:.2f}"/>')
    elif moisture >= 70:
        for sx, sy in ((54, 54), (546, 326)):
            parts.append(f'<circle cx="{sx}" cy="{sy}" r="3.2" fill="#B8934A"/>')
            for r in (28, 54, 80):
                parts.append(
                    f'<circle cx="{sx}" cy="{sy}" r="{r}" fill="none" stroke="#2B6478" stroke-dasharray="4 5" opacity="0.28"/>'
                )

    # Grass tufts, dandelions, and daisies
    tuft_n = int(45 + height * 1.1)
    tuft_len = 4 + (height / 100.0) * 5.5
    for _ in range(tuft_n):
        tx, ty = rng.uniform(36, 564), rng.uniform(36, 344)
        parts.append(
            f'<path d="M{tx:.1f},{ty:.1f} l-2.2,-{tuft_len:.1f} M{tx:.1f},{ty:.1f} l0,-{tuft_len*1.1:.1f} M{tx:.1f},{ty:.1f} l2.2,-{tuft_len:.1f}" '
            'stroke="#244229" stroke-width="0.9" opacity="0.45"/>'
        )

    if height >= 65:
        for _ in range(int((height - 60) * 0.45)):
            dx, dy = rng.uniform(42, 558), rng.uniform(42, 338)
            parts.append(f'<circle cx="{dx:.1f}" cy="{dy:.1f}" r="3.4" fill="#C69728"/>')

    if health >= 75 and damage < 20:
        for _ in range(14):
            fx, fy = rng.uniform(44, 556), rng.uniform(44, 336)
            parts.append(f'<circle cx="{fx:.1f}" cy="{fy:.1f}" r="2.6" fill="#FAF7F0"/>')
            parts.append(f'<circle cx="{fx:.1f}" cy="{fy:.1f}" r="1.1" fill="#C69728"/>')

    # Trample mud & bootprints per chain
    chain_paths = {
        "GIWA Sepolia": ((95, 336), (175, 195), (235, 58), "#5E4126", "#422B16"),
        "Base Sepolia": ((260, 336), (345, 190), (425, 58), "#4B5D6B", "#2F3D48"),
        "ETH Sepolia": ((430, 336), (485, 195), (520, 62), "#7A4232", "#592D21"),
    }
    if damage > 0:
        mud_map = state["active_mud_by_chain"]
        for c_key, (p0, p1, p2, mud_col, boot_col) in chain_paths.items():
            cnt = min(14, mud_map.get(c_key, 0))
            if cnt <= 0:
                continue
            for i in range(cnt):
                t = i / 13.0
                mt = 1.0 - t
                bx = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
                by = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
                side = -7 if i % 2 == 0 else 7
                parts.append(
                    f'<ellipse cx="{bx+side:.1f}" cy="{by:.1f}" rx="12" ry="8" fill="{mud_col}" opacity="0.52"/>'
                )
                parts.append(
                    f'<use href="#boot" x="{bx+side:.1f}" y="{by:.1f}" fill="{boot_col}" transform="rotate(-18 {bx+side:.1f} {by:.1f})"/>'
                )
        if damage >= 45:
            short_c = CHAIN_BY_KEY.get(last_chain, {}).get("short", "TX")
            parts.append(
                f'<rect x="255" y="135" width="150" height="72" fill="none" stroke="#B83A2D" stroke-dasharray="4 3" stroke-width="1.2"/>'
                f'<text x="260" y="129" font-family="IBM Plex Mono, monospace" font-size="9" font-weight="600" fill="#B83A2D">TRAMPLE ZONE · {html.escape(short_c)}</text>'
            )

    # KEEP OFF THE GRASS sign (stands straight <45, knocked sideways >=45)
    fallen = damage >= 45
    sign_tf = 'translate(96, 86) rotate(34)' if fallen else 'translate(96, 80)'
    mud_u = (
        '<ellipse cx="96" cy="94" rx="22" ry="8" fill="#4F3822" opacity="0.55"/>'
        if fallen
        else '<ellipse cx="96" cy="95" rx="14" ry="3.5" fill="#1C231B" opacity="0.22"/>'
    )
    parts.append(
        f'{mud_u}<g transform="{sign_tf}">'
        '<rect x="-2" y="2" width="4" height="14" fill="#5C4430"/>'
        '<rect x="-32" y="-14" width="64" height="21" fill="#FAF7F0" stroke="#1C231B" stroke-width="1.2"/>'
        '<text x="0" y="-4" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="6.8" font-weight="600" fill="#1C231B">KEEP OFF</text>'
        '<text x="0" y="4" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="6.8" font-weight="600" fill="#B83A2D">THE GRASS</text>'
        '</g>'
    )

    # Bottom-left status + bottom-right cartouche cleanly inset inside turf
    if health >= 80 and damage <= 15:
        parts.append(
            '<text x="42" y="338" font-family="IBM Plex Mono, monospace" font-size="10" font-weight="600" fill="#FAF7F0">✓ PRIME TURF</text>'
        )
    parts.append(
        '<g transform="translate(492, 304)">'
        '<rect width="68" height="36" fill="#FAF7F0" stroke="#1C231B" stroke-width="1"/>'
        '<text x="34" y="14" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="9" font-weight="600" fill="#1C231B">N ↑</text>'
        '<text x="34" y="28" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="8.5" fill="#5C6356">PLOT 01</text>'
        '</g></svg>'
    )
    return "".join(parts)


# =============================================================================
# MAIN HTML RENDERER ("The Groundsman's Inspection Sheet" + Embedded 3D Yard)
# =============================================================================
def _status_verdict(state: dict) -> tuple[str, str, str, str]:
    """Returns (stamp_text, stamp_class, temperament_text, temperament_color)."""
    if state["damage"] >= 45:
        return ("TRAMPLED", "stamp-red", "FUMING", "#B83A2D")
    if state["moisture"] < 30:
        return ("PARCHED", "stamp-ochre", "PARCHED & TESTY", "#A87B1E")
    if state["height"] >= 75:
        return ("OVERGROWN", "stamp-ochre", "OVERWHELMED", "#7C6F26")
    if state["health"] >= 80 and state["damage"] < 15:
        return ("PRISTINE", "stamp-green", "GRUDGINGLY CONTENT", "#3B6B46")
    return ("FAIR", "stamp-ink", "SUSPICIOUS", "#5C6356")


def render_page(
    raw_live_state: dict,
    wallet: str = WALLET_ADDRESS,
    preview_mode: str | None = None,
    state_json_url: str = "/state.json",
) -> str:
    live_state = normalize_state(raw_live_state)
    state, active_preview = apply_preview(live_state, preview_mode)

    stamp_text, stamp_cls, temp_text, temp_col = _status_verdict(state)
    refresh_meta = "" if active_preview else '<meta http-equiv="refresh" content="30">'

    # Vital notes & bar colors
    h_note = "Don’t touch it." if state["health"] >= 85 else ("Holding together." if state["health"] >= 60 else "Looking rough.")
    ht_note = "Knee-high jungle." if state["height"] >= 75 else ("Getting shaggy." if state["height"] >= 50 else "Wimbledon trim.")
    m_note = "Sprinklers active." if state["moisture"] >= 68 else ("Cracking dry." if state["moisture"] < 30 else "Adequate.")
    d_note = "Untrodden. Suspicious." if state["damage"] == 0 else ("Bootprints everywhere." if state["damage"] >= 45 else "Scuffed turf.")

    h_col = "#B83A2D" if state["health"] < 50 else ("#C69728" if state["health"] < 75 else "#3B6B46")
    ht_col = "#C69728" if state["height"] >= 70 else "#3B6B46"
    m_col = "#C69728" if state["moisture"] < 30 else "#2B6478"
    d_col = "#B83A2D" if state["damage"] >= 40 else "#C69728"

    # Preview bar
    pv_modes = [(None, "LIVE"), ("trampled", "TRAMPLED"), ("parched", "PARCHED"), ("overgrown", "OVERGROWN")]
    pv_links = []
    for k, lbl in pv_modes:
        href = "/" if k is None else f"/?preview={k}"
        cls = "pv-link active" if active_preview == k else "pv-link"
        pv_links.append(f'<a class="{cls}" href="{href}">{lbl}</a>')
    pv_banner = (
        '<div class="pv-banner">SIMULATION PREVIEW · NOT LIVE STATE · <a href="/">RETURN TO LIVE</a></div>'
        if active_preview
        else ""
    )

    # Trespass Citation per chain
    citation_html = ""
    if state["totals"]["tramples"] > 0 or state["damage"] > 0:
        lc = state["last_chain"] or "GIWA Sepolia"
        c_meta = CHAIN_BY_KEY.get(lc, CHAINS[0])
        exp_url = f'{c_meta["explorer"]}{html.escape(wallet)}'
        short_addr = f"{wallet[:6]}…{wallet[-4:]}" if len(wallet) > 12 else wallet
        breakdown = " · ".join(
            f'{c["short"]} {state["tx_by_chain"].get(c["key"], 0)}' for c in CHAINS
        )
        citation_html = (
            '<aside class="citation">'
            '<div class="cit-head">'
            f'<span>TRESPASS CITATION #{state["totals"]["tramples"]:02d}</span>'
            f'<span>{html.escape(lc.upper())}</span>'
            '</div>'
            '<div class="cit-body">'
            f'OFFENDER: <a href="{exp_url}" target="_blank" rel="noopener">{html.escape(short_addr)}</a>'
            f' · DAMAGE: <strong>{state["damage"]}/100</strong>'
            f' · TALLY: {html.escape(breakdown)}'
            '</div></aside>'
        )

    # Diary entries
    diary = state["diary"]
    if diary:
        lead = diary[0]
        lead_kind = lead["kind"].upper()
        lead_border = {
            "trample": "#B83A2D",
            "water": "#2B6478",
            "mow": "#3B6B46",
            "reseed": "#C69728",
        }.get(lead["kind"], "#5C6356")
        lead_html = (
            f'<div class="lead-entry" style="border-left-color:{lead_border};">'
            f'<div class="lead-meta">LATEST · {html.escape(lead["t"] or "RECENT")} · [{html.escape(lead_kind)}]</div>'
            f'<blockquote class="lead-quote">“{html.escape(lead["text"])}”</blockquote>'
            '</div>'
        )
        rows = []
        for entry in diary[1:]:
            k = entry["kind"]
            dot_col = {
                "trample": "#B83A2D",
                "water": "#2B6478",
                "mow": "#3B6B46",
                "reseed": "#C69728",
            }.get(k, "#5C6356")
            rows.append(
                '<li class="log-row">'
                f'<div class="log-ts"><span class="log-dot" style="background:{dot_col};"></span>{html.escape(entry["t"])}</div>'
                f'<div class="log-txt">{html.escape(entry["text"])}</div>'
                '</li>'
            )
        history_html = f'<ul class="log-list">{"".join(rows)}</ul>' if rows else ""
    else:
        lead_html = '<div class="lead-entry"><blockquote class="lead-quote">“Fresh sod laid. No entries yet—enjoy the silence.”</blockquote></div>'
        history_html = ""

    # Clickable footer chain explorer links
    chain_links_html = " · ".join(
        f'<a href="{c["explorer"]}{html.escape(wallet)}" target="_blank" rel="noopener">{html.escape(c["key"].upper())} ↗</a>'
        for c in CHAINS
    )

    # Safe JSON payload injected directly into PRESETS.live (no </script> breakout)
    def safe_json(obj: object) -> str:
        return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")

    payload_json = safe_json(
        {
            "live": live_state,
            "active": state,
            "previewMode": active_preview,
            "stateUrl": state_json_url,
            "chains": [c["key"] for c in CHAINS],
        }
    )

    svg_2d = render_topdown_svg(state)
    last_ts = html.escape(diary[0]["t"]) if diary and diary[0]["t"] else "LIVE"
    started_line = (
        f'<div>TENDING SINCE {html.escape(state["started_at"])}</div>'
        if state["started_at"]
        else ""
    )
    dot_cls = "dot red" if state["damage"] >= 45 else "dot"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
{refresh_meta}
<title>GrassKeeper — Form GK-01</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,600;1,6..72,400&display=swap" rel="stylesheet">
<style>
  :root {{
    --paper: #F2ECE0;
    --sheet: #FAF7F0;
    --ink: #1C231B;
    --muted: #5C6356;
    --rule: #D5CCB8;
    --green: #3B6B46;
    --red: #B83A2D;
    --teal: #2B6478;
    --ochre: #C69728;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: var(--paper);
    color: var(--ink);
    font-family: 'Newsreader', Georgia, serif;
    padding: 14px 10px 28px;
    -webkit-font-smoothing: antialiased;
  }}
  .sheet {{
    max-width: 720px;
    margin: 0 auto;
    background: var(--sheet);
    border: 2px solid var(--ink);
    outline: 1px solid var(--ink);
    outline-offset: 3px;
    padding: 16px 18px 20px;
  }}
  .mono {{ font-family: 'IBM Plex Mono', ui-monospace, Menlo, monospace; font-variant-numeric: tabular-nums; }}

  /* Preview Banner & Bar */
  .pv-banner {{
    background: var(--red); color: var(--sheet);
    font: 600 11px/1.4 'IBM Plex Mono', monospace; letter-spacing: .06em;
    text-align: center; padding: 6px 10px; margin-bottom: 10px;
  }}
  .pv-banner a {{ color: var(--sheet); text-decoration: underline; }}

  .meta-bar {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 8px; padding-bottom: 8px; border-bottom: 1px solid var(--rule);
    font: 500 10.5px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; color: var(--muted);
  }}
  .live-ind {{ display: inline-flex; align-items: center; gap: 6px; color: var(--ink); }}
  .dot {{ width: 7px; height: 7px; border-radius: 50%; background: var(--green); display: inline-block; }}
  .dot.red {{ background: var(--red); }}

  .pv-bar {{
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
    padding: 8px 0; border-bottom: 1px solid var(--rule);
    font: 500 10.5px/1 'IBM Plex Mono', monospace; letter-spacing: .05em; color: var(--muted);
  }}
  .pv-links {{ display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px; }}
  .pv-link, .ctrl-btn {{
    color: var(--ink); background: transparent; text-decoration: none;
    padding: 4px 8px; border: 1px solid var(--rule); cursor: pointer;
    font: 500 10.5px/1 'IBM Plex Mono', monospace; letter-spacing: .05em;
  }}
  .pv-link.active, .ctrl-btn.active {{ background: var(--ink); color: var(--sheet); border-color: var(--ink); }}
  .ctrl-btn.on {{ background: var(--green); color: var(--sheet); border-color: var(--green); }}

  /* Masthead */
  .masthead {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 12px; padding: 14px 0 12px; border-bottom: 1.5px solid var(--ink);
  }}
  .title {{
    font-size: clamp(1.9rem, 5vw, 2.55rem); font-weight: 600;
    letter-spacing: -0.02em; line-height: 1.02;
  }}
  .subtitle {{ font-style: italic; font-size: 0.98rem; color: var(--muted); margin-top: 3px; }}
  .stamp {{
    display: inline-block; padding: 5px 11px; border: 2px solid;
    font: 600 12px/1 'IBM Plex Mono', monospace; letter-spacing: .12em;
    transform: rotate(-4deg);
  }}
  .stamp-green {{ color: var(--green); border-color: var(--green); }}
  .stamp-red {{ color: var(--red); border-color: var(--red); background: rgba(184,58,45,0.06); }}
  .stamp-ochre {{ color: #9E7318; border-color: #9E7318; }}
  .stamp-ink {{ color: var(--ink); border-color: var(--ink); }}

  /* Hero Stage (3D Front Yard + 2D SVG Toggle) */
  .plate-wrap {{ margin-top: 14px; border: 1px solid var(--ink); background: #EBF1E4; position: relative; }}
  #yard-3d-wrap {{ position: relative; width: 100%; height: clamp(270px, 46vw, 390px); cursor: grab; touch-action: pan-y; }}
  #yard-3d-wrap:active {{ cursor: grabbing; }}
  #yard-canvas {{ display: block; width: 100%; height: 100%; }}
  #yard-2d-wrap {{ display: none; background: var(--sheet); }}
  .stage-hint {{
    position: absolute; bottom: 8px; right: 10px;
    font: 500 9.5px/1 'IBM Plex Mono', monospace; letter-spacing: .06em;
    color: var(--ink); background: rgba(250,247,240,0.82); padding: 4px 7px;
    border: 1px solid var(--rule); pointer-events: none;
  }}
  .plate-cap {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px;
    padding: 7px 10px; border-top: 1px solid var(--ink); background: var(--sheet);
    font: 500 10px/1.3 'IBM Plex Mono', monospace; letter-spacing: .06em; color: var(--muted);
  }}

  /* 2x2 Condition Ledger */
  .vitals {{
    display: grid; grid-template-columns: repeat(2, 1fr);
    border: 1px solid var(--ink); border-top: none;
  }}
  .v-cell {{ padding: 11px 13px; border-right: 1px solid var(--rule); border-bottom: 1px solid var(--rule); }}
  .v-cell:nth-child(2n) {{ border-right: none; }}
  .v-cell:nth-child(n+3) {{ border-bottom: none; }}
  .v-top {{ display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }}
  .v-lbl {{ font: 600 10.5px/1 'IBM Plex Mono', monospace; letter-spacing: .08em; color: var(--muted); }}
  .v-num {{ font: 600 14px/1 'IBM Plex Mono', monospace; font-variant-numeric: tabular-nums; }}
  .bar-track {{
    height: 4px; background: linear-gradient(90deg, transparent 24.5%, var(--sheet) 24.5%, var(--sheet) 25.5%, transparent 25.5%, transparent 49.5%, var(--sheet) 49.5%, var(--sheet) 50.5%, transparent 50.5%, transparent 74.5%, var(--sheet) 74.5%, var(--sheet) 75.5%, transparent 75.5%), #E2DAC9;
    margin-bottom: 6px; overflow: hidden;
  }}
  .bar-fill {{ height: 100%; }}
  .v-note {{ font-style: italic; font-size: 0.9rem; color: var(--muted); }}

  /* 5-Column Duty Tally Strip */
  .tally {{
    display: grid; grid-template-columns: repeat(5, 1fr);
    border: 1px solid var(--ink); border-top: none;
  }}
  .t-cell {{ padding: 10px 6px; text-align: center; border-right: 1px solid var(--rule); }}
  .t-cell:last-child {{ border-right: none; }}
  .t-num {{ font: 600 17px/1.1 'IBM Plex Mono', monospace; font-variant-numeric: tabular-nums; }}
  .t-lbl {{ font: 500 9.5px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; color: var(--muted); margin-top: 3px; }}
  .rules-line {{
    font: 500 10px/1.4 'IBM Plex Mono', monospace; letter-spacing: .06em; color: var(--muted);
    padding: 6px 10px; border: 1px solid var(--ink); border-top: none; background: rgba(213,204,184,0.22);
  }}

  /* Trespass Citation */
  .citation {{
    border: 1.5px dashed var(--red); background: #FDF6F2; padding: 10px 12px;
    margin-top: 14px; font-family: 'IBM Plex Mono', monospace;
  }}
  .cit-head {{
    display: flex; justify-content: space-between; flex-wrap: wrap; gap: 6px;
    font-size: 11px; font-weight: 600; color: var(--red); letter-spacing: .06em; margin-bottom: 4px;
  }}
  .cit-body {{ font-size: 11px; color: var(--ink); line-height: 1.5; overflow-wrap: anywhere; }}
  .cit-body a {{ color: var(--teal); text-decoration: underline; }}

  /* Groundsman's Log */
  .log-sec {{ margin-top: 18px; }}
  .log-head {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 8px;
    padding-bottom: 7px; border-bottom: 1.5px solid var(--ink);
    font: 600 11px/1.2 'IBM Plex Mono', monospace; letter-spacing: .08em;
  }}
  .lead-entry {{ padding: 12px 0 12px 13px; border-left: 3px solid var(--green); margin: 12px 0 6px; }}
  .lead-meta {{ font: 500 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .07em; color: var(--muted); margin-bottom: 5px; }}
  .lead-quote {{ font-style: italic; font-size: 1.15rem; line-height: 1.45; }}
  .log-list {{ list-style: none; border-top: 1px solid var(--rule); }}
  .log-row {{
    display: grid; grid-template-columns: 128px 1fr; gap: 10px;
    padding: 9px 0; border-bottom: 1px solid var(--rule); align-items: baseline;
  }}
  .log-ts {{ font: 500 10.5px/1.2 'IBM Plex Mono', monospace; color: var(--muted); display: flex; align-items: center; gap: 6px; }}
  .log-dot {{ width: 6px; height: 6px; border-radius: 50%; flex-shrink: 0; }}
  .log-txt {{ font-size: 0.96rem; line-height: 1.45; }}
  .signoff {{
    text-align: right; font-style: italic; font-size: 0.88rem; color: var(--muted); margin-top: 10px;
  }}

  /* Colophon Footer */
  .footer {{
    margin-top: 18px; padding-top: 14px; border-top: 3px double var(--ink);
    display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px;
  }}
  .f-copy {{ font-size: 0.9rem; line-height: 1.5; color: var(--muted); }}
  .f-copy strong {{ color: var(--ink); }}
  .f-copy a, .f-meta a {{ color: var(--teal); text-decoration: underline; }}
  .f-meta {{ font: 500 10.5px/1.6 'IBM Plex Mono', monospace; color: var(--muted); }}
  .wallet {{ color: var(--ink); overflow-wrap: anywhere; word-break: break-all; margin: 2px 0 4px; }}

  @media (max-width: 540px) {{
    .sheet {{ padding: 12px; }}
    .tally {{ grid-template-columns: repeat(3, 1fr); }}
    .t-cell:nth-child(3) {{ border-right: none; }}
    .t-cell:nth-child(n+4) {{ border-top: 1px solid var(--rule); }}
    .log-row {{ grid-template-columns: 1fr; gap: 3px; }}
    .footer {{ grid-template-columns: 1fr; }}
  }}
  @media (max-width: 380px) {{
    .vitals {{ grid-template-columns: 1fr; }}
    .v-cell {{ border-right: none; border-bottom: 1px solid var(--rule); }}
    .v-cell:last-child {{ border-bottom: none; }}
  }}
</style>
</head>
<body>
<main class="sheet">
  {pv_banner}

  <div class="meta-bar">
    <span>FORM GK-01 // FLY.IO SPRITE</span>
    <span class="live-ind"><span class="{dot_cls}"></span>LIVE · REFRESH 30S · {last_ts}</span>
  </div>

  <nav class="pv-bar" aria-label="Inspection controls">
    <div class="pv-links">
      <span>VIEW:</span>
      {" ".join(pv_links)}
    </div>
    <div class="pv-links">
      <button type="button" class="ctrl-btn active" id="btn-3d">3D YARD</button>
      <button type="button" class="ctrl-btn" id="btn-2d">2D SURVEY</button>
      <button type="button" class="ctrl-btn" id="btn-audio" aria-pressed="false">🔇 AUDIO</button>
    </div>
  </nav>

  <header class="masthead">
    <div>
      <h1 class="title">GRASSKEEPER</h1>
      <p class="subtitle">Municipal Turf &amp; On-Chain Trespass Survey.</p>
    </div>
    <div class="stamp {stamp_cls}">{stamp_text}</div>
  </header>

  <section class="plate-wrap">
    <div id="yard-3d-wrap" aria-label="Interactive 3D front yard">
      <canvas id="yard-canvas"></canvas>
      <div class="stage-hint">DRAG TO ORBIT · 3 CHAIN TRAILS</div>
    </div>
    <div id="yard-2d-wrap">{svg_2d}</div>
    <noscript><style>#yard-3d-wrap{{display:none}}#yard-2d-wrap{{display:block}}</style></noscript>
    <div class="plate-cap">
      <span>FIG. 1 — FRONT YARD SURVEY · HEALTH {state["health"]} · HEIGHT {state["height"]} · MOISTURE {state["moisture"]} · DAMAGE {state["damage"]}</span>
      <span>GIWA · BASE · ETH</span>
    </div>
  </section>

  <section class="vitals" aria-label="Lawn vitals">
    <div class="v-cell">
      <div class="v-top"><span class="v-lbl">HEALTH</span><span class="v-num">{state["health"]}/100</span></div>
      <div class="bar-track"><div class="bar-fill" style="width:{state["health"]}%;background:{h_col};"></div></div>
      <div class="v-note">{h_note}</div>
    </div>
    <div class="v-cell">
      <div class="v-top"><span class="v-lbl">HEIGHT</span><span class="v-num">{state["height"]}/100</span></div>
      <div class="bar-track"><div class="bar-fill" style="width:{state["height"]}%;background:{ht_col};"></div></div>
      <div class="v-note">{ht_note}</div>
    </div>
    <div class="v-cell">
      <div class="v-top"><span class="v-lbl">MOISTURE</span><span class="v-num">{state["moisture"]}/100</span></div>
      <div class="bar-track"><div class="bar-fill" style="width:{state["moisture"]}%;background:{m_col};"></div></div>
      <div class="v-note">{m_note}</div>
    </div>
    <div class="v-cell">
      <div class="v-top"><span class="v-lbl">TRAMPLE DAMAGE</span><span class="v-num">{state["damage"]}/100</span></div>
      <div class="bar-track"><div class="bar-fill" style="width:{state["damage"]}%;background:{d_col};"></div></div>
      <div class="v-note">{d_note}</div>
    </div>
  </section>

  <section class="tally" aria-label="Operational counters">
    <div class="t-cell"><div class="t-num">{state["totals"]["tramples"]}</div><div class="t-lbl">TX TRAMPLES</div></div>
    <div class="t-cell"><div class="t-num">{state["totals"]["waters"]}</div><div class="t-lbl">WATERINGS</div></div>
    <div class="t-cell"><div class="t-num">{state["totals"]["mows"]}</div><div class="t-lbl">MOWINGS</div></div>
    <div class="t-cell"><div class="t-num">{state["totals"]["reseeds"]}</div><div class="t-lbl">RESEEDS</div></div>
    <div class="t-cell"><div class="t-num">{state["ticks"]}</div><div class="t-lbl">MIN ON DUTY</div></div>
  </section>
  <div class="rules-line">AUTO-RULES: WATER &lt;30 · MOW &gt;78 · RESEED IF DAMAGE &gt;60 · SIGN KNOCKS OVER AT DAMAGE ≥45</div>

  {citation_html}

  <section class="log-sec" aria-label="Groundsman diary">
    <div class="log-head">
      <span>GROUNDSMAN’S LOG</span>
      <span style="color:{temp_col};">TEMPERAMENT: {temp_text}</span>
    </div>
    {lead_html}
    {history_html}
    <p class="signoff">— Logged automatically after {state["ticks"]}m on duty. Do not step on the edging.</p>
  </section>

  <footer class="footer">
    <p class="f-copy">
      Autonomous agent living on a persistent <strong>Fly.io Sprite</strong> microVM. Polls public read-only RPCs every minute, tends the front yard autonomously, and pens its log via the <strong>Sprites OpenRouter Connector</strong> without holding an API key. Raw state: <a href="{html.escape(state_json_url)}">/state.json</a>.
    </p>
    <div class="f-meta">
      <div>WALLET UNDER SURVEY</div>
      <div class="wallet">{html.escape(wallet)}</div>
      <div>CHAINS: {chain_links_html}</div>
      <div>READ-ONLY. NO KEYS. NO SIGNING.</div>
      {started_line}
    </div>
  </footer>
</main>

<script>
(function () {{
  'use strict';

  // Live state injected directly server-side from state.json into PRESETS.live
  const PAYLOAD = {payload_json};
  const PRESETS = {{ live: PAYLOAD.live }};
  const STATE = PAYLOAD.active || PRESETS.live;

  // View toggle (3D Yard vs 2D Archival SVG)
  const wrap3d = document.getElementById('yard-3d-wrap');
  const wrap2d = document.getElementById('yard-2d-wrap');
  const btn3d = document.getElementById('btn-3d');
  const btn2d = document.getElementById('btn-2d');
  let viewMode = '3d';

  btn3d.addEventListener('click', () => {{
    viewMode = '3d';
    wrap3d.style.display = 'block';
    wrap2d.style.display = 'none';
    btn3d.classList.add('active');
    btn2d.classList.remove('active');
    resize();
  }});
  btn2d.addEventListener('click', () => {{
    viewMode = '2d';
    wrap3d.style.display = 'none';
    wrap2d.style.display = 'block';
    btn2d.classList.add('active');
    btn3d.classList.remove('active');
  }});

  // =========================================================================
  // 1. ZERO-DEPENDENCY PROCEDURAL WEB AUDIO (NATURE + AMBIENT + SPRINKLER)
  // =========================================================================
  const AudioFX = {{
    ctx: null, master: null, spGain: null, on: false, bTimer: null, mTimer: null,
    init() {{
      if (this.ctx) return;
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      this.ctx = new AC();
      this.master = this.ctx.createGain();
      this.master.gain.value = 0.0001;
      this.master.connect(this.ctx.destination);

      const sr = this.ctx.sampleRate, len = sr * 2;
      const buf = this.ctx.createBuffer(1, len, sr);
      const d = buf.getChannelData(0);
      let b0 = 0, b1 = 0, b2 = 0;
      for (let i = 0; i < len; i++) {{
        const w = Math.random() * 2 - 1;
        b0 = 0.997 * b0 + w * 0.029;
        b1 = 0.985 * b1 + w * 0.032;
        b2 = 0.950 * b2 + w * 0.048;
        d[i] = (b0 + b1 + b2 + w * 0.015) * 0.25;
      }}

      // Breeze
      const ws = this.ctx.createBufferSource(); ws.buffer = buf; ws.loop = true;
      const wf = this.ctx.createBiquadFilter(); wf.type = 'bandpass'; wf.frequency.value = 340; wf.Q.value = 0.9;
      const lfo = this.ctx.createOscillator(); lfo.frequency.value = 0.14;
      const lg = this.ctx.createGain(); lg.gain.value = 140;
      lfo.connect(lg).connect(wf.frequency); lfo.start();
      const wg = this.ctx.createGain(); wg.gain.value = 0.28;
      ws.connect(wf).connect(wg).connect(this.master); ws.start();

      // Sprinkler hiss when moisture >= 68
      const ss = this.ctx.createBufferSource(); ss.buffer = buf; ss.loop = true;
      const sf = this.ctx.createBiquadFilter(); sf.type = 'highpass'; sf.frequency.value = 2600;
      this.spGain = this.ctx.createGain();
      this.spGain.gain.value = STATE.moisture >= 68 ? 0.12 : 0.0001;
      ss.connect(sf).connect(this.spGain).connect(this.master); ss.start();

      // Warm quiet drone
      [196.0, 293.66].forEach((f, idx) => {{
        const o = this.ctx.createOscillator(); o.type = 'sine'; o.frequency.value = f;
        const g = this.ctx.createGain(); g.gain.value = idx === 0 ? 0.018 : 0.011;
        o.connect(g).connect(this.master); o.start();
      }});

      const birdLoop = () => {{
        this.bTimer = setTimeout(() => {{
          if (this.on && STATE.damage < 65) {{
            const now = this.ctx.currentTime, bf = 2300 + Math.random() * 800;
            for (let i = 0; i < 2; i++) {{
              const t = now + i * 0.13, o = this.ctx.createOscillator(), g = this.ctx.createGain();
              o.frequency.setValueAtTime(bf, t);
              o.frequency.exponentialRampToValueAtTime(bf * 1.35, t + 0.055);
              g.gain.setValueAtTime(0.0001, t);
              g.gain.linearRampToValueAtTime(0.028, t + 0.02);
              g.gain.exponentialRampToValueAtTime(0.0001, t + 0.11);
              o.connect(g).connect(this.master); o.start(t); o.stop(t + 0.12);
            }}
          }}
          birdLoop();
        }}, 4200 + Math.random() * 5000);
      }};
      const notes = [392, 440, 493.88, 587.33, 659.25];
      const chimeLoop = () => {{
        this.mTimer = setTimeout(() => {{
          if (this.on) {{
            const now = this.ctx.currentTime, o = this.ctx.createOscillator(), g = this.ctx.createGain();
            o.type = 'triangle'; o.frequency.value = notes[Math.floor(Math.random() * notes.length)];
            g.gain.setValueAtTime(0.0001, now);
            g.gain.linearRampToValueAtTime(0.036, now + 0.03);
            g.gain.exponentialRampToValueAtTime(0.0001, now + 1.6);
            o.connect(g).connect(this.master); o.start(now); o.stop(now + 1.65);
          }}
          chimeLoop();
        }}, 2800 + Math.random() * 2600);
      }};
      birdLoop(); chimeLoop();
    }},
    toggle() {{
      this.init();
      if (!this.ctx) return false;
      if (this.ctx.state === 'suspended') this.ctx.resume();
      this.on = !this.on;
      const now = this.ctx.currentTime;
      this.master.gain.cancelScheduledValues(now);
      this.master.gain.linearRampToValueAtTime(this.on ? 0.55 : 0.0001, now + 0.4);
      return this.on;
    }}
  }};

  const btnAudio = document.getElementById('btn-audio');
  btnAudio.addEventListener('click', () => {{
    const active = AudioFX.toggle();
    btnAudio.classList.toggle('on', active);
    btnAudio.setAttribute('aria-pressed', String(active));
    btnAudio.textContent = active ? '🔊 NATURE ON' : '🔇 AUDIO';
  }});

  // =========================================================================
  // 2. ZERO-DEPENDENCY VANILLA JS 3D FRONT YARD ENGINE (NO PEOPLE)
  // =========================================================================
  const canvas = document.getElementById('yard-canvas');
  const ctx = canvas.getContext('2d');
  let W = 680, H = 360, DPR = Math.min(window.devicePixelRatio || 1, 2);

  function seededRand(seed) {{
    let s = seed % 2147483647;
    if (s <= 0) s += 2147483646;
    return function () {{ s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; }};
  }}

  // Session-persistent random seed (survives 30s auto-refresh, randomizes per new session)
  let sessionSeed = 0;
  try {{
    const saved = sessionStorage.getItem('gk_trail_seed');
    if (saved) {{
      sessionSeed = parseInt(saved, 10) || 0;
    }}
    if (!sessionSeed) {{
      sessionSeed = Math.floor(Math.random() * 900000) + 1000;
      sessionStorage.setItem('gk_trail_seed', String(sessionSeed));
    }}
  }} catch (e) {{
    sessionSeed = Math.floor(Math.random() * 900000) + 1000;
  }}

  // 3 distinct randomized Bezier trails for GIWA Sepolia, Base Sepolia, ETH Sepolia
  const CHAIN_MUD = {{
    'GIWA Sepolia': {{ mud: 'rgba(92,62,36,0.68)',  boot: '#422B16' }},
    'Base Sepolia': {{ mud: 'rgba(66,78,92,0.66)',  boot: '#2F3B47' }},
    'ETH Sepolia':  {{ mud: 'rgba(118,58,42,0.68)', boot: '#592B1E' }}
  }};

  function buildSessionTrails(seed) {{
    const r = seededRand(seed);
    const corridors = [
      {{ x0: -4.2 - r()*3.2, z0: 7.4, x1: -5.5 + r()*2.2, z1: 2.0 + (r()-0.5)*2, x2: -4.2 + r()*2.0, z2: -3.6, s: Math.floor(r()*9000)+10 }},
      {{ x0:  0.8 + r()*2.2, z0: 7.4, x1:  3.0 + (r()-0.5)*2, z1: 2.6 + (r()-0.5)*2, x2:  2.6 + r()*2.6, z2: -3.6, s: Math.floor(r()*9000)+10 }},
      {{ x0:  5.8 + r()*3.0, z0: 7.4, x1:  7.2 + (r()-0.5)*2, z1: 1.8 + (r()-0.5)*2, x2:  5.8 + r()*2.4, z2: -3.6, s: Math.floor(r()*9000)+10 }}
    ];
    for (let i = corridors.length - 1; i > 0; i--) {{
      const j = Math.floor(r() * (i + 1));
      const tmp = corridors[i]; corridors[i] = corridors[j]; corridors[j] = tmp;
    }}
    return {{
      'GIWA Sepolia': corridors[0],
      'Base Sepolia': corridors[1],
      'ETH Sepolia':  corridors[2]
    }};
  }}

  const TRAILS = buildSessionTrails(sessionSeed);

  function getChainSteps(chainKey, count) {{
    if (!count || count <= 0) return [];
    const tr = TRAILS[chainKey];
    if (!tr) return [];
    const maxN = 16, n = Math.min(maxN, count);
    const r = seededRand(tr.s);
    const out = [];
    for (let i = 0; i < n; i++) {{
      const t = i / (maxN - 1), mt = 1 - t;
      const cx = mt*mt*tr.x0 + 2*mt*t*tr.x1 + t*t*tr.x2;
      const cz = mt*mt*tr.z0 + 2*mt*t*tr.z1 + t*t*tr.z2;
      const dx = 2*mt*(tr.x1 - tr.x0) + 2*t*(tr.x2 - tr.x1);
      const dz = 2*mt*(tr.z1 - tr.z0) + 2*t*(tr.z2 - tr.z1);
      const len = Math.hypot(dx, dz) || 1;
      const nx = -dz / len, nz = dx / len;
      const side = i % 2 === 0 ? -0.32 : 0.32;
      out.push({{
        x: cx + nx * side + (r() - 0.5) * 0.14,
        z: cz + nz * side + (r() - 0.5) * 0.14,
        ang: Math.atan2(dx, dz)
      }});
    }}
    return out;
  }}

  // Precompute static yard flora & droplets
  const rFlora = seededRand(4242);
  const grassPts = [];
  for (let i = 0; i < 150; i++) {{
    let gx = (rFlora() - 0.5) * 20.5;
    let gz = (rFlora() - 0.5) * 13.5 + 0.5;
    if (Math.abs(gx + 1.2 - gz * -0.16) < 1.3 && gz > -4.2) gx += gx > 0 ? 2.4 : -2.4;
    grassPts.push({{ x: gx, z: gz, p: rFlora() * 6.28, h: 0.35 + rFlora() * 0.38 }});
  }}
  const daisies = Array.from({{ length: 24 }}, () => ({{
    x: (rFlora() - 0.5) * 19, z: (rFlora() - 0.5) * 12 + 0.5
  }}));
  const dandelions = Array.from({{ length: 24 }}, () => ({{
    x: (rFlora() - 0.5) * 19.5, z: (rFlora() - 0.5) * 12 + 0.5
  }}));
  const cracks = Array.from({{ length: 14 }}, () => {{
    let x = (rFlora() - 0.5) * 18, z = (rFlora() - 0.5) * 11 + 0.5;
    const segs = [[x, z]];
    for (let k = 0; k < 3; k++) {{ x += (rFlora()-0.5)*1.8; z += (rFlora()-0.5)*1.8; segs.push([x, z]); }}
    return segs;
  }});

  // Camera orbit state
  let yaw = -0.14, targetYaw = -0.14;
  let pitch = 0.44, targetPitch = 0.44;
  let camDist = 24.5;
  let dragging = false, lx = 0, ly = 0;

  wrap3d.addEventListener('pointerdown', e => {{
    dragging = true; lx = e.clientX; ly = e.clientY;
    wrap3d.setPointerCapture(e.pointerId);
  }});
  wrap3d.addEventListener('pointermove', e => {{
    if (!dragging) return;
    targetYaw = Math.max(-0.62, Math.min(0.62, targetYaw - (e.clientX - lx) * 0.005));
    targetPitch = Math.max(0.28, Math.min(0.72, targetPitch + (e.clientY - ly) * 0.0035));
    lx = e.clientX; ly = e.clientY;
  }});
  wrap3d.addEventListener('pointerup', () => {{ dragging = false; }});
  wrap3d.addEventListener('pointercancel', () => {{ dragging = false; }});

  function resize() {{
    const rect = wrap3d.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    W = rect.width; H = rect.height;
    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);
  }}
  window.addEventListener('resize', resize);
  resize();

  // Lightweight 3D perspective projector
  function makeCamera(t) {{
    const cy = Math.cos(yaw + Math.sin(t * 0.25) * 0.03);
    const sy = Math.sin(yaw + Math.sin(t * 0.25) * 0.03);
    const cp = Math.cos(pitch), sp = Math.sin(pitch);
    const camX = sy * cp * camDist;
    const camY = sp * camDist + 1.2;
    const camZ = cy * cp * camDist + 1.0;

    // LookAt target (0, 0.9, -1.0)
    const tx = 0, ty = 0.9, tz = -1.0;
    let fx = tx - camX, fy = ty - camY, fz = tz - camZ;
    const fl = Math.hypot(fx, fy, fz) || 1;
    fx /= fl; fy /= fl; fz /= fl;
    // Right = forward x up(0,1,0)
    let rx = -fz, ry = 0, rz = fx;
    const rl = Math.hypot(rx, rz) || 1;
    rx /= rl; rz /= rl;
    // Up = right x forward
    const ux = ry * fz - rz * fy;
    const uy = rz * fx - rx * fz;
    const uz = rx * fy - ry * fx;
    const fov = Math.min(W, H) * 1.48;

    return function proj(x, y, z) {{
      const dx = x - camX, dy = y - camY, dz = z - camZ;
      const cz = dx * fx + dy * fy + dz * fz;
      if (cz < 0.4) return null;
      const cx = dx * rx + dy * ry + dz * rz;
      const cy2 = dx * ux + dy * uy + dz * uz;
      return {{ x: W * 0.5 + (cx / cz) * fov, y: H * 0.54 - (cy2 / cz) * fov, z: cz, s: fov / cz }};
    }};
  }}

  function poly(proj, pts, fill, stroke, lw) {{
    const sp = [];
    for (let i = 0; i < pts.length; i++) {{
      const p = proj(pts[i][0], pts[i][1], pts[i][2]);
      if (!p) return;
      sp.push(p);
    }}
    ctx.beginPath();
    ctx.moveTo(sp[0].x, sp[0].y);
    for (let i = 1; i < sp.length; i++) ctx.lineTo(sp[i].x, sp[i].y);
    ctx.closePath();
    if (fill) {{ ctx.fillStyle = fill; ctx.fill(); }}
    if (stroke) {{ ctx.strokeStyle = stroke; ctx.lineWidth = lw || 0.8; ctx.stroke(); }}
  }}

  function box(proj, x, y, z, w, h, d, cTop, cFront, cSide, stroke) {{
    const hw = w/2, hd = d/2;
    // Top
    poly(proj, [[x-hw,y+h,z-hd],[x+hw,y+h,z-hd],[x+hw,y+h,z+hd],[x-hw,y+h,z+hd]], cTop, stroke);
    // Front (+Z)
    poly(proj, [[x-hw,y,z+hd],[x+hw,y,z+hd],[x+hw,y+h,z+hd],[x-hw,y+h,z+hd]], cFront, stroke);
    // Side (pick visible side based on yaw)
    if (yaw >= 0) {{
      poly(proj, [[x+hw,y,z-hd],[x+hw,y,z+hd],[x+hw,y+h,z+hd],[x+hw,y+h,z-hd]], cSide, stroke);
    }} else {{
      poly(proj, [[x-hw,y,z-hd],[x-hw,y,z+hd],[x-hw,y+h,z+hd],[x-hw,y+h,z-hd]], cSide, stroke);
    }}
  }}

  function mixColor(a, b, t) {{
    t = Math.max(0, Math.min(1, t));
    const r = Math.round(a[0] + (b[0] - a[0]) * t);
    const g = Math.round(a[1] + (b[1] - a[1]) * t);
    const bl = Math.round(a[2] + (b[2] - a[2]) * t);
    return `rgb(${{r}},${{g}},${{bl}})`;
  }}

  function drawFrame(nowMs) {{
    requestAnimationFrame(drawFrame);
    if (viewMode !== '3d' || document.hidden) return;

    const t = nowMs * 0.001;
    yaw += (targetYaw - yaw) * 0.09;
    pitch += (targetPitch - pitch) * 0.09;
    const proj = makeCamera(t);

    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);

    // 1. Warm sunlit archival sky gradient
    const sky = ctx.createLinearGradient(0, 0, 0, H);
    sky.addColorStop(0, '#CFE0DB');
    sky.addColorStop(0.45, '#ECECE0');
    sky.addColorStop(1, '#D5DEC2');
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, W, H);

    // Drifting soft clouds
    ctx.fillStyle = 'rgba(255,253,246,0.68)';
    for (let i = 0; i < 3; i++) {{
      const cx = ((t * (7 + i * 2) + i * 240) % (W + 160)) - 80;
      const cy = 26 + i * 18;
      ctx.beginPath();
      ctx.ellipse(cx, cy, 42 + i*8, 12, 0, 0, Math.PI*2);
      ctx.ellipse(cx + 22, cy - 6, 26, 10, 0, 0, Math.PI*2);
      ctx.fill();
    }}

    // 2. Lawn Slab (22 x 16) with brown soil cross-section edges
    const hNorm = STATE.health / 100, mNorm = STATE.moisture / 100;
    let turfCol = mixColor([142, 125, 84], [66, 122, 74], hNorm);
    if (mNorm < 0.35) turfCol = mixColor([110, 134, 78], [184, 158, 92], ((0.35 - mNorm) / 0.35) * 0.85);

    // Soil sides
    poly(proj, [[-11,0,8],[11,0,8],[11,-0.6,8],[-11,-0.6,8]], '#6E5035');
    poly(proj, [[11,0,-7.5],[11,0,8],[11,-0.6,8],[11,-0.6,-7.5]], '#583F29');
    poly(proj, [[-11,0,-7.5],[-11,0,8],[-11,-0.6,8],[-11,-0.6,-7.5]], '#583F29');
    // Turf top
    poly(proj, [[-11,0,-7.5],[11,0,-7.5],[11,0,8],[-11,0,8]], turfCol, 'rgba(28,35,27,0.18)', 0.8);

    // Mowed lawn stripes (fade as height increases)
    const stripeOp = Math.max(0, (76 - STATE.height) / 76) * 0.14;
    if (stripeOp > 0.01) {{
      const cols = 10, sw = 22 / cols;
      for (let i = 0; i < cols; i += 2) {{
        const x0 = -11 + i * sw;
        poly(proj, [[x0,0.01,-7.5],[x0+sw,0.01,-7.5],[x0+sw,0.01,8],[x0,0.01,8]], `rgba(255,250,224,${{stripeOp.toFixed(3)}})`);
      }}
    }}

    // Sidewalk along front (+Z)
    poly(proj, [[-12,0.02,8.1],[12,0.02,8.1],[12,0.02,9.7],[-12,0.02,9.7]], '#DBD4C4', '#B7AE9B', 0.8);

    // Curved flagstone walkway to front porch
    const stones = [[-1.5,7.4],[-1.8,6.0],[-1.9,4.6],[-1.6,3.2],[-1.1,1.8],[-0.6,0.4],[-0.2,-1.0],[0,-2.4],[0,-3.8]];
    stones.forEach(([sx, sz]) => {{
      const p = proj(sx, 0.04, sz);
      if (!p) return;
      ctx.fillStyle = '#CFC6B4';
      ctx.strokeStyle = '#9C9380';
      ctx.lineWidth = 0.8;
      ctx.beginPath();
      ctx.ellipse(p.x, p.y, p.s * 0.85, p.s * 0.42, 0, 0, Math.PI * 2);
      ctx.fill(); ctx.stroke();
    }});

    // Dry cracks if moisture < 32
    if (STATE.moisture < 32) {{
      ctx.strokeStyle = `rgba(98,74,44,${{(((32-STATE.moisture)/32)*0.58).toFixed(2)}})`;
      ctx.lineWidth = 1.2;
      cracks.forEach(segs => {{
        const p0 = proj(segs[0][0], 0.02, segs[0][1]);
        if (!p0) return;
        ctx.beginPath(); ctx.moveTo(p0.x, p0.y);
        for (let k = 1; k < segs.length; k++) {{
          const pk = proj(segs[k][0], 0.02, segs[k][1]);
          if (pk) ctx.lineTo(pk.x, pk.y);
        }}
        ctx.stroke();
      }});
    }}

    // 3. Mud & 3D Footprints for all 3 chains (GIWA Sepolia, Base Sepolia, ETH Sepolia)
    const activeFlies = [];
    if (STATE.damage > 0) {{
      const mudMap = STATE.active_mud_by_chain || {{}};
      Object.keys(TRAILS).forEach(chainKey => {{
        const steps = getChainSteps(chainKey, mudMap[chainKey] || 0);
        const pal = CHAIN_MUD[chainKey];
        steps.forEach(st => {{
          const p = proj(st.x, 0.03, st.z);
          if (!p) return;
          ctx.fillStyle = pal.mud;
          ctx.beginPath();
          ctx.ellipse(p.x, p.y, p.s * 0.44, p.s * 0.24, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = pal.boot;
          ctx.beginPath();
          ctx.ellipse(p.x, p.y, p.s * 0.16, p.s * 0.11, -st.ang * 0.4, 0, Math.PI * 2);
          ctx.fill();
          activeFlies.push(st);
        }});
      }});
    }}

    // 4. House Facade at back (z = -7.5..-12.5) — NO PEOPLE
    box(proj, 0, 0, -9.8, 13.6, 4.4, 4.6, '#EAE3D4', '#F5EFE2', '#DDD5C3', 'rgba(28,35,27,0.2)');
    // Gable roof slopes + dormer + chimney
    poly(proj, [[-7.3,4.3,-7.2],[7.3,4.3,-7.2],[7.3,6.4,-9.8],[-7.3,6.4,-9.8]], '#4E5B50', '#38433A', 0.9);
    box(proj, 4.0, 5.2, -10.0, 1.0, 2.2, 1.0, '#BFB7A8', '#995744', '#7E4535', 'rgba(28,35,27,0.2)');
    // Windows with shutters & flower boxes
    [-4.3, 4.3].forEach(wx => {{
      poly(proj, [[wx-1.0,1.7,-7.48],[wx+1.0,1.7,-7.48],[wx+1.0,3.4,-7.48],[wx-1.0,3.4,-7.48]], '#F8E2A6', '#FAF7F0', 2);
      poly(proj, [[wx-1.45,1.7,-7.47],[wx-1.05,1.7,-7.47],[wx-1.05,3.4,-7.47],[wx-1.45,3.4,-7.47]], '#355C40');
      poly(proj, [[wx+1.05,1.7,-7.47],[wx+1.45,1.7,-7.47],[wx+1.45,3.4,-7.47],[wx+1.05,3.4,-7.47]], '#355C40');
      box(proj, wx, 1.4, -7.25, 2.1, 0.32, 0.35, '#E37364', '#8F6A46', '#725335');
    }});
    // Porch deck, steps, front door, columns & porch roof
    box(proj, 0, 0, -6.3, 5.6, 0.38, 2.2, '#A9835E', '#8C6948', '#755639');
    poly(proj, [[-0.68,0.38,-7.47],[0.68,0.38,-7.47],[0.68,2.7,-7.47],[-0.68,2.7,-7.47]], '#2B5738', '#FAF7F0', 1.8);
    [-2.5, -1.1, 1.1, 2.5].forEach(cx => box(proj, cx, 0.38, -5.35, 0.18, 2.65, 0.18, '#FAF7F0', '#FAF7F0', '#E2DCCE'));
    box(proj, 0, 3.0, -6.3, 6.0, 0.24, 2.5, '#4E5B50', '#3E4A40', '#354037');

    // 5. Left Garden Shed + Parked Red Lawnmower (NO PEOPLE)
    box(proj, -8.6, 0, -2.8, 2.8, 2.2, 2.4, '#6B5644', '#A8825B', '#8C6A48', 'rgba(28,35,27,0.2)');
    poly(proj, [[-10.2,2.15,-1.5],[-7.0,2.15,-1.5],[-7.0,3.1,-2.8],[-10.2,3.1,-2.8]], '#58483B', '#3E3228', 0.8);
    box(proj, -6.6, 0.1, -0.6, 0.9, 0.28, 1.0, '#C94436', '#B83A2D', '#922B20');

    // 6. Swaying 3D Grass Tufts, Daisies & Dandelions
    const gScale = 0.45 + (STATE.height / 100) * 1.6;
    const windAmp = 0.16 + (STATE.height / 100) * 0.22;
    ctx.strokeStyle = STATE.moisture < 30 ? '#9D8842' : '#2C5C34';
    ctx.lineWidth = 1.25;
    for (let i = 0; i < grassPts.length; i++) {{
      const g = grassPts[i];
      const p0 = proj(g.x, 0, g.z);
      const sway = Math.sin(t * 2.3 + g.p + g.x * 0.3) * windAmp;
      const p1 = proj(g.x + sway, g.h * gScale, g.z);
      if (!p0 || !p1) continue;
      ctx.beginPath(); ctx.moveTo(p0.x, p0.y); ctx.lineTo(p1.x, p1.y); ctx.stroke();
    }}

    if (STATE.health >= 65 && STATE.damage < 45) {{
      daisies.forEach(d => {{
        const p = proj(d.x, 0.18, d.z);
        if (!p) return;
        ctx.fillStyle = '#FAF7F0'; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(1.8, p.s * 0.1), 0, Math.PI*2); ctx.fill();
        ctx.fillStyle = '#E2B13C'; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(0.9, p.s * 0.045), 0, Math.PI*2); ctx.fill();
      }});
    }}
    if (STATE.height >= 60) {{
      const wn = Math.floor((STATE.height - 55) * 0.52);
      for (let i = 0; i < Math.min(wn, dandelions.length); i++) {{
        const p = proj(dandelions[i].x, 0.35, dandelions[i].z);
        if (!p) return;
        ctx.fillStyle = '#E0AA22'; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(2.2, p.s * 0.12), 0, Math.PI*2); ctx.fill();
      }}
    }}

    // 7. Trees (layered canopy swaying) + Bushes
    const treeList = [[8.9,-3.8,1.25],[9.6,2.8,1.0],[-9.4,4.2,1.08],[-8.4,-6.4,1.2]];
    treeList.forEach(([tx, tz, ts], idx) => {{
      const sw = Math.sin(t * 1.2 + idx) * 0.14;
      box(proj, tx, 0, tz, 0.45*ts, 2.3*ts, 0.45*ts, '#6E5039', '#6E5039', '#573E2B');
      [[0,2.7,0,1.25,'#4C814D'],[0.75,2.45,0.2,0.9,'#3D6E42'],[-0.7,2.5,-0.15,0.92,'#5E9458']].forEach(([ox,oy,oz,r,col]) => {{
        const p = proj(tx + ox*ts + sw, oy*ts, tz + oz*ts);
        if (!p) return;
        ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(p.x, p.y, p.s * r * ts, 0, Math.PI * 2); ctx.fill();
      }});
    }});

    // 8. KEEP OFF THE GRASS Wooden Sign (knocks sideways at damage >= 45)
    const sx = 3.2, sz = 4.6;
    const knocked = STATE.damage >= 45;
    const spBase = proj(sx, 0, sz);
    const spTop = proj(sx + (knocked ? 0.65 : 0), knocked ? 0.42 : 0.95, sz);
    if (spBase && spTop) {{
      ctx.strokeStyle = '#6E5035'; ctx.lineWidth = Math.max(2, spBase.s * 0.09);
      ctx.beginPath(); ctx.moveTo(spBase.x, spBase.y); ctx.lineTo(spTop.x, spTop.y); ctx.stroke();
      ctx.save();
      ctx.translate(spTop.x, spTop.y);
      ctx.rotate(knocked ? 0.72 : -0.05);
      const bw = Math.max(28, spTop.s * 1.15), bh = Math.max(14, spTop.s * 0.56);
      ctx.fillStyle = '#FAF7F0'; ctx.strokeStyle = '#1C231B'; ctx.lineWidth = 1.2;
      ctx.fillRect(-bw/2, -bh/2, bw, bh); ctx.strokeRect(-bw/2, -bh/2, bw, bh);
      ctx.fillStyle = '#1C231B'; ctx.font = `600 ${{Math.max(6, Math.round(bh*0.36))}}px IBM Plex Mono, monospace`;
      ctx.textAlign = 'center';
      ctx.fillText('KEEP OFF', 0, -1);
      ctx.fillStyle = '#B83A2D';
      ctx.fillText('THE GRASS', 0, Math.max(6, bh*0.34));
      ctx.restore();
    }}

    // 9. Front White Picket Fence + Curbside Mailbox
    for (let fx = -10.5; fx <= 10.5; fx += 0.9) {{
      if (fx > -2.8 && fx < 0.1) continue;
      box(proj, fx, 0, 7.8, 0.16, 0.95, 0.1, '#FAF7F0', '#FAF7F0', '#E2DCCE');
    }}
    box(proj, -3.4, 0, 7.9, 0.15, 1.25, 0.15, '#8F6A46', '#8F6A46', '#725335');
    box(proj, -3.4, 1.22, 8.0, 0.42, 0.32, 0.6, '#2D3A30', '#2D3A30', '#1F2921');

    // 10. Animated Sprinkler Arcs (moisture >= 68) & Buzzing Flies (damage >= 35)
    if (STATE.moisture >= 68) {{
      ctx.fillStyle = 'rgba(182, 226, 242, 0.82)';
      [[-4.8, 2.2], [5.2, -0.4]].forEach(([ox, oz], si) => {{
        for (let i = 0; i < 16; i++) {{
          const ph = (t * 0.7 + i / 16 + si * 0.3) % 1;
          const ang = (i / 16) * Math.PI * 2 + t * 0.9;
          const p = proj(ox + Math.cos(ang) * 2.8 * ph, 0.15 + Math.sin(ph * Math.PI) * 1.4, oz + Math.sin(ang) * 2.8 * ph);
          if (!p) continue;
          ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(1.4, p.s * 0.055), 0, Math.PI * 2); ctx.fill();
        }}
      }});
    }}

    if (STATE.damage >= 35 && activeFlies.length > 0) {{
      ctx.fillStyle = '#1C231B';
      for (let i = 0; i < Math.min(8, activeFlies.length); i++) {{
        const st = activeFlies[(i * 2) % activeFlies.length];
        const p = proj(st.x + Math.cos(t * 5.2 + i) * 0.45, 0.55 + Math.sin(t * 8 + i) * 0.16, st.z + Math.sin(t * 6.1 + i) * 0.45);
        if (!p) continue;
        ctx.beginPath(); ctx.arc(p.x, p.y, 1.8, 0, Math.PI * 2); ctx.fill();
      }}
    }}
  }}

  requestAnimationFrame(drawFrame);
}})();
</script>
</body>
</html>
"""


# =============================================================================
# STDLIB HTTP SERVER (serves / and /state.json)
# =============================================================================
def load_state_file(path: str = STATE_FILE) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "health": 100,
            "height": 32,
            "moisture": 72,
            "damage": 0,
            "nonces": {"GIWA Sepolia": 0, "Base Sepolia": 0, "ETH Sepolia": 0},
            "last_chain": None,
            "tx_by_chain": {"GIWA Sepolia": 0, "Base Sepolia": 0, "ETH Sepolia": 0},
            "totals": {"tramples": 0, "waters": 0, "mows": 0, "reseeds": 0},
            "diary": [
                {
                    "t": "BOOT",
                    "kind": "boot",
                    "text": "Fresh sod laid across the front yard. Watching GIWA Sepolia, Base Sepolia, and ETH Sepolia.",
                }
            ],
            "ticks": 0,
            "started_at": "",
        }


class GrassKeeperHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        live = load_state_file()

        if parsed.path == "/state.json":
            body = json.dumps(live, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/":
            preview = parse_qs(parsed.query).get("preview", [None])[0]
            page = render_page(live, wallet=WALLET_ADDRESS, preview_mode=preview)
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_error(404, "Not Found")

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = HTTPServer(("0.0.0.0", port), GrassKeeperHandler)
    print(f"GrassKeeper serving on http://0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()