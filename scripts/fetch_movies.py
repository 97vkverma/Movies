import os
import json
import subprocess
from pathlib import Path
from datetime import datetime, timedelta, timezone
from urllib.request import urlretrieve
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

TMDB_API_KEY = os.environ["TMDB_API_KEY"]
GITHUB_REPO = os.environ.get("GITHUB_REPOSITORY", "97vkverma/Movies")
RAW_BASE = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main"
BRAND_WATERMARK = "MOVIES ON DEMAND  •  TRAILER FRAME EDIT"  # Update if you rename your Page

BASE_URL = "https://api.themoviedb.org/3"
IMG_POSTER = "https://image.tmdb.org/t/p/w780"
IMG_BACKDROP = "https://image.tmdb.org/t/p/w1280"
IMG_PROFILE = "https://image.tmdb.org/t/p/w500"

OUT_DIR = Path("posters")
OUT_DIR.mkdir(exist_ok=True)
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

today = datetime.now(timezone.utc).date()
week_ago = (today - timedelta(days=7)).isoformat()
today_str = today.isoformat()
tomorrow_str = (today + timedelta(days=1)).isoformat()
next_7 = (today + timedelta(days=7)).isoformat()
next_90 = (today + timedelta(days=90)).isoformat()

GENRE_MAP = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy",
    80: "Crime", 99: "Documentary", 18: "Drama", 10751: "Family",
    14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
    9648: "Mystery", 10749: "Romance", 878: "Sci-Fi", 53: "Thriller",
    10752: "War", 37: "Western",
}

BADGE_COLORS = {
    "Now in Cinema": (220, 38, 38),
    "Upcoming": (37, 99, 235),
    "OTT Release": (147, 51, 234),
}


def load_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def discover(params: dict) -> list:
    params = dict(params)
    params.update({
        "api_key": TMDB_API_KEY,
        "language": "en-US",
        "include_adult": "false",
        "region": "IN",
        "sort_by": "popularity.desc",
        "page": 1,
    })
    r = requests.get(f"{BASE_URL}/discover/movie", params=params, timeout=20)
    r.raise_for_status()
    return r.json().get("results", [])


def get_ott_provider(movie_id: int):
    try:
        r = requests.get(
            f"{BASE_URL}/movie/{movie_id}/watch/providers",
            params={"api_key": TMDB_API_KEY},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        in_data = r.json().get("results", {}).get("IN", {})
        flatrate = in_data.get("flatrate", [])
        if flatrate:
            return flatrate[0].get("provider_name")
    except Exception:
        pass
    return None


def get_trailer_url(movie_id: int):
    try:
        r = requests.get(
            f"{BASE_URL}/movie/{movie_id}/videos",
            params={"api_key": TMDB_API_KEY, "language": "en-US"},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        videos = r.json().get("results", [])
        for v in videos:
            if v.get("site") == "YouTube" and v.get("type") == "Trailer" and v.get("official"):
                return f"https://www.youtube.com/watch?v={v['key']}"
        for v in videos:
            if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser"):
                return f"https://www.youtube.com/watch?v={v['key']}"
    except Exception:
        pass
    return None


def get_movie_backgrounds(movie_id: int, fallback_backdrop: str | None) -> list:
    """Fetches up to 10 backdrop/scene images from the same movie."""
    bgs = []
    try:
        r = requests.get(
            f"{BASE_URL}/movie/{movie_id}/images",
            params={"api_key": TMDB_API_KEY, "include_image_language": "en,null"},
            timeout=15,
        )
        if r.status_code == 200:
            for bd in r.json().get("backdrops", [])[:10]:
                fp = bd.get("file_path")
                if fp:
                    url = f"{IMG_BACKDROP}{fp}"
                    if url not in bgs:
                        bgs.append(url)
    except Exception:
        pass
    if fallback_backdrop and fallback_backdrop not in bgs:
        bgs.insert(0, fallback_backdrop)
    return bgs[:10]


def get_person_images(person_id: int, primary_profile: str | None) -> list:
    """Fetches up to 5 photo options for a single cast member."""
    imgs = []
    if primary_profile:
        imgs.append(primary_profile)
    try:
        r = requests.get(
            f"{BASE_URL}/person/{person_id}/images",
            params={"api_key": TMDB_API_KEY},
            timeout=10,
        )
        if r.status_code == 200:
            for p in r.json().get("profiles", []):
                fp = p.get("file_path")
                if fp:
                    url = f"{IMG_PROFILE}{fp}"
                    if url not in imgs:
                        imgs.append(url)
                if len(imgs) >= 5:
                    break
    except Exception:
        pass
    return imgs[:5]


def get_movie_details(movie_id: int) -> dict:
    """Fetches director, up to 7 main characters (5 photos each), runtime, and rating."""
    empty = {
        "director": None,
        "cast": [],
        "characters": [],
        "runtime": None,
        "rating": None,
    }
    try:
        r = requests.get(
            f"{BASE_URL}/movie/{movie_id}",
            params={"api_key": TMDB_API_KEY, "append_to_response": "credits"},
            timeout=15,
        )
        if r.status_code != 200:
            return empty
        data = r.json()
        crew = data.get("credits", {}).get("crew", [])
        cast_raw = data.get("credits", {}).get("cast", [])
        director = next((c["name"] for c in crew if c.get("job") == "Director"), None)

        top_cast_names = [c["name"] for c in cast_raw[:7] if c.get("name")]
        characters = []
        for c in cast_raw[:7]:
            pid = c.get("id")
            if not pid:
                continue
            primary = f"{IMG_PROFILE}{c['profile_path']}" if c.get("profile_path") else None
            options = get_person_images(pid, primary)
            if options:
                characters.append({
                    "id": str(pid),
                    "actor": c.get("name", ""),
                    "character": c.get("character", ""),
                    "images": options,
                })

        return {
            "director": director,
            "cast": top_cast_names,
            "characters": characters,
            "runtime": data.get("runtime"),
            "rating": round(data["vote_average"], 1) if data.get("vote_average") else None,
        }
    except Exception:
        return empty


def extract_trailer_frames(trailer_url: str, movie_id: str) -> list:
    """Pulls up to 3 HD frames from the YouTube trailer using yt-dlp + ffmpeg."""
    if not trailer_url:
        return []
    try:
        stream_url = subprocess.check_output(
            ["yt-dlp", "-f", "best[height<=720]", "--no-warnings", "-g", trailer_url],
            text=True,
            timeout=35,
            stderr=subprocess.DEVNULL,
        ).strip().splitlines()[0]
    except Exception as e:
        print(f"  [yt-dlp fallback] {movie_id}: {e}")
        return []

    frames = []
    for idx, ts in enumerate(["00:00:25", "00:00:48", "00:01:12"]):
        out_path = OUT_DIR / f"{movie_id}_f{idx}.jpg"
        cmd = [
            "ffmpeg", "-y", "-ss", ts, "-i", stream_url,
            "-frames:v", "1", "-q:v", "2", str(out_path),
        ]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            if out_path.exists() and out_path.stat().st_size > 5000:
                frames.append(out_path)
        except Exception:
            pass
    return frames


def download_backdrop_fallback(backdrop_url: str, movie_id: str) -> list:
    if not backdrop_url:
        return []
    out_path = OUT_DIR / f"{movie_id}_bd.jpg"
    try:
        urlretrieve(backdrop_url, out_path)
        if out_path.exists() and out_path.stat().st_size > 5000:
            return [out_path]
    except Exception as e:
        print(f"  [backdrop fallback failed] {movie_id}: {e}")
    return []


def wrap_text(draw, text: str, font, max_width: int) -> list:
    words = text.split()
    lines, current = [], []
    for w in words:
        test = " ".join(current + [w])
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current.append(w)
        else:
            if current:
                lines.append(" ".join(current))
            current = [w]
    if current:
        lines.append(" ".join(current))
    return lines[:2]


def build_vertical_poster(frames: list, movie: dict) -> str:
    """Combines trailer frames into a custom 1080x1920 vertical poster."""
    canvas = Image.new("RGB", (1080, 1920), (10, 10, 14))

    hero = Image.open(frames[0]).convert("RGB")
    hero = ImageEnhance.Contrast(hero).enhance(1.18)
    hero = ImageEnhance.Color(hero).enhance(1.15)
    hw, hh = hero.size
    hero_h = 1280 if len(frames) >= 3 else 1560
    target_ratio = 1080 / hero_h
    if hw / hh > target_ratio:
        new_w = int(hh * target_ratio)
        left = (hw - new_w) // 2
        hero = hero.crop((left, 0, left + new_w, hh))
    else:
        new_h = int(hw / target_ratio)
        top = (hh - new_h) // 2
        hero = hero.crop((0, top, hw, top + new_h))
    hero = hero.resize((1080, hero_h), Image.Resampling.LANCZOS)
    canvas.paste(hero, (0, 0))

    if len(frames) >= 3:
        for i, fp in enumerate(frames[1:3]):
            im = Image.open(fp).convert("RGB")
            im = ImageEnhance.Contrast(im).enhance(1.12)
            im = ImageEnhance.Color(im).enhance(1.10)
            im = im.resize((536, 330), Image.Resampling.LANCZOS)
            canvas.paste(im, (i * 544, 1290))

    overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for y in range(1180, 1920):
        alpha = int(min(245, (y - 1180) * 0.42))
        od.line([(0, y), (1080, y)], fill=(8, 8, 12, alpha))

    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(canvas)

    category = movie.get("category", "Upcoming")
    badge_text = category.upper()
    if movie.get("ott_platform"):
        badge_text = f"{badge_text}  •  {movie['ott_platform'].upper()}"
    badge_font = load_font(34, bold=True)
    bbox = d.textbbox((0, 0), badge_text, font=badge_font)
    bw = bbox[2] - bbox[0]
    badge_color = BADGE_COLORS.get(category, (220, 38, 38))
    d.rounded_rectangle([54, 54, 54 + bw + 56, 124], radius=16, fill=badge_color)
    d.text((82, 70), badge_text, fill=(255, 255, 255), font=badge_font)

    title_font = load_font(62, bold=True)
    title_lines = wrap_text(d, movie["title"], title_font, 960)
    y_cursor = 1650 if len(title_lines) == 2 else 1705
    for line in title_lines:
        d.text((60, y_cursor), line, fill=(255, 255, 255), font=title_font)
        y_cursor += 72

    meta_font = load_font(32, bold=False)
    genres_str = " • ".join(movie.get("genres", []))
    meta_text = f"{movie.get('release_date', '')}   |   {genres_str}" if genres_str else movie.get("release_date", "")
    d.text((60, 1815), meta_text, fill=(210, 215, 225), font=meta_font)

    brand_font = load_font(26, bold=True)
    d.text((60, 1865), BRAND_WATERMARK, fill=(160, 165, 180), font=brand_font)

    final_path = OUT_DIR / f"{movie['id']}_poster.jpg"
    canvas.save(final_path, "JPEG", quality=92)

    for fp in frames:
        try:
            fp.unlink()
        except Exception:
            pass

    return f"{RAW_BASE}/posters/{movie['id']}_poster.jpg"


def format_movie(m: dict, category: str, channel: str) -> dict:
    mid = str(m["id"])
    genres = [GENRE_MAP[g] for g in m.get("genre_ids", []) if g in GENRE_MAP][:3]
    tmdb_poster = f"{IMG_POSTER}{m['poster_path']}" if m.get("poster_path") else None
    backdrop = f"{IMG_BACKDROP}{m['backdrop_path']}" if m.get("backdrop_path") else None
    ott = get_ott_provider(m["id"]) if channel == "OTT" else None
    trailer_url = get_trailer_url(m["id"])
    details = get_movie_details(m["id"])
    backgrounds = get_movie_backgrounds(m["id"], backdrop)

    movie = {
        "id": mid,
        "title": m.get("title", "Untitled"),
        "genres": genres,
        "release_date": m.get("release_date", ""),
        "category": category,
        "channel": channel,
        "ott_platform": ott,
        "director": details["director"],
        "cast": details["cast"],
        "characters": details["characters"],
        "backgrounds": backgrounds,
        "runtime": details["runtime"],
        "rating": details["rating"],
        "overview": m.get("overview", ""),
        "trailer_url": trailer_url,
        "poster_url": tmdb_poster,
        "backdrop_url": backdrop,
        "poster_source": "tmdb",
        "reel_path": None,
        "status": {
            "reel_created": False,
            "posted_github": False,
            "posted_facebook": False,
            "posted_at": None,
        },
    }

    print(f"Processing [{category}] {movie['title']} ({mid})...")
    frames = extract_trailer_frames(trailer_url, mid)
    if frames:
        movie["poster_url"] = build_vertical_poster(frames, movie)
        movie["poster_source"] = "trailer"
    else:
        bd_frames = download_backdrop_fallback(backdrop, mid)
        if bd_frames:
            movie["poster_url"] = build_vertical_poster(bd_frames, movie)
            movie["poster_source"] = "backdrop_edit"

    return movie


def main():
    now_cinema = discover({
        "with_release_type": "2|3",
        "release_date.gte": week_ago,
        "release_date.lte": today_str,
    })[:5]

    upcoming_cinema = discover({
        "with_release_type": "2|3",
        "release_date.gte": tomorrow_str,
        "release_date.lte": next_90,
    })[:6]

    ott_movies = discover({
        "with_release_type": "4",
        "release_date.gte": week_ago,
        "release_date.lte": next_7,
    })[:5]

    seen = set()
    final_list = []
    for group, label, channel in [
        (now_cinema, "Now in Cinema", "Cinema"),
        (upcoming_cinema, "Upcoming", "Cinema"),
        (ott_movies, "OTT Release", "OTT"),
    ]:
        for m in group:
            mid = str(m.get("id"))
            if mid in seen or (not m.get("poster_path") and not m.get("backdrop_path")):
                continue
            seen.add(mid)
            final_list.append(format_movie(m, label, channel))

    out_file = DATA_DIR / "movies.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(final_list, f, indent=2, ensure_ascii=False)

    print(f"Done! Saved {len(final_list)} movies to {out_file}.")


if __name__ == "__main__":
    main()
