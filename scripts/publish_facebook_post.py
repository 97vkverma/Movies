import glob
import json
import os
import shutil
import sys
import urllib.parse
import urllib.request

FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "").strip()
FB_PAGE_ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN", "").strip()
QUEUE_DIR = "out/queue"
POSTED_DIR = "out/posted"
LEDGER_PATH = "data/state_ledger.json"


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def encode_multipart(fields, files):
    boundary = "----ReelPulseBoundary7MA4YWxkTrZu0gW"
    body = bytearray()

    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")

    for name, (filename, content_bytes, content_type) in files.items():
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        body.extend(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        body.extend(content_bytes)
        body.extend(b"\r\n")

    body.extend(f"--{boundary}--\r\n".encode("utf-8"))
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def publish_photo(image_path, message):
    url = f"https://graph.facebook.com/v21.0/{urllib.parse.quote(FB_PAGE_ID)}/photos"
    with open(image_path, "rb") as f:
        img_bytes = f.read()

    payload, content_type = encode_multipart(
        fields={
            "message": message,
            "access_token": FB_PAGE_ACCESS_TOKEN,
            "published": "true",
        },
        files={
            "source": (os.path.basename(image_path), img_bytes, "image/png"),
        },
    )
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Content-Type", content_type)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    if not FB_PAGE_ID or not FB_PAGE_ACCESS_TOKEN:
        print("ERROR: FB_PAGE_ID or FB_PAGE_ACCESS_TOKEN missing.", file=sys.stderr)
        sys.exit(1)

    os.makedirs(POSTED_DIR, exist_ok=True)
    ledger = load_json(LEDGER_PATH, {"entries": {}, "posted_files": {}})
    posted_files = ledger.setdefault("posted_files", {})

    meta_paths = sorted(glob.glob(os.path.join(QUEUE_DIR, "*.json")))
    published_count = 0

    for meta_path in meta_paths:
        meta = load_json(meta_path, {})
        if not meta.get("approved", False):
            continue

        job_id = meta.get("job_id") or os.path.splitext(os.path.basename(meta_path))[0]
        if job_id in posted_files:
            continue

        image_path = meta.get("image_path") or os.path.join(QUEUE_DIR, f"{job_id}.png")
        if not os.path.exists(image_path):
            print(f"SKIP: Missing image for {job_id} at {image_path}")
            continue

        caption = meta.get("caption", "")
        result = publish_photo(image_path, caption)
        fb_post_id = result.get("post_id") or result.get("id")
        print(f"PUBLISHED {job_id} -> FB ID {fb_post_id}")

        posted_files[job_id] = {"fb_post_id": fb_post_id, "image_path": image_path}

        shutil.move(image_path, os.path.join(POSTED_DIR, os.path.basename(image_path)))
        shutil.move(meta_path, os.path.join(POSTED_DIR, os.path.basename(meta_path)))
        published_count += 1

    save_json(LEDGER_PATH, ledger)
    print(f"Published {published_count} queued Facebook posts.")


if __name__ == "__main__":
    main()
