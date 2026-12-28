#!/usr/bin/env python3
"""
Birthday Bard — Discord Webhook Bot
====================================
Posts a sweet birthday greeting every morning for anyone celebrating that day.
Never mentions age or birth year — just the celebration. 🎂

Environment variables:
  BIRTHDAY_BARD_WEBHOOK   (required)  Discord webhook URL
  BIRTHDAY_LIST           (required)  the birthday list, as one line of JSON
  BARD_MODE               (optional)  check | force | online | preview | list
  BARD_NAME               (optional)  name to use with preview mode

Usage:
  python birthday_bard.py                    # normal daily check
  python birthday_bard.py --online           # posts "Birthday Bard is online."
  python birthday_bard.py --preview TheirName # preview one person's greeting
  python birthday_bard.py --list             # check the list loads (no names, no post)
  python birthday_bard.py --force            # post today, ignore floor + dedup
"""

from __future__ import annotations

import argparse
import calendar
import json
import os
import random
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import requests

try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except ImportError:  # pragma: no cover
    from backports.zoneinfo import ZoneInfo  # type: ignore


# ══════════════════════════════════════════════════════════════════════
#  🎂  THE BIRTHDAY LIST  —  NOT IN THIS FILE
# ══════════════════════════════════════════════════════════════════════
#
#  This repo is public, so the list lives in a GitHub secret named
#  BIRTHDAY_LIST. It is one line of JSON:
#
#      [{"name": "TheirName", "date": "MM/DD"}, {"name": ...}]
#
#  Optional extras for each person:
#
#      "id":   "123456789012345678"   -> @pings them (right-click user →
#                                        Copy User ID; needs Developer Mode on)
#      "note": "custom line for them" -> a personal message under the greeting
#
#  To change it, edit your private copy and paste the WHOLE list back into
#  the secret, then run the workflow in 'list' mode to check it.
#
#  Dates are MONTH/DAY. The year is deliberately not stored — the Bard
#  never announces anyone's age.
#
#  Feb 29 birthdays are automatically celebrated on Feb 28 in non-leap years.
#
#  Logs are public too: never print a name, date or note from this list.
#
# ══════════════════════════════════════════════════════════════════════

BIRTHDAYS: list[dict] = []   # filled from the secret when the script starts


# ══════════════════════════════════════════════════════════════════════
#  CONFIG
# ══════════════════════════════════════════════════════════════════════

WEBHOOK_URL = os.environ.get("BIRTHDAY_BARD_WEBHOOK", "").strip()

TIMEZONE = ZoneInfo("America/Chicago")
STATE_FILE = Path(__file__).parent / "birthday_state.json"

BOT_NAME = "Birthday Bard"

# Earliest local hour the Bard is willing to post. There is deliberately NO
# upper bound: GitHub Actions delays always push a run LATER, never earlier,
# so a ceiling can silently eat every run of the day. A floor cannot.
# Set to 0 to let the Bard post at any hour.
FIRE_HOUR_MIN = 8

# Soft pastel pink
COLOR_BIRTHDAY = 0xFFB3D9
COLOR_ONLINE = 0xB4E7CE


# ══════════════════════════════════════════════════════════════════════
#  GREETING CONTENT
# ══════════════════════════════════════════════════════════════════════

TITLE_EMOJIS = ["🎂", "🎉", "🎈", "🥳", "✨", "💖", "🌸", "🎀", "🧁", "🍰", "💐", "🌷"]

TITLES = [
    "Happy Birthday, {name}! 🎂",
    "It's {name}'s Birthday! 🎉",
    "Happiest of Birthdays, {name}! 🎈",
    "Today We Celebrate {name}! 🥳",
    "A Very Happy Birthday to {name}! 🌸",
    "Cheers to {name}! 🧁",
]

GREETINGS = [
    "Wishing you the sweetest day filled with cake, laughter, and every single thing that makes you smile. 💖",
    "May today be as lovely and wonderful as you are. You deserve all the good things. 🌸",
    "Sending you the biggest, warmest birthday hug today. Hope it's absolutely magical. 🤍",
    "Here's to a day full of sunshine, sweetness, and people who adore you. 🌷",
    "Wishing you a day that's just as bright and delightful as you make everyone else's. ✨",
    "Hope your day is soft, joyful, and completely wonderful from start to finish. 🎀",
    "May your day be filled with kindness, good company, and an unreasonable amount of cake. 🍰",
    "Sending all the love your way today. Thank you for being exactly who you are. 💕",
    "Wishing you a beautiful day and a year ahead that's even lovelier. 💐",
    "Hope today treats you gently and brings you every bit of happiness you deserve. 🌼",
]

CLOSERS = [
    "Drop a 🎂 to wish them well!",
    "Everybody say happy birthday! 🎉",
    "Show some love in the chat below 💕",
    "React with 🥳 to join the celebration!",
    "Let's make their day a little brighter ✨",
    "Send them your warmest wishes! 🎈",
]

# Little decorative banner strings
BANNERS = [
    "🎈🎂🎉  ・  ✨  ・  🎉🎂🎈",
    "🌸💖🎀  ・  ✨  ・  🎀💖🌸",
    "🧁🍰🎁  ・  ✨  ・  🎁🍰🧁",
    "💐🌷🌼  ・  ✨  ・  🌼🌷💐",
]


# ══════════════════════════════════════════════════════════════════════
#  STATE  (prevents double-posting from the redundant crons)
# ══════════════════════════════════════════════════════════════════════

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            with STATE_FILE.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("state file is not a JSON object")
            data.setdefault("last_run_date", None)
            # Older versions stored this. It gave away birthdays publicly.
            data.pop("last_posted_date", None)
            return data
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            print(f"[Birthday Bard] ⚠️  Could not read state ({exc}); starting fresh.")
    return {"last_run_date": None}


def save_state(state: dict) -> None:
    try:
        with STATE_FILE.open("w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        print(f"[Birthday Bard] 💾  State saved (last run: {state.get('last_run_date')}).")
    except OSError as exc:
        print(f"[Birthday Bard] ⚠️  Could not save state: {exc}")


# ══════════════════════════════════════════════════════════════════════
#  DIAGNOSTICS
# ══════════════════════════════════════════════════════════════════════

def print_diagnostics(state: dict) -> None:
    now_local = datetime.now(TIMEZONE)
    now_utc = datetime.now(timezone.utc)
    print("[Birthday Bard] ── diagnostics ──────────────────────────────")
    print(f"[Birthday Bard]   trigger     : {os.environ.get('GITHUB_EVENT_NAME', 'local')}")
    print(f"[Birthday Bard]   UTC now     : {now_utc:%Y-%m-%d %H:%M}")
    print(f"[Birthday Bard]   Chicago now : {now_local:%Y-%m-%d %H:%M %Z}")
    print(f"[Birthday Bard]   fire floor  : {FIRE_HOUR_MIN:02d}:00 local (no ceiling)")
    print(f"[Birthday Bard]   last run    : {state.get('last_run_date')}")
    print("[Birthday Bard] ─────────────────────────────────────────────")


# ══════════════════════════════════════════════════════════════════════
#  DATE HELPERS
# ══════════════════════════════════════════════════════════════════════

def parse_md(raw: str) -> tuple[int, int] | None:
    """Parse an 'MM/DD' string into (month, day). Returns None if malformed."""
    try:
        parts = str(raw).strip().split("/")
        if len(parts) != 2:
            return None
        month, day = int(parts[0]), int(parts[1])
    except (ValueError, AttributeError):
        return None

    if not (1 <= month <= 12):
        return None
    # 29 is allowed for Feb; leap handling happens at match time
    max_day = 29 if month == 2 else calendar.monthrange(2024, month)[1]
    if not (1 <= day <= max_day):
        return None
    return month, day


def load_birthdays() -> bool:
    """Fill BIRTHDAYS from the secret. Prints what went wrong, never the contents."""
    raw = os.environ.get("BIRTHDAY_LIST", "").strip()
    if not raw:
        print("[Birthday Bard] ❌  BIRTHDAY_LIST is not set.")
        return False
    try:
        people = json.loads(raw)
    except ValueError as exc:
        where = f" near character {exc.pos}" if isinstance(exc, json.JSONDecodeError) else ""
        print(f"[Birthday Bard] ❌  BIRTHDAY_LIST is not valid JSON{where}.")
        return False
    if not isinstance(people, list) or not people:
        print("[Birthday Bard] ❌  BIRTHDAY_LIST must be a list with at least one person.")
        return False
    BIRTHDAYS[:] = people
    return True


def validate_list() -> list[str]:
    """Drop unusable entries from BIRTHDAYS and describe them by position only."""
    problems: list[str] = []
    seen_names: set[str] = set()
    good: list[dict] = []

    for i, person in enumerate(BIRTHDAYS, start=1):
        if not isinstance(person, dict):
            problems.append(f"Entry #{i}: not a person entry.")
            continue
        name = person.get("name")
        if not isinstance(name, str) or not name.strip():
            problems.append(f"Entry #{i}: missing a 'name'.")
        elif name.strip().lower() in seen_names:
            problems.append(f"Entry #{i}: duplicate name.")
        elif parse_md(person.get("date", "")) is None:
            problems.append(f"Entry #{i}: bad date — expected \"MM/DD\".")
        else:
            seen_names.add(name.strip().lower())
            good.append(person)

    BIRTHDAYS[:] = good
    return problems


def celebrates_today(person: dict, today: date) -> bool:
    md = parse_md(person.get("date", ""))
    if md is None:
        return False
    month, day = md

    # Feb 29 birthdays get celebrated Feb 28 in non-leap years
    if month == 2 and day == 29 and not calendar.isleap(today.year):
        month, day = 2, 28

    return today.month == month and today.day == day


def todays_birthdays(today: date) -> list[dict]:
    return [p for p in BIRTHDAYS if celebrates_today(p, today)]


# ══════════════════════════════════════════════════════════════════════
#  EMBED BUILDERS
# ══════════════════════════════════════════════════════════════════════

def build_birthday_embed(person: dict) -> dict:
    name = person["name"]
    title = random.choice(TITLES).format(name=name)
    greeting = random.choice(GREETINGS)
    closer = random.choice(CLOSERS)
    banner = random.choice(BANNERS)

    description = f"{banner}\n\n{greeting}"

    note = person.get("note")
    if note:
        # Discord blockquotes only span one line, so prefix each line.
        quoted = "\n".join(f"> {line}" if line.strip() else ">"
                           for line in str(note).split("\n"))
        description += f"\n\n{quoted}"

    description += f"\n\n{closer}"

    return {
        "title": title,
        "description": description,
        "color": COLOR_BIRTHDAY,
        "footer": {"text": f"{BOT_NAME} 🎀 | Wishing you the loveliest day"},
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def build_online_embed() -> dict:
    return {
        "title": "🎀 Birthday Bard is online.",
        "description": (
            "Standing by and ready to celebrate! ✨\n\n"
            f"Currently watching over **{len(BIRTHDAYS)}** birthdays. 🎂"
        ),
        "color": COLOR_ONLINE,
        "footer": {"text": f"{BOT_NAME} 🎀 | Test message"},
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def build_payload(people: list[dict]) -> dict:
    """Build one message. Multiple birthdays on the same day share a post."""
    embeds = [build_birthday_embed(p) for p in people[:10]]

    # @ping anyone who has an "id" set
    pings = [f"<@{p['id']}>" for p in people if p.get("id")]
    content = " ".join(pings) if pings else None

    payload: dict = {"embeds": embeds}
    if content:
        payload["content"] = content
        payload["allowed_mentions"] = {"parse": ["users"]}
    return payload


# ══════════════════════════════════════════════════════════════════════
#  WEBHOOK
# ══════════════════════════════════════════════════════════════════════

def fire_webhook(payload: dict) -> bool:
    if not WEBHOOK_URL:
        print("[Birthday Bard] ❌  BIRTHDAY_BARD_WEBHOOK is not set.")
        return False
    try:
        r = requests.post(
            WEBHOOK_URL,
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
            timeout=20,
        )
    except requests.RequestException as exc:
        # Only the error type: the full message can contain the private URL.
        print(f"[Birthday Bard] ❌  Request failed: {type(exc).__name__}")
        return False

    if r.status_code in (200, 204):
        print("[Birthday Bard] ✅  Webhook fired successfully.")
        return True

    print(f"[Birthday Bard] ❌  Discord returned {r.status_code}.")
    return False


# ══════════════════════════════════════════════════════════════════════
#  MODES
# ══════════════════════════════════════════════════════════════════════

def mode_online() -> int:
    print("[Birthday Bard] 🎀  Online test — firing now.")
    return 0 if fire_webhook({"embeds": [build_online_embed()]}) else 1


def preview_name_from_event() -> str:
    """Read the name typed into the Run workflow box. It comes from GitHub's
    event file because anything passed through 'env:' is printed in the log."""
    try:
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            return str((json.load(f).get("inputs") or {}).get("name") or "").strip()
    except (KeyError, OSError, ValueError, AttributeError):
        return ""


def mode_preview(name: str) -> int:
    target = name.strip().lower()
    match = next((p for p in BIRTHDAYS if p["name"].strip().lower() == target), None)

    if not match:
        print("[Birthday Bard] ❌  That name is not on the list. Nothing was posted.")
        return 1

    print("[Birthday Bard] 👀  Previewing one greeting.")
    return 0 if fire_webhook(build_payload([match])) else 1


def mode_list() -> int:
    print(f"[Birthday Bard] 📋  {len(BIRTHDAYS)} birthday(s) loaded and ready. Nothing was posted.")
    return 0


def should_fire(state: dict) -> bool:
    now = datetime.now(TIMEZONE)
    today = now.strftime("%Y-%m-%d")

    if state.get("last_run_date") == today:
        print(f"[Birthday Bard] ⏭️  Already handled today ({today}). Skipping.")
        return False

    if now.hour < FIRE_HOUR_MIN:
        # Nothing is written to state here, so the next cron of the day
        # still gets its shot.
        print(
            f"[Birthday Bard] 🌅  Too early (local {now:%H:%M} CT, "
            f"floor is {FIRE_HOUR_MIN:02d}:00). Waiting for a later run."
        )
        return False

    return True


def mode_check(forced: bool) -> int:
    state = load_state()
    print_diagnostics(state)

    if forced:
        print("[Birthday Bard] 🔔  Forced run — ignoring floor and dedup.")
    elif not should_fire(state):
        return 0

    today = datetime.now(TIMEZONE).date()
    today_str = today.strftime("%Y-%m-%d")
    people = todays_birthdays(today)

    if not people:
        print("[Birthday Bard] 🌙  No birthdays today. Resting.")
        state["last_run_date"] = today_str
        save_state(state)
        return 0

    if not fire_webhook(build_payload(people)):
        # State stays untouched so a later run retries instead of
        # marking the day done with nothing posted.
        return 1

    state["last_run_date"] = today_str
    save_state(state)
    return 0


# ══════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════

def main() -> int:
    parser = argparse.ArgumentParser(description="Birthday Bard — Discord Webhook Bot")
    parser.add_argument("--online", action="store_true",
                        help='Post "Birthday Bard is online." as a test.')
    parser.add_argument("--preview", metavar="NAME",
                        help="Post a preview greeting for one person.")
    parser.add_argument("--list", action="store_true",
                        help="Check that the birthday list loads (posts nothing).")
    parser.add_argument("--force", action="store_true",
                        help="Post today's birthdays, ignoring the floor and dedup.")
    args = parser.parse_args()

    # Env vars let the GitHub Actions workflow drive the same modes
    env_mode = os.environ.get("BARD_MODE", "").strip().lower()
    env_name = os.environ.get("BARD_NAME", "").strip() or preview_name_from_event()

    if not load_birthdays():
        return 1

    # Validate the list before doing anything else
    problems = validate_list()
    if problems:
        print("[Birthday Bard] ⚠️  Problems found in BIRTHDAY_LIST:")
        for p in problems:
            print(f"    • {p}")
        print("[Birthday Bard] ⚠️  Those entries will be skipped.\n")

    if args.list or env_mode == "list":
        result = mode_list()
    elif args.online or env_mode == "online":
        result = mode_online()
    elif args.preview or env_mode == "preview":
        result = mode_preview(args.preview or env_name)
    else:
        result = mode_check(forced=args.force or env_mode == "force")

    # Everyone else still gets their greeting, but a skipped entry marks the
    # run as failed so it gets noticed and fixed.
    return result or (1 if problems else 0)


if __name__ == "__main__":
    sys.exit(main())
