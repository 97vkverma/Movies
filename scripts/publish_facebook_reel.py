import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
import requests

GRAPH_VERSION = "v27.0"
PAGE_ID = os.environ["FB_PAGE_ID"]
PAGE_TOKEN = os.environ["FB_PAGE_ACCESS_TOKEN"]

def main():
    movie_id = os.environ["MOVIE_ID"]
    reel_path = Path(os.environ["REEL_PATH"])
    caption = os.environ["CAPTION"]

    if not reel_path.exists():
        print(f"Reel file not found: {reel_path}", file=sys.stderr)
        sys.exit(1)

    base_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/video_reels"

    # 1. Initialize upload session
    start_res = requests.post(
        base_url,
        json={"upload_phase": "start", "access_token": PAGE_TOKEN},
        timeout=30,
    )
    start_res.raise_for_status()
    start_data = start_res.json()
    video_id = start_data["video_id"]
    upload_url = start_data["upload_url"]

    # 2. Upload binary video file
    with reel_path.open("rb") as f:
        up_res = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {PAGE_TOKEN}",
                "offset": "0",
                "file_size": str(reel_path.stat().st_size),
            },
            data=f,
            timeout=120,
        )
    up_res.raise_for_status()

    # 3. Publish Reel
    pub_res = requests.post(
        base_url,
        params={
            "access_token": PAGE_TOKEN,
            "video_id": video_id,
            "upload_phase": "finish",
            "video_state": "PUBLISHED",
            "description": caption,
        },
        timeout=30,
    )
    pub_res.raise_for_status()
    print("Published Facebook Reel:", pub_res.json())

    # 4. Update repo state so the app locks GitHub & Facebook tabs
    movies_file = Path("data/movies.json")
    movies = json.loads(movies_file.read_text(encoding="utf-8"))
    for m in movies:
        if str(m["id"]) == str(movie_id):
            m["status"]["posted_github"] = True
            m["status"]["posted_facebook"] = True
            m["status"]["posted_at"] = datetime.now(timezone.utc).isoformat()
    movies_file.write_text(json.dumps(movies, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
