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
        description="Scrape TikTok comments using Selenium."
    )
    parser.add_argument(
        "--keywords-file",
        default="tiktok_keywords.txt",
        help="Text file containing one TikTok search keyword per line.",
    )
    parser.add_argument(
        "--urls-file",
        default="tiktok_urls.txt",
        help="Optional text file with manual TikTok video URLs. Format: keyword;url",
    )
    parser.add_argument(
        "--output",
        default="data/raw/tiktok_comments.csv",
        help="CSV output path for comments.",
    )
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=250,
        help="Stop after saving this many comments in total (existing + new).",
    )
    parser.add_argument(
        "--max-comments-per-video",
        type=int,
        default=50,
        help="Maximum comments collected per video.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter.",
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


def load_keywords(path):
    keyword_path = Path(path)
    if not keyword_path.exists():
        return []
    return [
        line.strip()
        for line in keyword_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def read_video_urls_file(path):
    urls_path = Path(path)
    if not urls_path.exists():
        return []

    records = []
    for line in urls_path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ";" in stripped:
            keyword, url = [part.strip() for part in stripped.split(";", 1)]
        else:
            keyword, url = "manual TikTok URL", stripped
        if "tiktok.com/@" in url and "/video/" in url:
            records.append((keyword or "manual TikTok URL", url.split("?")[0]))
    return records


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
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, Gecko) Chrome/120.0.0.0 Safari/537.36")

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


def harvest_tiktok_urls(driver, keywords, fallback_urls):
    tiktok_urls = []
    queries = [(keyword, f'site:tiktok.com "{keyword}"') for keyword in keywords]

    print("Attempting to harvest TikTok URLs from Google Search...")
    for keyword, query in queries:
        try:
            url = f"https://www.google.com/search?q={quote_plus(query)}"
            driver.get(url)
            time.sleep(3)

            links = driver.find_elements(By.TAG_NAME, "a")
            for link in links:
                href = link.get_attribute("href")
                if href and "tiktok.com/@" in href and "/video/" in href:
                    clean_url = href.split("?")[0]
                    record = (keyword, clean_url)
                    if record not in tiktok_urls:
                        tiktok_urls.append(record)
        except Exception as e:
            print(f"Warning: Failed to fetch query '{query}': {e}")

    if not tiktok_urls:
        print("Google Search returned 0 results or was blocked by CAPTCHA. Using URLs from tiktok_urls.txt...")
        return fallback_urls

    print(f"Successfully harvested {len(tiktok_urls)} unique TikTok video URLs from Google.")
    return tiktok_urls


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


def clean_comment_text(text):
    if not text:
        return ""
    # Remove carriage returns and newlines
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def scrape_tiktok_comments(driver, url, keyword, max_comments, seen_comment_ids):
    print(f"Opening TikTok video: {url}")
    driver.get(url)

    # Wait for page to load
    time.sleep(6)

    driver.save_screenshot("tiktok_video_debug.png")
    print("Saved debug screenshot to tiktok_video_debug.png")

    # Dismiss login overlay/modal using JS injection
    driver.execute_script("""
        // Find and remove any overlay containers or modals that block the screen
        const overlays = document.querySelectorAll('div[class*="DivLoginContainer"], div[class*="DivLoginModal"], div[class*="ModalContainer"], div[role="dialog"]');
        overlays.forEach(el => {
            let parent = el;
            // Go up to find portal or root level parent if possible
            for (let i = 0; i < 3; i++) {
                if (parent.parentElement && parent.parentElement !== document.body) {
                    parent = parent.parentElement;
                }
            }
            parent.remove();
        });

        // Remove close buttons if any
        const closeBtns = document.querySelectorAll('[data-e2e="close-icon"], div[class*="ButtonClose"]');
        closeBtns.forEach(btn => btn.click());

        // Enable scroll
        document.body.style.overflow = 'auto';
        document.body.style.setProperty('overflow', 'auto', 'important');
        document.documentElement.style.overflow = 'auto';
        document.documentElement.style.setProperty('overflow', 'auto', 'important');

        // Try to click comment icon
        let commentIcon = document.querySelector('[data-e2e="comment-icon"], [class*="CommentIcon"]');
        if (commentIcon) {
            commentIcon.click();
        }

        // Try to click Comments tab by text
        let elements = document.querySelectorAll('div, span, p, h2');
        for (let el of elements) {
            let text = el.innerText ? el.innerText.trim() : '';
            if (text === 'Comments' || text === 'Komentar') {
                el.click();
                break;
            }
        }
    """)
    time.sleep(2)
    driver.save_screenshot("tiktok_comments_active.png")
    print("Saved active comments screenshot to tiktok_comments_active.png")

    print("Scrolling comments section...")
    # Scroll the comment container inside the panel
    for i in range(12):
        driver.execute_script("""
            let list = document.querySelector('[data-e2e="comment-list"]');
            if (list) {
                list.scrollTop = list.scrollHeight;
            } else {
                let item = document.querySelector('[data-e2e="comment-item"]');
                if (item) {
                    let parent = item.parentElement;
                    while (parent && parent !== document.body) {
                        if (parent.scrollHeight > parent.clientHeight) {
                            parent.scrollTop = parent.scrollHeight;
                            break;
                        }
                        parent = parent.parentElement;
                    }
                } else {
                    // Fallback to scrolling main page
                    window.scrollTo(0, document.body.scrollHeight);
                }
            }
        """)
        time.sleep(2.0)

    # Extract comment elements
    # Try multiple selectors for comment container elements
    comment_elements = []
    comment_selectors = [
        '[data-e2e="comment-item"]',
        'div[class*="CommentItem"]',
        'div[class*="CommentItemContainer"]',
        'div[class*="DivCommentItemContainer"]',
        'div[class*="CommentContainer"]',
        'div[class*="DivCommentListContainer"] > div'
    ]
    for sel in comment_selectors:
        comment_elements = driver.find_elements(By.CSS_SELECTOR, sel)
        if comment_elements and len(comment_elements) > 2:
            print(f"Successfully found comments using selector: {sel}")
            break

    print(f"Found {len(comment_elements)} comment elements on page.")

    comments_found = []

    for idx, el in enumerate(comment_elements):
        try:
            # Extract username and display name
            username_elem = None
            username_selectors = [
                '[data-e2e="comment-username"]',
                'a[href*="/@"]',
                'span[class*="SpanUsername"]',
                'h4[class*="H4Link"]',
                'span[class*="CommentUsername"]'
            ]
            for u_sel in username_selectors:
                try:
                    username_elem = el.find_element(By.CSS_SELECTOR, u_sel)
                    if username_elem:
                        break
                except:
                    pass

            username = ""
            display_name = ""
            if username_elem:
                display_name = username_elem.text.strip()
                href = username_elem.get_attribute("href")
                if not href:
                    try:
                        link_elem = username_elem.find_element(By.CSS_SELECTOR, 'a[href*="/@"]')
                        if link_elem:
                            href = link_elem.get_attribute("href")
                    except:
                        pass

                if href and "/@" in href:
                    username = href.split("/@")[1].split("?")[0].split("/")[0]
                elif display_name:
                    username = display_name.replace("@", "")

            if not username:
                continue

            # Extract comment text
            comment_text = ""
            text_selectors = [
                '[data-e2e="comment-level-1"]',
                '[data-e2e="comment-level-1-text"]',
                'p[class*="PCommentText"]',
                'p[class*="CommentText"]',
                'p[class*="CommentLevel1"]',
                'span[class*="SpanCommentText"]',
                'p'
            ]
            for t_sel in text_selectors:
                try:
                    text_elem = el.find_element(By.CSS_SELECTOR, t_sel)
                    if text_elem and text_elem.text.strip():
                        candidate_text = clean_comment_text(text_elem.text)
                        # Ensure we didn't accidentally scrape the display name or username
                        if candidate_text and candidate_text != display_name and candidate_text.replace("@", "") != username:
                            comment_text = candidate_text
                            break
                except:
                    pass

            if not comment_text:
                continue

            # Extract like count
            like_count = "0"
            like_selectors = [
                '[data-e2e="comment-like-count"]',
                'span[class*="LikeCount"]',
                'div[class*="LikeContainer"]',
                'span[class*="CommentLikeCount"]'
            ]
            for l_sel in like_selectors:
                try:
                    like_elem = el.find_element(By.CSS_SELECTOR, l_sel)
                    if like_elem and like_elem.text.strip():
                        like_count = like_elem.text.strip()
                        break
                except:
                    pass

            # Create a unique comment id based on video_id and username/index
            video_id = url.split("/video/")[1].split("?")[0]
            comment_id = f"tt_{video_id}_{username}_{idx}"

            if comment_id in seen_comment_ids:
                continue

            comment_row = {
                "platform": "tiktok",
                "keyword": keyword,
                "video_url": url,
                "comment_id": comment_id,
                "comment_text": comment_text,
                "comment_author_username": username,
                "comment_author_name": display_name,
                "comment_published_at": "",
                "like_count": like_count,
                "reply_count": "0",
                "collected_at": datetime.now(timezone.utc).isoformat(),
            }

            seen_comment_ids.add(comment_id)
            comments_found.append(comment_row)

            if len(comments_found) >= max_comments:
                break

        except Exception as e:
            print(f"Error parsing comment element {idx}: {e}")

    return comments_found


def main():
    args = parse_args()

    comment_fieldnames = [
        "platform",
        "keyword",
        "video_url",
        "comment_id",
        "comment_text",
        "comment_author_username",
        "comment_author_name",
        "comment_published_at",
        "like_count",
        "reply_count",
        "collected_at",
    ]

    seen_comment_ids = existing_values(args.output, "comment_id", args.csv_delimiter)
    print(f"Loaded {len(seen_comment_ids)} existing comments from {args.output}")

    if len(seen_comment_ids) >= args.target_total_comments:
        print(f"Target total comments ({args.target_total_comments}) already met. Exiting.")
        return

    driver = setup_driver(headless=args.headless)

    try:
        keywords = load_keywords(args.keywords_file)
        fallback_urls = read_video_urls_file(args.urls_file)
        video_records = harvest_tiktok_urls(driver, keywords, fallback_urls)

        total_new_saved = 0

        for keyword, url in video_records:
            current_total = len(seen_comment_ids)
            if current_total >= args.target_total_comments:
                print(f"Reached target total comments ({args.target_total_comments}). Stopping.")
                break

            comments = scrape_tiktok_comments(
                driver=driver,
                url=url,
                keyword=keyword,
                max_comments=args.max_comments_per_video,
                seen_comment_ids=seen_comment_ids,
            )

            if comments:
                append_rows(args.output, comments, comment_fieldnames, args.csv_delimiter)
                total_new_saved += len(comments)
                print(f"Successfully scraped and saved {len(comments)} comments from video {url}.")
            else:
                print(f"No new comments found or failed to scrape for video {url}.")

            time.sleep(5)

    finally:
        driver.quit()

    print(f"\nDone! Scraped and saved {total_new_saved} new comments.")
    print(f"Total TikTok comments in {args.output}: {len(seen_comment_ids)}")


if __name__ == "__main__":
    main()
