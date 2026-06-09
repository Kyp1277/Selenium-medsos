import argparse
import csv
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from tqdm import tqdm


DEFAULT_ENDPOINT = "https://api.keyapi.ai/v1/threads/search_recent"
DEFAULT_FIELDS = (
    "id,permalink,owner,username,text,timestamp,shortcode,"
    "is_quote_post,quoted_post,reposted_post,has_replies"
)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect public Threads posts with a third-party Threads keyword search API."
    )
    parser.add_argument(
        "--keywords-file",
        default="threads_keywords.txt",
        help="Text file containing one search keyword per line.",
    )
    parser.add_argument(
        "--output",
        default="data/raw/threads_posts.csv",
        help="CSV output path. One row equals one Threads post.",
    )
    parser.add_argument(
        "--api-endpoint",
        default=os.getenv("THREADS_API_ENDPOINT", DEFAULT_ENDPOINT),
        help="Threads keyword search endpoint.",
    )
    parser.add_argument(
        "--query-param",
        default=os.getenv("THREADS_QUERY_PARAM", "query"),
        help="Query parameter name used by the provider. KeyAPI uses 'query'; Meta uses 'q'.",
    )
    parser.add_argument(
        "--cursor-param",
        default=os.getenv("THREADS_CURSOR_PARAM", "end_cursor"),
        help="Cursor parameter name used by the provider. KeyAPI uses 'end_cursor'; Meta uses 'after'.",
    )
    parser.add_argument(
        "--provider",
        default="keyapi",
        choices=["keyapi", "custom", "meta"],
        help="Provider preset for request parameters and token handling.",
    )
    parser.add_argument(
        "--search-type",
        default="RECENT",
        choices=["TOP", "RECENT"],
        help="Threads search type.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum posts requested per API call.",
    )
    parser.add_argument(
        "--fields",
        default=DEFAULT_FIELDS,
        help="Comma-separated Threads fields requested from the API.",
    )
    parser.add_argument(
        "--target-total-posts",
        type=int,
        default=200,
        help="Stop after saving this many new posts across all keywords.",
    )
    parser.add_argument(
        "--max-posts-per-keyword",
        type=int,
        default=50,
        help="Maximum new posts saved for each keyword.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter. Use ',' for standard CSV or ';' for Indonesian Excel compatibility.",
    )
    parser.add_argument(
        "--sleep-seconds",
        type=float,
        default=1.0,
        help="Delay between API requests.",
    )
    parser.add_argument(
        "--published-after",
        default="2026-05-01T00:00:00Z",
        help="ISO date filter (e.g. 2026-05-01T00:00:00Z) or Unix timestamp. Only collect posts created after this date.",
    )
    parser.add_argument(
        "--comments-output",
        default="data/raw/threads_comments.csv",
        help="CSV output path for comments. One row equals one comment.",
    )
    parser.add_argument(
        "--max-comments-per-post",
        type=int,
        default=50,
        help="Maximum comments collected per post.",
    )
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=200,
        help="Stop after saving this many new comments across all posts.",
    )
    parser.add_argument(
        "--comments-endpoint",
        default=os.getenv("THREADS_COMMENTS_ENDPOINT", "https://api.keyapi.ai/v1/threads/fetch_post_comments"),
        help="Threads comments endpoint.",
    )
    return parser.parse_args()


def load_keywords(path):
    keywords_path = Path(path)
    if not keywords_path.exists():
        raise FileNotFoundError(f"Keyword file not found: {keywords_path}")

    keywords = [
        line.strip()
        for line in keywords_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not keywords:
        raise ValueError("Keyword file is empty.")
    return keywords


def normalize_text(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def existing_values(output_path, fieldname, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        return {
            row[fieldname]
            for row in reader
            if row.get(fieldname)
        }


def existing_comment_parent_ids(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        return {
            row["parent_post_id"]
            for row in reader
            if row.get("parent_post_id")
        }


def append_rows(output_path, rows, fieldnames, delimiter):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    with path.open("a", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=delimiter)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def get_nested(data, keys, default=""):
    current = data
    for key in keys:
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
    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        return []

    search_results = get_nested(payload, ("data", "searchResults"), None)
    if isinstance(search_results, dict) and isinstance(search_results.get("edges"), list):
        posts = []
        for edge in search_results["edges"]:
            thread_items = get_nested(edge, ("node", "thread", "thread_items"), [])
            if not isinstance(thread_items, list):
                continue
            for item in thread_items:
                post = item.get("post") if isinstance(item, dict) else None
                if isinstance(post, dict):
                    posts.append(post)
        return posts

    for key in ("data", "posts", "items", "results", "threads"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested_posts = extract_posts(value)
            if nested_posts:
                return nested_posts

    return []


def next_cursor(payload):
    if not isinstance(payload, dict):
        return None

    for key in ("end_cursor", "next_cursor", "cursor"):
        if payload.get(key):
            return payload[key]

    keyapi_end_cursor = get_nested(
        payload,
        ("data", "searchResults", "page_info", "end_cursor"),
        None,
    )
    if keyapi_end_cursor:
        return keyapi_end_cursor

    keyapi_comments_end_cursor = get_nested(
        payload,
        ("data", "page_info", "end_cursor"),
        None,
    )
    if keyapi_comments_end_cursor:
        return keyapi_comments_end_cursor

    paging = payload.get("paging")
    if not isinstance(paging, dict):
        return None

    cursors = paging.get("cursors")
    if isinstance(cursors, dict):
        return cursors.get("after")

    return paging.get("next_cursor") or paging.get("next")


def post_id_from_row(row):
    if row["post_id"]:
        return row["post_id"]
    return f"{row['post_url']}::{row['post_text'][:80]}"


def parse_date_to_timestamp(date_str):
    if not date_str:
        return None
    date_str = str(date_str).strip()
    if date_str.isdigit():
        return int(date_str)

    # Try ISO formats
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(date_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue

    # Try ISO fromisoformat fallback (Python 3.7+)
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except ValueError:
        return None


def is_news_post(row):
    username = str(row.get("author_username") or "").lower()
    name = str(row.get("author_name") or "").lower()
    text = str(row.get("post_text") or "").lower()

    news_keywords = (
        "news", "detik", "kompas", "tempo", "kumparan", "tribun", "cnn", "tvone",
        "liputan6", "tirto", "merdeka", "antara", "cnbc", "republika", "jawapos",
        "viva", "mediaindonesia", "okezone", "sindonews", "antaranews", "berita",
        "harian", "portal", "media", "tv"
    )

    for kw in news_keywords:
        if kw in username or kw in name:
            return True

    # Typical Indonesian news lead-in patterns (e.g. "jakarta, -", "kompas.com -")
    if any(lead in text for lead in ["jakarta, cnn", "jakarta, detik", "kompas.com -", "kumparan -", "tempo.co -"]):
        return True

    return False


def fetch_comments_for_post(endpoint, api_key, post_id, limit, sleep_seconds):
    if "_" in str(post_id):
        post_id = str(post_id).split("_")[0]

    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "Mozilla/5.0 (compatible; data-science-collector/1.0)",
    }
    comments = []
    cursor = None

    while len(comments) < limit:
        params = {
            "post_id": post_id,
        }
        if cursor:
            params["end_cursor"] = cursor

        try:
            response = requests.get(endpoint, headers=headers, params=params, timeout=30)
            if response.status_code >= 400:
                print(f"Failed to fetch comments for post {post_id}: {response.status_code}")
                break

            payload = response.json()
        except Exception as e:
            print(f"Exception while fetching comments for post {post_id}: {e}")
            break

        edges = get_nested(payload, ("data", "edges"), [])
        if not edges:
            break

        before_count = len(comments)
        for edge in edges:
            thread_items = get_nested(edge, ("node", "thread_items"), [])
            if not isinstance(thread_items, list):
                continue
            for item in thread_items:
                post = item.get("post") if isinstance(item, dict) else None
                if isinstance(post, dict) and len(comments) < limit:
                    comments.append(post)

        cursor = next_cursor(payload)
        if not cursor or len(comments) == before_count:
            break

        time.sleep(sleep_seconds)

    return comments


def normalize_comment(comment, parent_row, keyword):
    normalized = normalize_post(comment, keyword)
    return {
        "platform": "threads",
        "keyword": keyword,
        "parent_post_id": parent_row["post_id"],
        "parent_post_url": parent_row["post_url"],
        "comment_id": normalized["post_id"],
        "comment_url": normalized["post_url"],
        "comment_text": normalized["post_text"],
        "comment_author_username": normalized["author_username"],
        "comment_author_name": normalized["author_name"],
        "comment_published_at": normalized["published_at"],
        "like_count": normalized["like_count"],
        "reply_count": normalized["reply_count"],
        "repost_count": normalized["repost_count"],
        "quote_count": normalized["quote_count"],
        "collected_at": normalized["collected_at"],
    }


def normalize_post(post, keyword):
    author_username = first_value(
        post,
        [
            ("author", "username"),
            ("user", "username"),
            ("user", "username"),
            ("owner", "username"),
            ("username",),
        ],
    )
    author_name = first_value(
        post,
        [
            ("author", "full_name"),
            ("author", "name"),
            ("user", "full_name"),
            ("user", "name"),
            ("full_name",),
            ("name",),
        ],
    )

    row = {
        "platform": "threads",
        "keyword": keyword,
        "post_id": normalize_text(
            first_value(post, [("id",), ("pk",), ("post_id",), ("thread_id",), ("code",)])
        ),
        "post_url": normalize_text(
            first_value(post, [("url",), ("post_url",), ("permalink",), ("link",)])
            or (
                f"https://www.threads.net/@{get_nested(post, ('user', 'username'), '')}/post/{post.get('code')}"
                if get_nested(post, ("user", "username"), "") and post.get("code")
                else ""
            )
        ),
        "post_text": normalize_text(
            first_value(
                post,
                [
                    ("text",),
                    ("caption", "text"),
                    ("caption",),
                    ("content",),
                    ("message",),
                ],
            )
        ),
        "author_username": normalize_text(author_username),
        "author_name": normalize_text(author_name),
        "published_at": normalize_text(
            first_value(post, [("created_at",), ("taken_at",), ("published_at",), ("timestamp",)])
        ),
        "like_count": normalize_text(
            first_value(post, [("like_count",), ("likes",), ("metrics", "likes")], 0)
        ),
        "reply_count": normalize_text(
            first_value(
                post,
                [
                    ("reply_count",),
                    ("text_post_app_info", "direct_reply_count"),
                    ("replies",),
                    ("metrics", "replies"),
                ],
                0,
            )
        ),
        "repost_count": normalize_text(
            first_value(
                post,
                [
                    ("repost_count",),
                    ("text_post_app_info", "repost_count"),
                    ("reposts",),
                    ("metrics", "reposts"),
                ],
                0,
            )
        ),
        "quote_count": normalize_text(
            first_value(
                post,
                [
                    ("quote_count",),
                    ("text_post_app_info", "quote_count"),
                    ("quotes",),
                    ("metrics", "quotes"),
                ],
                0,
            )
        ),
        "collected_at": iso_now(),
    }

    return row


def search_threads(
    endpoint,
    api_key,
    keyword,
    search_type,
    fields,
    limit,
    query_param,
    cursor_param,
    provider,
    cursor=None,
):
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "Mozilla/5.0 (compatible; data-science-collector/1.0)",
    }
    params = {
        query_param: keyword,
    }

    if provider == "keyapi":
        pass
    elif provider == "meta":
        params.update(
            {
                "search_type": search_type,
                "fields": fields,
                "limit": limit,
            }
        )
    else:
        params["limit"] = limit
        params["search_type"] = search_type.lower()

    if cursor:
        params[cursor_param] = cursor

    response = requests.get(endpoint, headers=headers, params=params, timeout=30)
    if response.status_code >= 400:
        detail = normalize_text(response.text)[:500]
        raise requests.HTTPError(
            f"{response.status_code} error from provider: {detail}",
            response=response,
        )
    return response.json()


def main():
    args = parse_args()
    load_dotenv()

    access_token = (
        os.getenv("THREADS_PROVIDER_API_KEY")
        or os.getenv("THREADS_ACCESS_TOKEN")
        or os.getenv("THREADS_API_KEY")
    )
    if not access_token:
        raise RuntimeError(
            "THREADS_PROVIDER_API_KEY is missing. Add your third-party Threads API key to .env."
        )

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

    comment_fieldnames = [
        "platform",
        "keyword",
        "parent_post_id",
        "parent_post_url",
        "comment_id",
        "comment_url",
        "comment_text",
        "comment_author_username",
        "comment_author_name",
        "comment_published_at",
        "like_count",
        "reply_count",
        "repost_count",
        "quote_count",
        "collected_at",
    ]

    keywords = load_keywords(args.keywords_file)
    seen_post_ids = existing_values(args.output, "post_id", args.csv_delimiter)
    seen_comment_ids = existing_values(args.comments_output, "comment_id", args.csv_delimiter)
    seen_comment_parent_ids = existing_comment_parent_ids(args.comments_output, args.csv_delimiter)

    cutoff_timestamp = parse_date_to_timestamp(args.published_after)
    if cutoff_timestamp:
        print(f"Filtering posts: Only collecting posts created on or after {args.published_after} (timestamp: {cutoff_timestamp})")
    else:
        print("No date filter applied.")

    total_saved = 0
    total_comments_saved = 0
    stop_collection = False

    # Process existing posts in output file to fetch comments for them if they don't have comments yet
    existing_posts = []
    if Path(args.output).exists():
        with Path(args.output).open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file, delimiter=args.csv_delimiter)
            for r in reader:
                post_timestamp = parse_date_to_timestamp(r.get("published_at"))
                if cutoff_timestamp and post_timestamp and post_timestamp < cutoff_timestamp:
                    continue

                # Check if it has replies and we haven't fetched comments for it yet
                reply_count = 0
                try:
                    reply_count = int(r.get("reply_count") or 0)
                except ValueError:
                    pass

                if reply_count > 0 and r.get("post_id") not in seen_comment_parent_ids:
                    existing_posts.append(r)

    if existing_posts:
        print(f"Found {len(existing_posts)} existing posts from May 2026 onwards that have replies but no collected comments yet.")
        news_existing = [r for r in existing_posts if is_news_post(r)]
        other_existing = [r for r in existing_posts if not is_news_post(r)]

        # Process existing news posts first
        for row in news_existing:
            if args.target_total_comments and total_comments_saved >= args.target_total_comments:
                break
            print(f"Fetching comments for existing news post {row['post_id']} (keyword: {row['keyword']})...")
            comments_data = fetch_comments_for_post(
                endpoint=args.comments_endpoint,
                api_key=access_token,
                post_id=row["post_id"],
                limit=args.max_comments_per_post,
                sleep_seconds=args.sleep_seconds,
            )
            comment_rows = []
            for comment in comments_data:
                c_row = normalize_comment(comment, row, row["keyword"])
                if c_row["comment_id"] not in seen_comment_ids:
                    seen_comment_ids.add(c_row["comment_id"])
                    comment_rows.append(c_row)
            if comment_rows:
                append_rows(args.comments_output, comment_rows, comment_fieldnames, args.csv_delimiter)
                total_comments_saved += len(comment_rows)
                print(f"Saved {len(comment_rows)} comments for existing news post {row['post_id']}.")
            seen_comment_parent_ids.add(row["post_id"])
            time.sleep(args.sleep_seconds)

        # Process existing other posts next
        for row in other_existing:
            if args.target_total_comments and total_comments_saved >= args.target_total_comments:
                break
            print(f"Fetching comments for existing other post {row['post_id']} (keyword: {row['keyword']})...")
            comments_data = fetch_comments_for_post(
                endpoint=args.comments_endpoint,
                api_key=access_token,
                post_id=row["post_id"],
                limit=args.max_comments_per_post,
                sleep_seconds=args.sleep_seconds,
            )
            comment_rows = []
            for comment in comments_data:
                c_row = normalize_comment(comment, row, row["keyword"])
                if c_row["comment_id"] not in seen_comment_ids:
                    seen_comment_ids.add(c_row["comment_id"])
                    comment_rows.append(c_row)
            if comment_rows:
                append_rows(args.comments_output, comment_rows, comment_fieldnames, args.csv_delimiter)
                total_comments_saved += len(comment_rows)
                print(f"Saved {len(comment_rows)} comments for existing other post {row['post_id']}.")
            seen_comment_parent_ids.add(row["post_id"])
            time.sleep(args.sleep_seconds)

    for keyword in keywords:
        if stop_collection or total_saved >= args.target_total_posts:
            break
        if args.target_total_comments and total_comments_saved >= args.target_total_comments:
            break

        print(f"Searching Threads posts for keyword: {keyword}")
        rows = []
        cursor = None
        stop_keyword = False
        with tqdm(desc=f"Threads: {keyword}", total=args.max_posts_per_keyword) as progress:
            while len(rows) < args.max_posts_per_keyword and total_saved + len(rows) < args.target_total_posts:
                try:
                    payload = search_threads(
                        endpoint=args.api_endpoint,
                        api_key=access_token,
                        keyword=keyword,
                        search_type=args.search_type,
                        fields=args.fields,
                        limit=args.limit,
                        query_param=args.query_param,
                        cursor_param=args.cursor_param,
                        provider=args.provider,
                        cursor=cursor,
                    )
                except requests.RequestException as error:
                    print(f"Skipped keyword '{keyword}' because of API error: {error}")
                    response = getattr(error, "response", None)
                    if response is not None and response.status_code in (401, 402, 403):
                        print("Stopping collection because the provider rejected API access.")
                        stop_collection = True
                    break

                posts = extract_posts(payload)
                if not posts:
                    break

                before_count = len(rows)
                for post in posts:
                    if len(rows) >= args.max_posts_per_keyword:
                        break
                    if total_saved + len(rows) >= args.target_total_posts:
                        break

                    row = normalize_post(post, keyword)

                    # Apply date filtering
                    post_timestamp = parse_date_to_timestamp(row["published_at"])
                    if cutoff_timestamp and post_timestamp and post_timestamp < cutoff_timestamp:
                        print(f"Post {row['post_id']} timestamp {post_timestamp} is older than cutoff {cutoff_timestamp}. Stopping keyword search.")
                        stop_keyword = True
                        break

                    post_key = post_id_from_row(row)
                    if not post_key or post_key in seen_post_ids:
                        continue

                    seen_post_ids.add(post_key)
                    if not row["post_id"]:
                        row["post_id"] = post_key
                    rows.append(row)
                    progress.update(1)

                if stop_keyword:
                    break

                cursor = next_cursor(payload)
                if not cursor or len(rows) == before_count:
                    break

                time.sleep(args.sleep_seconds)

        if rows:
            append_rows(args.output, rows, fieldnames, args.csv_delimiter)
            total_saved += len(rows)

            # Prioritize fetching comments for news posts
            news_posts = [r for r in rows if is_news_post(r)]
            other_posts = [r for r in rows if not is_news_post(r)]

            print(f"\nKeyword '{keyword}' collected {len(rows)} posts ({len(news_posts)} news, {len(other_posts)} other).")

            # Fetch comments for news posts first
            for row in news_posts:
                if args.target_total_comments and total_comments_saved >= args.target_total_comments:
                    break
                print(f"Fetching comments for news post {row['post_id']}...")
                comments_data = fetch_comments_for_post(
                    endpoint=args.comments_endpoint,
                    api_key=access_token,
                    post_id=row["post_id"],
                    limit=args.max_comments_per_post,
                    sleep_seconds=args.sleep_seconds,
                )
                comment_rows = []
                for comment in comments_data:
                    c_row = normalize_comment(comment, row, keyword)
                    if c_row["comment_id"] not in seen_comment_ids:
                        seen_comment_ids.add(c_row["comment_id"])
                        comment_rows.append(c_row)
                if comment_rows:
                    append_rows(args.comments_output, comment_rows, comment_fieldnames, args.csv_delimiter)
                    total_comments_saved += len(comment_rows)
                    print(f"Saved {len(comment_rows)} comments for news post {row['post_id']}.")
                seen_comment_parent_ids.add(row["post_id"])

            # Then fetch comments for other posts
            for row in other_posts:
                if args.target_total_comments and total_comments_saved >= args.target_total_comments:
                    break
                print(f"Fetching comments for other post {row['post_id']}...")
                comments_data = fetch_comments_for_post(
                    endpoint=args.comments_endpoint,
                    api_key=access_token,
                    post_id=row["post_id"],
                    limit=args.max_comments_per_post,
                    sleep_seconds=args.sleep_seconds,
                )
                comment_rows = []
                for comment in comments_data:
                    c_row = normalize_comment(comment, row, keyword)
                    if c_row["comment_id"] not in seen_comment_ids:
                        seen_comment_ids.add(c_row["comment_id"])
                        comment_rows.append(c_row)
                if comment_rows:
                    append_rows(args.comments_output, comment_rows, comment_fieldnames, args.csv_delimiter)
                    total_comments_saved += len(comment_rows)
                    print(f"Saved {len(comment_rows)} comments for other post {row['post_id']}.")
                seen_comment_parent_ids.add(row["post_id"])

        time.sleep(args.sleep_seconds)

    print(f"Done. Saved {total_saved} new Threads posts to {args.output}")
    print(f"Done. Saved {total_comments_saved} new Threads comments to {args.comments_output}")


if __name__ == "__main__":
    main()
