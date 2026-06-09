import argparse
import csv
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from tqdm import tqdm


YOUTUBE_API_SERVICE_NAME = "youtube"
YOUTUBE_API_VERSION = "v3"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect YouTube comments for Indonesian public discourse research."
    )
    parser.add_argument(
        "--keywords-file",
        default="youtube_keywords.txt",
        help="Text file containing one search keyword per line.",
    )
    parser.add_argument(
        "--comments-output",
        default="data/raw/youtube_comments.csv",
        help="CSV output path for comments. One row equals one comment.",
    )
    parser.add_argument(
        "--videos-output",
        default="data/raw/youtube_videos.csv",
        help="CSV output path for video metadata. One row equals one video-keyword match.",
    )
    parser.add_argument(
        "--published-after",
        default=None,
        help="Optional ISO date filter, e.g. 2025-01-01T00:00:00Z.",
    )
    parser.add_argument(
        "--published-before",
        default=None,
        help="Optional ISO date filter, e.g. 2026-01-01T00:00:00Z.",
    )
    parser.add_argument(
        "--max-videos-per-keyword",
        type=int,
        default=10,
        help="Maximum videos collected from each keyword.",
    )
    parser.add_argument(
        "--max-comments-per-video",
        type=int,
        default=500,
        help="Maximum top-level comments collected from each video.",
    )
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=None,
        help="Stop after saving this many new comments across all videos.",
    )
    parser.add_argument(
        "--order",
        default="relevance",
        choices=["date", "rating", "relevance", "title", "videoCount", "viewCount"],
        help="YouTube search ordering.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=",",
        help="CSV delimiter. Use ',' for standard CSV or ';' for Indonesian Excel compatibility.",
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
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def build_client(api_key):
    return build(
        YOUTUBE_API_SERVICE_NAME,
        YOUTUBE_API_VERSION,
        developerKey=api_key,
    )


def search_videos(youtube, keyword, max_videos, order, published_after, published_before):
    videos = []
    next_page_token = None

    while len(videos) < max_videos:
        request_kwargs = {
            "part": "snippet",
            "q": keyword,
            "type": "video",
            "maxResults": min(50, max_videos - len(videos)),
            "order": order,
            "relevanceLanguage": "id",
            "regionCode": "ID",
            "pageToken": next_page_token,
        }
        if published_after:
            request_kwargs["publishedAfter"] = published_after
        if published_before:
            request_kwargs["publishedBefore"] = published_before

        response = youtube.search().list(**request_kwargs).execute()

        for item in response.get("items", []):
            videos.append(
                {
                    "video_id": item["id"]["videoId"],
                    "video_title": normalize_text(item["snippet"].get("title")),
                    "channel_title": normalize_text(item["snippet"].get("channelTitle")),
                    "video_published_at": item["snippet"].get("publishedAt", ""),
                    "keyword": keyword,
                    "video_url": f"https://www.youtube.com/watch?v={item['id']['videoId']}",
                    "collected_at": iso_now(),
                }
            )

        next_page_token = response.get("nextPageToken")
        if not next_page_token:
            break

    return videos


def iter_top_level_comments(youtube, video, max_comments):
    collected = 0
    next_page_token = None

    while collected < max_comments:
        request_kwargs = {
            "part": "snippet",
            "videoId": video["video_id"],
            "maxResults": min(100, max_comments - collected),
            "textFormat": "plainText",
            "order": "relevance",
            "pageToken": next_page_token,
        }

        try:
            response = youtube.commentThreads().list(**request_kwargs).execute()
        except HttpError as error:
            reason = str(error)
            if "commentsDisabled" in reason or "disabled comments" in reason.lower():
                return
            raise

        for item in response.get("items", []):
            snippet = item["snippet"]["topLevelComment"]["snippet"]
            collected += 1
            yield {
                "platform": "youtube",
                "keyword": video["keyword"],
                "video_id": video["video_id"],
                "video_url": video["video_url"],
                "video_title": video["video_title"],
                "channel_title": video["channel_title"],
                "video_published_at": video["video_published_at"],
                "comment_id": item["snippet"]["topLevelComment"]["id"],
                "comment_text": normalize_text(snippet.get("textDisplay")),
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
        return {
            row[fieldname]
            for row in reader
            if row.get(fieldname)
        }


def existing_video_keyword_keys(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        return {
            video_keyword_key(row)
            for row in reader
            if row.get("video_id") and row.get("keyword")
        }


def video_keyword_key(video):
    return f"{video['video_id']}::{video['keyword']}"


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
    load_dotenv()

    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        raise RuntimeError(
            "YOUTUBE_API_KEY is missing. Copy .env.example to .env and fill in your API key."
        )

    video_fieldnames = [
        "platform",
        "keyword",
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
    keywords = load_keywords(args.keywords_file)
    seen_comment_ids = existing_values(args.comments_output, "comment_id", args.csv_delimiter)
    seen_video_keyword_keys = existing_video_keyword_keys(args.videos_output, args.csv_delimiter)

    total_videos_saved = 0
    total_comments_saved = 0

    for keyword in keywords:
        print(f"Searching videos for keyword: {keyword}")
        if args.target_total_comments and total_comments_saved >= args.target_total_comments:
            break

        videos = search_videos(
            youtube=youtube,
            keyword=keyword,
            max_videos=args.max_videos_per_keyword,
            order=args.order,
            published_after=args.published_after,
            published_before=args.published_before,
        )

        unique_videos = {
            video["video_id"]: video
            for video in videos
        }

        new_video_rows = []
        for video in unique_videos.values():
            video_row = {
                "platform": "youtube",
                "keyword": video["keyword"],
                "video_id": video["video_id"],
                "video_url": video["video_url"],
                "video_title": video["video_title"],
                "channel_title": video["channel_title"],
                "video_published_at": video["video_published_at"],
                "collected_at": video["collected_at"],
            }
            key = video_keyword_key(video_row)
            if key in seen_video_keyword_keys:
                continue
            seen_video_keyword_keys.add(key)
            new_video_rows.append(video_row)

        if new_video_rows:
            append_rows(args.videos_output, new_video_rows, video_fieldnames, args.csv_delimiter)
            total_videos_saved += len(new_video_rows)

        for video in tqdm(unique_videos.values(), desc=f"Comments: {keyword}"):
            if args.target_total_comments and total_comments_saved >= args.target_total_comments:
                break

            batch = []
            try:
                for row in iter_top_level_comments(
                    youtube=youtube,
                    video=video,
                    max_comments=args.max_comments_per_video,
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
                print(f"Skipped video {video['video_id']} because of API error: {error}")

    print(f"Done. Saved {total_videos_saved} new video rows to {args.videos_output}")
    print(f"Done. Saved {total_comments_saved} new comments to {args.comments_output}")


if __name__ == "__main__":
    main()
