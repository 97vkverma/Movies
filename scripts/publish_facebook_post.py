import datetime
import glob
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request

GRAPH_VERSION = os.environ.get("FB_GRAPH_VERSION", "v21.0")
PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN", "").strip()
MAX_POSTS_ENV = os.environ.get("MAX_POSTS", "").strip()
POST_STORY_ENV = os.environ.get("POST_STORY", "").strip().lower()

QUEUE_DIR = "out/queue"
POSTED_DIR = "out/posted"
LEDGER_PATH = "data/state_ledger.json"
PUBLISH_STATE_PATH = "data/publish_state.json"
RULES_PATH = "config/page_rules.json"


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def resolve_batch_limit(rules):
    if MAX_POSTS_ENV:
        try:
            val = int(MAX_POSTS_ENV)
            return val if val > 0 else None
        except ValueError:
            print(f"WARN: Invalid MAX_POSTS='{MAX_POSTS_ENV}', ignoring.", file=sys.stderr)

    raw_limit = rules.get("publish_batch_size")
    if raw_limit is None or raw_limit == "" or str(raw_limit).lower() == "all":
        return None
    try:
        val = int(raw_limit)
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def count_posted_today(posted_files):
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    return sum(1 for rec in posted_files.values() if str(rec.get("posted_at", "")).startswith(today))


def should_post_story(meta, rules):
    if POST_STORY_ENV in ("true", "1", "yes"):
        return True
    if POST_STORY_ENV in ("false", "0", "no"):
        return False
    if "post_story" in meta:
        return bool(meta["post_story"])
    return bool(rules.get("auto_publish_stories", True))


def upload_photo_to_facebook(image_path, caption="", published=True):
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/photos"
    boundary = "----ReelPulseBoundary7MA4YWxkTrZu0gW"
    filename = os.path.basename(image_path)
    content_type = "image/jpeg" if filename.lower().endswith((".jpg", ".jpeg")) else "image/png"

    with open(image_path, "rb") as f:
        image_bytes = f.read()

    body = bytearray()

    def add_field(name, value):
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")

    if published and caption:
        add_field("caption", caption)
    add_field("published", "true" if published else "false")
    add_field("access_token", ACCESS_TOKEN)

    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(
        f'Content-Disposition: form-data; name="source"; filename="{filename}"\r\n'.encode("utf-8")
    )
    body.extend(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
    body.extend(image_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    req = urllib.request.Request(
        url,
        data=bytes(body),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )

    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Facebook HTTP {exc.code}: {err_body}") from exc


def publish_photo_story(image_path):
    unpub = upload_photo_to_facebook(image_path, caption="", published=False)
    photo_id = unpub.get("id")
    if not photo_id:
        raise RuntimeError(f"Missing photo_id from unpublished upload: {unpub}")

    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/photo_stories"
    encoded = urllib.parse.urlencode({"photo_id": photo_id, "access_token": ACCESS_TOKEN}).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Facebook Story HTTP {exc.code}: {err_body}") from exc


def main():
    if not PAGE_ID or not ACCESS_TOKEN:
        print("ERROR: FB_PAGE_ID or FB_PAGE_ACCESS_TOKEN is missing.", file=sys.stderr)
        sys.exit(1)

    if not os.path.isdir(QUEUE_DIR):
        print("No out/queue directory found; nothing to publish.")
        return

    rules = load_json(RULES_PATH, {})
    ledger = load_json(LEDGER_PATH, {"entries": {}, "posted_files": {}})
    publish_state = load_json(PUBLISH_STATE_PATH, {})
    posted_files = ledger.setdefault("posted_files", {})

    batch_limit = resolve_batch_limit(rules)
    max_per_day = rules.get("max_posts_per_day")
    if isinstance(max_per_day, int) and max_per_day > 0:
        already_today = count_posted_today(posted_files)
        remaining_today = max(0, max_per_day - already_today)
        if remaining_today == 0:
            print(f"Daily cap reached ({already_today}/{max_per_day} posted today UTC). Skipping run.")
            return
        batch_limit = min(batch_limit, remaining_today) if batch_limit else remaining_today

    json_files = sorted(glob.glob(os.path.join(QUEUE_DIR, "*.json")))

    candidates = []
    for meta_path in json_files:
        meta = load_json(meta_path, {})
        job_id = meta.get("job_id") or os.path.splitext(os.path.basename(meta_path))[0]
        if meta.get("approved") is False:
            continue
        if job_id in posted_files:
            continue

        # Support both target_image_path and legacy image_path keys
        img_path = (
            meta.get("target_image_path")
            or meta.get("image_path")
            or os.path.splitext(meta_path)[0] + ".png"
        )
        if not os.path.exists(img_path):
            print(f"WARN: Missing PNG for {job_id} at {img_path}, skipping.", file=sys.stderr)
            continue

        story_path = meta.get("target_story_path") or os.path.splitext(meta_path)[0] + "_story.png"
        if not os.path.exists(story_path):
            story_path = img_path

        caption = (meta.get("caption") or "").strip()
        if not caption:
            fields = meta.get("fields", {})
            caption = f"Movie Name: {fields.get('movie_name', job_id)}"

        candidates.append((job_id, meta, meta_path, img_path, story_path, caption))

    if not candidates:
        print("No unposted approved items in out/queue.")
        return

    to_publish = candidates[:batch_limit] if batch_limit else candidates
    print(
        f"Found {len(candidates)} ready items; publishing {len(to_publish)}"
        + (f" (batch limit: {batch_limit})." if batch_limit else " (no limit).")
    )

    os.makedirs(POSTED_DIR, exist_ok=True)
    published_count = 0

    for job_id, meta, meta_path, img_path, story_path, caption in to_publish:
        try:
            res = upload_photo_to_facebook(img_path, caption, published=True)
        except Exception as exc:
            print(f"ERROR publishing {job_id}: {exc}", file=sys.stderr)
            continue

        post_id = res.get("post_id") or res.get("id")
        story_post_id = None
        if should_post_story(meta, rules):
            try:
                story_res = publish_photo_story(story_path)
                story_post_id = story_res.get("post_id") or story_res.get("id")
                print(f"Published Story {job_id} -> story_post_id={story_post_id}")
            except Exception as exc:
                print(f"WARN: Story publish failed for {job_id} (feed succeeded): {exc}", file=sys.stderr)

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        posted_files[job_id] = {
            "post_id": post_id,
            "fb_post_id": post_id,
            "story_post_id": story_post_id,
            "posted_at": now_iso,
            "image_path": img_path,
            "source_meta": os.path.basename(meta_path),
        }

        movie_key = str(meta.get("movie_id") or job_id)
        st = publish_state.setdefault(movie_key, {})
        st.update({
            "posted_github": True,
            "posted_facebook": True,
            "feed_post_id": post_id,
            "story_post_id": story_post_id,
            "posted_at": now_iso,
        })

        shutil.move(img_path, os.path.join(POSTED_DIR, os.path.basename(img_path)))
        if story_path != img_path and os.path.exists(story_path):
            shutil.move(story_path, os.path.join(POSTED_DIR, os.path.basename(story_path)))
        shutil.move(meta_path, os.path.join(POSTED_DIR, os.path.basename(meta_path)))
        published_count += 1
        print(f"Published {job_id} -> post_id={post_id}")

    save_json(LEDGER_PATH, ledger)
    save_json(PUBLISH_STATE_PATH, publish_state)
    print(f"Done. Published {published_count}/{len(to_publish)} items.")


if __name__ == "__main__":
    main()
