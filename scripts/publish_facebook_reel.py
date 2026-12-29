import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GRAPH_VERSION = os.environ.get("FB_GRAPH_VERSION", "v21.0")
PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN", "").strip()

REEL_PATH = os.environ.get("REEL_PATH", "").strip()
CAPTION = os.environ.get("REEL_CAPTION", "").strip()
MOVIE_ID = os.environ.get("MOVIE_ID", "").strip()
IS_AI_GENERATED = os.environ.get("IS_AI_GENERATED", "false").strip().lower() == "true"
POST_VIDEO_STORY = os.environ.get("POST_VIDEO_STORY", "false").strip().lower() == "true"

LEDGER_PATH = "data/state_ledger.json"
PUBLISH_STATE_PATH = "data/publish_state.json"


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def http_post_form(url, data, timeout=60):
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"ERROR HTTP {exc.code} from {url}: {body}", file=sys.stderr)
        sys.exit(1)


def http_get_json(url, timeout=30):
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def upload_binary(upload_url, file_path, timeout=180):
    file_size = os.path.getsize(file_path)
    with open(file_path, "rb") as f:
        video_bytes = f.read()

    req = urllib.request.Request(
        upload_url,
        data=video_bytes,
        method="POST",
        headers={
            "Authorization": f"OAuth {ACCESS_TOKEN}",
            "offset": "0",
            "file_size": str(file_size),
            "Content-Type": "application/octet-stream",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"ERROR HTTP {exc.code} uploading video bytes: {body}", file=sys.stderr)
        sys.exit(1)


def poll_video_status(video_id, attempts=5, delay=6):
    url = (
        f"https://graph.facebook.com/{GRAPH_VERSION}/{video_id}"
        f"?fields=status&access_token={urllib.parse.quote(ACCESS_TOKEN)}"
    )
    for i in range(attempts):
        try:
            data = http_get_json(url)
            status = data.get("status", {})
            print(f"Status poll {i + 1}/{attempts}: {status}")
            p_phase = (status.get("processing_phase") or {}).get("status")
            pub_phase = (status.get("publishing_phase") or {}).get("status")
            if p_phase in ("complete", "error") or pub_phase in ("complete", "error"):
                return status
        except Exception as exc:
            print(f"WARN: Status poll failed: {exc}", file=sys.stderr)
            return None
        time.sleep(delay)
    return None


def publish_video_story(file_path):
    start_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/video_stories"
    start_resp = http_post_form(start_url, {"upload_phase": "start", "access_token": ACCESS_TOKEN})
    video_id = start_resp.get("video_id")
    upload_url = start_resp.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH_VERSION}/{video_id}"
    if not video_id:
        raise RuntimeError(f"No video_id for video story: {start_resp}")
    upload_binary(upload_url, file_path)
    finish_data = {
        "upload_phase": "finish",
        "video_id": video_id,
        "access_token": ACCESS_TOKEN,
    }
    if IS_AI_GENERATED:
        finish_data["is_ai_generated"] = "true"
    return http_post_form(start_url, finish_data)


def main():
    if not PAGE_ID or not ACCESS_TOKEN:
        print("ERROR: FB_PAGE_ID or FB_PAGE_ACCESS_TOKEN is missing.", file=sys.stderr)
        sys.exit(1)

    if not REEL_PATH:
        print("ERROR: REEL_PATH is empty.", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(REEL_PATH):
        print(
            f"ERROR: Reel file not found at '{REEL_PATH}'. Make sure ReelPulse committed the video to GitHub first.",
            file=sys.stderr,
        )
        sys.exit(1)

    file_size = os.path.getsize(REEL_PATH)
    if file_size < 50000:
        print(f"ERROR: Reel file '{REEL_PATH}' is too small ({file_size} bytes).", file=sys.stderr)
        sys.exit(1)

    start_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/video_reels"
    print(f"Initializing Reel upload for '{REEL_PATH}' ({file_size} bytes)...")
    start_resp = http_post_form(
        start_url,
        {
            "upload_phase": "start",
            "access_token": ACCESS_TOKEN,
        },
    )

    video_id = start_resp.get("video_id")
    upload_url = (
        start_resp.get("upload_url")
        or f"https://rupload.facebook.com/video-upload/{GRAPH_VERSION}/{video_id}"
    )
    if not video_id:
        print(f"ERROR: No video_id returned from start phase: {start_resp}", file=sys.stderr)
        sys.exit(1)

    print(f"Uploading binary for video_id={video_id}...")
    upload_resp = upload_binary(upload_url, REEL_PATH)
    print(f"Upload response: {upload_resp}")

    description = CAPTION or (f"Movie ID: {MOVIE_ID}" if MOVIE_ID else "")
    if IS_AI_GENERATED and "ai" not in description.lower():
        description = f"{description}\n\nAI-assisted visual/poster & video.".strip()

    print(f"Publishing Reel video_id={video_id} to Facebook Page {PAGE_ID}...")
    finish_resp = http_post_form(
        start_url,
        {
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": description,
            "access_token": ACCESS_TOKEN,
        },
    )
    print(f"Reel published finish response: {finish_resp}")

    final_status = poll_video_status(video_id)

    story_resp = None
    if POST_VIDEO_STORY:
        try:
            story_resp = publish_video_story(REEL_PATH)
            print(f"Video Story published: {story_resp}")
        except Exception as exc:
            print(f"WARN: Video story cross-post failed: {exc}", file=sys.stderr)

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    publish_state = load_json(PUBLISH_STATE_PATH, {})
    item_key = MOVIE_ID or os.path.splitext(os.path.basename(REEL_PATH))[0]
    st = publish_state.setdefault(item_key, {})
    st.update({
        "posted_github": True,
        "posted_facebook": True,
        "reel_posted_facebook": True,
        "reel_video_id": video_id,
        "reel_path": REEL_PATH,
        "reel_status": final_status,
        "story_response": story_resp,
        "facebook_dispatched_at": now_iso,
        "posted_at": now_iso,
    })
    save_json(PUBLISH_STATE_PATH, publish_state)

    ledger = load_json(LEDGER_PATH, {"entries": {}, "posted_files": {}})
    ledger.setdefault("posted_files", {})[f"{item_key}_REEL"] = {
        "video_id": video_id,
        "fb_post_id": video_id,
        "reel_path": REEL_PATH,
        "posted_at": now_iso,
    }
    save_json(LEDGER_PATH, ledger)
    print("Reel state recorded in data/publish_state.json and data/state_ledger.json.")


if __name__ == "__main__":
    main()
