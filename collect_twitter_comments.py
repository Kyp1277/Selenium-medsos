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
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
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
    parser = argparse.ArgumentParser(description="Scrape public X/Twitter replies with Selenium.")
    parser.add_argument("--output", default="data/raw/twitter_comments.csv")
    parser.add_argument("--target-total-comments", type=int, default=250)
    parser.add_argument("--max-comments-per-post", type=int, default=50)
    parser.add_argument("--csv-delimiter", default=";")
    parser.add_argument("--published-after", default="2026-05-01T00:00:00Z")
    parser.add_argument("--post-url", action="append", default=[])
    parser.add_argument("--urls-file", default="twitter_urls.txt")
    parser.add_argument("--user-data-dir", default="data/chrome_twitter_profile")
    parser.add_argument("--profile-directory", default="")
    parser.add_argument(
        "--debugger-address",
        default="",
        help="Attach to an existing Chrome launched with --remote-debugging-port, for example 127.0.0.1:9222.",
    )
    parser.add_argument("--login-wait", type=int, default=0)
    parser.add_argument(
        "--rate-limit-wait",
        type=int,
        default=180,
        help="Seconds to wait for manual X/Twitter login when rate limit/login wall appears.",
    )
    parser.add_argument(
        "--require-login",
        action="store_true",
        help="Stop if X/Twitter login session is not detected. Default keeps scraping public pages like Threads.",
    )
    parser.add_argument(
        "--use-x-search",
        action="store_true",
        help="Also use X internal search when logged in. Default uses Google/Yahoo only to avoid X login/captcha flow.",
    )
    parser.add_argument(
        "--captcha-wait",
        type=int,
        default=180,
        help="Seconds to wait on search CAPTCHA pages so you can solve them manually.",
    )
    parser.add_argument(
        "--max-search-rounds",
        type=int,
        default=3,
        help="How many Google/Yahoo query rounds to run when the target has not been reached.",
    )
    parser.add_argument(
        "--reply-scroll-rounds",
        type=int,
        default=18,
        help="How many scroll/click rounds to use inside each X/Twitter post.",
    )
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
                "Tutup semua Chrome, lalu jalankan: "
                'powershell -ExecutionPolicy Bypass -File .\\start_chrome_debug_person1.ps1 '
                "Setelah Chrome terbuka dan X sudah login, jalankan scraper lagi dengan "
                f"--debugger-address {debugger_address}"
            ) from e
        chrome_options.add_experimental_option("debuggerAddress", debugger_address)
        return webdriver.Chrome(options=chrome_options)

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


def normalize_twitter_url(url):
    if not url:
        return ""

    url = unquote(url)
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    for key in ("q", "url", "u", "uddg", "RU"):
        for candidate in query.get(key, []):
            decoded = unquote(candidate)
            direct = normalize_twitter_url(decoded)
            if direct:
                return direct
            bing_decoded = decode_bing_redirect(decoded)
            direct = normalize_twitter_url(bing_decoded)
            if direct:
                return direct

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if not any(domain in host for domain in ("x.com", "twitter.com")):
        return ""

    match = re.search(r"/([^/?#]+)/status/(\d+)", parsed.path)
    if not match:
        return ""
    username, status_id = match.groups()
    if username.lower() in {"i", "intent", "share", "home", "search"}:
        return ""
    return f"https://x.com/{username}/status/{status_id}"


def extract_twitter_urls_from_text(text):
    if not text:
        return []
    decoded = unquote(text)
    candidates = set()
    patterns = [
        r"https?://(?:www\.)?(?:x|twitter)\.com/[A-Za-z0-9_]+/status/\d+",
        r"(?:www\.)?(?:x|twitter)\.com/[A-Za-z0-9_]+/status/\d+",
    ]
    for pattern in patterns:
        for match in re.findall(pattern, decoded):
            url = match if match.startswith("http") else f"https://{match}"
            normalized = normalize_twitter_url(url)
            if normalized:
                candidates.add(normalized)
    return sorted(candidates)


def tweet_id_from_url(url):
    match = re.search(r"/status/(\d+)", url)
    if match:
        return match.group(1)
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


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

    print(f"{provider_name} CAPTCHA/anti-bot detected. Please solve it in the browser within {seconds} seconds...")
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

    print(f"{provider_name} CAPTCHA wait finished; continuing with current page state.")
    try:
        page_text = driver.find_element(By.TAG_NAME, "body").text
        return not is_search_blocked(page_text)
    except Exception:
        return False


def is_probably_logged_in(driver):
    try:
        state = driver.execute_script(
            """
            const text = (document.body ? document.body.innerText : '').toLowerCase();
            const links = Array.from(document.querySelectorAll('a[href]')).map(a => {
              try { return new URL(a.href, location.href).pathname; } catch { return a.getAttribute('href') || ''; }
            });
            return {
              url: location.href,
              hasPassword: Boolean(document.querySelector('input[name="password"], input[type="password"]')),
              hasHomeNav: links.includes('/home') || links.includes('/explore') || links.includes('/messages') ||
                          Boolean(document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]')),
              text
            };
            """
        )
    except Exception:
        return False

    current_url = str(state.get("url") or "").lower()
    if state.get("hasPassword") or "/login" in current_url or "/i/flow/login" in current_url:
        return False
    if state.get("hasHomeNav"):
        return True
    text = str(state.get("text") or "")
    if "sign in" in text or "log in" in text:
        return False
    return ("x.com" in current_url or "twitter.com" in current_url) and bool(text)


def is_rate_limited_or_blocked_on_x(driver):
    try:
        text = clean_text(driver.find_element(By.TAG_NAME, "body").text).lower()
    except Exception:
        return False
    markers = [
        "rate limit exceeded",
        "something went wrong",
        "try reloading",
        "sign in to x",
        "log in to x",
        "login to x",
        "masuk ke x",
    ]
    return any(marker in text for marker in markers)


def is_unavailable_x_post(driver):
    try:
        text = clean_text(driver.find_element(By.TAG_NAME, "body").text).lower()
    except Exception:
        return False
    markers = [
        "you’re unable to view this post",
        "you're unable to view this post",
        "you are unable to view this post",
        "this account owner limits who can view their posts",
        "these posts are protected",
        "this post is unavailable",
        "this post doesn’t exist",
        "this post doesn't exist",
        "account suspended",
    ]
    return any(marker in text for marker in markers)


def wait_for_manual_login(driver, seconds):
    if seconds <= 0:
        return
    print(f"Opening X/Twitter login page. Please log in within {seconds} seconds...")
    safe_get(driver, "https://x.com/home", "X login")
    end_at = time.time() + seconds
    last_notice = 0
    while time.time() < end_at:
        if is_probably_logged_in(driver):
            print("X/Twitter login session detected.")
            return
        remaining = int(end_at - time.time())
        if remaining // 15 != last_notice // 15:
            print(f"Still waiting for X/Twitter login session... {remaining}s remaining")
            last_notice = remaining
        time.sleep(2)
    print("Login wait finished. Continuing with the current browser session.")


def wait_for_x_unblocked(driver, seconds):
    if seconds <= 0:
        return False

    print(
        f"X/Twitter is showing rate limit/login wall. Please log in or resolve it within {seconds} seconds..."
    )
    safe_get(driver, "https://x.com/home", "X login")
    end_at = time.time() + seconds
    last_notice = 0
    while time.time() < end_at:
        if is_probably_logged_in(driver) and not is_rate_limited_or_blocked_on_x(driver):
            print("X/Twitter login/unblock detected.")
            return True
        remaining = int(end_at - time.time())
        if remaining // 15 != last_notice // 15:
            print(f"Still waiting for X/Twitter login/unblock... {remaining}s remaining")
            last_notice = remaining
        time.sleep(2)
    print("X/Twitter wait finished. Continuing with current page state.")
    return is_probably_logged_in(driver)


def remove_twitter_login_wall(driver):
    driver.execute_script(
        """
        const loginWords = [
          'sign in to x',
          'sign in',
          'log in',
          'create your account',
          'join x today',
          'masuk ke x',
          'masuk',
          'daftar'
        ];
        const looksLikeLoginWall = (el) => {
          const text = (el.innerText || '').trim().toLowerCase();
          return text && loginWords.some(word => text.includes(word));
        };
        const removeSafely = (el) => {
          if (!el || !looksLikeLoginWall(el)) return;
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
          .querySelectorAll('div[role="dialog"], div[aria-modal="true"], div[data-testid="sheetDialog"]')
          .forEach(removeSafely);

        document.querySelectorAll('button, div[role="button"]').forEach(el => {
          const label = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
          if (['close', 'tutup', 'not now', 'nanti saja'].includes(label)) {
            try { el.click(); } catch {}
          }
        });

        for (const node of [document.body, document.documentElement]) {
          node.style.overflow = 'auto';
          node.style.setProperty('overflow', 'auto', 'important');
        }
        """
    )


def twitter_search_queries(search_round=0):
    query_rounds = [
        [
            'site:x.com "Nadiem" "Chromebook"',
            'site:x.com "Nadiem Makarim" "Chromebook"',
            'site:x.com "pengadaan laptop" "Chromebook"',
            'site:x.com "korupsi Chromebook"',
            'site:twitter.com "Nadiem" "Chromebook"',
            '"x.com" "Nadiem" "Chromebook" "status"',
            '"twitter.com" "Nadiem Makarim" "Chromebook" "status"',
        ],
        [
            'site:x.com "Nadiem" "laptop Chromebook"',
            'site:x.com "Nadiem" "pengadaan Chromebook"',
            'site:x.com "Nadiem dituntut" "Chromebook"',
            'site:x.com "Nadiem Makarim dituntut"',
            'site:x.com "Rp5,6 triliun" "Nadiem"',
            'site:x.com "Kemendikbud" "Chromebook"',
            'site:twitter.com "pengadaan Chromebook" "Nadiem"',
            '"x.com" "Nadiem Makarim Dituntut 18 tahun"',
        ],
        [
            'site:x.com "kasus Chromebook" "Nadiem"',
            'site:x.com "korupsi laptop Chromebook"',
            'site:x.com "Mendikbudristek" "Chromebook"',
            'site:x.com "CDM" "Chromebook" "Nadiem"',
            'site:x.com "laptop Chromebook" "Kemendikbud"',
            'site:twitter.com "korupsi laptop Chromebook"',
            '"x.com" "Nadiem" "pengganti Rp5,6 triliun"',
            '"twitter.com" "Nadiem" "Chromebook" "Korupsi"',
        ],
        [
            'site:x.com "Nadiem" "laptop"',
            'site:x.com "Chromebook" "Kejagung"',
            'site:x.com "Nadiem" "Kejagung"',
            'site:x.com "Chromebook" "Kemendikbudristek"',
            'site:twitter.com "Nadiem" "Kejagung" "Chromebook"',
            '"x.com" "Nadiem" "18 tahun" "status"',
            '"x.com" "Chromebook" "status" "Nadiem"',
        ],
    ]
    if search_round < len(query_rounds):
        return query_rounds[search_round]
    return query_rounds[-1]


def harvest_twitter_urls_from_search_engines(driver, captcha_wait=180, search_round=0):
    queries = twitter_search_queries(search_round)
    providers = [
        ("Google", "https://www.google.com/search?q={query}"),
        ("Yahoo", "https://search.yahoo.com/search?p={query}"),
    ]

    records = []
    seen = set()
    print(f"Attempting to harvest X/Twitter post URLs from search engines (round {search_round + 1})...")
    for provider_name, template in providers:
        before = len(records)
        print(f"Trying {provider_name} Search...")
        for query in queries:
            try:
                safe_get(driver, template.format(query=quote_plus(query)), f"{provider_name} search")
                time.sleep(3)
                remove_twitter_login_wall(driver)
                page_text = driver.find_element(By.TAG_NAME, "body").text
                if is_search_blocked(page_text):
                    solved = wait_for_search_captcha(driver, provider_name, captcha_wait)
                    if not solved:
                        print(f"{provider_name} still appears blocked. Moving to next provider.")
                        break
                for link in driver.find_elements(By.TAG_NAME, "a"):
                    href = normalize_twitter_url(link.get_attribute("href"))
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword_from_query(query), href))
                for href in extract_twitter_urls_from_text(driver.page_source):
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword_from_query(query), href))
            except Exception as e:
                print(f"Warning: Failed to fetch {provider_name} query '{query}': {e}")
        found = len(records) - before
        if found:
            print(f"{provider_name} yielded {found} X/Twitter URLs.")
    return records


def harvest_twitter_urls_from_x_search(driver, max_urls=80):
    queries = [
        "Nadiem Chromebook",
        "Nadiem Makarim Chromebook",
        "pengadaan laptop Chromebook",
        "korupsi Chromebook",
        "Mendikbud Chromebook",
        "Kemendikbud Chromebook",
    ]
    records = []
    seen = set()
    print("Attempting to harvest X/Twitter URLs from X search...")
    for query in queries:
        try:
            url = f"https://x.com/search?q={quote_plus(query)}&src=typed_query&f=live"
            safe_get(driver, url, "X search")
            time.sleep(5)
            remove_twitter_login_wall(driver)
            for _ in range(8):
                for href in extract_twitter_urls_from_text(driver.page_source):
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword_from_query(query), href))
                        if len(records) >= max_urls:
                            return records
                driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.85));")
                time.sleep(1.5)
        except Exception as e:
            print(f"Warning: Failed to harvest X search query '{query}': {e}")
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
            keyword, url = "manual Twitter URL", stripped
        normalized = normalize_twitter_url(url)
        if normalized:
            records.append((keyword or "manual Twitter URL", normalized))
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


def click_show_more_replies(driver):
    return driver.execute_script(
        """
        const labels = ['show more replies', 'show replies', 'show more', 'lihat balasan', 'tampilkan balasan'];
        let clicked = 0;
        for (const el of document.querySelectorAll('div[role="button"], span[role="button"], button')) {
          const text = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
          if (labels.some(label => text.includes(label))) {
            try { el.click(); clicked += 1; if (clicked >= 4) break; } catch {}
          }
        }
        return clicked;
        """
    )


def scroll_replies(driver, rounds=12):
    body = driver.find_element(By.TAG_NAME, "body")
    for _ in range(rounds):
        remove_twitter_login_wall(driver)
        click_show_more_replies(driver)
        driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.85));")
        try:
            body.send_keys(Keys.PAGE_DOWN)
        except Exception:
            pass
        time.sleep(1.5)


def print_twitter_debug_snapshot(driver):
    try:
        debug = driver.execute_script(
            """
            const clean = value => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
            return {
              articles: document.querySelectorAll('article[data-testid="tweet"]').length,
              tweetText: document.querySelectorAll('[data-testid="tweetText"]').length,
              statusLinks: document.querySelectorAll('a[href*="/status/"]').length,
              bodySample: clean(document.body ? document.body.innerText : '').slice(0, 500),
              buttons: Array.from(document.querySelectorAll('div[role="button"], button'))
                .map(el => clean(el.innerText || el.getAttribute('aria-label') || ''))
                .filter(Boolean)
                .slice(0, 12)
            };
            """
        )
        print(
            "X/Twitter debug: "
            f"articles={debug.get('articles')}, "
            f"tweetText={debug.get('tweetText')}, "
            f"statusLinks={debug.get('statusLinks')}, "
            f"buttons={debug.get('buttons')}, "
            f"bodySample={debug.get('bodySample')}"
        )
    except Exception as e:
        print(f"X/Twitter debug failed: {e}")


def extract_tweet_replies_with_js(driver, post_url):
    rows = driver.execute_script(
        """
        const clean = value => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
        const usernameFromHref = href => {
          try {
            const u = new URL(href, location.href);
            const p = u.pathname.split('/').filter(Boolean);
            if (!u.hostname.includes('x.com') && !u.hostname.includes('twitter.com')) return '';
            if (p.length !== 1) return '';
            if (['home', 'search', 'explore', 'i', 'intent', 'messages', 'notifications'].includes(p[0])) return '';
            return p[0];
          } catch { return ''; }
        };
        const tweetIdFromHref = href => {
          try {
            const u = new URL(href, location.href);
            const m = u.pathname.match(/\\/status\\/(\\d+)/);
            return m ? m[1] : '';
          } catch { return ''; }
        };
        const metric = (article, testid) => {
          const el = article.querySelector(`[data-testid="${testid}"]`);
          const label = (el?.getAttribute('aria-label') || el?.innerText || '').trim();
          const m = label.match(/[\\d.,]+/);
          return m ? m[0] : '0';
        };

        const articles = Array.from(document.querySelectorAll('article[data-testid="tweet"]'));
        const out = [];
        for (const article of articles) {
          const statusLinks = Array.from(article.querySelectorAll('a[href*="/status/"]'));
          const statusHref = statusLinks.map(a => a.href).find(Boolean) || '';
          const tweetId = tweetIdFromHref(statusHref);
          const usernameLink = Array.from(article.querySelectorAll('a[href]')).find(a => usernameFromHref(a.href));
          const username = usernameFromHref(usernameLink?.href || '');
          const name = clean(usernameLink?.innerText || username);
          const text = clean(Array.from(article.querySelectorAll('[data-testid="tweetText"]')).map(el => el.innerText).join(' '));
          const time = article.querySelector('time')?.getAttribute('datetime') || '';
          if (!tweetId || !username || !text) continue;
          out.push({
            tweet_id: tweetId,
            username,
            display_name: name,
            text,
            published_at: time,
            like_count: metric(article, 'like'),
            reply_count: metric(article, 'reply')
          });
        }
        return out;
        """
    )

    parent_id = tweet_id_from_url(post_url)
    parsed = []
    seen = set()
    for row in rows:
        tweet_id = clean_text(row.get("tweet_id"))
        if not tweet_id or tweet_id == parent_id or tweet_id in seen:
            continue
        seen.add(tweet_id)
        text = clean_text(row.get("text"))
        if not text:
            continue
        parsed.append(
            {
                "platform": "twitter",
                "keyword": "",
                "post_url": post_url,
                "comment_id": f"x_{tweet_id}",
                "comment_text": text,
                "comment_author_username": clean_text(row.get("username")),
                "comment_author_name": clean_text(row.get("display_name")),
                "comment_published_at": clean_text(row.get("published_at")),
                "like_count": clean_text(row.get("like_count")) or "0",
                "reply_count": clean_text(row.get("reply_count")) or "0",
                "collected_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    return parsed


def scrape_twitter_replies(
    driver,
    url,
    keyword,
    max_comments,
    seen_comment_ids,
    published_after_ts,
    require_login,
    rate_limit_wait,
    reply_scroll_rounds,
):
    print(f"Opening X/Twitter URL: {url}")
    safe_get(driver, url, "X/Twitter post")
    time.sleep(6)
    remove_twitter_login_wall(driver)
    time.sleep(1)

    if is_rate_limited_or_blocked_on_x(driver):
        if wait_for_x_unblocked(driver, rate_limit_wait):
            safe_get(driver, url, "X/Twitter post after login")
            time.sleep(6)
            remove_twitter_login_wall(driver)
        else:
            print(f"Still blocked/rate limited on X/Twitter. Skipping: {url}")
            return []

    if require_login and not is_probably_logged_in(driver):
        raise RuntimeError(
            "X/Twitter login session was not detected. Jalankan: "
            "python collect_twitter_comments.py --no-headless --login-wait 180 "
            "--target-total-comments 250 --max-comments-per-post 50"
        )
    if not is_probably_logged_in(driver):
        print("Warning: X/Twitter login session not detected; trying public page mode like Threads.")

    if is_unavailable_x_post(driver):
        print(f"Skipping unavailable/private X post: {url}")
        return []

    try:
        parent_time = driver.find_element(By.CSS_SELECTOR, "article[data-testid='tweet'] time").get_attribute("datetime")
    except Exception:
        parent_time = ""
    parent_ts = parse_date_to_timestamp(parent_time)
    if published_after_ts and parent_ts and parent_ts < published_after_ts:
        print(f"Skipping old post ({parent_time}): {url}")
        return []

    scroll_replies(driver, rounds=reply_scroll_rounds)
    rows = extract_tweet_replies_with_js(driver, url)
    print(f"Extracted {len(rows)} X/Twitter reply candidates.")
    if not rows:
        print_twitter_debug_snapshot(driver)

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
    print(f"Loaded {len(seen_comment_ids)} existing X/Twitter replies from {args.output}")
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
            normalized = normalize_twitter_url(post_url)
            if normalized:
                seed_records.append(("manual Twitter URL", normalized))

        file_records = read_post_urls_file(args.urls_file)
        if file_records:
            print(f"Loaded {len(file_records)} X/Twitter URLs from {args.urls_file}")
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

            print(f"Prepared {len(prepared)} X/Twitter post URLs to inspect from {source_label}.")
            saved_this_batch = 0
            for keyword, post_url in prepared:
                if len(seen_comment_ids) >= args.target_total_comments:
                    print(f"Reached target total comments ({args.target_total_comments}). Stopping.")
                    break

                comments = scrape_twitter_replies(
                    driver=driver,
                    url=post_url,
                    keyword=keyword,
                    max_comments=args.max_comments_per_post,
                    seen_comment_ids=seen_comment_ids,
                    published_after_ts=published_after_ts,
                    require_login=args.require_login,
                    rate_limit_wait=args.rate_limit_wait,
                    reply_scroll_rounds=args.reply_scroll_rounds,
                )
                if comments:
                    append_rows(args.output, comments, COMMENT_FIELDNAMES, args.csv_delimiter)
                    total_new_saved += len(comments)
                    saved_this_batch += len(comments)
                    print(f"Saved {len(comments)} X/Twitter replies from {post_url}.")
                else:
                    print(f"No new replies found for {post_url}.")
                time.sleep(4)
            return saved_this_batch

        if seed_records:
            scrape_records(seed_records, "manual/file seeds")

        for search_round in range(args.max_search_rounds):
            if len(seen_comment_ids) >= args.target_total_comments:
                break

            search_records = harvest_twitter_urls_from_search_engines(
                driver,
                captcha_wait=args.captcha_wait,
                search_round=search_round,
            )
            x_search_records = []
            if args.use_x_search and is_probably_logged_in(driver):
                x_search_records = harvest_twitter_urls_from_x_search(
                    driver,
                    max_urls=80 + (search_round * 40),
                )

            batch_records = []
            seen_batch_urls = set()
            for record in search_records + x_search_records:
                if record[1] not in seen_batch_urls:
                    seen_batch_urls.add(record[1])
                    batch_records.append(record)

            if not batch_records:
                print(f"No X/Twitter post URLs found in search round {search_round + 1}.")
                continue

            before_total = len(seen_comment_ids)
            scrape_records(batch_records, f"search round {search_round + 1}")
            gained = len(seen_comment_ids) - before_total
            if gained == 0:
                print(f"Search round {search_round + 1} added 0 new replies; trying broader queries if available.")

        if len(seen_comment_ids) < args.target_total_comments:
            print(
                f"Target not reached yet: {len(seen_comment_ids)}/{args.target_total_comments}. "
                "Likely remaining search results are private, deleted, old, or rate-limited."
            )
    finally:
        driver.quit()

    print(f"\nDone! Scraped and saved {total_new_saved} new X/Twitter replies.")
    print(f"Total X/Twitter replies in {args.output}: {len(seen_comment_ids)}")


if __name__ == "__main__":
    main()
