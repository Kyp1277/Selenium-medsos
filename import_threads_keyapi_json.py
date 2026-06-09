import argparse
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convert a KeyAPI Threads JSON response into the research CSV format."
    )
    parser.add_argument(
        "input_json",
        help="Path to a JSON file copied/exported from KeyAPI Threads search_recent.",
    )
    parser.add_argument(
        "--keyword",
        required=True,
        help="Keyword used in the KeyAPI playground/API request.",
    )
    parser.add_argument(
        "--output",
        default="data/raw/threads_posts.csv",
        help="CSV output path. One row equals one Threads post.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter. Use ';' for Indonesian Excel compatibility.",
    )
    return parser.parse_args()


def normalize_text(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def get_nested(data, keys, default=""):
    current = data
    for key in keys:
        if isinstance(key, int) and isinstance(current, list):
            if key >= len(current):
                return default
            current = current[key]
            continue
        if not isinstance(current, dict):
            return default
        current = current.get(key)
    return default if current is None else current


def first_value(data, paths, default=""):
    for path in paths:
        value = get_nested(data, path, None)
        if value not in (None, ""):
            return value
    return default


def extract_posts(payload):
    search_results = get_nested(payload, ("data", "searchResults"), None)
    if not isinstance(search_results, dict):
        return []

    posts = []
    for edge in search_results.get("edges", []):
        thread_items = get_nested(edge, ("node", "thread", "thread_items"), [])
        if not isinstance(thread_items, list):
            continue
        for item in thread_items:
            post = item.get("post") if isinstance(item, dict) else None
            if isinstance(post, dict):
                posts.append(post)
    return posts


def post_url(post):
    direct_url = first_value(post, [("url",), ("post_url",), ("permalink",), ("link",)])
    if direct_url:
        return direct_url

    username = get_nested(post, ("user", "username"), "")
    code = post.get("code")
    if username and code:
        return f"https://www.threads.net/@{username}/post/{code}"
    return ""


def post_text(post):
    text = first_value(
        post,
        [
            ("text",),
            ("caption", "text"),
            ("caption",),
            ("text_post_app_info", "text_fragments", "fragments", 0, "plaintext"),
        ],
    )
    if text:
        return text

    fragments = get_nested(
        post,
        ("text_post_app_info", "text_fragments", "fragments"),
        [],
    )
    if isinstance(fragments, list):
        return " ".join(
            normalize_text(fragment.get("plaintext"))
            for fragment in fragments
            if isinstance(fragment, dict) and fragment.get("plaintext")
        )
    return ""


def normalize_post(post, keyword):
    return {
        "platform": "threads",
        "keyword": keyword,
        "post_id": normalize_text(first_value(post, [("id",), ("pk",), ("post_id",), ("code",)])),
        "post_url": normalize_text(post_url(post)),
        "post_text": normalize_text(post_text(post)),
        "author_username": normalize_text(get_nested(post, ("user", "username"), "")),
        "author_name": normalize_text(
            first_value(post, [("user", "full_name"), ("user", "name"), ("full_name",), ("name",)])
        ),
        "published_at": normalize_text(
            first_value(post, [("taken_at",), ("created_at",), ("published_at",), ("timestamp",)])
        ),
        "like_count": normalize_text(first_value(post, [("like_count",), ("metrics", "likes")], 0)),
        "reply_count": normalize_text(
            first_value(
                post,
                [("reply_count",), ("text_post_app_info", "direct_reply_count"), ("metrics", "replies")],
                0,
            )
        ),
        "repost_count": normalize_text(
            first_value(
                post,
                [("repost_count",), ("text_post_app_info", "repost_count"), ("metrics", "reposts")],
                0,
            )
        ),
        "quote_count": normalize_text(
            first_value(
                post,
                [("quote_count",), ("text_post_app_info", "quote_count"), ("metrics", "quotes")],
                0,
            )
        ),
        "collected_at": iso_now(),
    }


def existing_ids(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        return {row["post_id"] for row in reader if row.get("post_id")}


def append_rows(output_path, rows, fieldnames, delimiter):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    with path.open("a", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=delimiter)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def main():
    args = parse_args()
    payload = json.loads(Path(args.input_json).read_text(encoding="utf-8"))

    fieldnames = [
        "platform",
        "keyword",
        "post_id",
        "post_url",
        "post_text",
        "author_username",
        "author_name",
        "published_at",
        "like_count",
        "reply_count",
        "repost_count",
        "quote_count",
        "collected_at",
    ]

    seen = existing_ids(args.output, args.csv_delimiter)
    rows = []
    for post in extract_posts(payload):
        row = normalize_post(post, args.keyword)
        if not row["post_id"] or row["post_id"] in seen:
            continue
        seen.add(row["post_id"])
        rows.append(row)

    append_rows(args.output, rows, fieldnames, args.csv_delimiter)
    print(f"Imported {len(rows)} new Threads posts to {args.output}")


if __name__ == "__main__":
    main()
