import argparse
import base64
import csv
import hashlib
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import urlopen

from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager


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


def parse_args():
    parser = argparse.ArgumentParser(description="Scrape Facebook comments with Selenium.")
    parser.add_argument("--output", default="data/raw/facebook_comments.csv")
    parser.add_argument("--target-total-comments", type=int, default=250)
    parser.add_argument("--max-comments-per-post", type=int, default=60)
    parser.add_argument("--csv-delimiter", default=";")
    parser.add_argument("--published-after", default="2026-05-01T00:00:00Z")
    parser.add_argument("--post-url", action="append", default=[])
    parser.add_argument("--urls-file", default="facebook_urls.txt")
    parser.add_argument("--user-data-dir", default="data/chrome_facebook_profile")
    parser.add_argument("--profile-directory", default="")
    parser.add_argument(
        "--debugger-address",
        default="",
        help="Attach to Chrome launched with --remote-debugging-port, for example 127.0.0.1:9222.",
    )
    parser.add_argument("--login-wait", type=int, default=0)
    parser.add_argument(
        "--captcha-wait",
        type=int,
        default=180,
        help="Seconds to wait on search CAPTCHA pages so you can solve them manually.",
    )
    parser.add_argument("--max-search-rounds", type=int, default=3)
    parser.add_argument("--comment-scroll-rounds", type=int, default=24)
    parser.add_argument("--use-facebook-search", action="store_true")
    parser.add_argument("--headless", action="store_true", default=True)
    parser.add_argument("--no-headless", action="store_false", dest="headless")
    return parser.parse_args()


def setup_driver(headless=True, user_data_dir="", profile_directory="", debugger_address=""):
    chrome_options = Options()
    if debugger_address:
        try:
            with urlopen(f"http://{debugger_address}/json", timeout=3) as response:
                response.read(1)
        except Exception as e:
            raise RuntimeError(
                f"Cannot connect to Chrome remote debugging at {debugger_address}. "
                "Tutup semua Chrome, lalu buka Chrome debug dengan profile yang sudah login."
            ) from e
        chrome_options.add_experimental_option("debuggerAddress", debugger_address)
        return webdriver.Chrome(options=chrome_options)

    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1366,1100")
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

    try:
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
    except Exception as e:
        print(f"Warning: Failed to setup Chrome via webdriver-manager: {e}")
        print("Attempting to fallback to system ChromeDriver default...")
        driver = webdriver.Chrome(options=chrome_options)

    driver.set_page_load_timeout(40)
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "const newProto = navigator.__proto__; delete newProto.webdriver; navigator.__proto__ = newProto;"},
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


def clean_text(text):
    if not text:
        return ""
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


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


def normalize_facebook_url(url):
    if not url:
        return ""
    url = unquote(url)
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    for key in ("q", "url", "u", "uddg", "RU"):
        for candidate in query.get(key, []):
            direct = normalize_facebook_url(candidate)
            if direct:
                return direct
            decoded = decode_bing_redirect(candidate)
            direct = normalize_facebook_url(decoded)
            if direct:
                return direct

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "facebook.com" not in host and "fb.watch" not in host:
        return ""
    if "sharer.php" in parsed.path or "/login" in parsed.path or "/plugins/" in parsed.path:
        return ""

    if "fb.watch" in host:
        return f"https://www.facebook.com{parsed.path}".rstrip("/") + "/"

    path = re.sub(r"/+", "/", parsed.path)
    post_like = any(
        marker in path
        for marker in (
            "/posts/",
            "/videos/",
            "/reel/",
            "/watch/",
            "/photo/",
            "/story.php",
            "/permalink.php",
        )
    )
    if not post_like and not query.get("story_fbid") and not query.get("fbid") and not query.get("v"):
        return ""

    keep_query = {}
    for key in ("story_fbid", "id", "fbid", "v"):
        if query.get(key):
            keep_query[key] = query[key][0]
    query_string = ""
    if keep_query:
        query_string = "?" + "&".join(f"{key}={value}" for key, value in keep_query.items())
    return f"https://www.facebook.com{path.rstrip('/')}/{query_string}"


def extract_facebook_urls_from_text(text):
    if not text:
        return []
    decoded = unquote(text)
    patterns = [
        r"https?://(?:www\.)?facebook\.com/[^\s\"'<>]+",
        r"https?://fb\.watch/[^\s\"'<>]+",
        r"(?:www\.)?facebook\.com/[^\s\"'<>]+",
    ]
    urls = set()
    for pattern in patterns:
        for match in re.findall(pattern, decoded):
            candidate = match if match.startswith("http") else f"https://{match}"
            normalized = normalize_facebook_url(candidate)
            if normalized:
                urls.add(normalized)
    return sorted(urls)


def stable_id(*parts):
    joined = "|".join(clean_text(str(part)) for part in parts if part is not None)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]


def keyword_from_query(query):
    lowered = query.lower()
    if "korupsi" in lowered:
        return "korupsi Chromebook"
    if "pengadaan" in lowered:
        return "pengadaan laptop Chromebook"
    if "nadiem makarim" in lowered:
        return "Nadiem Makarim Chromebook"
    return "Nadiem Chromebook"


def is_search_blocked(page_text):
    lowered = page_text.lower()
    return any(
        marker in lowered
        for marker in ("captcha", "unusual traffic", "our systems have detected", "verify you are human")
    )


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


def is_probably_logged_in(driver):
    try:
        state = driver.execute_script(
            """
            const text = (document.body ? document.body.innerText : '').toLowerCase();
            const links = Array.from(document.querySelectorAll('a[href]')).map(a => a.href || '');
            return {
              url: location.href,
              hasPassword: Boolean(document.querySelector('input[type="password"], input[name="pass"]')),
              hasComposer: text.includes("what's on your mind") || text.includes("apa yang anda pikirkan") ||
                           text.includes("apa yang kamu pikirkan"),
              hasHome: links.some(h => h.includes('/home.php') || h.endsWith('/home')),
              text
            };
            """
        )
    except Exception:
        return False
    current_url = str(state.get("url") or "").lower()
    if state.get("hasPassword") or "/login" in current_url:
        return False
    if state.get("hasComposer") or state.get("hasHome"):
        return True
    text = str(state.get("text") or "")
    if "log in" in text or "masuk" in text or "password" in text:
        return False
    return "facebook.com" in current_url and bool(text)


def wait_for_manual_login(driver, seconds):
    if seconds <= 0:
        return
    print(f"Opening Facebook login page. Please log in within {seconds} seconds...")
    safe_get(driver, "https://www.facebook.com/", "Facebook login")
    end_at = time.time() + seconds
    last_notice = 0
    while time.time() < end_at:
        if is_probably_logged_in(driver):
            print("Facebook login session detected.")
            return
        remaining = int(end_at - time.time())
        if remaining // 15 != last_notice // 15:
            print(f"Still waiting for Facebook login session... {remaining}s remaining")
            last_notice = remaining
        time.sleep(2)
    print("Login wait finished. Continuing with the current browser session.")


def remove_facebook_login_wall(driver):
    try:
        driver.execute_script(
            """
            const textOf = el => ((el.innerText || el.getAttribute('aria-label') || '') + '').toLowerCase();
            for (const el of Array.from(document.querySelectorAll('div[role="dialog"], div[aria-modal="true"]'))) {
              const text = textOf(el);
              if (text.includes('log in') || text.includes('sign up') || text.includes('masuk') ||
                  text.includes('daftar') || text.includes('create new account')) {
                el.remove();
              }
            }
            for (const node of [document.body, document.documentElement]) {
              if (!node) continue;
              node.style.overflow = 'auto';
              node.style.setProperty('overflow', 'auto', 'important');
            }
            """
        )
    except Exception:
        pass


def facebook_search_queries(search_round=0):
    rounds = [
        [
            'site:facebook.com "Nadiem" "Chromebook"',
            'site:facebook.com "Nadiem Makarim" "Chromebook"',
            'site:facebook.com "pengadaan laptop" "Chromebook"',
            'site:facebook.com "korupsi Chromebook"',
            '"facebook.com" "Nadiem" "Chromebook" "posts"',
        ],
        [
            'site:facebook.com "Nadiem" "laptop Chromebook"',
            'site:facebook.com "Nadiem dituntut" "Chromebook"',
            'site:facebook.com "Rp5,6 triliun" "Nadiem"',
            'site:facebook.com "Kemendikbud" "Chromebook"',
            '"facebook.com" "Nadiem Makarim Dituntut 18 tahun"',
        ],
        [
            'site:facebook.com "kasus Chromebook" "Nadiem"',
            'site:facebook.com "korupsi laptop Chromebook"',
            'site:facebook.com "Mendikbudristek" "Chromebook"',
            'site:facebook.com "Chromebook" "Kejagung"',
            '"facebook.com" "Nadiem" "pengganti Rp5,6 triliun"',
        ],
    ]
    if search_round < len(rounds):
        return rounds[search_round]
    return rounds[-1]


def fallback_facebook_pages():
    return [
        ("Nadiem Chromebook", "https://www.facebook.com/kompascom"),
        ("Nadiem Chromebook", "https://www.facebook.com/detikcom"),
        ("Nadiem Makarim Chromebook", "https://www.facebook.com/tempodotco"),
        ("pengadaan laptop Chromebook", "https://www.facebook.com/CNNIndonesia"),
        ("korupsi Chromebook", "https://www.facebook.com/narasi.tv"),
        ("korupsi Chromebook", "https://www.facebook.com/MetroTV"),
        ("Nadiem Chromebook", "https://www.facebook.com/liputan6online"),
        ("Nadiem Chromebook", "https://www.facebook.com/merdeka"),
        ("pengadaan laptop Chromebook", "https://www.facebook.com/tvOneNews"),
    ]


def harvest_facebook_urls_from_search_engines(driver, captcha_wait=180, search_round=0):
    providers = [
        ("Google", "https://www.google.com/search?q={query}"),
        ("Yahoo", "https://search.yahoo.com/search?p={query}"),
    ]
    records = []
    seen = set()
    print(f"Attempting to harvest Facebook post URLs from search engines (round {search_round + 1})...")
    for provider_name, template in providers:
        before = len(records)
        print(f"Trying {provider_name} Search...")
        for query in facebook_search_queries(search_round):
            try:
                safe_get(driver, template.format(query=quote_plus(query)), f"{provider_name} search")
                time.sleep(3)
                page_text = driver.find_element(By.TAG_NAME, "body").text
                if is_search_blocked(page_text):
                    solved = wait_for_search_captcha(driver, provider_name, captcha_wait)
                    if not solved:
                        print(f"{provider_name} still appears blocked. Moving to next provider.")
                        break
                for link in driver.find_elements(By.TAG_NAME, "a"):
                    href = normalize_facebook_url(link.get_attribute("href"))
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword_from_query(query), href))
                for href in extract_facebook_urls_from_text(driver.page_source):
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword_from_query(query), href))
            except Exception as e:
                print(f"Warning: Failed to fetch {provider_name} query '{query}': {e}")
        found = len(records) - before
        if found:
            print(f"{provider_name} yielded {found} Facebook URLs.")
    return records


def discover_posts_from_facebook_page(driver, page_url, keyword, max_urls=30):
    print(f"Fallback page seed, discovering posts from: {page_url}")
    safe_get(driver, page_url, "Facebook page")
    time.sleep(5)
    remove_facebook_login_wall(driver)
    seen = set()
    records = []
    body = driver.find_element(By.TAG_NAME, "body")
    for _ in range(12):
        for href in extract_facebook_urls_from_text(driver.page_source):
            if href not in seen:
                seen.add(href)
                records.append((keyword, href))
                if len(records) >= max_urls:
                    return records
        driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.9));")
        try:
            body.send_keys(Keys.PAGE_DOWN)
        except Exception:
            pass
        time.sleep(1.5)
    return records


def harvest_facebook_urls_from_facebook_search(driver, max_urls=80):
    queries = [
        "Nadiem Chromebook",
        "Nadiem Makarim Chromebook",
        "pengadaan laptop Chromebook",
        "korupsi Chromebook",
        "Kemendikbud Chromebook",
    ]
    records = []
    seen = set()
    print("Attempting to harvest Facebook URLs from Facebook search...")
    for query in queries:
        safe_get(driver, f"https://www.facebook.com/search/posts/?q={quote_plus(query)}", "Facebook search")
        time.sleep(5)
        remove_facebook_login_wall(driver)
        body = driver.find_element(By.TAG_NAME, "body")
        for _ in range(8):
            for href in extract_facebook_urls_from_text(driver.page_source):
                if href not in seen:
                    seen.add(href)
                    records.append((keyword_from_query(query), href))
                    if len(records) >= max_urls:
                        return records
            driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.85));")
            try:
                body.send_keys(Keys.PAGE_DOWN)
            except Exception:
                pass
            time.sleep(1.5)
    return records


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
            keyword, url = "manual Facebook URL", stripped
        normalized = normalize_facebook_url(url)
        if normalized:
            records.append((keyword or "manual Facebook URL", normalized))
    return records


def existing_values(output_path, fieldname, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set()
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        return {row[fieldname] for row in reader if row.get(fieldname)}


def append_rows(output_path, rows, fieldnames, delimiter):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()
    with path.open("a", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=delimiter)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def click_comment_controls(driver):
    return driver.execute_script(
        """
        const labels = [
          'view more comments', 'more comments', 'view previous comments', 'most relevant',
          'all comments', 'comment', 'lihat komentar lainnya', 'komentar lainnya',
          'lihat komentar sebelumnya', 'semua komentar', 'paling relevan'
        ];
        let clicked = 0;
        for (const el of document.querySelectorAll('div[role="button"], span[role="button"], button, a[role="button"]')) {
          const text = ((el.innerText || el.getAttribute('aria-label') || '') + '').trim().toLowerCase();
          if (labels.some(label => text.includes(label))) {
            try { el.click(); clicked += 1; if (clicked >= 8) break; } catch {}
          }
        }
        return clicked;
        """
    )


def scroll_comments(driver, rounds=24):
    body = driver.find_element(By.TAG_NAME, "body")
    for _ in range(rounds):
        remove_facebook_login_wall(driver)
        clicked = click_comment_controls(driver)
        if clicked:
            time.sleep(1)
        driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.75));")
        try:
            body.send_keys(Keys.PAGE_DOWN)
        except Exception:
            pass
        time.sleep(1.3)


def extract_facebook_comments_with_js(driver, post_url):
    rows = driver.execute_script(
        """
        const clean = value => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
        const uiWords = new Set([
          'like', 'reply', 'share', 'comment', 'likes', 'replies', 'edited', 'send',
          'suka', 'balas', 'bagikan', 'komentar', 'lihat terjemahan', 'terjemahan',
          'most relevant', 'all comments', 'paling relevan', 'semua komentar'
        ]);
        const profileFromHref = href => {
          try {
            const u = new URL(href, location.href);
            if (!u.hostname.includes('facebook.com')) return '';
            if (u.pathname.includes('/profile.php')) return u.searchParams.get('id') || '';
            const p = u.pathname.split('/').filter(Boolean)[0] || '';
            if (['story.php', 'photo.php', 'watch', 'reel', 'groups', 'pages', 'events', 'login'].includes(p)) return '';
            return p;
          } catch { return ''; }
        };
        const commentIdFromHref = href => {
          try {
            const u = new URL(href, location.href);
            return u.searchParams.get('comment_id') || u.searchParams.get('reply_comment_id') || '';
          } catch { return ''; }
        };
        const visibleTextBlocks = root => Array.from(root.querySelectorAll('div[dir="auto"], span[dir="auto"]'))
          .map(el => clean(el.innerText))
          .filter(Boolean)
          .filter(text => text.length > 1 && !uiWords.has(text.toLowerCase()));

        const selectors = [
          '[aria-label^="Comment by"]',
          '[aria-label*="Comment by"]',
          '[aria-label*="komentar oleh"]',
          '[aria-label*="Komentar oleh"]',
          'div[role="article"]'
        ];
        const candidates = [];
        for (const selector of selectors) {
          for (const el of document.querySelectorAll(selector)) {
            if (!candidates.includes(el)) candidates.push(el);
          }
        }

        return candidates.map((el, index) => {
          const links = Array.from(el.querySelectorAll('a[href]'));
          let authorName = '';
          let username = '';
          for (const a of links) {
            const text = clean(a.innerText || a.getAttribute('aria-label') || '');
            const profile = profileFromHref(a.href);
            if (profile && text && !authorName) {
              authorName = text;
              username = profile;
              break;
            }
          }
          const timeLink = links.find(a => commentIdFromHref(a.href)) || links.find(a => /\\d+[smhdwy]|menit|jam|hari|minggu|pekan/.test(clean(a.innerText).toLowerCase()));
          const commentId = timeLink ? commentIdFromHref(timeLink.href) : '';
          const publishedAt = timeLink ? clean(timeLink.innerText || timeLink.getAttribute('aria-label') || '') : '';
          const blocks = visibleTextBlocks(el);
          const commentText = blocks
            .filter(text => text !== authorName && text !== username)
            .sort((a, b) => b.length - a.length)[0] || '';
          const likeText = Array.from(el.querySelectorAll('[aria-label], span, div'))
            .map(n => clean(n.getAttribute('aria-label') || n.innerText || ''))
            .find(text => /\\b\\d+[\\d., rbkm]*\\b.*(like|suka)/i.test(text)) || '';
          const replyText = Array.from(el.querySelectorAll('[aria-label], span, div'))
            .map(n => clean(n.getAttribute('aria-label') || n.innerText || ''))
            .find(text => /\\b\\d+[\\d., rbkm]*\\b.*(reply|balasan)/i.test(text)) || '';
          return {
            index,
            username,
            display_name: authorName,
            comment_text: commentText,
            comment_id: commentId,
            published_at: publishedAt,
            like_count: likeText,
            reply_count: replyText
          };
        }).filter(row => row.comment_text && row.display_name);
        """
    )

    parsed = []
    seen_texts = set()
    for index, row in enumerate(rows):
        text = clean_text(row.get("comment_text"))
        username = clean_text(row.get("username"))
        display_name = clean_text(row.get("display_name"))
        if not text or text.lower() in {username.lower(), display_name.lower()}:
            continue
        if len(text) < 2 or text.lower() in {"like", "reply", "suka", "balas"}:
            continue
        text_key = (username.lower(), text.lower())
        if text_key in seen_texts:
            continue
        seen_texts.add(text_key)
        raw_id = clean_text(row.get("comment_id"))
        comment_id = raw_id or f"{stable_id(post_url, username, index, text)}"
        parsed.append(
            {
                "platform": "facebook",
                "keyword": "",
                "post_url": post_url,
                "comment_id": comment_id,
                "comment_text": text,
                "comment_author_username": username,
                "comment_author_name": display_name,
                "comment_published_at": clean_text(row.get("published_at")),
                "like_count": clean_text(row.get("like_count")) or "0",
                "reply_count": clean_text(row.get("reply_count")) or "0",
                "collected_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    return parsed


def print_facebook_debug_snapshot(driver):
    try:
        debug = driver.execute_script(
            """
            const clean = value => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
            return {
              articles: document.querySelectorAll('div[role="article"]').length,
              commentLabels: Array.from(document.querySelectorAll('[aria-label*="Comment"], [aria-label*="Komentar"], [aria-label*="komentar"]')).length,
              dirAuto: document.querySelectorAll('div[dir="auto"], span[dir="auto"]').length,
              buttons: Array.from(document.querySelectorAll('div[role="button"], button'))
                .map(el => clean(el.innerText || el.getAttribute('aria-label') || ''))
                .filter(Boolean)
                .slice(0, 14),
              bodySample: clean(document.body ? document.body.innerText : '').slice(0, 600)
            };
            """
        )
        print(
            "Facebook debug: "
            f"articles={debug.get('articles')}, "
            f"commentLabels={debug.get('commentLabels')}, "
            f"dirAuto={debug.get('dirAuto')}, "
            f"buttons={debug.get('buttons')}, "
            f"bodySample={debug.get('bodySample')}"
        )
    except Exception as e:
        print(f"Facebook debug failed: {e}")


def scrape_facebook_comments(
    driver,
    url,
    keyword,
    max_comments,
    seen_comment_ids,
    published_after_ts,
    comment_scroll_rounds,
):
    print(f"Opening Facebook URL: {url}")
    safe_get(driver, url, "Facebook post")
    time.sleep(7)
    remove_facebook_login_wall(driver)
    if not is_probably_logged_in(driver):
        print("Warning: Facebook login session not detected; comments may be hidden.")

    try:
        parent_time = driver.execute_script(
            """
            const time = document.querySelector('abbr[title], a[href*="comment_id="], a[aria-label*="May"], a[aria-label*="Jun"]');
            return time ? (time.getAttribute('title') || time.getAttribute('aria-label') || time.innerText || '') : '';
            """
        )
    except Exception:
        parent_time = ""
    parent_ts = parse_date_to_timestamp(parent_time)
    if published_after_ts and parent_ts and parent_ts < published_after_ts:
        print(f"Skipping old post ({parent_time}): {url}")
        return []

    scroll_comments(driver, rounds=comment_scroll_rounds)
    rows = extract_facebook_comments_with_js(driver, url)
    print(f"Extracted {len(rows)} Facebook comment candidates.")
    if not rows:
        print_facebook_debug_snapshot(driver)

    comments = []
    for row in rows:
        row["keyword"] = keyword
        if row["comment_id"] in seen_comment_ids:
            continue
        seen_comment_ids.add(row["comment_id"])
        comments.append(row)
        if len(comments) >= max_comments:
            break
    return comments


def main():
    args = parse_args()
    seen_comment_ids = existing_values(args.output, "comment_id", args.csv_delimiter)
    print(f"Loaded {len(seen_comment_ids)} existing Facebook comments from {args.output}")
    if len(seen_comment_ids) >= args.target_total_comments:
        print(f"Target total comments ({args.target_total_comments}) already met. Exiting.")
        return

    published_after_ts = parse_date_to_timestamp(args.published_after)
    driver = setup_driver(
        headless=args.headless,
        user_data_dir=args.user_data_dir,
        profile_directory=args.profile_directory,
        debugger_address=args.debugger_address,
    )
    total_new_saved = 0

    try:
        wait_for_manual_login(driver, args.login_wait)

        seed_records = []
        for post_url in args.post_url:
            normalized = normalize_facebook_url(post_url)
            if normalized:
                seed_records.append(("manual Facebook URL", normalized))

        file_records = read_post_urls_file(args.urls_file)
        if file_records:
            print(f"Loaded {len(file_records)} Facebook URLs from {args.urls_file}")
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

            print(f"Prepared {len(prepared)} Facebook post URLs to inspect from {source_label}.")
            saved_this_batch = 0
            for keyword, post_url in prepared:
                if len(seen_comment_ids) >= args.target_total_comments:
                    print(f"Reached target total comments ({args.target_total_comments}). Stopping.")
                    break
                comments = scrape_facebook_comments(
                    driver=driver,
                    url=post_url,
                    keyword=keyword,
                    max_comments=args.max_comments_per_post,
                    seen_comment_ids=seen_comment_ids,
                    published_after_ts=published_after_ts,
                    comment_scroll_rounds=args.comment_scroll_rounds,
                )
                if comments:
                    append_rows(args.output, comments, COMMENT_FIELDNAMES, args.csv_delimiter)
                    total_new_saved += len(comments)
                    saved_this_batch += len(comments)
                    print(f"Saved {len(comments)} Facebook comments from {post_url}.")
                else:
                    print(f"No new comments found for {post_url}.")
                time.sleep(4)
            return saved_this_batch

        if seed_records:
            scrape_records(seed_records, "manual/file seeds")

        for search_round in range(args.max_search_rounds):
            if len(seen_comment_ids) >= args.target_total_comments:
                break

            search_records = harvest_facebook_urls_from_search_engines(
                driver,
                captcha_wait=args.captcha_wait,
                search_round=search_round,
            )
            facebook_search_records = []
            if args.use_facebook_search and is_probably_logged_in(driver):
                facebook_search_records = harvest_facebook_urls_from_facebook_search(driver)

            batch_records = []
            seen_batch_urls = set()
            for record in search_records + facebook_search_records:
                if record[1] not in seen_batch_urls:
                    seen_batch_urls.add(record[1])
                    batch_records.append(record)

            if not batch_records and search_round == 0:
                for keyword, page_url in fallback_facebook_pages():
                    batch_records.extend(discover_posts_from_facebook_page(driver, page_url, keyword))

            if not batch_records:
                print(f"No Facebook post URLs found in search round {search_round + 1}.")
                continue

            before_total = len(seen_comment_ids)
            scrape_records(batch_records, f"search round {search_round + 1}")
            gained = len(seen_comment_ids) - before_total
            if gained == 0:
                print(f"Search round {search_round + 1} added 0 new comments; trying broader queries if available.")

        if len(seen_comment_ids) < args.target_total_comments:
            print(
                f"Target not reached yet: {len(seen_comment_ids)}/{args.target_total_comments}. "
                "Facebook may be hiding comments, requiring login, or search results may be unrelated/private."
            )
    finally:
        driver.quit()

    print(f"\nDone! Scraped and saved {total_new_saved} new Facebook comments.")
    print(f"Total Facebook comments in {args.output}: {len(seen_comment_ids)}")


if __name__ == "__main__":
    main()
