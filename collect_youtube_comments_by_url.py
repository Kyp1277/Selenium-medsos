import argparse
import csv
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from tqdm import tqdm


EMOJI_RE = re.compile(
    "["
    "\U0001F1E6-\U0001F1FF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]"
)

YOUTUBE_API_SERVICE_NAME = "youtube"
YOUTUBE_API_VERSION = "v3"


def contains_emoji(text):
    return bool(EMOJI_RE.search(text or ""))


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect YouTube comments from direct video or playlist URLs."
    )
    parser.add_argument(
        "--urls-file",
        default="youtube_urls.txt",
        help="Text file containing one YouTube video, Shorts, or playlist URL per line.",
    )
    parser.add_argument(
        "--video-url",
        action="append",
        default=[],
        help="Optional YouTube URL. Can be passed more than once.",
    )
    parser.add_argument(
        "--comments-output",
        default="data/raw/youtube_comments_by_url.csv",
        help="CSV output path for comments. One row equals one comment.",
    )
    parser.add_argument(
        "--videos-output",
        default="data/raw/youtube_videos_by_url.csv",
        help="CSV output path for video metadata.",
    )
    parser.add_argument(
        "--max-videos-per-playlist",
        type=int,
        default=50,
        help="Maximum videos collected from each playlist URL.",
    )
    parser.add_argument(
        "--max-comments-per-video",
        type=int,
        default=500,
        help="Maximum top-level comments inspected from each video.",
    )
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=280,
        help="Stop after saving this many new comments across all URLs.",
    )
    parser.add_argument(
        "--comment-order",
        default="relevance",
        choices=["relevance", "time"],
        help="Comment ordering used by the YouTube Data API.",
    )
    parser.add_argument(
        "--emoji-only",
        action="store_true",
        help="Save only comments that contain emoji. By default, all comments are saved.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter. Use ',' for standard CSV or ';' for Indonesian Excel compatibility.",
    )
    return parser.parse_args()


def load_urls(path, extra_urls):
    urls = []
    urls_path = Path(path)
    if urls_path.exists():
        urls.extend(
            line.strip()
            for line in urls_path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    urls.extend(url.strip() for url in extra_urls if url and url.strip())

    unique_urls = []
    seen = set()
    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        unique_urls.append(url)
    if not unique_urls:
        raise ValueError(
            f"No URLs found. Add links to {path} or pass --video-url."
        )
    return unique_urls


def normalize_text(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def build_client(api_key):
    return build(
        YOUTUBE_API_SERVICE_NAME,
        YOUTUBE_API_VERSION,
        developerKey=api_key,
    )


def parse_youtube_url(raw_url):
    parsed = urlparse(raw_url.strip())
    host = (parsed.hostname or "").lower().replace("www.", "")
    path_parts = [part for part in parsed.path.split("/") if part]
    query = parse_qs(parsed.query)

    if "list" in query:
        return {"type": "playlist", "id": query["list"][0], "source_url": raw_url}

    if host == "youtu.be" and path_parts:
        return {"type": "video", "id": path_parts[0], "source_url": raw_url}

    if host.endswith("youtube.com"):
        if parsed.path == "/watch" and query.get("v"):
            return {"type": "video", "id": query["v"][0], "source_url": raw_url}
        if path_parts and path_parts[0] in {"shorts", "embed", "live"} and len(path_parts) > 1:
            return {"type": "video", "id": path_parts[1], "source_url": raw_url}

    if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw_url.strip()):
        return {
            "type": "video",
            "id": raw_url.strip(),
            "source_url": f"https://www.youtube.com/watch?v={raw_url.strip()}",
        }

    print(f"Skipped unsupported YouTube URL: {raw_url}", flush=True)
    return None


def playlist_video_ids(youtube, playlist_id, max_videos):
    video_ids = []
    next_page_token = None

    while len(video_ids) < max_videos:
        response = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=playlist_id,
            maxResults=min(50, max_videos - len(video_ids)),
            pageToken=next_page_token,
        ).execute()

        for item in response.get("items", []):
            video_id = item.get("contentDetails", {}).get("videoId")
            if video_id:
                video_ids.append(video_id)

        next_page_token = response.get("nextPageToken")
        if not next_page_token:
            break

    return video_ids


def get_video_details(youtube, video_sources):
    videos = []
    source_by_id = {}
    ordered_ids = []

    for video_id, source_url, source_label in video_sources:
        if video_id not in source_by_id:
            ordered_ids.append(video_id)
            source_by_id[video_id] = {
                "source_url": source_url,
                "source_label": source_label,
            }

    for index in range(0, len(ordered_ids), 50):
        chunk = ordered_ids[index:index + 50]
        response = youtube.videos().list(
            part="snippet",
            id=",".join(chunk),
        ).execute()

        found_ids = set()
        for item in response.get("items", []):
            video_id = item["id"]
            found_ids.add(video_id)
            source = source_by_id[video_id]
            videos.append(
                {
                    "video_id": video_id,
                    "video_title": normalize_text(item["snippet"].get("title")),
                    "channel_title": normalize_text(item["snippet"].get("channelTitle")),
                    "video_published_at": item["snippet"].get("publishedAt", ""),
                    "keyword": source["source_label"],
                    "source_url": source["source_url"],
                    "video_url": f"https://www.youtube.com/watch?v={video_id}",
                    "collected_at": iso_now(),
                }
            )

        for missing_id in set(chunk) - found_ids:
            print(f"Skipped unavailable video ID: {missing_id}", flush=True)

    return videos


def resolve_urls_to_videos(youtube, urls, max_videos_per_playlist):
    video_sources = []

    for raw_url in urls:
        parsed_url = parse_youtube_url(raw_url)
        if not parsed_url:
            continue

        if parsed_url["type"] == "video":
            video_sources.append((parsed_url["id"], parsed_url["source_url"], "manual_url"))
            continue

        if parsed_url["type"] == "playlist":
            print(f"Reading playlist: {parsed_url['id']}", flush=True)
            try:
                for video_id in playlist_video_ids(
                    youtube,
                    parsed_url["id"],
                    max_videos=max_videos_per_playlist,
                ):
                    video_sources.append(
                        (video_id, parsed_url["source_url"], f"playlist:{parsed_url['id']}")
                    )
            except HttpError as error:
                print(f"Skipped playlist {parsed_url['id']} because of API error: {error}", flush=True)

    return get_video_details(youtube, video_sources)


def iter_top_level_comments(youtube, video, max_comments, order, emoji_only):
    inspected = 0
    next_page_token = None

    while inspected < max_comments:
        request_kwargs = {
            "part": "snippet",
            "videoId": video["video_id"],
            "maxResults": min(100, max_comments - inspected),
            "textFormat": "plainText",
            "order": order,
            "pageToken": next_page_token,
        }

        try:
            response = youtube.commentThreads().list(**request_kwargs).execute()
        except HttpError as error:
            reason = str(error)
            if "commentsDisabled" in reason or "disabled comments" in reason.lower():
                print(f"Comments are disabled on video {video['video_id']}.", flush=True)
                return
            raise

        items = response.get("items", [])
        inspected += len(items)

        for item in items:
            snippet = item["snippet"]["topLevelComment"]["snippet"]
            text = normalize_text(snippet.get("textDisplay"))
            if emoji_only and not contains_emoji(text):
                continue

            yield {
                "platform": "youtube",
                "keyword": video["keyword"],
                "video_id": video["video_id"],
                "video_url": video["video_url"],
                "video_title": video["video_title"],
                "channel_title": video["channel_title"],
                "video_published_at": video["video_published_at"],
                "comment_id": item["snippet"]["topLevelComment"]["id"],
                "comment_text": text,
                "comment_author": normalize_text(snippet.get("authorDisplayName")),
                "comment_published_at": snippet.get("publishedAt", ""),
                "comment_updated_at": snippet.get("updatedAt", ""),
                "like_count": snippet.get("likeCount", 0),
                "total_reply_count": item["snippet"].get("totalReplyCount", 0),
                "collected_at": iso_now(),
            }

        next_page_token = response.get("nextPageToken")
        if not next_page_token:
            break

        time.sleep(0.1)


def existing_values(output_path, fieldname, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        if not reader.fieldnames or fieldname not in reader.fieldnames:
            return set()
        return {
            row[fieldname]
            for row in reader
            if row.get(fieldname)
        }


def existing_video_ids(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        if not reader.fieldnames or "video_id" not in reader.fieldnames:
            return set()
        return {
            row["video_id"]
            for row in reader
            if row.get("video_id")
        }


def append_rows(output_path, rows, fieldnames, delimiter):
    if not rows:
        return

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
    load_dotenv()

    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        raise RuntimeError(
            "YOUTUBE_API_KEY is missing. Copy .env.example to .env and fill in your API key."
        )

    video_fieldnames = [
        "platform",
        "keyword",
        "source_url",
        "video_id",
        "video_url",
        "video_title",
        "channel_title",
        "video_published_at",
        "collected_at",
    ]

    comment_fieldnames = [
        "platform",
        "keyword",
        "video_id",
        "video_url",
        "video_title",
        "channel_title",
        "video_published_at",
        "comment_id",
        "comment_text",
        "comment_author",
        "comment_published_at",
        "comment_updated_at",
        "like_count",
        "total_reply_count",
        "collected_at",
    ]

    youtube = build_client(api_key)
    urls = load_urls(args.urls_file, args.video_url)
    seen_comment_ids = existing_values(args.comments_output, "comment_id", args.csv_delimiter)
    seen_video_ids = existing_video_ids(args.videos_output, args.csv_delimiter)

    videos = resolve_urls_to_videos(
        youtube=youtube,
        urls=urls,
        max_videos_per_playlist=args.max_videos_per_playlist,
    )

    unique_videos = {
        video["video_id"]: video
        for video in videos
    }
    if not unique_videos:
        print("No valid YouTube videos found to process.", flush=True)
        return

    new_video_rows = []
    for video in unique_videos.values():
        if video["video_id"] in seen_video_ids:
            continue
        seen_video_ids.add(video["video_id"])
        new_video_rows.append(
            {
                "platform": "youtube",
                "keyword": video["keyword"],
                "source_url": video["source_url"],
                "video_id": video["video_id"],
                "video_url": video["video_url"],
                "video_title": video["video_title"],
                "channel_title": video["channel_title"],
                "video_published_at": video["video_published_at"],
                "collected_at": video["collected_at"],
            }
        )

    append_rows(args.videos_output, new_video_rows, video_fieldnames, args.csv_delimiter)

    total_comments_saved = 0
    for video in tqdm(unique_videos.values(), desc="Comments from URLs"):
        if args.target_total_comments and total_comments_saved >= args.target_total_comments:
            break

        batch = []
        try:
            for row in iter_top_level_comments(
                youtube=youtube,
                video=video,
                max_comments=args.max_comments_per_video,
                order=args.comment_order,
                emoji_only=args.emoji_only,
            ):
                if row["comment_id"] in seen_comment_ids:
                    continue
                seen_comment_ids.add(row["comment_id"])
                batch.append(row)

                if args.target_total_comments and (
                    total_comments_saved + len(batch) >= args.target_total_comments
                ):
                    break

                if len(batch) >= 100:
                    append_rows(args.comments_output, batch, comment_fieldnames, args.csv_delimiter)
                    total_comments_saved += len(batch)
                    batch = []

            if batch:
                append_rows(args.comments_output, batch, comment_fieldnames, args.csv_delimiter)
                total_comments_saved += len(batch)

        except HttpError as error:
            print(f"Skipped video {video['video_id']} because of API error: {error}", flush=True)

    print(f"Done. Saved {len(new_video_rows)} new video rows to {args.videos_output}", flush=True)
    print(f"Done. Saved {total_comments_saved} new comments to {args.comments_output}", flush=True)


if __name__ == "__main__":
    main()
