#!/usr/bin/env python3
"""
Math Garden Poster - posts the newest Math Garden plate to Discord each morning.

Math Garden (a separate repo) grows a new psychedelic plate around 2am
Chicago time. This script runs several times between 5am and 5pm. The first
run at or after 5am that finds a plate it hasn't posted yet posts it; every
later run that day does nothing. If a run is skipped or delayed, a later one
picks it up.

  python math_garden_post.py              normal run (time + once-per-day guards)
  python math_garden_post.py --dry-run    fetch everything and print, post nothing

Needs the MATH_GARDEN_WEBHOOK environment variable (a GitHub Secret).
Set FORCE_POST=true to post right now and skip the guards.
"""

import json
import os
import sys
from datetime import datetime

import requests

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("America/Chicago")
except Exception:                    # no tz database: fall back to UTC
    from datetime import timezone
    LOCAL_TZ = timezone.utc

# ── settings you might want to change ────────────────────────────────────
POST_FROM_HOUR = 5                   # don't post before 5am local time
EMBED_COLOR = 0xFF00C8               # hot magenta sidebar
REPO_RAW = "https://raw.githubusercontent.com/WikyWiky1/math-garden/main/docs"
GALLERY_URL = "https://wikywiky1.github.io/math-garden/"
STATE_FILE = "math_garden_state.json"

LENS_NAMES = {
    "Kaleidoscope": "Kaleidoscope",
    "Wormhole": "Log-polar wormhole",
    "Vortex": "Singular vortex",
    "Bloom": "zⁿ bloom",
    "Lattice": "sin(z) lattice",
    "Inversion": "Joukowski inversion",
}


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")


def latest_plate():
    r = requests.get(f"{REPO_RAW}/archive.json", timeout=30)
    r.raise_for_status()
    return r.json()[0]


def build_embed(plate, filename):
    lens = LENS_NAMES.get(plate.get("lens", ""), plate.get("lens", "Relief"))
    if plate.get("fold"):
        lens += f" × {plate['fold']}-fold mirror"
    fields = [
        ("🔮 Lens", lens),
        ("🎨 Palette", plate.get("palette", "?")),
        ("🧪 Chemistry", plate.get("regime", "?")),
        ("🌱 Generation", f"{plate.get('generation', 0):,} steps"),
    ]
    if "seed" in plate:
        fields.append(("🎲 Seed", str(plate["seed"])))
    return {
        "title": f"✨ {plate['title']}",
        "url": GALLERY_URL,
        "description": "Today's plate from the Math Garden has finished growing.",
        "color": EMBED_COLOR,
        "fields": [{"name": n, "value": v, "inline": True} for n, v in fields],
        "image": {"url": f"attachment://{filename}"},
        "footer": {"text": f"Math Garden · Plate No. {plate['run']}"},
    }


def main():
    dry_run = "--dry-run" in sys.argv
    force = os.environ.get("FORCE_POST", "").lower() == "true"
    webhook = os.environ.get("MATH_GARDEN_WEBHOOK", "").strip()
    now = datetime.now(LOCAL_TZ)
    today = now.date().isoformat()
    state = load_state()

    if not force and not dry_run:
        if now.hour < POST_FROM_HOUR:
            print(f"[Math Garden] ⏰ {now:%H:%M} local is before {POST_FROM_HOUR}:00; a later run will post.")
            return
        if state.get("last_posted_date") == today:
            print("[Math Garden] ✅ Already posted today.")
            return

    plate = latest_plate()
    if not force and not dry_run and plate["run"] == state.get("last_posted_run"):
        print(f"[Math Garden] 💤 Plate {plate['run']} was already posted; no new plate yet. A later run will retry.")
        return

    filename = plate["file"]
    img = requests.get(f"{REPO_RAW}/archive/{filename}", timeout=60)
    img.raise_for_status()
    payload = {"embeds": [build_embed(plate, filename)]}

    if dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        print(f"[Math Garden] 🧪 Dry run: image {filename} downloaded ({len(img.content):,} bytes). Nothing posted.")
        return
    if not webhook:
        sys.exit("[Math Garden] ❌ MATH_GARDEN_WEBHOOK is not set.")

    try:
        r = requests.post(
            webhook,
            data={"payload_json": json.dumps(payload)},
            files={"files[0]": (filename, img.content, "image/jpeg")},
            timeout=60,
        )
    except requests.RequestException as exc:
        # Only the error type: the full message can contain the private URL.
        sys.exit(f"[Math Garden] ❌ Request failed: {type(exc).__name__}")
    if r.status_code >= 300:
        sys.exit(f"[Math Garden] ❌ Discord said {r.status_code}: {r.text[:300]}")

    state.update(last_posted_run=plate["run"], last_posted_date=today,
                 last_posted_title=plate["title"])
    save_state(state)
    print(f"[Math Garden] 🎨 Posted plate {plate['run']}: {plate['title']}")


if __name__ == "__main__":
    main()
