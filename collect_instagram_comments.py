import argparse
import base64
import csv
import hashlib
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager

from social_auto_login import auto_login_instagram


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


def contains_emoji(text):
    return bool(EMOJI_RE.search(text))


COMMENT_FIELDNAMES = [
    "platform",
    "keyword",
    "post_url",
    "comment_id",
    "comment_text",
    "comment_author_username",
    "comment_author_name",
    "comment_published_at",
    "like_count",
    "reply_count",
    "collected_at",
]

PROFILE_SEED_PREFIX = "__profile_seed__:"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Scrape public Instagram comments using Selenium."
    )
    parser.add_argument(
        "--output",
        default="data/raw/instagram_comments.csv",
        help="CSV output path for Instagram comments.",
    )
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=280,
        help="Stop after saving this many comments in total (existing + new).",
    )
    parser.add_argument(
        "--max-comments-per-post",
        type=int,
        default=50,
        help="Maximum comments collected per Instagram post/reel.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="CSV delimiter.",
    )
    parser.add_argument(
        "--published-after",
        default="2026-01-01T00:00:00Z",
        help="Prefer posts published on or after this ISO date when timestamps are visible.",
    )
    parser.add_argument(
        "--post-url",
        action="append",
        default=[],
        help="Instagram post/reel URL to scrape directly. Can be passed multiple times.",
    )
    parser.add_argument(
        "--urls-file",
        default="instagram_urls.txt",
        help="Optional text file with one Instagram post/reel URL per line.",
    )
    parser.add_argument(
        "--keywords-file",
        default="instagram_keywords.txt",
        help="Text file containing one Instagram search keyword per line.",
    )
    parser.add_argument(
        "--profiles-file",
        default="instagram_profiles.txt",
        help="Optional fallback profile seeds. Format: keyword;https://www.instagram.com/profile/",
    )
    parser.add_argument(
        "--fallback-posts-per-profile",
        type=int,
        default=30,
        help="Maximum fallback posts/reels to discover from each news profile.",
    )
    parser.add_argument(
        "--fallback-profile-scrolls",
        type=int,
        default=12,
        help="Maximum scroll rounds when discovering fallback posts from a profile.",
    )
    parser.add_argument(
        "--max-search-rounds",
        type=int,
        default=15,
        help="How many Google/Yahoo query rounds to run when more Instagram comments are needed.",
    )
    parser.add_argument(
        "--comment-scroll-rounds",
        type=int,
        default=20,
        help="How many scroll/click rounds to use inside each Instagram post/reel.",
    )
    parser.add_argument(
        "--user-data-dir",
        default="data/chrome_instagram_profile",
        help="Chrome user data directory for a reusable Instagram login session.",
    )
    parser.add_argument(
        "--profile-directory",
        default="",
        help="Optional Chrome profile directory name, for example 'Default'.",
    )
    parser.add_argument(
        "--login-wait",
        type=int,
        default=0,
        help="Seconds to wait after opening Instagram so you can log in manually.",
    )
    parser.add_argument(
        "--allow-public-scrape",
        action="store_true",
        help="Continue scraping even when no Instagram login session is detected.",
    )
    parser.add_argument(
        "--use-instagram-search",
        action="store_true",
        help="Use Instagram's internal search/hashtag fallback rather than Google/Yahoo search engines.",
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
    parser.add_argument(
        "--captcha-wait",
        type=int,
        default=120,
        help="Seconds to wait on search CAPTCHA pages so you can solve them manually.",
    )
    return parser.parse_args()


def setup_driver(headless=True, user_data_dir="", profile_directory=""):
    chrome_options = Options()
    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1280,1024")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)
    if user_data_dir:
        profile_path = Path(user_data_dir).resolve()
        profile_path.mkdir(parents=True, exist_ok=True)
        chrome_options.add_argument(f"--user-data-dir={profile_path}")
    if profile_directory:
        chrome_options.add_argument(f"--profile-directory={profile_directory}")
    chrome_options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )

    if os.environ.get("SKIP_WEBDRIVER_MANAGER") == "1":
        driver = webdriver.Chrome(options=chrome_options)
    else:
        try:
            service = Service(ChromeDriverManager().install())
            driver = webdriver.Chrome(service=service, options=chrome_options)
        except Exception as e:
            print(f"Warning: Failed to setup Chrome via webdriver-manager: {e}")
            print("Attempting to fallback to system ChromeDriver default...")
            driver = webdriver.Chrome(options=chrome_options)

    driver.set_page_load_timeout(35)
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {
            "source": (
                "const newProto = navigator.__proto__;"
                "delete newProto.webdriver;"
                "navigator.__proto__ = newProto;"
            )
        },
    )
    return driver


def safe_get(driver, url, label="page"):
    try:
        driver.get(url)
        return True
    except TimeoutException:
        print(f"Warning: Timed out loading {label}: {url}")
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass
        return False


def parse_date_to_timestamp(date_str):
    if not date_str:
        return None
    value = str(date_str).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except ValueError:
        return None


def clean_text(text):
    if not text:
        return ""
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def decode_bing_redirect(value):
    if not value:
        return ""
    if value.startswith("a1"):
        value = value[2:]
    try:
        padding = "=" * (-len(value) % 4)
        return base64.urlsafe_b64decode(value + padding).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def normalize_instagram_url(url):
    if not url:
        return ""

    url = unquote(url).strip()
    if url.startswith("/"):
        url = "https://www.instagram.com" + url

    parsed = urlparse(url)
    query = parse_qs(parsed.query)

    redirect_candidates = []
    for key in ("q", "url", "u", "uddg", "RU"):
        redirect_candidates.extend(query.get(key, []))

    for candidate in redirect_candidates:
        decoded_candidate = unquote(candidate)
        if "instagram.com" in decoded_candidate:
            direct = normalize_instagram_url(decoded_candidate)
            if direct:
                return direct

        bing_decoded = decode_bing_redirect(decoded_candidate)
        if "instagram.com" in bing_decoded:
            direct = normalize_instagram_url(bing_decoded)
            if direct:
                return direct

    parsed = urlparse(url)
    if "instagram.com" not in parsed.netloc:
        return ""

    path = parsed.path.rstrip("/")
    match = re.search(r"/(p|reel|tv)/([^/?#]+)", path)
    if not match:
        return ""

    return f"https://www.instagram.com/{match.group(1)}/{match.group(2)}/"


def extract_instagram_urls_from_text(text):
    if not text:
        return []

    candidates = set()
    decoded = unquote(text)
    patterns = [
        r"https?://(?:www\.)?instagram\.com/(?:p|reel|tv)/[A-Za-z0-9_-]+/?",
        r"(?:www\.)?instagram\.com/(?:p|reel|tv)/[A-Za-z0-9_-]+/?",
    ]
    for pattern in patterns:
        for match in re.findall(pattern, decoded):
            url = match
            if not url.startswith("http"):
                url = f"https://{url}"
            normalized = normalize_instagram_url(url)
            if normalized:
                candidates.add(normalized)
    return sorted(candidates)


def shortcode_from_url(url):
    match = re.search(r"/(?:p|reel|tv)/([^/?#]+)/?", url)
    if match:
        return match.group(1)
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def load_keywords(path):
    keyword_path = Path(path)
    if not keyword_path.exists():
        return []
    return [
        line.strip()
        for line in keyword_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def is_search_blocked(page_text):
    lowered = page_text.lower()
    blocked_markers = [
        "captcha",
        "unusual traffic",
        "our systems have detected",
        "verify you are human",
        "checking your browser",
    ]
    return any(marker in lowered for marker in blocked_markers)


def wait_for_search_captcha(driver, provider_name, seconds):
    if seconds <= 0:
        return False
    print(f"{provider_name} CAPTCHA/anti-bot detected. Please solve it within {seconds} seconds...")
    end_at = time.time() + seconds
    last_notice = 0
    while time.time() < end_at:
        try:
            page_text = driver.find_element(By.TAG_NAME, "body").text
            if not is_search_blocked(page_text):
                print(f"{provider_name} CAPTCHA appears solved. Continuing search harvest...")
                return True
        except Exception:
            pass
        remaining = int(end_at - time.time())
        if remaining // 15 != last_notice // 15:
            print(f"Still waiting for {provider_name} CAPTCHA... {remaining}s remaining")
            last_notice = remaining
        time.sleep(2)
    return False


def fallback_instagram_urls(path):
    profiles_path = Path(path)
    if not profiles_path.exists():
        return []

    records = []
    for line in profiles_path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ";" in stripped:
            keyword, url = [part.strip() for part in stripped.split(";", 1)]
        else:
            keyword, url = "manual Instagram profile", stripped
        parsed = urlparse(url)
        if "instagram.com" in parsed.netloc.lower():
            clean_url = f"https://www.instagram.com{parsed.path.rstrip('/')}/"
            records.append((keyword or "manual Instagram profile", clean_url))
    return records


def instagram_search_queries(keywords, search_round=0):
    patterns = [
        ['site:instagram.com/p "{keyword}"', 'site:instagram.com/reel "{keyword}"'],
        ['"instagram.com/p/" "{keyword}"', '"instagram.com/reel/" "{keyword}"'],
        ['site:instagram.com "{keyword}"'],
    ]
    selected = patterns[min(search_round, len(patterns) - 1)]
    return [
        (keyword, pattern.format(keyword=keyword))
        for keyword in keywords
        for pattern in selected
    ]


def harvest_instagram_urls(driver, keywords, profiles_file, captcha_wait=120, search_round=0):
    queries = instagram_search_queries(keywords, search_round)
    records = []
    seen_urls = set()

    providers = [
        ("Google", "https://www.google.com/search?q={query}"),
        ("Yahoo", "https://search.yahoo.com/search?p={query}"),
    ]

    print(f"Attempting to harvest Instagram post URLs from search engines (round {search_round + 1})...")
    for provider_name, template in providers:
        provider_found_before = len(records)
        print(f"Trying {provider_name} Search...")
        for keyword, query in queries:
            try:
                search_url = template.format(query=quote_plus(query))
                safe_get(driver, search_url, f"{provider_name} search")
                time.sleep(3)

                page_text = driver.find_element(By.TAG_NAME, "body").text
                if is_search_blocked(page_text):
                    solved = wait_for_search_captcha(driver, provider_name, captcha_wait)
                    if not solved:
                        print(f"{provider_name} still appears blocked. Moving to next provider.")
                        break

                for link in driver.find_elements(By.TAG_NAME, "a"):
                    href = normalize_instagram_url(link.get_attribute("href"))
                    if not href or href in seen_urls:
                        continue
                    seen_urls.add(href)
                    records.append((keyword, href))

                for href in extract_instagram_urls_from_text(driver.page_source):
                    if href in seen_urls:
                        continue
                    seen_urls.add(href)
                    records.append((keyword, href))
            except Exception as e:
                print(f"Warning: Failed to fetch {provider_name} query '{query}': {e}")

        found_now = len(records) - provider_found_before
        if found_now:
            print(f"{provider_name} yielded {found_now} Instagram URLs.")

    if records:
        print(f"Successfully harvested {len(records)} unique Instagram URLs from search engines.")
        return records

    print("Search engines returned no usable Instagram post URLs. Using fallback profile seeds.")
    return fallback_instagram_urls(profiles_file)


def harvest_instagram_urls_from_instagram_search(driver, keywords, max_urls=80, search_round=0):
    records = []
    seen = set()
    print("Attempting to harvest Instagram URLs directly from Instagram Search...")

    # Go to Instagram main page
    safe_get(driver, "https://www.instagram.com/", "Instagram main page")
    time.sleep(5)

    from social_auto_login import _first

    for keyword in keywords:
        try:
            # Click the search menu item in the left sidebar
            search_button = _first(driver, [
                "svg[aria-label='Search']",
                "svg[aria-label='Cari']",
                "a[href='/search/']",
                "div[role='button'] svg[aria-label='Search']"
            ])
            if search_button:
                try:
                    search_button.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", search_button)
                time.sleep(2)

            # Find the search input
            search_input = _first(driver, [
                "input[aria-label='Search input']",
                "input[placeholder='Search']",
                "input[placeholder='Cari']"
            ])
            if not search_input:
                # Fallback to explore page search
                safe_get(driver, "https://www.instagram.com/explore/", "Instagram explore page")
                time.sleep(4)
                search_input = _first(driver, [
                    "input[aria-label='Search input']",
                    "input[placeholder='Search']",
                    "input[placeholder='Cari']"
                ])

            if search_input:
                try:
                    search_input.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", search_input)
                time.sleep(0.5)
                search_input.send_keys(Keys.CONTROL, "a")
                search_input.send_keys(keyword)
                search_input.send_keys(Keys.ENTER)
                time.sleep(4)

                # Extract links from search result panel
                links = driver.find_elements(By.TAG_NAME, "a")
                for link in links:
                    href = normalize_instagram_url(link.get_attribute("href"))
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword, href))
                        if len(records) >= max_urls:
                            return records
        except Exception as e:
            print(f"Warning: Instagram direct search failed for keyword '{keyword}': {e}")

    # If direct search failed or returned nothing, try hashtag fallback
    if not records:
        print("Instagram direct search returned 0 results. Trying Hashtag search fallback...")
        for keyword in keywords:
            hashtag = re.sub(r"\s+", "", keyword.strip("#")).lower()
            if not hashtag:
                continue
            try:
                safe_get(driver, f"https://www.instagram.com/explore/tags/{hashtag}/", f"Hashtag {hashtag} search")
                time.sleep(6)
                
                # Scroll down to load more posts, scroll deeper on later search rounds
                scrolls = 4 + (search_round * 4)
                for _ in range(scrolls):
                    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                    time.sleep(1.5)
                    
                links = driver.find_elements(By.TAG_NAME, "a")
                for link in links:
                    href = normalize_instagram_url(link.get_attribute("href"))
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword, href))
                        if len(records) >= max_urls:
                            return records
            except Exception as e:
                print(f"Warning: Hashtag tag search failed for '{hashtag}': {e}")

    return records


def existing_values(output_path, fieldname, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        return {row[fieldname] for row in reader if row.get(fieldname)}


def normalize_comment_for_dedupe(text):
    text = clean_text(text).lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def instagram_comment_content_key(row):
    post_url = normalize_instagram_url(row.get("post_url", "")) or clean_text(row.get("post_url", ""))
    comment_text = normalize_comment_for_dedupe(row.get("comment_text", ""))
    if not post_url or not comment_text:
        return ""
    return f"{post_url}|{comment_text}"


def existing_comment_content_keys(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()

    keys = set()
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        for row in reader:
            key = instagram_comment_content_key(row)
            if key:
                keys.add(key)
    return keys


def append_rows(output_path, rows, fieldnames, delimiter):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    with path.open("a", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=delimiter)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def read_post_urls_file(file_path):
    path = Path(file_path)
    if not path.exists():
        return []

    records = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ";" in stripped:
            keyword, url = [part.strip() for part in stripped.split(";", 1)]
        else:
            keyword, url = "manual Instagram URL", stripped
        normalized = normalize_instagram_url(url)
        if normalized:
            records.append((keyword or "manual Instagram URL", normalized))
    return records


def remove_instagram_login_wall(driver):
    driver.execute_script(
        """
        const looksLikeLoginWall = (el) => {
            const text = (el.innerText || '').toLowerCase();
            return (
                text.includes('log in') ||
                text.includes('sign up') ||
                text.includes('masuk') ||
                text.includes('daftar') ||
                text.includes('lanjutkan sebagai') ||
                text.includes('continue as')
            );
        };

        const removeWithParents = (el) => {
            if (!el) return;
            if (!looksLikeLoginWall(el)) return;
            let target = el;
            for (let i = 0; i < 4; i++) {
                if (
                    target.parentElement &&
                    target.parentElement !== document.body &&
                    target.parentElement.children.length <= 2 &&
                    looksLikeLoginWall(target.parentElement)
                ) {
                    target = target.parentElement;
                }
            }
            target.remove();
        };

        document
            .querySelectorAll('div[role="dialog"], div[aria-modal="true"], div[class*="RnEpo"]')
            .forEach(removeWithParents);

        document.querySelectorAll('body > div').forEach(el => {
            const style = window.getComputedStyle(el);
            if (style.position === 'fixed' && looksLikeLoginWall(el)) {
                el.remove();
            }
        });

        document.querySelectorAll('button, div[role="button"]').forEach(el => {
            const text = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
            if (
                text === 'not now' ||
                text === 'nanti saja' ||
                text === 'close' ||
                text === 'tutup' ||
                text === '×'
            ) {
                try { el.click(); } catch (err) {}
            }
        });

        for (const node of [document.body, document.documentElement]) {
            node.style.overflow = 'auto';
            node.style.setProperty('overflow', 'auto', 'important');
            node.style.position = 'static';
            node.style.setProperty('position', 'static', 'important');
        }
        """
    )


def is_probably_logged_in(driver):
    try:
        state = driver.execute_script(
            """
            const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
            const labels = Array.from(document.querySelectorAll('svg[aria-label], [aria-label]'))
                .map(el => (el.getAttribute('aria-label') || '').toLowerCase());
            const links = Array.from(document.querySelectorAll('a[href]'))
                .map(el => {
                    try { return new URL(el.href, location.href).pathname; }
                    catch (err) { return el.getAttribute('href') || ''; }
                });
            return {
                currentUrl: location.href,
                bodyText: clean(document.body ? document.body.innerText : '').toLowerCase(),
                hasLoginForm: Boolean(
                    document.querySelector('input[name="username"], input[name="password"], input[type="password"]')
                ),
                hasLoggedInNav: Boolean(
                    links.some(path => ['/', '/explore/', '/reels/', '/direct/inbox/'].includes(path)) ||
                    links.some(path => path.startsWith('/direct/') || path.startsWith('/accounts/edit/')) ||
                    labels.some(label =>
                        ['home', 'beranda', 'search', 'cari', 'explore', 'jelajahi', 'reels', 'profile', 'profil']
                            .some(marker => label.includes(marker))
                    )
                )
            };
            """
        )
    except Exception:
        return False

    current_url = str(state.get("currentUrl") or "").lower()
    body_text = str(state.get("bodyText") or "").lower()
    if state.get("hasLoginForm") or "/accounts/login" in current_url:
        return False
    if state.get("hasLoggedInNav"):
        return True

    login_markers = [
        "log in",
        "sign up",
        "masuk",
        "daftar",
        "continue as",
        "lanjutkan sebagai",
    ]
    if any(marker in body_text for marker in login_markers):
        return False

    return "instagram.com" in current_url and bool(body_text)


def wait_for_manual_login(driver, seconds):
    if seconds <= 0:
        return

    print("Trying Instagram auto-login from social_accounts.env...")
    if auto_login_instagram(driver):
        if is_probably_logged_in(driver):
            print("Instagram auto-login session detected.")
            return
        print("Instagram auto-login submitted, but login session not confirmed. Manual/captcha step may be required.")
    else:
        print("Instagram auto-login skipped. Check INSTAGRAM_USERNAME and INSTAGRAM_PASSWORD in social_accounts.env.")

    print(f"Please finish Instagram login/captcha within {seconds} seconds...")
    safe_get(driver, "https://www.instagram.com/", "Instagram login")
    end_at = time.time() + seconds
    last_notice = 0
    while time.time() < end_at:
        if is_probably_logged_in(driver):
            print("Instagram login session detected.")
            return
        remaining = int(end_at - time.time())
        if remaining // 15 != last_notice // 15:
            print(f"Still waiting for Instagram login session... {remaining}s remaining")
            last_notice = remaining
        time.sleep(2)
    print("Login wait finished. Continuing with the current browser session.")


def click_comment_entrypoints(driver):
    return driver.execute_script(
        """
        const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
        const shouldClickText = (value) => {
            const text = clean(value).toLowerCase();
            if (!text) return false;
            return (
                /view all\\s+[\\d.,]+\\s+comments?/.test(text) ||
                /view\\s+[\\d.,]+\\s+comments?/.test(text) ||
                /lihat semua\\s+[\\d.,]+\\s+komentar/.test(text) ||
                /lihat\\s+[\\d.,]+\\s+komentar/.test(text) ||
                /^[\\d.,]+\\s*(comments?|komentar)$/.test(text) ||
                text.includes('view all comments') ||
                text.includes('lihat semua komentar') ||
                text.includes('lihat komentar lainnya') ||
                text.includes('muat komentar lainnya')
            );
        };
        let clicked = 0;
        const candidates = Array.from(document.querySelectorAll('button, div[role="button"], span[role="button"], a'));
        for (const el of candidates) {
            const text = clean(el.innerText || el.getAttribute('aria-label') || '');
            if (shouldClickText(text)) {
                try {
                    el.scrollIntoView({block: 'center', inline: 'center'});
                    el.click();
                    clicked += 1;
                    if (clicked >= 4) break;
                } catch (err) {}
            }
        }

        if (clicked === 0) {
            const commentSvgs = Array.from(document.querySelectorAll('svg[aria-label]'))
                .filter(svg => ['comment', 'komentar'].includes((svg.getAttribute('aria-label') || '').trim().toLowerCase()));
            for (const svg of commentSvgs) {
                const button = svg.closest('button, div[role="button"], a');
                if (!button) continue;
                try {
                    button.scrollIntoView({block: 'center', inline: 'center'});
                    button.click();
                    clicked += 1;
                    if (clicked >= 2) break;
                } catch (err) {}
            }
        }
        return clicked;
        """
    )


def click_more_comment_buttons(driver):
    return driver.execute_script(
        """
        const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim().toLowerCase();
        const shouldClick = (value) => {
            const text = clean(value);
            return (
                text.includes('view more comments') ||
                text.includes('load more comments') ||
                text.includes('show more comments') ||
                text.includes('view replies') ||
                text.includes('show replies') ||
                text.includes('show more replies') ||
                text.includes('more replies') ||
                text.includes('view all comments') ||
                text.includes('lihat komentar lainnya') ||
                text.includes('muat komentar lainnya') ||
                text.includes('tampilkan komentar lainnya') ||
                text.includes('lihat balasan') ||
                text.includes('tampilkan balasan') ||
                text.includes('balasan lainnya') ||
                text.includes('lihat semua komentar') ||
                /view all\\s+[\\d.,]+\\s+comments?/.test(text) ||
                /lihat semua\\s+[\\d.,]+\\s+komentar/.test(text)
            );
        };
        let clicked = 0;
        const candidates = document.querySelectorAll('button, div[role="button"], span[role="button"], a');
        for (const el of candidates) {
            const text = el.innerText || el.getAttribute('aria-label') || '';
            if (shouldClick(text)) {
                try {
                    el.scrollIntoView({block: 'center', inline: 'center'});
                    el.click();
                    clicked += 1;
                    if (clicked >= 4) break;
                } catch (err) {}
            }
        }
        return clicked;
        """
    )


def scroll_comments(driver, rounds=14):
    for _ in range(rounds):
        remove_instagram_login_wall(driver)
        clicked = click_more_comment_buttons(driver)
        driver.execute_script(
            """
            const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim().toLowerCase();
            const nodes = Array.from(document.querySelectorAll('main div, main section, main ul, div[role="dialog"] div'));
            const candidates = nodes
                .map(node => {
                    const rect = node.getBoundingClientRect();
                    const text = clean(node.innerText || node.textContent || '');
                    return { node, rect, text };
                })
                .filter(item =>
                    item.node.scrollHeight > item.node.clientHeight + 60 &&
                    item.rect.width >= 220 &&
                    item.rect.width <= 1200 &&
                    item.rect.height >= 180 &&
                    item.text.length > 80 &&
                    (
                        item.text.includes('reply') ||
                        item.text.includes('balas') ||
                        item.text.includes('likes') ||
                        item.text.includes('suka')
                    )
                )
                .sort((a, b) => {
                    const aScore = (a.rect.left > window.innerWidth * 0.35 ? 1000 : 0) + a.rect.height;
                    const bScore = (b.rect.left > window.innerWidth * 0.35 ? 1000 : 0) + b.rect.height;
                    return bScore - aScore;
                });

            if (candidates.length) {
                const target = candidates[0].node;
                target.scrollTop = Math.min(
                    target.scrollHeight,
                    target.scrollTop + Math.max(260, target.clientHeight * 0.75)
                );
                target.dispatchEvent(new WheelEvent('wheel', { deltaY: 500, bubbles: true, cancelable: true }));
                return true;
            }

            return false;
            """
        )
        if clicked:
            time.sleep(1.5)
        else:
            time.sleep(1.2)


def reset_page_scroll_near_post(driver):
    driver.execute_script(
        """
        const main = document.querySelector('main');
        if (main) {
            main.scrollIntoView({block: 'start', inline: 'nearest'});
        }
        window.scrollBy(0, -120);
        """
    )


def extract_username(link_href):
    if not link_href:
        return ""
    parsed = urlparse(link_href)
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) == 1 and parts[0] not in {"p", "reel", "tv", "explore"}:
        return parts[0]
    return ""


def parse_like_count(text):
    cleaned = clean_text(text).lower()
    if not cleaned:
        return "0"
    match = re.search(r"([\d.,]+)\s*(likes?|suka)", cleaned)
    if match:
        return match.group(1)
    if re.fullmatch(r"[\d.,]+", cleaned):
        return cleaned
    return "0"


def extract_comment_candidates(driver):
    candidates = []
    selectors = [
        "ul ul li",
        "main ul li",
        "div[role='dialog'] ul li",
        "main div",
        "main div:has(a[href])",
        "main div[role='button']",
        "main div:has(a[href])",
        "li",
    ]
    for selector in selectors:
        try:
            elements = driver.find_elements(By.CSS_SELECTOR, selector)
            if len(elements) > len(candidates):
                candidates = elements
        except Exception:
            continue
    return candidates


def keyword_markers(keyword):
    return [
        part
        for part in re.split(r"\s+", keyword.lower())
        if len(part) >= 4
    ]


def is_relevant_visible_post(driver, keyword):
    try:
        visible_text = clean_text(driver.find_element(By.TAG_NAME, "body").text).lower()
    except Exception:
        return True

    markers = keyword_markers(keyword)
    return not markers or any(marker in visible_text for marker in markers)


def extract_comments_with_js(driver, post_url, post_owner=""):
    rows = driver.execute_script(
        """
        const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
        const usernameFromHref = (href) => {
            try {
                const url = new URL(href, location.href);
                if (!url.hostname.includes('instagram.com')) return '';
                const parts = url.pathname.split('/').filter(Boolean);
                if (parts.length !== 1) return '';
                if (['p', 'reel', 'tv', 'explore', 'accounts'].includes(parts[0])) return '';
                return parts[0];
            } catch (err) {
                return '';
            }
        };
        const isMeta = (value) => {
            const text = clean(value).toLowerCase();
            return (
                !text ||
                text === 'reply' ||
                text === 'balas' ||
                text === 'like' ||
                text === 'suka' ||
                text === 'verified' ||
                text.startsWith('view ') ||
                text.startsWith('lihat ') ||
                /^\\d+\\s*(s|m|h|d|w|j|menit|jam|hari|minggu)$/.test(text) ||
                /^(\\d+[\\d.,]*)\\s*(likes?|suka)$/.test(text)
            );
        };

        const postOwner = arguments[0] || '';
        const output = [];
        const seen = new Set();

        const commentRows = document.querySelectorAll('li, div[role="menuitem"]');
        for (const row of commentRows) {
            const links = Array.from(row.querySelectorAll('a[href]'));
            let username = '';
            for (const a of links) {
                const u = usernameFromHref(a.href);
                const text = clean(a.innerText || a.textContent || '');
                if (u && text && text.toLowerCase() === u.toLowerCase()) {
                    username = u;
                    break;
                }
            }
            if (!username) continue;

            const rawRowText = row.innerText || row.textContent || '';
            const rowText = clean(rawRowText);
            const lines = rawRowText.split('\\n').map(l => clean(l)).filter(l => l.length > 0);
            if (lines.length < 2) continue;

            let commentText = '';
            let publishedAt = '';
            let likeCount = '0';

            let metaLineIdx = -1;
            for (let i = 1; i < lines.length; i++) {
                const lower = lines[i].toLowerCase();
                if (lower.includes('reply') || lower.includes('balas') || 
                    /^\\d+\\s*(s|m|h|d|w|j|menit|jam|hari|minggu)/.test(lower)) {
                    metaLineIdx = i;
                    break;
                }
            }

            if (metaLineIdx !== -1) {
                if (metaLineIdx === 1) {
                    const inlineText = lines[0];
                    if (inlineText.toLowerCase().startsWith(username.toLowerCase())) {
                        commentText = clean(inlineText.slice(username.length));
                    }
                } else {
                    commentText = clean(lines.slice(1, metaLineIdx).join(' '));
                }

                const metaText = lines[metaLineIdx];
                const metaTokens = metaText.split(/\\s+/);
                for (const token of metaTokens) {
                    const lowerToken = token.toLowerCase();
                    if (/^\\d+\\s*(s|m|h|d|w|j)$/i.test(token) || /^(menit|jam|hari|minggu)$/i.test(token)) {
                        publishedAt = token;
                    }
                }
                const fullMetaText = lines.slice(metaLineIdx).join(' ').toLowerCase();
                const likeMatch = fullMetaText.match(/(\\d+[\\d.,]*)\\s*(like|suka)/);
                if (likeMatch) {
                    likeCount = likeMatch[1];
                }
            } else {
                const spans = Array.from(row.querySelectorAll('span'));
                const textSpans = spans.filter(s => {
                    const t = clean(s.innerText || s.textContent || '');
                    return t && t.toLowerCase() !== username.toLowerCase() && !isMeta(t);
                });
                if (textSpans.length) {
                    textSpans.sort((a, b) => b.innerText.length - a.innerText.length);
                    commentText = clean(textSpans[0].innerText || textSpans[0].textContent || '');
                }
            }

            if (!commentText) continue;
            if (commentText.toLowerCase().includes('tambahkan komentar') || commentText.toLowerCase().includes('add a comment')) continue;

            const lowerRowText = rowText.toLowerCase();
            const hasReplyOrBalas = lowerRowText.includes('reply') || lowerRowText.includes('balas');
            if (postOwner && username.toLowerCase() === postOwner.toLowerCase() && !hasReplyOrBalas) {
                continue;
            }

            const key = username + '|' + commentText;
            if (seen.has(key)) continue;
            seen.add(key);

            output.push({
                username,
                display_name: username,
                comment_text: commentText,
                published_at: publishedAt,
                like_count: likeCount
            });
        }
        return output;
        """,
        post_owner
    )

    parsed_rows = []
    shortcode = shortcode_from_url(post_url)
    for idx, row in enumerate(rows):
        comment_text = clean_text(row.get("comment_text"))
        username = clean_text(row.get("username"))
        if not comment_text or not username:
            continue
        if not contains_emoji(comment_text):
            continue
        digest = hashlib.sha1(comment_text.encode("utf-8")).hexdigest()[:10]
        parsed_rows.append(
            {
                "platform": "instagram",
                "keyword": "",
                "post_url": post_url,
                "comment_id": f"ig_{shortcode}_{username}_{digest}",
                "comment_text": comment_text,
                "comment_author_username": username,
                "comment_author_name": clean_text(row.get("display_name")),
                "comment_published_at": clean_text(row.get("published_at")),
                "like_count": clean_text(row.get("like_count")) or "0",
                "reply_count": "0",
                "collected_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    return parsed_rows


def extract_comment_from_element(element, post_url, idx, post_owner=""):
    links = element.find_elements(By.CSS_SELECTOR, "a[href]")
    username = ""
    display_name = ""
    for link in links:
        href = link.get_attribute("href")
        username = extract_username(href)
        if username:
            display_name = clean_text(link.text)
            break

    if not username:
        return None

    raw_text = element.get_attribute("innerText") or ""
    lines = [clean_text(line) for line in raw_text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return None

    # Exclude post caption/description
    lower_text = raw_text.lower()
    has_reply_or_balas = "reply" in lower_text or "balas" in lower_text
    if post_owner and username.lower() == post_owner.lower() and not has_reply_or_balas:
        return None

    skip_exact = {
        username.lower(),
        f"@{username}".lower(),
        display_name.lower(),
        "reply",
        "balas",
        "view replies",
        "lihat balasan",
        "like",
        "suka",
        "verified",
    }
    comment_lines = []
    like_count = "0"
    published_at = ""

    for line in lines:
        lowered = line.lower()
        if lowered in skip_exact:
            continue
        if re.fullmatch(r"\d+\s*(w|d|h|m|s|minggu|hari|jam|menit)", lowered):
            if not published_at:
                published_at = line
            continue
        if "likes" in lowered or "suka" in lowered:
            like_count = parse_like_count(line)
            continue
        if lowered.startswith("view ") or lowered.startswith("lihat "):
            continue
        comment_lines.append(line)

    while comment_lines and comment_lines[0].lower() in skip_exact:
        comment_lines.pop(0)

    comment_text = clean_text(" ".join(comment_lines))
    if not comment_text:
        return None
    if comment_text.lower() in skip_exact:
        return None
    if comment_text.replace("@", "").lower() == username.lower():
        return None
    if not contains_emoji(comment_text):
        return None

    shortcode = shortcode_from_url(post_url)
    digest = hashlib.sha1(comment_text.encode("utf-8")).hexdigest()[:10]
    comment_id = f"ig_{shortcode}_{username}_{digest}"

    return {
        "platform": "instagram",
        "keyword": "",
        "post_url": post_url,
        "comment_id": comment_id,
        "comment_text": comment_text,
        "comment_author_username": username,
        "comment_author_name": display_name,
        "comment_published_at": published_at,
        "like_count": like_count,
        "reply_count": "0",
        "collected_at": datetime.now(timezone.utc).isoformat(),
    }


def extract_post_timestamp(driver):
    try:
        time_element = driver.find_element(By.CSS_SELECTOR, "time[datetime]")
        return time_element.get_attribute("datetime") or ""
    except Exception:
        return ""


def print_instagram_debug_snapshot(driver):
    try:
        debug = driver.execute_script(
            """
            const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
            const text = clean(document.body ? document.body.innerText : '');
            const snippets = Array.from(document.querySelectorAll('article button, article a, article span, article div[role="button"]'))
                .map(el => clean(el.innerText || el.getAttribute('aria-label') || ''))
                .filter(Boolean)
                .filter(value => /comment|komentar|balasan|reply|lihat|view|\\d/.test(value.toLowerCase()))
                .slice(0, 12);
            return {
                bodyLength: text.length,
                articleCount: document.querySelectorAll('article').length,
                liCount: document.querySelectorAll('article li, main li').length,
                commentWords: (text.match(/comment|komentar/gi) || []).length,
                snippets
            };
            """
        )
        print(
            "Instagram debug: "
            f"articles={debug.get('articleCount')}, "
            f"li={debug.get('liCount')}, "
            f"comment_words={debug.get('commentWords')}, "
            f"snippets={debug.get('snippets')}"
        )
    except Exception as e:
        print(f"Instagram debug failed: {e}")


def scrape_instagram_comments(
    driver,
    url,
    keyword,
    max_comments,
    seen_comment_ids,
    seen_comment_content_keys,
    published_after_ts=None,
    allow_public_scrape=False,
    comment_scroll_rounds=20,
):
    print(f"Opening Instagram URL: {url}")
    safe_get(driver, url, "Instagram post")
    time.sleep(6)
    remove_instagram_login_wall(driver)
    time.sleep(1)

    if not is_probably_logged_in(driver):
        if not allow_public_scrape:
            raise RuntimeError(
                "Instagram login session was not detected. Stop dulu agar tidak menghasilkan 0 terus. "
                "Jalankan: python collect_instagram_comments.py --no-headless --login-wait 180 "
                "--target-total-comments 250 --max-comments-per-post 50"
            )
        print("Warning: Instagram login session was not detected; comments may be hidden.")

    from_profile_seed = keyword.startswith(PROFILE_SEED_PREFIX)
    clean_keyword = keyword.replace(PROFILE_SEED_PREFIX, "", 1)

    if from_profile_seed and not is_relevant_visible_post(driver, clean_keyword):
        print(f"Skipping post because visible text is not related to keyword '{clean_keyword}': {url}")
        return []

    post_timestamp = extract_post_timestamp(driver)
    post_ts = parse_date_to_timestamp(post_timestamp)
    if published_after_ts and post_ts and post_ts < published_after_ts:
        print(f"Skipping old post ({post_timestamp}): {url}")
        return []

    reset_page_scroll_near_post(driver)
    time.sleep(0.5)

    clicked_entrypoints = click_comment_entrypoints(driver)
    if clicked_entrypoints:
        print(f"Clicked {clicked_entrypoints} Instagram comment entrypoint(s).")
        time.sleep(2)
        remove_instagram_login_wall(driver)

    scroll_comments(driver, rounds=comment_scroll_rounds)

    comment_elements = extract_comment_candidates(driver)
    print(f"Found {len(comment_elements)} possible Instagram comment elements.")

    comments_found = []
    local_seen = set()

    post_owner = ""
    try:
        first_user_link = driver.find_element(By.CSS_SELECTOR, "main a[href], div[role='dialog'] a[href]")
        href = first_user_link.get_attribute("href")
        post_owner = extract_username(href)
        if post_owner:
            print(f"Instagram post owner detected: {post_owner}")
    except Exception:
        pass

    js_rows = extract_comments_with_js(driver, url, post_owner)
    if js_rows:
        print(f"Extracted {len(js_rows)} Instagram comments with JS parser.")
    for row in js_rows:
        row["keyword"] = clean_keyword
        content_key = instagram_comment_content_key(row)
        if (
            row["comment_id"] in seen_comment_ids
            or row["comment_id"] in local_seen
            or content_key in seen_comment_content_keys
            or content_key in local_seen
        ):
            continue
        seen_comment_ids.add(row["comment_id"])
        if content_key:
            seen_comment_content_keys.add(content_key)
        local_seen.add(row["comment_id"])
        local_seen.add(content_key)
        comments_found.append(row)
        if len(comments_found) >= max_comments:
            return comments_found

    for idx, element in enumerate(comment_elements):
        try:
            row = extract_comment_from_element(element, url, idx, post_owner)
            if not row:
                continue
            row["keyword"] = clean_keyword
            if post_timestamp and not row["comment_published_at"]:
                row["comment_published_at"] = ""
            content_key = instagram_comment_content_key(row)
            if (
                row["comment_id"] in seen_comment_ids
                or row["comment_id"] in local_seen
                or content_key in seen_comment_content_keys
                or content_key in local_seen
            ):
                continue
            seen_comment_ids.add(row["comment_id"])
            if content_key:
                seen_comment_content_keys.add(content_key)
            local_seen.add(row["comment_id"])
            local_seen.add(content_key)
            comments_found.append(row)
            if len(comments_found) >= max_comments:
                break
        except Exception as e:
            if isinstance(e, StaleElementReferenceException):
                continue
            print(f"Error parsing Instagram comment candidate {idx}: {e}")

    if not comments_found:
        print_instagram_debug_snapshot(driver)

    return comments_found


def discover_posts_from_profile(driver, profile_url, keyword, limit=30, scroll_rounds=12):
    print(f"Fallback seed is a profile, discovering posts from: {profile_url}")
    safe_get(driver, profile_url, "Instagram profile")
    time.sleep(5)
    remove_instagram_login_wall(driver)
    posts = []
    seen = set()
    for _ in range(scroll_rounds):
        for link in driver.find_elements(By.TAG_NAME, "a"):
            href = normalize_instagram_url(link.get_attribute("href"))
            if href and href not in seen:
                seen.add(href)
                posts.append((f"{PROFILE_SEED_PREFIX}{keyword}", href))
                if len(posts) >= limit:
                    return posts
        for href in extract_instagram_urls_from_text(driver.page_source):
            if href and href not in seen:
                seen.add(href)
                posts.append((f"{PROFILE_SEED_PREFIX}{keyword}", href))
                if len(posts) >= limit:
                    return posts
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(1.5)
    return posts


def expand_profile_seeds(driver, records, posts_per_profile=30, profile_scrolls=12):
    expanded = []
    for keyword, url in records:
        normalized = normalize_instagram_url(url)
        if normalized:
            expanded.append((keyword, normalized))
        elif "instagram.com" in url:
            expanded.extend(
                discover_posts_from_profile(
                    driver,
                    url,
                    keyword,
                    limit=posts_per_profile,
                    scroll_rounds=profile_scrolls,
                )
            )
    return expanded


def main():
    args = parse_args()
    seen_comment_ids = existing_values(args.output, "comment_id", args.csv_delimiter)
    seen_comment_content_keys = existing_comment_content_keys(args.output, args.csv_delimiter)
    print(f"Loaded {len(seen_comment_ids)} existing Instagram comments from {args.output}")
    if len(seen_comment_content_keys) != len(seen_comment_ids):
        duplicate_text_rows = max(0, len(seen_comment_ids) - len(seen_comment_content_keys))
        print(
            "Detected "
            f"{duplicate_text_rows} duplicate Instagram comment text rows "
            "already present in the output. New runs will skip duplicates by post + comment text."
        )

    if len(seen_comment_content_keys) >= args.target_total_comments:
        print(f"Target total comments ({args.target_total_comments}) already met. Exiting.")
        return

    published_after_ts = parse_date_to_timestamp(args.published_after)
    driver = setup_driver(
        headless=args.headless,
        user_data_dir=args.user_data_dir,
        profile_directory=args.profile_directory,
    )
    total_new_saved = 0

    try:
        wait_for_manual_login(driver, args.login_wait)

        seed_records = []
        for post_url in args.post_url:
            normalized = normalize_instagram_url(post_url)
            if normalized:
                seed_records.append(("manual Instagram URL", normalized))

        file_records = read_post_urls_file(args.urls_file)
        if file_records:
            print(f"Loaded {len(file_records)} Instagram URLs from {args.urls_file}")
            seed_records.extend(file_records)

        processed_urls = set()

        def scrape_records(post_records, source_label):
            nonlocal total_new_saved
            prepared = []
            for keyword, post_url in post_records:
                if post_url in processed_urls:
                    continue
                processed_urls.add(post_url)
                prepared.append((keyword, post_url))

            if not prepared:
                return 0

            print(f"Prepared {len(prepared)} Instagram post/reel URLs to inspect from {source_label}.")
            saved_this_batch = 0
            for keyword, post_url in prepared:
                current_total = len(seen_comment_content_keys)
                if current_total >= args.target_total_comments:
                    print(f"Reached target total comments ({args.target_total_comments}). Stopping.")
                    break

                comments = scrape_instagram_comments(
                    driver=driver,
                    url=post_url,
                    keyword=keyword,
                    max_comments=args.max_comments_per_post,
                    seen_comment_ids=seen_comment_ids,
                    seen_comment_content_keys=seen_comment_content_keys,
                    published_after_ts=published_after_ts,
                    allow_public_scrape=args.allow_public_scrape,
                    comment_scroll_rounds=args.comment_scroll_rounds,
                )

                if comments:
                    append_rows(args.output, comments, COMMENT_FIELDNAMES, args.csv_delimiter)
                    total_new_saved += len(comments)
                    saved_this_batch += len(comments)
                    print(f"Saved {len(comments)} Instagram comments from {post_url}.")
                else:
                    print(f"No new public comments found for {post_url}.")

                time.sleep(4)
            return saved_this_batch

        if seed_records:
            scrape_records(seed_records, "manual/file seeds")

        keywords = load_keywords(args.keywords_file)
        consecutive_no_progress = 0
        for search_round in range(args.max_search_rounds):
            if len(seen_comment_content_keys) >= args.target_total_comments:
                break

            if args.use_instagram_search:
                raw_urls = harvest_instagram_urls_from_instagram_search(
                    driver,
                    keywords=keywords,
                    max_urls=args.fallback_posts_per_profile * 3,
                    search_round=search_round
                )
            else:
                raw_urls = harvest_instagram_urls(
                    driver,
                    keywords=keywords,
                    profiles_file=args.profiles_file,
                    captcha_wait=args.captcha_wait,
                    search_round=search_round,
                )

            post_records = expand_profile_seeds(
                driver,
                raw_urls,
                posts_per_profile=args.fallback_posts_per_profile,
                profile_scrolls=args.fallback_profile_scrolls,
            )
            if not post_records:
                print(f"No Instagram post URLs were found in search round {search_round + 1}.")
                consecutive_no_progress += 1
                if consecutive_no_progress >= 3:
                    print("No new post URLs found for 3 consecutive rounds. Stopping search.")
                    break
                continue

            before_total = len(seen_comment_content_keys)
            scrape_records(post_records, f"search round {search_round + 1}")
            gained = len(seen_comment_content_keys) - before_total
            if gained == 0:
                print(f"Search round {search_round + 1} added 0 new Instagram comments; trying broader queries if available.")
                consecutive_no_progress += 1
            else:
                consecutive_no_progress = 0

            if consecutive_no_progress >= 3:
                print("No new comments added for 3 consecutive rounds. Stopping search to prevent infinite loop.")
                break

        if len(seen_comment_content_keys) < args.target_total_comments:
            print(
                f"Target not reached yet: {len(seen_comment_content_keys)}/{args.target_total_comments}. "
                "Likely remaining posts are hidden, unrelated, old, or already collected."
            )
    finally:
        driver.quit()

    print(f"\nDone! Scraped and saved {total_new_saved} new Instagram comments.")
    print(f"Total unique Instagram comments in {args.output}: {len(seen_comment_content_keys)}")


if __name__ == "__main__":
    main()
