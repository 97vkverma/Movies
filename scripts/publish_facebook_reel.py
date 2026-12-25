import json
import os
import sys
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


def main():
    if not PAGE_ID or not ACCESS_TOKEN:
        print("ERROR: FB_PAGE_ID or FB_PAGE_ACCESS_TOKEN is missing.", file=sys.stderr)
        sys.exit(1)

    if not REEL_PATH:
        print("ERROR: REEL_PATH is empty.", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(REEL_PATH):
        print(f"ERROR: Reel file not found at '{REEL_PATH}'. Make sure ReelPulse committed the .mp4 to GitHub first.", file=sys.stderr)
        sys.exit(1)

    # Step 1: Initialize Reel upload session
    start_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/video_reels"
    print(f"Initializing Reel upload for '{REEL_PATH}'...")
    start_resp = http_post_form(
        start_url,
        {
            "upload_phase": "start",
            "access_token": ACCESS_TOKEN,
        },
    )

    video_id = start_resp.get("video_id")
    upload_url = start_resp.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH_VERSION}/{video_id}"
    if not video_id:
        print(f"ERROR: No video_id returned from start phase: {start_resp}", file=sys.stderr)
        sys.exit(1)

    # Step 2: Upload MP4 bytes
    print(f"Uploading binary for video_id={video_id}...")
    upload_resp = upload_binary(upload_url, REEL_PATH)
    print(f"Upload response: {upload_resp}")

    # Step 3: Publish the Reel
    description = CAPTION or (f"Movie ID: {MOVIE_ID}" if MOVIE_ID else "")
    if IS_AI_GENERATED and "ai" not in description.lower():
        description = f"{description}\n\nAI-assisted video/voiceover.".strip()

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
    print(f"Reel published successfully: {finish_resp}")


if __name__ == "__main__":
    main()
