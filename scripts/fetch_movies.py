import json
import os
from datetime import date
from pathlib import Path
import requests

TMDB_API_KEY = os.environ["TMDB_API_KEY"]
OUT_FILE = Path("data/movies.json")

GENRE_MAP = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy",
    80: "Crime", 18: "Drama", 27: "Horror", 878: "Sci-Fi", 53: "Thriller"
}

def main():
    resp = requests.get(
        "https://api.themoviedb.org/3/movie/upcoming",
        params={"api_key": TMDB_API_KEY, "language": "en-US", "page": 1},
        timeout=30,
    )
    resp.raise_for_status()
    results = resp.json().get("results", [])

    existing = {}
    if OUT_FILE.exists():
        for item in json.loads(OUT_FILE.read_text(encoding="utf-8")):
            existing[str(item["id"])] = item

    movies = []
    for m in results[:15]:
        mid = str(m["id"])
        prev = existing.get(mid, {})
        genres = [GENRE_MAP.get(g, "Drama") for g in m.get("genre_ids", [])] or ["Drama"]
        release_date = m.get("release_date") or str(date.today())

        movies.append({
            "id": mid,
            "title": m.get("title", "Untitled"),
            "genres": genres,
            "release_date": release_date,
            "channel": prev.get("channel", "Cinema"),  # Cinema | OTT | Both
            "ott_platform": prev.get("ott_platform", None),
            "overview": m.get("overview", ""),
            "reel_path": prev.get("reel_path"),
            "status": prev.get("status", {
                "reel_created": False,
                "posted_github": False,
                "posted_facebook": False,
                "posted_at": None,
            }),
        })

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(movies, indent=2), encoding="utf-8")
    print(f"Saved {len(movies)} upcoming movies to {OUT_FILE}")

if __name__ == "__main__":
    main()
