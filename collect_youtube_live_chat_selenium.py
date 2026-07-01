import argparse
import csv
import hashlib
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from selenium import webdriver
from selenium.common.exceptions import InvalidSessionIdException, NoSuchWindowException, TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager


FIELDNAMES = [
    "platform",
    "source_type",
    "video_id",
    "video_url",
    "chat_id",
    "chat_text",
    "chat_author",
    "chat_published_at",
    "chat_timestamp",
    "collected_at",
]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect visible YouTube live chat or replay chat using Selenium."
    )
    parser.add_argument(
        "--urls-file",
        default="youtube_live_urls.txt",
        help="Text file containing one YouTube live/video URL per line.",
    )
    parser.add_argument(
        "--video-url",
        action="append",
        default=[],
        help="Optional YouTube live/video URL. Can be passed more than once.",
    )
    parser.add_argument(
        "--output",
        default="data/raw/youtube_live_chat_selenium.csv",
        help="CSV output path.",
    )
    parser.add_argument(
        "--target-total-chats",
        type=int,
        default=5000,
        help="Stop after this many total unique chat rows are in the output file.",
    )
    parser.add_argument(
        "--max-chats-per-video",
        type=int,
        default=5000,
        help="Maximum unique chats collected from each video/live URL.",
    )
    parser.add_argument(
        "--poll-seconds",
        type=int,
        default=600,
        help="Maximum seconds to watch/poll each live chat.",
    )
    parser.add_argument(
        "--scroll-passes",
        type=int,
        default=250,
        help="Maximum scroll/poll passes per URL.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter. Use ';' for Indonesian Excel compatibility.",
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
        help="Run Chrome in visible mode. Recommended when YouTube blocks headless.",
    )
    parser.add_argument(
        "--chrome-profile-dir",
        default="data/chrome_youtube_live_profile",
        help="Chrome profile directory for cookies/session reuse.",
    )
    return parser.parse_args()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def normalize_text(value):
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def load_urls(path, extra_urls):
    urls = []
    file_path = Path(path)
    if file_path.exists():
        urls.extend(
            line.strip()
            for line in file_path.read_text(encoding="utf-8-sig").splitlines()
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
        raise ValueError(f"No URLs found. Add links to {path} or pass --video-url.")
    return unique_urls


def video_id_from_url(url):
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if host in {"youtu.be", "www.youtu.be"}:
        return parsed.path.strip("/")
    if "youtube.com" in host:
        parts = [part for part in parsed.path.split("/") if part]
        if parsed.path == "/watch":
            return parse_qs(parsed.query).get("v", [""])[0]
        if parts and parts[0] in {"live", "shorts", "embed"} and len(parts) > 1:
            return parts[1]
    return ""


def setup_driver(headless=True, chrome_profile_dir=None):
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1366,1200")
    options.add_argument("--lang=id-ID")
    options.page_load_strategy = "eager"
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )

    if chrome_profile_dir:
        profile_path = Path(chrome_profile_dir)
        profile_path.mkdir(parents=True, exist_ok=True)
        options.add_argument(f"--user-data-dir={profile_path.resolve()}")

    try:
        driver = webdriver.Chrome(options=options)
    except WebDriverException:
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)

    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"},
        )
    except WebDriverException:
        pass

    return driver


def existing_chat_ids(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        if not reader.fieldnames or "chat_id" not in reader.fieldnames:
            return set()
        return {row["chat_id"] for row in reader if row.get("chat_id")}


def append_rows(output_path, rows, delimiter):
    if not rows:
        return

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    with path.open("a", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=FIELDNAMES,
            delimiter=delimiter,
            quoting=csv.QUOTE_ALL,
        )
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def safe_text(element, selectors):
    for selector in selectors:
        try:
            child = element.find_element(By.CSS_SELECTOR, selector)
            text = normalize_text(child.text)
            if text:
                return text
        except WebDriverException:
            continue
    return ""


def safe_attr(element, selectors, attr):
    for selector in selectors:
        try:
            child = element.find_element(By.CSS_SELECTOR, selector)
            value = normalize_text(child.get_attribute(attr))
            if value:
                return value
        except WebDriverException:
            continue
    return ""


def fallback_chat_id(video_id, author, text, timestamp):
    key = f"{video_id}|{author}|{text}|{timestamp}"
    return hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()


def parse_chat_item(element, metadata):
    text = safe_text(element, ["#message", "yt-formatted-string#message", ".message"])
    author = safe_text(element, ["#author-name", ".author-name"])
    timestamp = safe_text(element, ["#timestamp", ".timestamp"])
    published_at = safe_attr(element, ["#timestamp", ".timestamp"], "title")

    if not text:
        raw = normalize_text(element.text)
        if not raw:
            return None
        text = raw

    item_id = normalize_text(element.get_attribute("id"))
    chat_id = item_id or fallback_chat_id(
        metadata["video_id"],
        author,
        text,
        published_at or timestamp,
    )

    return {
        "platform": "youtube_live_chat",
        "source_type": metadata["source_type"],
        "video_id": metadata["video_id"],
        "video_url": metadata["video_url"],
        "chat_id": chat_id,
        "chat_text": text,
        "chat_author": author,
        "chat_published_at": published_at,
        "chat_timestamp": timestamp,
        "collected_at": iso_now(),
    }


def switch_to_chat_frame(driver):
    driver.switch_to.default_content()

    frame_selectors = [
        "iframe#chatframe",
        "iframe[src*='live_chat']",
        "iframe[src*='live_chat_replay']",
    ]
    for selector in frame_selectors:
        frames = driver.find_elements(By.CSS_SELECTOR, selector)
        for frame in frames:
            try:
                driver.switch_to.frame(frame)
                if driver.find_elements(By.CSS_SELECTOR, "yt-live-chat-app, yt-live-chat-item-list-renderer"):
                    return True
                driver.switch_to.default_content()
            except WebDriverException:
                driver.switch_to.default_content()

    return False


def open_popout_chat(driver):
    candidates = driver.find_elements(By.CSS_SELECTOR, "a[href*='live_chat'], a[href*='live_chat_replay']")
    for link in candidates:
        href = normalize_text(link.get_attribute("href"))
        if href:
            driver.get(href)
            return True
    return False


def find_chat_items(driver):
    selectors = [
        "yt-live-chat-text-message-renderer",
        "yt-live-chat-paid-message-renderer",
        "yt-live-chat-membership-item-renderer",
        "yt-live-chat-viewer-engagement-message-renderer",
    ]
    items = []
    for selector in selectors:
        try:
            items.extend(driver.find_elements(By.CSS_SELECTOR, selector))
        except (InvalidSessionIdException, NoSuchWindowException):
            raise
        except WebDriverException:
            continue
    return items


def scroll_chat(driver):
    driver.execute_script(
        """
        const candidates = [
          document.querySelector('#item-scroller'),
          document.querySelector('#items'),
          document.querySelector('yt-live-chat-item-list-renderer')
        ].filter(Boolean);
        const target = candidates[0] || document.scrollingElement || document.documentElement;
        target.scrollTop = target.scrollHeight;
        """
    )


def collect_chat_from_url(driver, url, args, global_seen):
    video_id = video_id_from_url(url)
    metadata = {
        "source_type": "live_or_replay",
        "video_id": video_id,
        "video_url": url,
    }

    driver.get(url)
    time.sleep(4)

    in_frame = switch_to_chat_frame(driver)
    if not in_frame:
        if open_popout_chat(driver):
            time.sleep(4)
        else:
            print(f"Warning: live chat frame/link not found for {url}", flush=True)

    try:
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located(
                (
                    By.CSS_SELECTOR,
                    "yt-live-chat-text-message-renderer, "
                    "yt-live-chat-paid-message-renderer, "
                    "yt-live-chat-item-list-renderer",
                )
            )
        )
    except TimeoutException:
        print(f"Warning: live chat did not load or is unavailable for {url}", flush=True)

    rows = []
    local_seen = set()
    start_time = time.time()
    stagnant_passes = 0
    last_count = 0

    for pass_index in range(args.scroll_passes):
        if len(rows) >= args.max_chats_per_video:
            break
        if time.time() - start_time > args.poll_seconds:
            break

        try:
            items = find_chat_items(driver)
        except (InvalidSessionIdException, NoSuchWindowException):
            print(
                "Chrome window was closed while collecting live chat. "
                "Keep the Chrome window open until the script finishes.",
                flush=True,
            )
            break

        for item in items:
            if len(rows) >= args.max_chats_per_video:
                break
            try:
                row = parse_chat_item(item, metadata)
            except (InvalidSessionIdException, NoSuchWindowException):
                print(
                    "Chrome window was closed while reading a chat item. "
                    "Saving rows collected so far.",
                    flush=True,
                )
                return rows
            except WebDriverException:
                continue
            if not row:
                continue
            if row["chat_id"] in local_seen or row["chat_id"] in global_seen:
                continue
            local_seen.add(row["chat_id"])
            global_seen.add(row["chat_id"])
            rows.append(row)

        if len(rows) == last_count:
            stagnant_passes += 1
        else:
            stagnant_passes = 0
            last_count = len(rows)
            print(f"Collected {len(rows)} live chat rows from this URL...", flush=True)

        if stagnant_passes >= 25 and rows:
            break

        try:
            scroll_chat(driver)
        except (InvalidSessionIdException, NoSuchWindowException):
            print("Chrome window was closed while scrolling. Saving rows collected so far.", flush=True)
            break
        except WebDriverException:
            pass
        time.sleep(1.5)

    return rows


def main():
    args = parse_args()
    urls = load_urls(args.urls_file, args.video_url)
    seen_chat_ids = existing_chat_ids(args.output, args.csv_delimiter)

    if args.target_total_chats and len(seen_chat_ids) >= args.target_total_chats:
        print(f"Target total chats ({args.target_total_chats}) already met. Exiting.", flush=True)
        return

    driver = setup_driver(args.headless, args.chrome_profile_dir)
    total_saved = 0

    try:
        for url in urls:
            if args.target_total_chats and len(seen_chat_ids) >= args.target_total_chats:
                break

            print(f"Opening live chat/replay: {url}", flush=True)
            rows = collect_chat_from_url(driver, url, args, seen_chat_ids)

            if args.target_total_chats:
                remaining = args.target_total_chats - (len(seen_chat_ids) - len(rows))
                rows = rows[:max(0, remaining)]

            append_rows(args.output, rows, args.csv_delimiter)
            total_saved += len(rows)
            print(f"Saved {len(rows)} rows from this URL. New this run: {total_saved}", flush=True)
    finally:
        try:
            driver.quit()
        except WebDriverException:
            pass

    print(f"Done. Saved {total_saved} new live chat rows to {args.output}", flush=True)


if __name__ == "__main__":
    main()
