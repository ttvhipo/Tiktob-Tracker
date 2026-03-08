"""
TikTok Account Monitor with Discord Notifications
---------------------------------------------------
Watches a TikTok account for new videos and stories,
then sends Discord alerts when new content is detected.

Requirements:
    pip install requests

Deployment (Railway):
    Set the following environment variables in Railway's Variables tab:
        TIKTOK_USERNAME        — TikTok account to monitor (without @)
        RAPIDAPI_KEY           — Your RapidAPI key
        RAPIDAPI_HOST          — e.g. tiktok-scraper7.p.rapidapi.com
        DISCORD_WEBHOOK_URL    — Your Discord channel webhook URL
        CHECK_INTERVAL_SECONDS — How often to check in seconds (default: 600)
"""

import json
import os
import time
import logging
import requests
from pathlib import Path
from datetime import datetime

# ─────────────────────────────────────────────
# CONFIG — reads from environment variables
# ─────────────────────────────────────────────
CONFIG = {
    "tiktok_username":        os.environ.get("TIKTOK_USERNAME", ""),
    "rapidapi_key":           os.environ.get("RAPIDAPI_KEY", ""),
    "rapidapi_host":          os.environ.get("RAPIDAPI_HOST", "tiktok-scraper7.p.rapidapi.com"),
    "discord_webhook_url":    os.environ.get("DISCORD_WEBHOOK_URL", ""),
    "check_interval_seconds": int(os.environ.get("CHECK_INTERVAL_SECONDS", "600")),
    "state_file":             "tiktok_monitor_state.json",
}
# ─────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


def validate_config(cfg: dict) -> None:
    """Exit early with a clear message if required variables are missing."""
    required = ["tiktok_username", "rapidapi_key", "discord_webhook_url"]
    missing = [key for key in required if not cfg.get(key)]
    if missing:
        log.error("Missing required environment variables: %s", ", ".join(k.upper() for k in missing))
        raise SystemExit(1)


# ── State helpers ──────────────────────────────────────────────────────────────

def load_state(path: str) -> dict:
    p = Path(path)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            log.warning("State file corrupted — starting fresh.")
    return {"last_video_id": None, "last_story_id": None}


def save_state(path: str, state: dict) -> None:
    Path(path).write_text(json.dumps(state, indent=2))


# ── Discord ────────────────────────────────────────────────────────────────────

def send_discord(webhook_url: str, title: str, description: str, url: str = None, color: int = 0xFF0050) -> bool:
    """
    Sends a rich embed message to a Discord channel via webhook.
    color: integer representation of a hex color (default is TikTok pink)
    """
    embed = {
        "title": title,
        "description": description,
        "color": color,
        "timestamp": datetime.utcnow().isoformat(),
    }
    if url:
        embed["url"] = url

    payload = {"embeds": [embed]}

    try:
        r = requests.post(webhook_url, json=payload, timeout=10)
        r.raise_for_status()
        log.info("Discord notification sent.")
        return True
    except requests.RequestException as e:
        log.error("Failed to send Discord message: %s", e)
        return False


# ── TikTok API calls ───────────────────────────────────────────────────────────

def _rapidapi_headers(cfg: dict) -> dict:
    return {
        "x-rapidapi-key": cfg["rapidapi_key"],
        "x-rapidapi-host": cfg["rapidapi_host"],
    }


def fetch_latest_video(cfg: dict) -> dict | None:
    """
    Returns {"id": str, "url": str, "desc": str} for the most recent video,
    or None on failure.

    Endpoint used: GET /user/posts (tiktok-scraper7 API)
    Adjust the URL / params if you use a different RapidAPI TikTok provider.
    """
    url = "https://tiktok-scraper7.p.rapidapi.com/user/posts"
    params = {
        "unique_id": cfg["tiktok_username"],
        "count": "1",
        "cursor": "0",
    }
    try:
        r = requests.get(url, headers=_rapidapi_headers(cfg), params=params, timeout=15)
        r.raise_for_status()
        data = r.json()

        # Navigate response — tiktok-scraper7 structure:
        videos = data.get("data", {}).get("videos", [])
        if not videos:
            log.warning("No videos returned by API.")
            return None

        v = videos[0]
        video_id = str(v.get("video_id") or v.get("id") or "")
        video_url = f"https://www.tiktok.com/@{cfg['tiktok_username']}/video/{video_id}"
        desc = v.get("title") or v.get("desc") or "(no description)"
        return {"id": video_id, "url": video_url, "desc": desc}

    except (requests.RequestException, KeyError, IndexError) as e:
        log.error("Error fetching latest video: %s", e)
        return None


def fetch_active_story(cfg: dict) -> dict | None:
    """
    Returns {"id": str} for the first active story, or None if none / on failure.

    Stories endpoint: GET /user/story (tiktok-scraper7 API)
    Adjust if needed.
    """
    url = "https://tiktok-scraper7.p.rapidapi.com/user/story"
    params = {"unique_id": cfg["tiktok_username"]}
    try:
        r = requests.get(url, headers=_rapidapi_headers(cfg), params=params, timeout=15)
        r.raise_for_status()
        data = r.json()

        stories = data.get("data", {}).get("storyList", [])
        if not stories:
            return None  # no active stories right now

        s = stories[0]
        story_id = str(s.get("id") or s.get("story_id") or "")
        return {"id": story_id}

    except (requests.RequestException, KeyError, IndexError) as e:
        log.error("Error fetching story: %s", e)
        return None


# ── Core check loop ────────────────────────────────────────────────────────────

def run_check(cfg: dict, state: dict) -> dict:
    username = cfg["tiktok_username"]
    updated = False

    # ── Videos ──
    video = fetch_latest_video(cfg)
    if video and video["id"] and video["id"] != state["last_video_id"]:
        log.info("New video detected: %s", video["id"])
        send_discord(
            cfg["discord_webhook_url"],
            title=f"🎵 New TikTok Video — @{username}",
            description=f"📝 {video['desc']}\n\n🔗 [Watch on TikTok]({video['url']})",
            url=video["url"],
            color=0xFF0050,  # TikTok pink
        )
        state["last_video_id"] = video["id"]
        updated = True
    elif video:
        log.info("No new video (latest: %s)", video["id"])

    # ── Stories ──
    story = fetch_active_story(cfg)
    if story and story["id"] and story["id"] != state["last_story_id"]:
        log.info("New story detected: %s", story["id"])
        send_discord(
            cfg["discord_webhook_url"],
            title=f"📸 New TikTok Story — @{username}",
            description="Open TikTok to view it before it expires!",
            color=0x69C9D0,  # TikTok teal
        )
        state["last_story_id"] = story["id"]
        updated = True
    elif story is None:
        log.info("No active stories found.")
    else:
        log.info("No new story (current: %s)", story["id"])

    if updated:
        save_state(cfg["state_file"], state)

    return state


def main():
    cfg = CONFIG
    validate_config(cfg)

    log.info("Starting TikTok monitor for @%s", cfg["tiktok_username"])
    log.info("Checking every %d seconds.", cfg["check_interval_seconds"])

    state = load_state(cfg["state_file"])
    log.info("Loaded state: %s", state)

    # Send a startup message
    send_discord(
        cfg["discord_webhook_url"],
        title="🚀 TikTok Monitor Started",
        description=(
            f"Now watching **@{cfg['tiktok_username']}** for new content.\n"
            f"Checking every {cfg['check_interval_seconds'] // 60} minutes."
        ),
        color=0x5865F2,  # Discord blurple
    )

    while True:
        try:
            log.info("── Running check at %s ──", datetime.now().strftime("%H:%M:%S"))
            state = run_check(cfg, state)
        except Exception as e:
            log.exception("Unexpected error during check: %s", e)

        log.info("Sleeping for %d seconds…", cfg["check_interval_seconds"])
        time.sleep(cfg["check_interval_seconds"])


if __name__ == "__main__":
    main()
