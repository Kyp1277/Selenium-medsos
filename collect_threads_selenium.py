import argparse
import csv
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect Threads posts and comments using Selenium only."
    )

    # Ganti isi file ini jika ingin mengubah keyword pencarian.
    # Format file: satu keyword per baris, misalnya "Nadiem Chromebook".
    parser.add_argument(
        "--keywords-file",
        default="threads_keywords.txt",
        help="Text file containing one Threads search keyword per line.",
    )
    parser.add_argument(
        "--posts-output",
        default="data/raw/threads_posts.csv",
        help="CSV output path for collected Threads posts.",
    )
    parser.add_argument(
        "--comments-output",
        default="data/raw/threads_comments.csv",
        help="CSV output path for comments.",
    )

    # Jumlah data post yang ingin dikumpulkan.
    # Contoh: --target-total-posts 200 berarti berhenti setelah total post mencapai 200.
    parser.add_argument(
        "--target-total-posts",
        type=int,
        default=200,
        help="Stop after saving this many posts in total (existing + new).",
    )

    # Batas post per keyword supaya data tersebar dari beberapa keyword.
    # Contoh: --max-posts-per-keyword 50 berarti maksimal 50 post untuk tiap keyword.
    parser.add_argument(
        "--max-posts-per-keyword",
        type=int,
        default=50,
        help="Maximum posts collected per keyword.",
    )

    # Jumlah komentar yang ingin dikumpulkan dari semua post.
    # Contoh: --target-total-comments 200 berarti berhenti setelah total komentar mencapai 200.
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=200,
        help="Stop after saving this many comments in total (existing + new).",
    )

    # Batas komentar per post supaya tidak terlalu berat di satu postingan saja.
    # Contoh: --max-comments-per-post 50 berarti maksimal 50 komentar dari satu post.
    parser.add_argument(
        "--max-comments-per-post",
        type=int,
        default=50,
        help="Maximum comments collected per post.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter.",
    )
    parser.add_argument(
        "--published-after",
        default="2026-05-01T00:00:00Z",
        help="Only process existing posts created on or after this ISO date when the CSV contains dates.",
    )
    parser.add_argument(
        "--skip-comments",
        action="store_true",
        help="Only collect Threads posts; do not open each post for comments.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=True,
        help="Run Chrome in headless mode.",
    )
    parser.add_argument(
        "--no-headless",
        action="store_false",
        dest="headless",
        help="Run Chrome in headful (visible) mode.",
    )
    return parser.parse_args()


POST_FIELDNAMES = [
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


COMMENT_FIELDNAMES = [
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


def load_keywords(path):
    keyword_path = Path(path)
    if not keyword_path.exists():
        raise FileNotFoundError(f"Keyword file not found: {path}")

    with keyword_path.open("r", encoding="utf-8-sig") as file:
        return [
            line.strip()
            for line in file
            if line.strip() and not line.strip().startswith("#")
        ]


def parse_date_to_timestamp(date_str):
    if not date_str:
        return None
    date_str = str(date_str).strip()
    if date_str.isdigit():
        return int(date_str)

    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(date_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue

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

    if any(lead in text for lead in ["jakarta, cnn", "jakarta, detik", "kompas.com -", "kumparan -", "tempo.co -"]):
        return True

    return False


def setup_driver(headless=True):
    chrome_options = Options()
    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1280,1024")
    # Anti-bot detection options
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

    try:
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
    except Exception as e:
        print(f"Warning: Failed to setup Chrome via webdriver-manager: {e}")
        print("Attempting to fallback to system ChromeDriver default...")
        driver = webdriver.Chrome(options=chrome_options)

    # Mask webdriver identity
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {
            "source": "const newProto = navigator.__proto__; delete newProto.webdriver; navigator.__proto__ = newProto;"
        },
    )
    return driver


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


def append_rows(output_path, rows, fieldnames, delimiter):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    with path.open("a", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=delimiter)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def read_rows(path, delimiter):
    csv_path = Path(path)
    if not csv_path.exists():
        return []

    with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file, delimiter=delimiter))


def normalize_threads_url(url):
    if not url:
        return ""
    return url.split("?")[0].rstrip("/")


def post_id_from_url(url):
    clean_url = normalize_threads_url(url)
    if "/post/" not in clean_url:
        return ""
    return clean_url.split("/post/", 1)[1].split("/", 1)[0]


def clean_comment_text(lines, username):
    cleaned_lines = []
    skip_keywords = {"reply", "repost", "like", "share", "balas", "bagikan", "suka", "author", "·", "translate", "terjemahkan"}

    for line in lines:
        l_strip = line.strip()
        if not l_strip:
            continue
        l_lower = l_strip.lower()
        if l_lower == username.lower() or l_lower == f"@{username}".lower():
            continue
        if l_lower in skip_keywords:
            continue
        # Skip timestamps like "3h", "1d", "5m"
        if re.match(r"^\d+[shdwmyj]$", l_lower):
            continue
        # Skip metric counts like "12 likes", "3 replies"
        if re.match(r"^\d+\s+(suka|like|balasan|repl|repost|s)", l_lower):
            continue
        cleaned_lines.append(l_strip)

    return " ".join(cleaned_lines)


def extract_card_post(card, keyword, seen_post_ids):
    links = card.find_elements(By.TAG_NAME, "a")
    username = ""
    post_url = ""

    for link in links:
        href = normalize_threads_url(link.get_attribute("href"))
        if href and "/@" in href and not username:
            username = href.split("/@", 1)[1].split("/", 1)[0]
        if href and "/post/" in href:
            post_url = href

    post_id = post_id_from_url(post_url)
    if not post_id or post_id in seen_post_ids:
        return None

    inner_text = card.get_attribute("innerText") or ""
    lines = [line.strip() for line in inner_text.split("\n") if line.strip()]
    post_text = clean_comment_text(lines, username)

    return {
        "platform": "threads",
        "keyword": keyword,
        "post_id": post_id,
        "post_url": post_url,
        "post_text": post_text,
        "author_username": username,
        "author_name": "",
        "published_at": "",
        "like_count": "0",
        "reply_count": "0",
        "repost_count": "0",
        "quote_count": "0",
        "collected_at": datetime.now(timezone.utc).isoformat(),
    }


def dismiss_login_overlay(driver):
    driver.execute_script("""
        const dialog = document.querySelector('div[role="dialog"]');
        if (dialog) {
            const container = dialog.parentElement?.parentElement?.parentElement;
            if (container) container.remove();
        }
        document.body.style.overflow = 'auto';
        document.body.style.setProperty('overflow', 'auto', 'important');
        document.documentElement.style.overflow = 'auto';
        document.documentElement.style.setProperty('overflow', 'auto', 'important');
    """)


def collect_posts_for_keyword(driver, keyword, max_posts, seen_post_ids):
    search_url = f"https://www.threads.net/search?q={quote_plus(keyword)}&serp_type=default"
    print(f"Searching Threads for keyword: {keyword}")
    driver.get(search_url)
    time.sleep(5)
    dismiss_login_overlay(driver)

    rows = []
    body = driver.find_element(By.TAG_NAME, "body")
    stagnant_rounds = 0
    last_count = 0

    while len(rows) < max_posts and stagnant_rounds < 4:
        cards = driver.find_elements(By.CSS_SELECTOR, "div.xrvj5dj.xd0jker")
        for card in cards:
            row = extract_card_post(card, keyword, seen_post_ids)
            if not row:
                continue
            seen_post_ids.add(row["post_id"])
            rows.append(row)
            if len(rows) >= max_posts:
                break

        if len(rows) == last_count:
            stagnant_rounds += 1
        else:
            stagnant_rounds = 0
            last_count = len(rows)

        body.send_keys(Keys.PAGE_DOWN)
        time.sleep(2)

    print(f"Collected {len(rows)} posts for keyword: {keyword}")
    return rows


def scrape_comments(driver, url, parent_post_id, parent_post_url, keyword, max_comments, seen_comment_ids):
    print(f"Opening URL: {url}")
    driver.get(url)

    # Wait for page elements to load
    time.sleep(5)

    # Remove login overlay modal and enable scroll
    dismiss_login_overlay(driver)
    time.sleep(1)

    # Scroll down multiple times to load comments using PAGE_DOWN keys
    print("Scrolling to load comments...")
    try:
        body = driver.find_element(By.TAG_NAME, "body")
        for i in range(15):
            body.send_keys(Keys.PAGE_DOWN)
            time.sleep(1.5)
    except Exception as e:
        print(f"Warning: Failed to scroll via PAGE_DOWN keys: {e}")
        # Fallback to JS scroll
        for i in range(5):
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(2.5)

    # Find all comment cards
    cards = driver.find_elements(By.CSS_SELECTOR, "div.xrvj5dj.xd0jker")
    print(f"Found {len(cards)} card elements on page.")

    comments_found = []
    raw_parent_clean_id = str(parent_post_id).split("_")[0]

    for idx, card in enumerate(cards):
        try:
            # Extract username
            links = card.find_elements(By.TAG_NAME, "a")
            username = ""
            comment_url = ""

            for link in links:
                href = link.get_attribute("href")
                if href and "/@" in href:
                    parts = href.split("/@")
                    if len(parts) > 1:
                        username = parts[1].split("?")[0].split("/")[0]
                        break

            for link in links:
                href = link.get_attribute("href")
                if href and "/post/" in href:
                    comment_url = href
                    break

            if not username:
                continue

            # Extract comment id
            comment_id = ""
            if comment_url:
                parts = comment_url.split("/post/")
                if len(parts) > 1:
                    comment_id = parts[1].split("?")[0].split("/")[0]

            # Skip the main parent post itself
            if idx == 0 or comment_id == raw_parent_clean_id or comment_url == parent_post_url:
                continue

            if not comment_id:
                comment_id = f"sel_{parent_post_id}_{username}_{idx}"
                comment_url = f"https://www.threads.net/@{username}"

            if comment_id in seen_comment_ids:
                continue

            # Extract and clean comment text
            inner_text = card.get_attribute("innerText")
            lines = [l.strip() for l in inner_text.split("\n") if l.strip()]
            comment_text = clean_comment_text(lines, username)

            if not comment_text:
                continue

            comment_row = {
                "platform": "threads",
                "keyword": keyword,
                "parent_post_id": parent_post_id,
                "parent_post_url": parent_post_url,
                "comment_id": comment_id,
                "comment_url": comment_url,
                "comment_text": comment_text,
                "comment_author_username": username,
                "comment_author_name": "",
                "comment_published_at": "",
                "like_count": "0",
                "reply_count": "0",
                "repost_count": "0",
                "quote_count": "0",
                "collected_at": datetime.now(timezone.utc).isoformat(),
            }

            seen_comment_ids.add(comment_id)
            comments_found.append(comment_row)

            if len(comments_found) >= max_comments:
                break

        except Exception as e:
            print(f"Error parsing card {idx}: {e}")

    return comments_found


def main():
    args = parse_args()

    seen_post_ids = existing_values(args.posts_output, "post_id", args.csv_delimiter)
    seen_comment_ids = existing_values(args.comments_output, "comment_id", args.csv_delimiter)
    print(f"Loaded {len(seen_post_ids)} existing posts from {args.posts_output}")
    print(f"Loaded {len(seen_comment_ids)} existing comments from {args.comments_output}")

    driver = setup_driver(headless=args.headless)
    total_new_posts_saved = 0

    try:
        if len(seen_post_ids) < args.target_total_posts:
            keywords = load_keywords(args.keywords_file)
            remaining_posts = args.target_total_posts - len(seen_post_ids)

            for keyword in keywords:
                if remaining_posts <= 0:
                    break

                max_for_keyword = min(args.max_posts_per_keyword, remaining_posts)
                rows = collect_posts_for_keyword(driver, keyword, max_for_keyword, seen_post_ids)
                if rows:
                    append_rows(args.posts_output, rows, POST_FIELDNAMES, args.csv_delimiter)
                    total_new_posts_saved += len(rows)
                    remaining_posts -= len(rows)
                    time.sleep(2)

        print(f"Saved {total_new_posts_saved} new posts to {args.posts_output}")

        if args.skip_comments:
            return

        # Check if we are already at the target
        if len(seen_comment_ids) >= args.target_total_comments:
            print(f"Target total comments ({args.target_total_comments}) already met (currently {len(seen_comment_ids)}). Exiting.")
            return

        cutoff_timestamp = parse_date_to_timestamp(args.published_after)
        if cutoff_timestamp:
            print(f"Filtering posts: Only processing posts created on or after {args.published_after} when dates are available.")

        posts = []
        for row in read_rows(args.posts_output, args.csv_delimiter):
            post_timestamp = parse_date_to_timestamp(row.get("published_at"))
            if cutoff_timestamp and post_timestamp and post_timestamp < cutoff_timestamp:
                continue
            posts.append(row)

        if not posts:
            print("No matching posts found to scrape comments for.")
            return

        # Order posts to prioritize news sources
        news_posts = [p for p in posts if is_news_post(p)]
        other_posts = [p for p in posts if not is_news_post(p)]
        ordered_posts = news_posts + other_posts

        print(f"Found {len(ordered_posts)} posts to scrape comments for ({len(news_posts)} news, {len(other_posts)} other).")

        total_new_comments_saved = 0
        for post in ordered_posts:
            current_total = len(seen_comment_ids)
            if current_total >= args.target_total_comments:
                print(f"Reached target total comments ({args.target_total_comments}). Stopping.")
                break

            url = post.get("post_url")
            if not url:
                continue

            print(f"\n[{current_total}/{args.target_total_comments}] Processing post: {post['post_id']} (Keyword: {post['keyword']})")

            comments = scrape_comments(
                driver=driver,
                url=url,
                parent_post_id=post["post_id"],
                parent_post_url=url,
                keyword=post["keyword"],
                max_comments=args.max_comments_per_post,
                seen_comment_ids=seen_comment_ids,
            )

            if comments:
                append_rows(args.comments_output, comments, COMMENT_FIELDNAMES, args.csv_delimiter)
                total_new_comments_saved += len(comments)
                print(f"Successfully scraped and appended {len(comments)} comments for post {post['post_id']}.")
            else:
                print(f"No new comments found or failed to scrape for post {post['post_id']}.")

            # Brief sleep between posts
            time.sleep(3)

    finally:
        driver.quit()

    print(f"\nDone! Scraped and saved {total_new_comments_saved} new comments.")
    print(f"Total comments now in {args.comments_output}: {len(seen_comment_ids)}")


if __name__ == "__main__":
    main()
