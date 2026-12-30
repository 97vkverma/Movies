import datetime
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()
RULES_PATH = "config/page_rules.json"
MOVIES_PATH = "data/movies.json"
LEDGER_PATH = "data/state_ledger.json"
PENDING_RENDER_PATH = "out/pending_render.json"


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def tmdb_get(endpoint, params=None):
    params = dict(params or {})
    params["api_key"] = TMDB_API_KEY
    url = f"https://api.themoviedb.org/3{endpoint}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clean_rating_value(val):
    s = str(val or "").strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "NULL", "TBA", "TBD", "-"):
        return ""
    return s


def fetch_omdb_ratings(title, release_date="", imdb_id=""):
    """Fetch real IMDb and Rotten Tomatoes ratings from OMDb when OMDB_API_KEY is configured."""
    if not OMDB_API_KEY:
        return {"imdb_rating": "", "rotten_tomatoes": "", "imdb_id": imdb_id or ""}
    params = {"apikey": OMDB_API_KEY}
    if imdb_id:
        params["i"] = imdb_id
    else:
        params["t"] = title
        if release_date and len(str(release_date)) >= 4:
            params["y"] = str(release_date)[:4]
    url = f"https://www.omdbapi.com/?{urllib.parse.urlencode(params)}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if str(data.get("Response", "")).lower() != "true":
            return {"imdb_rating": "", "rotten_tomatoes": "", "imdb_id": imdb_id or ""}
        raw_imdb = clean_rating_value(data.get("imdbRating"))
        imdb_rating = f"{raw_imdb}/10" if raw_imdb else ""
        rotten_tomatoes = ""
        for item in data.get("Ratings") or []:
            if "rotten tomatoes" in str(item.get("Source", "")).lower():
                rotten_tomatoes = clean_rating_value(item.get("Value"))
                break
        return {
            "imdb_rating": imdb_rating,
            "rotten_tomatoes": rotten_tomatoes,
            "imdb_id": clean_rating_value(data.get("imdbID")) or imdb_id or "",
        }
    except Exception as exc:
        print(f"WARN: OMDb lookup skipped for '{title}': {exc}", file=sys.stderr)
        return {"imdb_rating": "", "rotten_tomatoes": "", "imdb_id": imdb_id or ""}


def parse_date(date_str):
    if not date_str:
        return None
    try:
        return datetime.date.fromisoformat(date_str[:10])
    except ValueError:
        return None


def extract_region_dates(release_dates_payload, europe_countries):
    """Returns dict mapping 'US', 'EUROPE', 'IN' -> earliest theatrical ISO date (type 3 or 2)."""
    by_country = {}
    for item in release_dates_payload.get("results", []):
        cc = item.get("iso_3166_1")
        dates = []
        for entry in item.get("release_dates", []):
            rtype = entry.get("type")
            d = parse_date(entry.get("release_date"))
            if d and rtype in (2, 3):  # Theatrical / Limited theatrical
                dates.append((d, entry.get("certification", "")))
        if dates:
            dates.sort(key=lambda x: x[0])
            by_country[cc] = dates[0]

    result = {}
    if "US" in by_country:
        result["USA"] = by_country["US"]

    eu_candidates = [by_country[c] for c in europe_countries if c in by_country]
    if eu_candidates:
        eu_candidates.sort(key=lambda x: x[0])
        result["EUROPE"] = eu_candidates[0]

    if "IN" in by_country:
        result["INDIA"] = by_country["IN"]

    return result


def extract_ott_info(providers_payload):
    """Returns (provider_name_or_None, earliest_stream_date_or_None) for IN/US."""
    results = providers_payload.get("results", {})
    for cc in ("IN", "US"):
        flatrate = results.get(cc, {}).get("flatrate", [])
        if flatrate:
            names = [p.get("provider_name") for p in flatrate if p.get("provider_name")]
            return ", ".join(names[:2]), cc
    return None, None


def group_regions(region_dates):
    """
    If USA, EUROPE, and INDIA are all present and share the exact same date -> WORLDWIDE.
    Otherwise return separate region entries.
    """
    keys = ("USA", "EUROPE", "INDIA")
    if all(k in region_dates for k in keys):
        d_set = {region_dates[k][0] for k in keys}
        if len(d_set) == 1:
            dt, cert = region_dates["USA"]
            return [("WORLDWIDE", dt, cert)]
    return [(reg, dt, cert) for reg, (dt, cert) in region_dates.items()]


def is_hindi_region(region):
    return str(region or "").strip().upper() in ("INDIA", "IN")


HI_GENRE_MAP = {
    "action": "एक्शन",
    "adventure": "एडवेंचर",
    "animation": "एनीमेशन",
    "comedy": "कॉमेडी",
    "crime": "क्राइम",
    "documentary": "डॉक्यूमेंट्री",
    "drama": "ड्रामा",
    "family": "फैमिली",
    "fantasy": "फैंटेसी",
    "history": "इतिहास",
    "horror": "हॉरर",
    "music": "म्यूज़िक",
    "mystery": "मिस्ट्री",
    "romance": "रोमांस",
    "science fiction": "साइंस फिक्शन",
    "sci-fi": "साइंस फिक्शन",
    "thriller": "थ्रिलर",
    "war": "युद्ध",
    "biography": "जीवनी",
}


def translate_genres_hi(genre_str):
    parts = [g.strip() for g in str(genre_str or "").split(",") if g.strip()]
    return ", ".join(HI_GENRE_MAP.get(g.lower(), g) for g in parts) or "ड्रामा"


def evaluate_milestone(release_date, today, window_type, entry_state, max_active_days, region="WORLDWIDE", ott_providers=None):
    """
    Updated Rules:
      - Pre-release (1 month before release): weekly posts PRE-W4 (26-32d), PRE-W3 (19-25d),
        PRE-W2 (11-18d), PRE-W1 (4-10d). Respects legacy T-30/T-15/T-7 already posted.
      - Launch: days == 0 (LAUNCH)
      - In cinema (days < 0): once every 7 days up to max_active_days (WEEKLY-1..N)
      - Hindi status lines automatically generated for INDIA/IN.
    """
    if not release_date:
        return None

    days_left = (release_date - today).days
    sent = set(entry_state.get("sent_milestones", []))
    last_weekly_date = parse_date(entry_state.get("last_weekly_date"))

    milestone = None
    if 26 <= days_left <= 32 and "PRE-W4" not in sent and "T-30" not in sent:
        milestone = "PRE-W4"
    elif 19 <= days_left <= 25 and "PRE-W3" not in sent:
        milestone = "PRE-W3"
    elif 11 <= days_left <= 18 and "PRE-W2" not in sent and "T-15" not in sent:
        milestone = "PRE-W2"
    elif 4 <= days_left <= 10 and "PRE-W1" not in sent and "T-7" not in sent:
        milestone = "PRE-W1"
    elif 1 <= days_left < 4:
        return None
    elif days_left == 0 and "LAUNCH" not in sent:
        milestone = "LAUNCH"
    elif days_left < 0:
        age_days = abs(days_left)
        if age_days > max_active_days:
            return None
        if last_weekly_date is None or (today - last_weekly_date).days >= 7:
            week_num = (age_days // 7) + 1
            milestone = f"WEEKLY-{week_num}"

    if not milestone:
        return None

    hi = is_hindi_region(region)
    if days_left > 0:
        status_label = (
            f"रिलीज़ तिथि: {release_date.strftime('%d %B %Y')}"
            if hi
            else f"Releasing on {release_date.strftime('%d %B %Y')}"
        )
    elif ott_providers:
        status_label = f"{ott_providers} पर उपलब्ध" if hi else f"Available on {ott_providers}"
    elif window_type == "OTT":
        status_label = "ओटीटी पर उपलब्ध" if hi else "Available on OTT"
    else:
        status_label = "अब सिनेमाघरों में उपलब्ध" if hi else "Available in Cinemas Now"

    return {
        "milestone": milestone,
        "days_left": days_left,
        "is_released": days_left <= 0,
        "status_line": status_label,
        "language": "hi" if hi else "en",
    }


def build_caption(movie, region, window_type, status_line, template_id):
    cast_val = str(movie.get("main_cast") or "").strip()
    has_cast = bool(cast_val and not any(tok in cast_val.lower() for tok in ("cast tba", "tba", "n/a")))
    genre_val = clean_rating_value(movie.get("genre"))
    runtime_val = clean_rating_value(movie.get("runtime"))
    cert_val = clean_rating_value(movie.get("rating"))
    imdb_val = clean_rating_value(movie.get("imdb_rating"))
    rt_val = clean_rating_value(movie.get("rotten_tomatoes"))

    if is_hindi_region(region):
        lines = [
            f"फ़िल्म का नाम: {movie['title']}",
            f"स्थिति: {status_line}",
            f"क्षेत्र: भारत ({'ओटीटी' if window_type == 'OTT' else 'सिनेमा'})",
            f"प्रस्तुतकर्ता: {movie['presented_by']}",
        ]
        if has_cast:
            lines.append(f"मुख्य कलाकार: {cast_val}")
        if genre_val:
            lines.append(f"शैली: {translate_genres_hi(genre_val)}")
        if runtime_val:
            lines.append(f"अवधि: {runtime_val}")
        if cert_val:
            lines.append(f"प्रमाणपत्र: {cert_val}")
        if imdb_val:
            lbl = "TMDb रेटिंग" if "tmdb" in imdb_val.lower() else "IMDb रेटिंग"
            lines.append(f"{lbl}: {imdb_val}")
        if rt_val:
            lines.append(f"Rotten Tomatoes: {rt_val}")
        lines.extend([
            "",
            "AI-सहायता प्राप्त सूचनात्मक ग्राफ़िक। #MoviesInDemand #HollywoodInHindi #CinemaUpdates",
        ])
        return "\n".join(lines)

    lines = [
        f"Movie Name: {movie['title']}",
        f"Releasing on: {status_line}" if not status_line.startswith("Available") else f"Status: {status_line}",
        f"Region: {region} ({window_type})",
        f"Presented by: {movie['presented_by']}",
    ]
    if has_cast:
        lines.append(f"Main Cast: {cast_val}")
    if genre_val:
        lines.append(f"Genre: {genre_val}")
    if runtime_val:
        lines.append(f"Runtime: {runtime_val}")
    if cert_val:
        lines.append(f"Rating: {cert_val}")
    if imdb_val:
        lbl = "TMDb Rating" if "tmdb" in imdb_val.lower() else "IMDb Rating"
        lines.append(f"{lbl}: {imdb_val}")
    if rt_val:
        lines.append(f"Rotten Tomatoes: {rt_val}")
    lines.extend([
        "",
        "AI-assisted informational graphic. #MovieInfo #CinemaSchedule #Hollywood",
    ])
    return "\n".join(lines)


def main():
    if not TMDB_API_KEY:
        print("ERROR: TMDB_API_KEY is not set.", file=sys.stderr)
        sys.exit(1)

    rules = load_json(RULES_PATH, {})
    ledger = load_json(LEDGER_PATH, {"entries": {}, "posted_files": {}})
    entries = ledger.setdefault("entries", {})

    today = datetime.datetime.now(datetime.timezone.utc).date()
    europe_countries = rules.get("europe_countries", ["GB", "FR", "DE", "IT", "ES"])
    region_templates = rules.get("region_templates", {})
    global_template = region_templates.get("default", "bauhaus_tiles")
    presented_by = rules.get("presented_by", "Movies in Demand")
    cast_placeholder = rules.get("default_cast_placeholder", "Cast TBA")
    max_theater_days = int(rules.get("max_active_theater_days", 56))
    max_ott_days = int(rules.get("max_active_ott_days", 90))

    # Fetch upcoming & now_playing Hollywood (English) movies
    candidate_ids = set()
    for endpoint in ("/movie/upcoming", "/movie/now_playing"):
        for page in (1, 2):
            data = tmdb_get(endpoint, {"language": "en-US", "region": "US", "page": page})
            for m in data.get("results", []):
                if m.get("original_language") == "en" and m.get("id"):
                    candidate_ids.add(int(m["id"]))

    movies_out = []
    pending_jobs = []

    for movie_id in sorted(candidate_ids):
        details = tmdb_get(f"/movie/{movie_id}", {"language": "en-US"})
        credits = tmdb_get(f"/movie/{movie_id}/credits", {"language": "en-US"})
        rel_dates = tmdb_get(f"/movie/{movie_id}/release_dates")
        providers = tmdb_get(f"/movie/{movie_id}/watch/providers")
        try:
            ext_ids = tmdb_get(f"/movie/{movie_id}/external_ids")
        except Exception:
            ext_ids = {}
        imdb_id = clean_rating_value(ext_ids.get("imdb_id") or details.get("imdb_id"))

        region_dates = extract_region_dates(rel_dates, europe_countries)
        if not region_dates:
            continue

        grouped = group_regions(region_dates)
        cast_details = [
            {"name": c.get("name", ""), "character": c.get("character", "")}
            for c in credits.get("cast", [])[:5]
            if c.get("name")
        ]
        cast_names = [c["name"] for c in cast_details[:3]]
        main_cast = ", ".join(cast_names) if cast_names else cast_placeholder
        genres = ", ".join(g.get("name") for g in details.get("genres", [])[:2] if g.get("name")) or "N/A"
        runtime_min = details.get("runtime")
        runtime_str = f"{runtime_min // 60}h {runtime_min % 60:02d} min" if runtime_min else "N/A"
        vote = details.get("vote_average")
        tmdb_rating_str = f"{vote:.1f}/10 (TMDb)" if isinstance(vote, (int, float)) and vote > 0 else ""
        omdb = fetch_omdb_ratings(details.get("title", ""), details.get("release_date", ""), imdb_id)
        imdb_id = omdb["imdb_id"] or imdb_id
        imdb_rating_str = omdb["imdb_rating"] or tmdb_rating_str or ""
        rotten_tomatoes_str = omdb["rotten_tomatoes"] or ""
        poster_path = details.get("poster_path") or ""
        backdrop_path = details.get("backdrop_path") or ""
        poster_url = f"https://image.tmdb.org/t/p/w780{poster_path}" if poster_path else ""
        backdrop_url = f"https://image.tmdb.org/t/p/w1280{backdrop_path}" if backdrop_path else ""

        ott_providers, ott_cc = extract_ott_info(providers)

        movie_record = {
            "id": movie_id,
            "title": details.get("title", "Movie"),
            "release_date": details.get("release_date", ""),
            "presented_by": presented_by,
            "main_cast": main_cast,
            "cast": cast_details,
            "genre": genres,
            "runtime": runtime_str,
            "vote_average": vote,
            "imdb_id": imdb_id or None,
            "imdb_rating": imdb_rating_str or None,
            "rotten_tomatoes": rotten_tomatoes_str or None,
            "overview": (details.get("overview") or "").strip(),
            "tagline": (details.get("tagline") or "").strip(),
            "poster_path": poster_path,
            "poster_url": poster_url,
            "backdrop_path": backdrop_path,
            "backdrop_url": backdrop_url,
            "ott_providers": ott_providers,
            "ott_region": ott_cc,
            "regions": {
                reg: {"date": dt.isoformat(), "certification": cert or "N/A"}
                for reg, (dt, cert) in region_dates.items()
            },
        }
        movies_out.append(movie_record)

        for region, rel_dt, cert in grouped:
            key = f"{movie_id}:{region}:THEATER"
            st = entries.setdefault(key, {"sent_milestones": [], "last_weekly_date": None})
            ev = evaluate_milestone(rel_dt, today, "THEATER", st, max_theater_days, region=region, ott_providers=ott_providers)
            if not ev:
                continue

            template_id = region_templates.get(region, global_template)
            job_id = f"{movie_id}_{region}_THEATER_{ev['milestone']}"
            job_hash = hashlib.sha256(job_id.encode()).hexdigest()[:12]

            movie_payload = {
                "movie_name": movie_record["title"],
                "releasing_on": ev["status_line"],
                "presented_by": presented_by,
                "main_cast": main_cast,
                "cast": cast_details,
                "genre": genres,
                "runtime": runtime_str,
                "rating": cert or "N/A",
                "imdb_id": imdb_id,
                "imdb_rating": imdb_rating_str,
                "rotten_tomatoes": rotten_tomatoes_str,
                "overview": movie_record["overview"],
                "poster_url": poster_url,
                "backdrop_url": backdrop_url,
                "ott_providers": ott_providers or "",
                "language": ev["language"],
            }

            pending_jobs.append({
                "job_id": job_id,
                "dedupe_hash": job_hash,
                "movie_id": movie_id,
                "region": region,
                "window_type": "THEATER",
                "milestone": ev["milestone"],
                "days_left": ev["days_left"],
                "is_released": ev["is_released"],
                "template_id": template_id,
                "target_image_path": f"out/queue/{job_id}.png",
                "target_story_path": f"out/queue/{job_id}_story.png",
                "target_meta_path": f"out/queue/{job_id}.json",
                "fields": movie_payload,
                "caption": build_caption(
                    {
                        **movie_record,
                        "rating": cert or "N/A",
                        "imdb_rating": imdb_rating_str,
                        "rotten_tomatoes": rotten_tomatoes_str,
                    },
                    region,
                    "THEATER",
                    ev["status_line"],
                    template_id,
                ),
            })

            st["sent_milestones"].append(ev["milestone"])
            if ev["milestone"].startswith("WEEKLY-"):
                st["last_weekly_date"] = today.isoformat()

        # OTT active status announcement (once per provider set if detected)
        if ott_providers:
            ott_key = f"{movie_id}:{ott_cc}:OTT"
            ott_st = entries.setdefault(ott_key, {"sent_milestones": [], "last_weekly_date": None})
            if "OTT_LIVE" not in ott_st["sent_milestones"]:
                template_id = region_templates.get(ott_cc, global_template)
                job_id = f"{movie_id}_{ott_cc}_OTT_LIVE"
                job_hash = hashlib.sha256(job_id.encode()).hexdigest()[:12]
                ott_lang = "hi" if is_hindi_region(ott_cc) else "en"
                status_line = f"{ott_providers} पर उपलब्ध" if ott_lang == "hi" else f"Available on {ott_providers}"
                pending_jobs.append({
                    "job_id": job_id,
                    "dedupe_hash": job_hash,
                    "movie_id": movie_id,
                    "region": ott_cc,
                    "window_type": "OTT",
                    "milestone": "OTT_LIVE",
                    "days_left": 0,
                    "is_released": True,
                    "template_id": template_id,
                    "target_image_path": f"out/queue/{job_id}.png",
                    "target_story_path": f"out/queue/{job_id}_story.png",
                    "target_meta_path": f"out/queue/{job_id}.json",
                    "fields": {
                        "movie_name": movie_record["title"],
                        "releasing_on": status_line,
                        "presented_by": presented_by,
                        "main_cast": main_cast,
                        "cast": cast_details,
                        "genre": genres,
                        "runtime": runtime_str,
                        "rating": "N/A",
                        "imdb_id": imdb_id,
                        "imdb_rating": imdb_rating_str,
                        "rotten_tomatoes": rotten_tomatoes_str,
                        "overview": movie_record["overview"],
                        "poster_url": poster_url,
                        "backdrop_url": backdrop_url,
                        "ott_providers": ott_providers,
                        "language": ott_lang,
                    },
                    "caption": build_caption(
                        {
                            **movie_record,
                            "rating": "N/A",
                            "imdb_rating": imdb_rating_str,
                            "rotten_tomatoes": rotten_tomatoes_str,
                        },
                        ott_cc,
                        "OTT",
                        status_line,
                        template_id,
                    ),
                })
                ott_st["sent_milestones"].append("OTT_LIVE")

    save_json(MOVIES_PATH, {"updated_at": today.isoformat(), "movies": movies_out})
    save_json(LEDGER_PATH, ledger)
    save_json(PENDING_RENDER_PATH, {"updated_at": today.isoformat(), "jobs": pending_jobs})
    print(f"Fetched {len(movies_out)} Hollywood movies; queued {len(pending_jobs)} render jobs.")


if __name__ == "__main__":
    main()
