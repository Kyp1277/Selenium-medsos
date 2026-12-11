import argparse
import base64
import csv
import hashlib
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import urlopen

# Auto-discover bundled local packages (.codex-python-packages) if present
_LOCAL_PACKAGES = Path(__file__).resolve().parent / ".codex-python-packages"
if _LOCAL_PACKAGES.is_dir() and str(_LOCAL_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_LOCAL_PACKAGES))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from selenium import webdriver
from selenium.common.exceptions import (
    InvalidSessionIdException,
    NoSuchWindowException,
    SessionNotCreatedException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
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

RESERVED_IG_PATHS = {
    "p",
    "reel",
    "reels",
    "tv",
    "explore",
    "accounts",
    "direct",
    "stories",
    "about",
    "legal",
    "developer",
    "privacy",
    "terms",
    "session",
    "challenge",
    "audio",
    "locations",
    "directory",
    "topics",
    "web",
    "api",
    "graphql",
    "nll",
}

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


def contains_emoji(text):
    return bool(EMOJI_RE.search(text or ""))


def is_browser_closed_error(exc):
    if isinstance(exc, (InvalidSessionIdException, NoSuchWindowException)):
        return True
    msg = str(exc).lower()
    markers = [
        "target window already closed",
        "no such window",
        "web view not found",
        "invalid session id",
        "disconnected",
        "not connected to devtools",
        "chrome not reachable",
    ]
    return any(marker in msg for marker in markers)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Pengumpul komentar Instagram menggunakan Selenium. "
            "Mendukung link post/reel langsung, profil @username, hashtag, dan pencarian keyword."
        ),
        formatter_class=argparse.RawTextHelpFormatter,
        epilog=(
            "Contoh pemakaian mudah:\n"
            "  1. Mode interaktif (paling mudah, tinggal pilih menu):\n"
            "     python collect_instagram_comments.py -i\n\n"
            "  2. Login sekali saja (sesi tersimpan otomatis untuk run berikutnya):\n"
            "     python collect_instagram_comments.py --login-only\n\n"
            "  3. Ambil komentar dari 1 atau beberapa link Post/Reel:\n"
            "     python collect_instagram_comments.py --no-headless --url \"https://www.instagram.com/p/SHORTCODE/\"\n\n"
            "  4. Ambil komentar dari daftar link di instagram_urls.txt saja (tanpa Google search):\n"
            "     python collect_instagram_comments.py --no-headless --urls-only\n\n"
            "  5. Ambil komentar dari akun/profil Instagram tertentu:\n"
            "     python collect_instagram_comments.py --no-headless --profile kompascom --max-new-comments 100\n\n"
            "  6. Ambil komentar khusus yang mengandung emoji saja:\n"
            "     python collect_instagram_comments.py --no-headless --urls-only --emoji-only\n"
        ),
    )
    parser.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Jalankan menu interaktif Bahasa Indonesia (mudah dipakai tanpa hafal argumen).",
    )
    parser.add_argument(
        "--login-only",
        action="store_true",
        help="Buka Chrome untuk login Instagram lalu simpan sesi ke folder profil dan keluar.",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "urls", "profiles", "instagram", "search"],
        default="",
        help=(
            "Sumber post Instagram:\n"
            "  urls      : Hanya dari --url/--post-url dan instagram_urls.txt\n"
            "  profiles  : Hanya dari --profile dan instagram_profiles.txt\n"
            "  instagram : Cari langsung lewat pencarian/hashtag internal Instagram\n"
            "  search    : Cari lewat Google/Yahoo + fallback profil\n"
            "  auto      : Otomatis (jika --url/--profile/--hashtag diisi, fokus ke situ;\n"
            "              jika tidak, baca instagram_urls.txt lalu lanjut pencarian keyword)"
        ),
    )
    parser.add_argument(
        "--urls-only",
        action="store_true",
        help="Hanya scrape URL dari --url/--post-url dan instagram_urls.txt (tanpa pencarian Google/Yahoo).",
    )
    parser.add_argument(
        "--output",
        default="data/raw/instagram_comments.csv",
        help="Path file CSV output (default: data/raw/instagram_comments.csv).",
    )
    parser.add_argument(
        "--fresh",
        "--overwrite",
        action="store_true",
        dest="fresh",
        help="Mulai file CSV output baru dari nol (timpa file output lama jika sudah ada).",
    )
    parser.add_argument(
        "--target-total-comments",
        type=int,
        default=280,
        help="Target total komentar unik di file CSV (existing + baru).",
    )
    parser.add_argument(
        "--max-new-comments",
        type=int,
        default=0,
        help="Batas komentar BARU pada sesi ini (0 = ikuti --target-total-comments).",
    )
    parser.add_argument(
        "--strict-total-target",
        action="store_true",
        help="Tetap berhenti jika isi CSV lama sudah memenuhi --target-total-comments meskipun --url diberikan.",
    )
    parser.add_argument(
        "--max-comments-per-post",
        type=int,
        default=100,
        help="Maksimal komentar yang diambil dari tiap post/reel (default: 100).",
    )
    parser.add_argument(
        "--emoji-only",
        action="store_true",
        help="Hanya simpan komentar yang mengandung emoji (default: simpan semua komentar).",
    )
    parser.add_argument(
        "--all-comments",
        action="store_false",
        dest="emoji_only",
        help="Simpan semua komentar baik beremoji maupun teks biasa (default).",
    )
    parser.add_argument(
        "--include-replies",
        action="store_true",
        default=True,
        help="Ikut membuka dan mengambil balasan komentar / replies (default: aktif).",
    )
    parser.add_argument(
        "--no-replies",
        action="store_false",
        dest="include_replies",
        help="Jangan klik tombol 'Lihat balasan' / 'View replies'.",
    )
    parser.add_argument(
        "--csv-delimiter",
        default=";",
        help="Pemisah kolom CSV (default ';' agar rapi dibuka di Excel Indonesia).",
    )
    parser.add_argument(
        "--published-after",
        default="",
        help="Filter opsional tanggal post minimal dalam format ISO, misal 2026-01-01T00:00:00Z (default: tanpa batas tanggal).",
    )
    parser.add_argument(
        "--url",
        "--post-url",
        action="append",
        default=[],
        dest="post_url",
        help="Link post/reel/profil Instagram. Bisa dipakai berkali-kali.",
    )
    parser.add_argument(
        "--profile",
        action="append",
        default=[],
        help="Username atau link profil Instagram (contoh: kompascom atau https://www.instagram.com/kompascom/).",
    )
    parser.add_argument(
        "--hashtag",
        action="append",
        default=[],
        help="Hashtag Instagram untuk dicari post-nya (contoh: chromebook atau #chromebook).",
    )
    parser.add_argument(
        "--keyword",
        action="append",
        default=[],
        help="Keyword pencarian tambahan langsung dari command line.",
    )
    parser.add_argument(
        "--urls-file",
        default="instagram_urls.txt",
        help="File teks daftar URL post/reel/profil Instagram (default: instagram_urls.txt).",
    )
    parser.add_argument(
        "--keywords-file",
        default="instagram_keywords.txt",
        help="File teks daftar keyword pencarian (default: instagram_keywords.txt).",
    )
    parser.add_argument(
        "--profiles-file",
        default="instagram_profiles.txt",
        help="File teks daftar profil Instagram (format: keyword;https://www.instagram.com/nama_akun/ atau @nama_akun).",
    )
    parser.add_argument(
        "--fallback-posts-per-profile",
        "--posts-per-profile",
        type=int,
        default=20,
        dest="fallback_posts_per_profile",
        help="Maksimal post/reel terbaru yang diambil dari setiap profil (default: 20).",
    )
    parser.add_argument(
        "--fallback-profile-scrolls",
        type=int,
        default=8,
        help="Maksimal scroll saat membuka halaman profil/hashtag (default: 8).",
    )
    parser.add_argument(
        "--max-search-rounds",
        type=int,
        default=10,
        help="Maksimal putaran pencarian keyword jika target komentar belum tercapai.",
    )
    parser.add_argument(
        "--comment-scroll-rounds",
        type=int,
        default=25,
        help="Maksimal putaran scroll komentar di dalam tiap post/reel (otomatis berhenti lebih cepat jika sudah mentok).",
    )
    parser.add_argument(
        "--user-data-dir",
        default="data/chrome_instagram_profile",
        help="Folder profil Chrome agar sesi login Instagram tersimpan otomatis.",
    )
    parser.add_argument(
        "--profile-directory",
        default="",
        help="Nama sub-profil Chrome opsional, misalnya 'Default' atau 'Profile 1'.",
    )
    parser.add_argument(
        "--debugger-address",
        default="",
        help="Hubungkan ke Chrome yang sudah terbuka (remote debugging), misal 127.0.0.1:9222.",
    )
    parser.add_argument(
        "--attach-chrome",
        action="store_true",
        help="Shortcut untuk menghubungkan ke Chrome remote debugging di 127.0.0.1:9222.",
    )
    parser.add_argument(
        "--login-wait",
        type=int,
        default=0,
        help="Detik waktu tunggu login manual (pada --no-headless otomatis menunggu hingga 180 detik jika belum login).",
    )
    parser.add_argument(
        "--no-auto-login-wait",
        action="store_true",
        help="Matikan tunggu login otomatis saat menjalankan --no-headless.",
    )
    parser.add_argument(
        "--allow-public-scrape",
        action="store_true",
        help="Tetap lanjut mencoba scrape publik meskipun sesi login Instagram tidak terdeteksi.",
    )
    parser.add_argument(
        "--use-instagram-search",
        action="store_true",
        help="Gunakan pencarian & hashtag internal Instagram (tanpa Google/Yahoo).",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=True,
        help="Jalankan Chrome tanpa jendela (headless).",
    )
    parser.add_argument(
        "--no-headless",
        "--visible",
        action="store_false",
        dest="headless",
        help="Tampilkan jendela Chrome (direkomendasikan untuk login awal atau pantau proses).",
    )
    parser.add_argument(
        "--captcha-wait",
        type=int,
        default=120,
        help="Detik tunggu maksimal saat pengguna menyelesaikan halaman verifikasi di browser yang tampil (--no-headless).",
    )
    return parser.parse_args(argv)


def clean_text(text):
    if not text:
        return ""
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def split_cli_items(values):
    result = []
    for item in values or []:
        if not item:
            continue
        for part in re.split(r"[\r\n]+", str(item)):
            cleaned = part.strip()
            if cleaned:
                result.append(cleaned)
    return result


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
    """Normalize any Instagram post/reel/tv URL (including /username/p/CODE/ and /reels/CODE/)."""
    if not url:
        return ""

    raw = unquote(str(url)).strip()
    if not raw:
        return ""

    # Support bare shortcode if clearly formatted with prefix shortcode:XXXX
    if raw.startswith("shortcode:"):
        code = raw.split(":", 1)[1].strip().strip("/")
        if re.fullmatch(r"[A-Za-z0-9_-]{8,20}", code):
            return f"https://www.instagram.com/p/{code}/"

    if raw.startswith("/"):
        raw = "https://www.instagram.com" + raw
    elif raw.startswith(("instagram.com/", "www.instagram.com/", "instagr.am/")):
        raw = "https://" + raw

    parsed = urlparse(raw)
    query = parse_qs(parsed.query)

    redirect_candidates = []
    for key in ("q", "url", "u", "uddg", "RU"):
        redirect_candidates.extend(query.get(key, []))

    for candidate in redirect_candidates:
        decoded_candidate = unquote(candidate)
        if "instagram.com" in decoded_candidate or "instagr.am" in decoded_candidate:
            direct = normalize_instagram_url(decoded_candidate)
            if direct:
                return direct

        bing_decoded = decode_bing_redirect(decoded_candidate)
        if "instagram.com" in bing_decoded:
            direct = normalize_instagram_url(bing_decoded)
            if direct:
                return direct

    host = parsed.netloc.lower()
    if "instagram.com" not in host and "instagr.am" not in host:
        return ""

    path = parsed.path.rstrip("/")
    match = re.search(r"/(?:[A-Za-z0-9._]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)", path)
    if not match:
        return ""

    kind = "reel" if match.group(1) == "reels" else match.group(1)
    shortcode = match.group(2)
    return f"https://www.instagram.com/{kind}/{shortcode}/"


def normalize_instagram_profile_url(value):
    """Normalize @username, username, or https://www.instagram.com/username/ into a canonical profile URL."""
    if not value:
        return ""
    raw = unquote(str(value)).strip()
    if not raw or raw.startswith("#"):
        return ""

    # If it's actually a post/reel URL, it's not a profile URL
    if normalize_instagram_url(raw):
        return ""

    if raw.startswith("@"):
        username = raw[1:].strip().strip("/")
        if re.fullmatch(r"[A-Za-z0-9._]{1,30}", username) and username.lower() not in RESERVED_IG_PATHS:
            return f"https://www.instagram.com/{username}/"
        return ""

    if "://" not in raw and "/" not in raw and not raw.endswith(".txt"):
        if re.fullmatch(r"[A-Za-z0-9._]{1,30}", raw) and raw.lower() not in RESERVED_IG_PATHS:
            return f"https://www.instagram.com/{raw}/"

    if raw.startswith(("instagram.com/", "www.instagram.com/")):
        raw = "https://" + raw

    parsed = urlparse(raw)
    if "instagram.com" not in parsed.netloc.lower():
        return ""

    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        return ""
    first = parts[0]
    if first.lower() in RESERVED_IG_PATHS:
        return ""
    if len(parts) >= 2 and parts[1].lower() in {"p", "reel", "reels", "tv"}:
        return ""
    if re.fullmatch(r"[A-Za-z0-9._]{1,30}", first):
        return f"https://www.instagram.com/{first}/"
    return ""


def normalize_hashtag(value):
    if not value:
        return ""
    cleaned = re.sub(r"\s+", "", str(value).strip().lstrip("#"))
    cleaned = re.sub(r"[^\w]", "", cleaned)
    return cleaned.lower()


def extract_instagram_urls_from_text(text):
    if not text:
        return []

    candidates = set()
    decoded = unquote(text)
    patterns = [
        r"https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9._]+/)?(?:p|reel|reels|tv)/[A-Za-z0-9_-]+/?",
        r"(?:www\.)?instagram\.com/(?:[A-Za-z0-9._]+/)?(?:p|reel|reels|tv)/[A-Za-z0-9_-]+/?",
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
    match = re.search(r"/(?:p|reel|reels|tv)/([^/?#]+)/?", url)
    if match:
        return match.group(1)
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def cleanup_stale_profile_locks(profile_path):
    """Remove stale DevToolsActivePort file that can cause Chrome SessionNotCreatedException after an unclean shutdown."""
    devtools_port_file = Path(profile_path) / "DevToolsActivePort"
    if devtools_port_file.exists():
        try:
            devtools_port_file.unlink()
        except OSError:
            pass


def _ensure_localhost_no_proxy():
    """Ensure local WebDriver HTTP traffic to 127.0.0.1/localhost bypasses any active HTTP proxy."""
    for env_key in ("NO_PROXY", "no_proxy"):
        current = os.environ.get(env_key, "")
        tokens = [t.strip() for t in current.split(",") if t.strip()]
        changed = False
        for host in ("127.0.0.1", "localhost"):
            if host not in tokens:
                tokens.append(host)
                changed = True
        if changed:
            os.environ[env_key] = ",".join(tokens)


def build_chrome_options(headless=True, user_data_dir="", profile_directory=""):
    chrome_options = Options()
    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1366,1024")
    chrome_options.add_argument("--lang=id-ID")
    chrome_options.page_load_strategy = "eager"
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)
    if user_data_dir:
        profile_path = Path(user_data_dir).resolve()
        profile_path.mkdir(parents=True, exist_ok=True)
        cleanup_stale_profile_locks(profile_path)
        chrome_options.add_argument(f"--user-data-dir={profile_path}")
    if profile_directory:
        chrome_options.add_argument(f"--profile-directory={profile_directory}")
    chrome_options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    return chrome_options


def _resolve_chromedriver_binary(installed_path):
    """Work around webdriver-manager bug on Windows returning THIRD_PARTY_NOTICES.chromedriver instead of chromedriver.exe."""
    candidate = Path(installed_path)
    if os.name == "nt" and candidate.suffix.lower() != ".exe":
        sibling = candidate.with_name("chromedriver.exe")
        if sibling.exists():
            return str(sibling)
        for found in candidate.parent.rglob("chromedriver.exe"):
            return str(found)
    return str(candidate)


def _instantiate_chrome(chrome_options):
    _ensure_localhost_no_proxy()
    if os.environ.get("SKIP_WEBDRIVER_MANAGER") == "1":
        return webdriver.Chrome(options=chrome_options)
    try:
        return webdriver.Chrome(options=chrome_options)
    except WebDriverException:
        driver_binary = _resolve_chromedriver_binary(ChromeDriverManager().install())
        service = Service(driver_binary)
        return webdriver.Chrome(service=service, options=chrome_options)


def setup_driver(headless=True, user_data_dir="", profile_directory="", debugger_address=""):
    if debugger_address:
        try:
            with urlopen(f"http://{debugger_address}/json", timeout=3) as response:
                response.read(1)
        except Exception as exc:
            raise RuntimeError(
                f"Tidak dapat terhubung ke Chrome remote debugging di {debugger_address}.\n"
                "Pastikan Chrome sudah dibuka dengan remote debugging port 9222, misalnya:\n"
                "  powershell -ExecutionPolicy Bypass -File .\\start_chrome_debug_person1.ps1\n"
                f"Lalu jalankan lagi dengan --debugger-address {debugger_address}"
            ) from exc

        attach_options = Options()
        attach_options.add_experimental_option("debuggerAddress", debugger_address)
        driver = _instantiate_chrome(attach_options)
        driver.set_page_load_timeout(35)
        return driver

    chrome_options = build_chrome_options(
        headless=headless,
        user_data_dir=user_data_dir,
        profile_directory=profile_directory,
    )
    try:
        driver = _instantiate_chrome(chrome_options)
    except SessionNotCreatedException as exc:
        raise RuntimeError(
            f"Gagal membuka profil Chrome di '{user_data_dir}'.\n"
            "Penyebab paling umum: masih ada jendela Chrome lain yang sedang memakai folder profil tersebut.\n"
            "Solusi:\n"
            "  1. Tutup jendela Chrome scraper yang masih terbuka, lalu jalankan ulang; ATAU\n"
            "  2. Gunakan folder profil lain dengan --user-data-dir data/chrome_instagram_profile2; ATAU\n"
            "  3. Hubungkan ke Chrome yang sedang aktif dengan --attach-chrome."
        ) from exc

    driver.set_page_load_timeout(35)
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": (
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                )
            },
        )
    except Exception:
        pass
    return driver


def safe_get(driver, url, label="page"):
    try:
        driver.get(url)
        return True
    except TimeoutException:
        print(f"Peringatan: Timeout saat memuat {label}: {url}")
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


def load_keywords(path, extra_keywords=None):
    items = []
    keyword_path = Path(path) if path else None
    if keyword_path and keyword_path.exists():
        items.extend(
            line.strip()
            for line in keyword_path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    if extra_keywords:
        items.extend(split_cli_items(extra_keywords))

    unique = []
    seen = set()
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def is_search_blocked(page_text):
    lowered = (page_text or "").lower()
    blocked_markers = [
        "captcha",
        "unusual traffic",
        "our systems have detected",
        "verify you are human",
        "checking your browser",
    ]
    return any(marker in lowered for marker in blocked_markers)


def wait_for_user_verification_if_visible(driver, provider_name, seconds, headless=True):
    """Never bypass CAPTCHAs; if blocked in headless mode stop immediately, if visible let the user complete it if they wish."""
    if headless or seconds <= 0:
        print(
            f"{provider_name} menampilkan halaman verifikasi/anti-bot. "
            "Melewati provider ini (jalankan --no-headless atau gunakan --use-instagram-search / --urls-only)."
        )
        return False

    print(
        f"{provider_name} membutuhkan verifikasi manual di jendela browser. "
        f"Silakan selesaikan secara manual dalam {seconds} detik (atau biarkan untuk lanjut ke fallback)..."
    )
    end_at = time.time() + seconds
    last_notice = 0
    while time.time() < end_at:
        try:
            page_text = driver.find_element(By.TAG_NAME, "body").text
            if not is_search_blocked(page_text):
                print(f"Halaman {provider_name} sudah terbuka. Melanjutkan...")
                return True
        except Exception as exc:
            if is_browser_closed_error(exc):
                raise
        remaining = int(end_at - time.time())
        if remaining // 15 != last_notice // 15:
            print(f"Menunggu verifikasi manual {provider_name}... sisa {remaining} detik")
            last_notice = remaining
        time.sleep(2)
    return False


def fallback_instagram_urls(path, extra_profiles=None):
    records = []
    profiles_path = Path(path) if path else None
    lines = []
    if profiles_path and profiles_path.exists():
        lines.extend(profiles_path.read_text(encoding="utf-8-sig").splitlines())
    if extra_profiles:
        lines.extend(split_cli_items(extra_profiles))

    seen = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ";" in stripped:
            keyword, raw_target = [part.strip() for part in stripped.split(";", 1)]
        else:
            keyword, raw_target = "", stripped

        profile_url = normalize_instagram_profile_url(raw_target)
        if profile_url and profile_url not in seen:
            seen.add(profile_url)
            username = profile_url.rstrip("/").split("/")[-1]
            records.append((keyword or f"@{username}", profile_url))
            continue

        post_url = normalize_instagram_url(raw_target)
        if post_url and post_url not in seen:
            seen.add(post_url)
            records.append((keyword or "manual Instagram profile", post_url))

    return records


def read_targets_file(file_path):
    """
    Read instagram_urls.txt supporting:
      - Direct post/reel URLs (with or without 'keyword;' prefix)
      - Profile URLs or @username (automatically expanded into posts!)
      - #hashtag lines
    """
    path = Path(file_path) if file_path else None
    if not path or not path.exists():
        return [], [], []

    post_records = []
    profile_records = []
    hashtag_records = []

    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("# "):
            continue
        # Comment lines start with '#' followed by space or explanatory comment words;
        # Single-token '#hashtag' without spaces is treated as a hashtag target!
        if stripped.startswith("#"):
            if " " not in stripped and len(stripped) > 1:
                tag = normalize_hashtag(stripped)
                if tag:
                    hashtag_records.append((f"#{tag}", tag))
            continue

        if ";" in stripped:
            keyword, target = [part.strip() for part in stripped.split(";", 1)]
        else:
            keyword, target = "", stripped

        if target.startswith("#") and " " not in target:
            tag = normalize_hashtag(target)
            if tag:
                hashtag_records.append((keyword or f"#{tag}", tag))
            continue

        normalized_post = normalize_instagram_url(target)
        if normalized_post:
            post_records.append((keyword or "manual Instagram URL", normalized_post))
            continue

        normalized_profile = normalize_instagram_profile_url(target)
        if normalized_profile:
            username = normalized_profile.rstrip("/").split("/")[-1]
            profile_records.append((keyword or f"@{username}", normalized_profile))
            continue

        print(f"Peringatan: Melewati baris URL tidak dikenali di {file_path}: {stripped}")

    return post_records, profile_records, hashtag_records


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


def harvest_posts_from_hashtag(driver, hashtag, label="", limit=40, scroll_rounds=6):
    tag = normalize_hashtag(hashtag)
    if not tag:
        return []
    keyword_label = label or f"#{tag}"
    url = f"https://www.instagram.com/explore/tags/{tag}/"
    print(f"Membuka halaman hashtag Instagram #{tag}: {url}")
    safe_get(driver, url, f"Instagram hashtag #{tag}")
    time.sleep(5)
    remove_instagram_login_wall(driver)

    records = []
    seen = set()
    for _ in range(max(1, scroll_rounds)):
        for link in driver.find_elements(By.TAG_NAME, "a"):
            try:
                href = normalize_instagram_url(link.get_attribute("href"))
            except StaleElementReferenceException:
                continue
            if href and href not in seen:
                seen.add(href)
                records.append((keyword_label, href))
                if len(records) >= limit:
                    return records
        for href in extract_instagram_urls_from_text(driver.page_source):
            if href and href not in seen:
                seen.add(href)
                records.append((keyword_label, href))
                if len(records) >= limit:
                    return records
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(1.5)
    print(f"Ditemukan {len(records)} post/reel dari hashtag #{tag}.")
    return records


def harvest_instagram_urls_from_instagram_search(driver, keywords, max_urls=80, search_round=0):
    records = []
    seen = set()
    print("Mencari URL post/reel langsung dari pencarian internal Instagram...")

    safe_get(driver, "https://www.instagram.com/", "Instagram main page")
    time.sleep(4)

    from social_auto_login import _first

    for keyword in keywords:
        if keyword.startswith("#") and " " not in keyword:
            tag_records = harvest_posts_from_hashtag(
                driver,
                keyword,
                label=keyword,
                limit=max(15, max_urls // max(1, len(keywords))),
                scroll_rounds=4 + search_round * 2,
            )
            for kw, href in tag_records:
                if href not in seen:
                    seen.add(href)
                    records.append((kw, href))
                    if len(records) >= max_urls:
                        return records
            continue

        try:
            search_button = _first(
                driver,
                [
                    "svg[aria-label='Search']",
                    "svg[aria-label='Cari']",
                    "a[href='/search/']",
                    "div[role='button'] svg[aria-label='Search']",
                ],
            )
            if search_button:
                try:
                    search_button.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", search_button)
                time.sleep(1.8)

            search_input = _first(
                driver,
                [
                    "input[aria-label='Search input']",
                    "input[placeholder='Search']",
                    "input[placeholder='Cari']",
                ],
            )
            if not search_input:
                safe_get(driver, "https://www.instagram.com/explore/", "Instagram explore page")
                time.sleep(3.5)
                search_input = _first(
                    driver,
                    [
                        "input[aria-label='Search input']",
                        "input[placeholder='Search']",
                        "input[placeholder='Cari']",
                    ],
                )

            if search_input:
                try:
                    search_input.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", search_input)
                time.sleep(0.4)
                search_input.send_keys(Keys.CONTROL, "a")
                search_input.send_keys(keyword)
                search_input.send_keys(Keys.ENTER)
                time.sleep(3.5)

                for link in driver.find_elements(By.TAG_NAME, "a"):
                    try:
                        href = normalize_instagram_url(link.get_attribute("href"))
                    except StaleElementReferenceException:
                        continue
                    if href and href not in seen:
                        seen.add(href)
                        records.append((keyword, href))
                        if len(records) >= max_urls:
                            return records
        except Exception as exc:
            if is_browser_closed_error(exc):
                raise
            print(f"Peringatan: Pencarian langsung Instagram gagal untuk '{keyword}': {exc}")

    if not records:
        print("Mencoba pencarian halaman Hashtag Instagram dari keyword...")
        for keyword in keywords:
            candidates = []
            joined = normalize_hashtag(keyword)
            if joined:
                candidates.append(joined)
            words = [normalize_hashtag(w) for w in keyword.split() if len(normalize_hashtag(w)) >= 4]
            if len(words) >= 2:
                candidates.append("".join(words[:2]))

            seen_tags = set()
            for tag in candidates:
                if not tag or tag in seen_tags:
                    continue
                seen_tags.add(tag)
                try:
                    tag_records = harvest_posts_from_hashtag(
                        driver,
                        tag,
                        label=keyword,
                        limit=max_urls - len(records),
                        scroll_rounds=3 + (search_round * 3),
                    )
                    for kw, href in tag_records:
                        if href not in seen:
                            seen.add(href)
                            records.append((kw, href))
                            if len(records) >= max_urls:
                                return records
                except Exception as exc:
                    if is_browser_closed_error(exc):
                        raise
                    print(f"Peringatan: Pencarian hashtag '#{tag}' gagal: {exc}")

    return records


def harvest_instagram_urls(
    driver,
    keywords,
    profiles_file,
    captcha_wait=120,
    search_round=0,
    headless=True,
):
    queries = instagram_search_queries(keywords, search_round)
    records = []
    seen_urls = set()

    providers = [
        ("Yahoo", "https://search.yahoo.com/search?p={query}"),
        ("Google", "https://www.google.com/search?q={query}"),
    ]

    print(f"Mencari URL post/reel Instagram lewat mesin pencari (putaran {search_round + 1})...")
    for provider_name, template in providers:
        provider_found_before = len(records)
        print(f"Mencoba {provider_name} Search...")
        for keyword, query in queries:
            try:
                search_url = template.format(query=quote_plus(query))
                safe_get(driver, search_url, f"{provider_name} search")
                time.sleep(2.5)

                page_text = driver.find_element(By.TAG_NAME, "body").text
                if is_search_blocked(page_text):
                    solved = wait_for_user_verification_if_visible(
                        driver,
                        provider_name,
                        captcha_wait,
                        headless=headless,
                    )
                    if not solved:
                        break

                for link in driver.find_elements(By.TAG_NAME, "a"):
                    try:
                        href = normalize_instagram_url(link.get_attribute("href"))
                    except StaleElementReferenceException:
                        continue
                    if not href or href in seen_urls:
                        continue
                    seen_urls.add(href)
                    records.append((keyword, href))

                for href in extract_instagram_urls_from_text(driver.page_source):
                    if href in seen_urls:
                        continue
                    seen_urls.add(href)
                    records.append((keyword, href))
            except Exception as exc:
                if is_browser_closed_error(exc):
                    raise
                print(f"Peringatan: Gagal mengambil hasil {provider_name} untuk '{query}': {exc}")

        found_now = len(records) - provider_found_before
        if found_now:
            print(f"{provider_name} menemukan {found_now} URL Instagram.")

    if records:
        print(f"Total menemukan {len(records)} URL Instagram unik dari mesin pencari.")
        return records

    print("Mesin pencari tidak mengembalikan URL post. Mencoba pencarian hashtag Instagram & profil cadangan...")
    ig_records = harvest_instagram_urls_from_instagram_search(
        driver,
        keywords=keywords,
        max_urls=60,
        search_round=search_round,
    )
    if ig_records:
        return ig_records

    return fallback_instagram_urls(profiles_file)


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
    author = clean_text(row.get("comment_author_username", "")).lower()
    comment_text = normalize_comment_for_dedupe(row.get("comment_text", ""))
    if not post_url or not comment_text:
        return ""
    if author:
        return f"{post_url}|{author}|{comment_text}"
    return f"{post_url}|{comment_text}"


def existing_comment_content_keys(output_path, delimiter):
    path = Path(output_path)
    if not path.exists():
        return set(), set()

    keys = set()
    legacy_keys = set()
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        for row in reader:
            key = instagram_comment_content_key(row)
            if key:
                keys.add(key)
            post_url = normalize_instagram_url(row.get("post_url", "")) or clean_text(row.get("post_url", ""))
            comment_text = normalize_comment_for_dedupe(row.get("comment_text", ""))
            if post_url and comment_text:
                legacy_keys.add(f"{post_url}|{comment_text}")
    return keys, legacy_keys


def append_rows(output_path, rows, fieldnames, delimiter):
    if not rows:
        return
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    for attempt in range(5):
        try:
            file_exists = path.exists() and path.stat().st_size > 0
            with path.open("a", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=delimiter)
                if not file_exists:
                    writer.writeheader()
                writer.writerows(rows)
            return
        except PermissionError as exc:
            if attempt == 4:
                raise
            print(
                f"File {output_path} sedang dikunci (mungkin terbuka di Excel), mencoba lagi dalam 1 detik... ({exc})"
            )
            time.sleep(1)


def remove_instagram_login_wall(driver):
    try:
        driver.execute_script(
            """
            const looksLikeLoginWall = (el) => {
                const text = (el.innerText || '').toLowerCase();
                if (!text || text.length > 1500) return false;
                return (
                    text.includes('log in') ||
                    text.includes('sign up') ||
                    text.includes('masuk') ||
                    text.includes('daftar') ||
                    text.includes('lanjutkan sebagai') ||
                    text.includes('continue as') ||
                    text.includes('see more from') ||
                    text.includes('lihat lainnya dari')
                );
            };

            // Only remove blocking login overlay dialogs, NEVER remove a post/comment dialog!
            document.querySelectorAll('div[role="dialog"], div[aria-modal="true"]').forEach(dialog => {
                const hasComments = dialog.querySelectorAll('time, ul li').length >= 2;
                const hasLoginInputs = Boolean(
                    dialog.querySelector('input[name="username"], input[name="password"], input[type="password"]')
                );
                if (!hasComments && (hasLoginInputs || looksLikeLoginWall(dialog))) {
                    dialog.remove();
                }
            });

            document.querySelectorAll('body > div').forEach(el => {
                const style = window.getComputedStyle(el);
                if (style.position === 'fixed' && looksLikeLoginWall(el) && !el.querySelector('main, article')) {
                    el.remove();
                }
            });

            document.querySelectorAll('button, div[role="button"]').forEach(el => {
                const text = (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
                if (
                    text === 'not now' ||
                    text === 'nanti saja' ||
                    text === 'lain kali'
                ) {
                    try { el.click(); } catch (err) {}
                }
            });

            for (const node of [document.body, document.documentElement]) {
                if (node) {
                    node.style.setProperty('overflow', 'auto', 'important');
                    node.style.setProperty('position', 'static', 'important');
                }
            }
            """
        )
    except Exception:
        pass


def is_probably_logged_in(driver):
    try:
        state = driver.execute_script(
            """
            const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
            const cookies = document.cookie || '';
            const labels = Array.from(document.querySelectorAll('svg[aria-label], [aria-label]'))
                .map(el => (el.getAttribute('aria-label') || '').toLowerCase());
            const links = Array.from(document.querySelectorAll('a[href]'))
                .map(el => {
                    try { return new URL(el.href, location.href).pathname; }
                    catch (err) { return el.getAttribute('href') || ''; }
                });
            return {
                currentUrl: location.href,
                hasDsUserId: cookies.includes('ds_user_id='),
                bodyText: clean(document.body ? document.body.innerText : '').toLowerCase(),
                hasLoginForm: Boolean(
                    document.querySelector('input[name="username"], input[name="password"], input[type="password"]')
                ),
                hasCommentComposer: Boolean(
                    document.querySelector('textarea[aria-label], textarea[placeholder], form textarea')
                ),
                hasLoggedInNav: Boolean(
                    links.some(path => ['/direct/inbox/', '/accounts/edit/'].includes(path)) ||
                    links.some(path => path.startsWith('/direct/')) ||
                    labels.some(label =>
                        ['home', 'beranda', 'new post', 'postingan baru', 'direct', 'pesan', 'notifications', 'notifikasi', 'profile', 'profil', 'settings', 'pengaturan']
                            .some(marker => label === marker || label.includes(marker))
                    )
                )
            };
            """
        )
    except Exception:
        return False

    current_url = str(state.get("currentUrl") or "").lower()
    if state.get("hasLoginForm") or "/accounts/login" in current_url or "/challenge/" in current_url:
        return False
    if state.get("hasDsUserId") or state.get("hasLoggedInNav") or state.get("hasCommentComposer"):
        return True

    body_text = str(state.get("bodyText") or "").lower()
    if "log in" in body_text and "sign up" in body_text:
        return False
    if "masuk" in body_text and "daftar" in body_text:
        return False

    return False


def ensure_instagram_session(
    driver,
    login_wait=0,
    headless=True,
    allow_public_scrape=False,
    auto_login_wait_when_visible=True,
    login_only=False,
):
    """
    Check if Instagram session is already active; if not:
      1. Try auto_login_instagram() using social_accounts.env if credentials exist.
      2. Wait for manual login when login_only, login_wait > 0, or visible mode (--no-headless).
    """
    safe_get(driver, "https://www.instagram.com/", "Instagram home")
    time.sleep(3.5)
    remove_instagram_login_wall(driver)

    if is_probably_logged_in(driver):
        print("Sesi login Instagram terdeteksi aktif.")
        return True

    print("Sesi login Instagram belum terdeteksi. Mencoba auto-login dari social_accounts.env (jika diisi)...")
    try:
        if auto_login_instagram(driver):
            time.sleep(3)
            if is_probably_logged_in(driver):
                print("Auto-login Instagram berhasil!")
                return True
            print("Form auto-login terkirim, tetapi masih butuh konfirmasi/OTP/verifikasi manual.")
    except Exception as exc:
        if is_browser_closed_error(exc):
            raise
        print(f"Auto-login dilewati: {exc}")

    effective_wait = login_wait
    if login_only and effective_wait <= 0:
        effective_wait = 300
    elif (
        effective_wait <= 0
        and not headless
        and not allow_public_scrape
        and auto_login_wait_when_visible
    ):
        effective_wait = 180

    if effective_wait > 0 and not headless:
        print(
            f"\nSilakan login ke akun Instagram di jendela Chrome yang terbuka (waktu tunggu maks {effective_wait} detik).\n"
            "Begitu login berhasil, script akan OTOMATIS lanjut tanpa menunggu hitungan habis..."
        )
        if "/accounts/login" not in (driver.current_url or ""):
            safe_get(driver, "https://www.instagram.com/accounts/login/", "Instagram login")
        end_at = time.time() + effective_wait
        last_notice = 0
        while time.time() < end_at:
            if is_probably_logged_in(driver):
                print("Login Instagram berhasil terdeteksi! Sesi telah tersimpan di profil Chrome.")
                time.sleep(2)
                return True
            remaining = int(end_at - time.time())
            if remaining // 15 != last_notice // 15:
                print(f"Menunggu login Instagram selesai... sisa {remaining} detik")
                last_notice = remaining
            time.sleep(2)

    if is_probably_logged_in(driver):
        print("Sesi login Instagram aktif.")
        return True

    if allow_public_scrape:
        print("Peringatan: Melanjutkan tanpa sesi login Instagram (--allow-public-scrape aktif). Sebagian komentar mungkin disembunyikan oleh Instagram.")
        return False

    return False


def detect_post_owner(driver):
    try:
        owner = driver.execute_script(
            """
            const reserved = new Set(arguments[0]);
            const clean = (v) => (v || '').replace(/\\s+/g, ' ').trim();
            const usernameFromHref = (href) => {
                try {
                    const url = new URL(href, location.href);
                    if (!url.hostname.includes('instagram.com')) return '';
                    const parts = url.pathname.split('/').filter(Boolean);
                    if (parts.length !== 1) return '';
                    const candidate = parts[0];
                    if (reserved.has(candidate.toLowerCase())) return '';
                    if (!/^[A-Za-z0-9._]{1,30}$/.test(candidate)) return '';
                    return candidate;
                } catch (err) {
                    return '';
                }
            };

            // 1. Check canonical URL or meta og:title / description if present
            const headerSelectors = [
                'article header a[href]',
                'main header a[href]',
                'div[role="dialog"] header a[href]',
                'main a[href]'
            ];
            for (const sel of headerSelectors) {
                for (const a of document.querySelectorAll(sel)) {
                    const u = usernameFromHref(a.href);
                    const t = clean(a.innerText || a.textContent || '');
                    if (u && (!t || t.toLowerCase() === u.toLowerCase())) {
                        return u;
                    }
                }
            }
            return '';
            """,
            list(RESERVED_IG_PATHS),
        )
        return clean_text(owner)
    except Exception:
        return ""


def count_visible_comments_quick(driver, post_owner=""):
    try:
        return int(
            driver.execute_script(
                """
                const buttons = Array.from(document.querySelectorAll('button, div[role="button"], span[role="button"], span'));
                let replyButtons = 0;
                for (const el of buttons) {
                    const t = (el.innerText || '').trim().toLowerCase();
                    if (t === 'reply' || t === 'balas') replyButtons += 1;
                }
                const liCount = document.querySelectorAll('ul ul li, main ul li, div[role="dialog"] ul li').length;
                return Math.max(replyButtons, liCount);
                """,
                post_owner,
            )
            or 0
        )
    except Exception:
        return 0


def open_comments_panel_if_needed(driver, url=""):
    """
    Open comments if hidden (e.g. 'View all X comments' link or Reels comment drawer icon).
    Never clicks toggle buttons twice so it won't open and immediately close a Reels comment drawer!
    """
    if count_visible_comments_quick(driver) >= 2:
        return 0

    try:
        return int(
            driver.execute_script(
                """
                const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
                const shouldClickText = (value) => {
                    const text = clean(value).toLowerCase();
                    if (!text) return false;
                    return (
                        /view all\\s+[\\d.,]+\\s+comments?/.test(text) ||
                        /lihat semua\\s+[\\d.,]+\\s+komentar/.test(text) ||
                        text === 'view all comments' ||
                        text === 'lihat semua komentar' ||
                        text === 'lihat komentar lainnya' ||
                        text === 'muat komentar lainnya'
                    );
                };

                const candidates = Array.from(document.querySelectorAll('button, div[role="button"], span[role="button"], a'));
                for (const el of candidates) {
                    const text = clean(el.innerText || el.getAttribute('aria-label') || '');
                    if (shouldClickText(text)) {
                        try {
                            el.scrollIntoView({block: 'center', inline: 'center'});
                            el.click();
                            return 1;
                        } catch (err) {}
                    }
                }

                // Only click the Comment icon SVG once if we are on a Reel page where the comment drawer starts closed
                if (location.pathname.includes('/reel/') || location.pathname.includes('/reels/')) {
                    const commentSvgs = Array.from(document.querySelectorAll('svg[aria-label]'))
                        .filter(svg => ['comment', 'comments', 'komentar'].includes((svg.getAttribute('aria-label') || '').trim().toLowerCase()));
                    for (const svg of commentSvgs) {
                        const button = svg.closest('button, div[role="button"]');
                        if (!button) continue;
                        try {
                            button.scrollIntoView({block: 'center', inline: 'center'});
                            button.click();
                            return 1;
                        } catch (err) {}
                    }
                }
                return 0;
                """
            )
            or 0
        )
    except Exception:
        return 0


def click_more_comment_buttons(driver, include_replies=True):
    try:
        return int(
            driver.execute_script(
                """
                const includeReplies = Boolean(arguments[0]);
                const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim().toLowerCase();
                const shouldSkip = (text) => (
                    !text ||
                    text.includes('hide ') ||
                    text.includes('sembunyikan') ||
                    text.includes('add a comment') ||
                    text.includes('tambahkan komentar')
                );
                const shouldClick = (value) => {
                    const text = clean(value);
                    if (shouldSkip(text) || text.length > 80) return false;
                    if (
                        text.includes('view more comments') ||
                        text.includes('load more comments') ||
                        text.includes('show more comments') ||
                        text.includes('view all comments') ||
                        text.includes('lihat komentar lainnya') ||
                        text.includes('muat komentar lainnya') ||
                        text.includes('tampilkan komentar lainnya') ||
                        text.includes('lihat semua komentar') ||
                        text.includes('view hidden comments') ||
                        text.includes('lihat komentar tersembunyi') ||
                        /view all\\s+[\\d.,]+\\s+comments?/.test(text) ||
                        /lihat semua\\s+[\\d.,]+\\s+komentar/.test(text)
                    ) {
                        return true;
                    }
                    if (includeReplies) {
                        if (
                            text.includes('view replies') ||
                            text.includes('view all') && text.includes('replies') ||
                            text.includes('show replies') ||
                            text.includes('more replies') ||
                            text.includes('lihat balasan') ||
                            text.includes('lihat semua') && text.includes('balasan') ||
                            text.includes('tampilkan balasan') ||
                            text.includes('balasan lainnya')
                        ) {
                            return true;
                        }
                    }
                    return false;
                };

                let clicked = 0;
                // Also check the '+' / 'Load more comments' circle SVG icon button inside comment list
                const plusSvgs = document.querySelectorAll(
                    'svg[aria-label*="more comments" i], svg[aria-label*="komentar lainnya" i], svg[aria-label*="Muat komentar" i]'
                );
                for (const svg of plusSvgs) {
                    const btn = svg.closest('button, div[role="button"]');
                    if (btn) {
                        try {
                            btn.scrollIntoView({block: 'center', inline: 'center'});
                            btn.click();
                            clicked += 1;
                            if (clicked >= 3) return clicked;
                        } catch (err) {}
                    }
                }

                const candidates = document.querySelectorAll('button, div[role="button"], span[role="button"]');
                for (const el of candidates) {
                    const text = el.innerText || el.getAttribute('aria-label') || '';
                    if (shouldClick(text)) {
                        try {
                            el.scrollIntoView({block: 'center', inline: 'center'});
                            el.click();
                            clicked += 1;
                            if (clicked >= 5) break;
                        } catch (err) {}
                    }
                }
                return clicked;
                """,
                include_replies,
            )
            or 0
        )
    except Exception:
        return 0


def scroll_comments(driver, rounds=20, target_comments=100, include_replies=True, post_owner=""):
    """
    Adaptively scroll the Instagram comment container (supports desktop split-pane, dialog modal,
    Reels comment drawer, and mobile/single-column page scroll) and stop early when exhausted or target met.
    """
    stagnant_rounds = 0
    best_count = 0

    for round_idx in range(max(1, rounds)):
        remove_instagram_login_wall(driver)
        clicked = click_more_comment_buttons(driver, include_replies=include_replies)

        moved = False
        try:
            moved = bool(
                driver.execute_script(
                    """
                    const nodes = Array.from(document.querySelectorAll('div[role="dialog"] div, main div, main ul, section div'));
                    const scrollables = nodes
                        .map(node => {
                            const style = window.getComputedStyle(node);
                            const overflowY = style ? style.overflowY : '';
                            const rect = node.getBoundingClientRect();
                            const canScroll = (
                                (overflowY === 'auto' || overflowY === 'scroll' || overflowY === 'overlay') &&
                                node.scrollHeight > node.clientHeight + 40 &&
                                rect.width >= 200 &&
                                rect.height >= 160
                            );
                            if (!canScroll) return null;
                            const linksCount = node.querySelectorAll('a[href]').length;
                            const timeCount = node.querySelectorAll('time').length;
                            const score = (
                                (rect.left > window.innerWidth * 0.3 ? 1000 : 0) +
                                (timeCount * 40) +
                                Math.min(linksCount * 10, 500) +
                                rect.height
                            );
                            return { node, score };
                        })
                        .filter(Boolean)
                        .sort((a, b) => b.score - a.score);

                    if (scrollables.length) {
                        let anyMoved = false;
                        for (const item of scrollables.slice(0, 2)) {
                            const target = item.node;
                            const before = target.scrollTop;
                            target.scrollTop = Math.min(
                                target.scrollHeight,
                                target.scrollTop + Math.max(380, Math.floor(target.clientHeight * 0.85))
                            );
                            target.dispatchEvent(new WheelEvent('wheel', { deltaY: 600, bubbles: true, cancelable: true }));
                            if (target.scrollTop > before + 2) {
                                anyMoved = true;
                            }
                        }
                        if (anyMoved) return true;
                    }

                    // Fallback to window scroll for single-column mobile/narrow layout
                    const beforeWin = window.scrollY;
                    window.scrollBy(0, 650);
                    return window.scrollY > beforeWin + 2;
                    """
                )
            )
        except Exception:
            pass

        time.sleep(1.3 if clicked else 1.0)

        visible_now = count_visible_comments_quick(driver, post_owner=post_owner)
        if visible_now >= max(target_comments + 10, int(target_comments * 1.2)):
            break

        if visible_now > best_count or clicked > 0 or moved:
            if visible_now > best_count:
                best_count = visible_now
                stagnant_rounds = 0
            elif clicked > 0:
                stagnant_rounds = 0
            else:
                stagnant_rounds += 1
        else:
            stagnant_rounds += 1

        if stagnant_rounds >= 3 and round_idx >= 2:
            break


def extract_comments_with_js(driver, post_url, post_owner="", emoji_only=False):
    """
    Structural DOM parser for modern Instagram React layouts (2025/2026) and classic <ul><li> layouts.
    Strictly selects leaf/individual comment containers so wrapper <div>s never concatenate the whole page!
    """
    rows = driver.execute_script(
        """
        const postOwner = (arguments[0] || '').toLowerCase();
        const reserved = new Set(arguments[1] || []);
        const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();

        const usernameFromHref = (href) => {
            try {
                const url = new URL(href, location.href);
                if (!url.hostname.includes('instagram.com')) return '';
                const parts = url.pathname.split('/').filter(Boolean);
                if (parts.length !== 1) return '';
                const u = parts[0];
                if (reserved.has(u.toLowerCase())) return '';
                if (!/^[A-Za-z0-9._]{1,30}$/.test(u)) return '';
                return u;
            } catch (err) {
                return '';
            }
        };

        const AGE_RE = /^(\\d+\\s*(?:s|m|h|d|w|y|j|dtk|mnt|jam|hr|hari|mgg|minggu|bln|bulan|thn|tahun)|just now|baru saja|kemarin|yesterday)(?:\\s*·\\s*(?:edited|diedit))?$/i;
        const LIKE_RE = /^([\\d.,]+)\\s*(?:likes?|suka)$/i;
        const REPLY_COUNT_RE = /(?:view|lihat|show|tampilkan)(?:\\s+all|\\s+semua)?\\s+([\\d.,]+)\\s+(?:more\\s+)?(?:replies|reply|balasan)/i;

        const UI_EXACT_SKIP = new Set([
            'reply', 'balas', 'like', 'suka', 'verified', 'terverifikasi',
            'see translation', 'lihat terjemahan', 'original', 'asli',
            'pinned', 'disematkan', 'author', 'penulis', 'creator', 'kreator',
            'edited', 'diedit', '·', '•', 'follow', 'ikuti', 'following', 'mengikuti',
            'more', 'lainnya', 'selengkapnya', 'hide replies', 'hide all replies',
            'sembunyikan balasan', 'sembunyikan semua balasan'
        ]);

        const PAGE_CHROME_MARKERS = [
            'more posts from ',
            'postingan lainnya dari ',
            'comments on this post have been limited',
            'komentar pada postingan ini dibatasi',
            'these comments were hidden',
            'komentar ini disembunyikan',
            'add a comment',
            'tambahkan komentar',
            'log in to like or comment',
            'masuk untuk menyukai atau mengomentari'
        ];

        const isReplyButtonText = (t) => t === 'reply' || t === 'balas';

        const countReplyActions = (el) => {
            let count = 0;
            const nodes = el.querySelectorAll('button, div[role="button"], span[role="button"], span');
            for (const n of nodes) {
                if (n.children.length === 0) {
                    const t = clean(n.innerText || n.textContent || '').toLowerCase();
                    if (isReplyButtonText(t)) count += 1;
                }
            }
            return count;
        };

        const findAuthorInBlock = (el) => {
            const links = Array.from(el.querySelectorAll('a[href]'));
            for (const a of links) {
                const u = usernameFromHref(a.href);
                if (!u) continue;
                const text = clean(a.innerText || a.textContent || '').replace(/^@/, '');
                if (text && text.toLowerCase() === u.toLowerCase()) {
                    return u;
                }
            }
            return '';
        };

        // Gather candidate elements from both modern React div blocks and classic li/menuitem blocks
        const rawCandidates = Array.from(
            document.querySelectorAll('ul li, div[role="menuitem"], div[role="dialog"] div, main div')
        );

        const validContainers = [];
        for (const el of rawCandidates) {
            // Quick size & structure bounds to reject huge page wrappers and tiny leaf icons immediately
            if (!el || el.children.length < 1) continue;
            const textLen = (el.textContent || '').length;
            if (textLen < 3 || textLen > 4500) continue;

            const timeCount = el.querySelectorAll('time').length;
            if (timeCount > 1) continue;

            const replyCount = countReplyActions(el);
            if (replyCount > 1) continue;

            // Must have either a Reply/Balas action OR a <time> element (or be an <li> inside a comment list)
            const isListItem = el.tagName === 'LI';
            if (replyCount === 0 && timeCount === 0 && !isListItem) continue;

            const author = findAuthorInBlock(el);
            if (!author) continue;

            const rawInner = el.innerText || '';
            const loweredInner = rawInner.toLowerCase();
            if (PAGE_CHROME_MARKERS.some(m => loweredInner.includes(m))) continue;

            validContainers.push({ el, author, replyCount, timeCount, textLen });
        }

        // Keep ONLY innermost containers: if container A contains another valid container B for a DIFFERENT comment
        // (or smaller tighter container for the same comment that still holds author + text + meta), prefer the tighter one!
        const leafContainers = validContainers.filter((cand, idx) => {
            for (let j = 0; j < validContainers.length; j++) {
                if (idx === j) continue;
                const other = validContainers[j];
                if (cand.el !== other.el && cand.el.contains(other.el)) {
                    const otherClean = clean(other.el.innerText || '');
                    if (otherClean.length > other.author.length + 2) {
                        return false;
                    }
                }
            }
            return true;
        });

        const consumePureMetaLine = (line, state) => {
            let rem = clean(line);
            if (!rem) return true;

            const replyMatch = rem.match(REPLY_COUNT_RE);
            if (replyMatch) {
                state.nestedReplies = replyMatch[1];
                rem = clean(rem.replace(REPLY_COUNT_RE, ' '));
            }

            const likeMatch = rem.match(/([\\d.,]+)\\s*(?:likes?|suka)\\b/i);
            if (likeMatch) {
                if (state.likeCount === '0') state.likeCount = likeMatch[1];
            }

            const ageMatch = rem.match(/\\b(\\d+\\s*(?:s|m|h|d|w|y|j|dtk|mnt|menit|jam|hr|hari|mgg|minggu|bln|bulan|thn|tahun)|just now|baru saja|kemarin|yesterday)\\b/i);
            if (ageMatch && !state.publishedAt) {
                state.publishedAt = ageMatch[1].trim();
            }

            const stripped = clean(
                rem
                    .replace(/(?:view|lihat|show|tampilkan|hide|sembunyikan)(?:\\s+all|\\s+semua)?(?:\\s+[\\d.,]+)?\\s+(?:more\\s+)?(?:replies|reply|balasan)\\b/gi, ' ')
                    .replace(/\\b(?:see translation|lihat terjemahan|hide replies|sembunyikan balasan)\\b/gi, ' ')
                    .replace(/([\\d.,]+)\\s*(?:likes?|suka)\\b/gi, ' ')
                    .replace(/\\b(\\d+\\s*(?:s|m|h|d|w|y|j|dtk|mnt|menit|jam|hr|hari|mgg|minggu|bln|bulan|thn|tahun)|just now|baru saja|kemarin|yesterday)\\b/gi, ' ')
                    .replace(/\\b(?:reply|balas|like|suka|edited|diedit|pinned|disematkan|verified|terverifikasi|author|penulis|creator|kreator|original|asli|follow|ikuti)\\b/gi, ' ')
                    .replace(/[·•\\-|]+/g, ' ')
            );
            return stripped.length === 0;
        };

        const output = [];
        const seen = new Set();

        for (const item of leafContainers) {
            const { el, author, replyCount } = item;
            const rawText = el.innerText || '';
            const lines = rawText.split('\\n').map(l => clean(l)).filter(Boolean);
            if (lines.length < 1) continue;

            // Skip the post owner's main caption block (which normally has no Reply/Balas action)
            if (postOwner && author.toLowerCase() === postOwner && replyCount === 0) {
                continue;
            }

            const metaState = {
                publishedAt: '',
                likeCount: '0',
                nestedReplies: '0'
            };
            const timeEl = el.querySelector('time');
            if (timeEl) {
                metaState.publishedAt = clean(timeEl.getAttribute('datetime') || timeEl.innerText || '');
            }

            const bodyParts = [];

            for (let i = 0; i < lines.length; i++) {
                let line = lines[i];
                const lower = line.toLowerCase();

                if (lower === author.toLowerCase() || lower === '@' + author.toLowerCase()) {
                    continue;
                }
                if (UI_EXACT_SKIP.has(lower)) {
                    continue;
                }

                // Check if the entire line is a metadata/action bar (e.g. "5h 1 like Reply" or "3 suka Balas Lihat terjemahan")
                const probeState = { ...metaState };
                if (consumePureMetaLine(line, probeState)) {
                    metaState.publishedAt = probeState.publishedAt;
                    metaState.likeCount = probeState.likeCount;
                    metaState.nestedReplies = probeState.nestedReplies;
                    continue;
                }

                // Strip inline leading username or leading '2w · Edited ' if glued to the first text line
                if (bodyParts.length === 0) {
                    if (lower.startsWith(author.toLowerCase() + ' ')) {
                        line = clean(line.slice(author.length));
                    }
                    line = clean(
                        line.replace(
                            /^(\\d+\\s*(?:s|m|h|d|w|y|j|menit|jam|hari|minggu)(?:\\s*·\\s*(?:edited|diedit))?)\\s+/i,
                            (full, agePart) => {
                                if (!metaState.publishedAt) {
                                    metaState.publishedAt = agePart.split('·')[0].trim();
                                }
                                return '';
                            }
                        )
                    );
                }

                // Strip trailing glued UI tokens (may appear in chain: "... 5h 1 like Reply See translation")
                let prevLine = '';
                while (line && line !== prevLine) {
                    prevLine = line;
                    line = clean(
                        line
                            .replace(/\\s+(?:see translation|lihat terjemahan|reply|balas)$/i, '')
                            .replace(/\\s+([\\d.,]+)\\s*(?:likes?|suka)$/i, (full, num) => {
                                if (metaState.likeCount === '0') metaState.likeCount = num;
                                return '';
                            })
                            .replace(/\\s+(\\d+\\s*(?:s|m|h|d|w|y|j|menit|jam|hari|minggu))$/i, (full, age) => {
                                if (!metaState.publishedAt) metaState.publishedAt = age.trim();
                                return '';
                            })
                    );
                }

                if (!line || UI_EXACT_SKIP.has(line.toLowerCase()) || AGE_RE.test(line)) {
                    continue;
                }
                if (line.toLowerCase() === author.toLowerCase()) {
                    continue;
                }

                bodyParts.push(line);
            }

            const commentText = clean(bodyParts.join(' '));
            if (!commentText) continue;
            if (PAGE_CHROME_MARKERS.some(m => commentText.toLowerCase().includes(m))) continue;

            const dedupeKey = author.toLowerCase() + '|' + commentText.toLowerCase();
            if (seen.has(dedupeKey)) continue;
            seen.add(dedupeKey);

            output.push({
                username: author,
                display_name: author,
                comment_text: commentText,
                published_at: metaState.publishedAt,
                like_count: metaState.likeCount,
                reply_count: metaState.nestedReplies
            });
        }

        return output;
        """,
        post_owner,
        list(RESERVED_IG_PATHS),
    )

    parsed_rows = []
    shortcode = shortcode_from_url(post_url)
    for row in rows or []:
        comment_text = clean_text(row.get("comment_text"))
        username = clean_text(row.get("username"))
        if not comment_text or not username:
            continue
        if emoji_only and not contains_emoji(comment_text):
            continue
        digest = hashlib.sha1(f"{username}|{comment_text}".encode("utf-8")).hexdigest()[:10]
        parsed_rows.append(
            {
                "platform": "instagram",
                "keyword": "",
                "post_url": post_url,
                "comment_id": f"ig_{shortcode}_{username}_{digest}",
                "comment_text": comment_text,
                "comment_author_username": username,
                "comment_author_name": clean_text(row.get("display_name")) or username,
                "comment_published_at": clean_text(row.get("published_at")),
                "like_count": clean_text(row.get("like_count")) or "0",
                "reply_count": clean_text(row.get("reply_count")) or "0",
                "collected_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    return parsed_rows


def extract_post_timestamp(driver):
    try:
        time_element = driver.find_element(By.CSS_SELECTOR, "time[datetime]")
        return time_element.get_attribute("datetime") or ""
    except Exception:
        return ""


def keyword_markers(keyword):
    return [part for part in re.split(r"\s+", keyword.lower()) if len(part) >= 4]


def is_relevant_visible_post(driver, keyword):
    if not keyword or keyword.startswith("@") or keyword.startswith("#") or keyword == "manual Instagram profile":
        return True
    try:
        visible_text = clean_text(driver.find_element(By.TAG_NAME, "body").text).lower()
    except Exception:
        return True

    markers = keyword_markers(keyword)
    return not markers or any(marker in visible_text for marker in markers)


def print_instagram_debug_snapshot(driver):
    try:
        debug = driver.execute_script(
            """
            const clean = (value) => (value || '').replace(/[\\r\\n]+/g, ' ').replace(/\\s+/g, ' ').trim();
            const text = clean(document.body ? document.body.innerText : '');
            return {
                url: location.href,
                bodyLength: text.length,
                timeCount: document.querySelectorAll('time').length,
                liCount: document.querySelectorAll('ul li').length,
                limitedComments: /comments on this post have been limited|komentar pada postingan ini dibatasi|no comments yet|belum ada komentar/i.test(text),
                preview: text.slice(0, 180)
            };
            """
        )
        if debug.get("limitedComments"):
            print("Info post: Komentar pada post ini kosong atau dibatasi oleh pemilik akun.")
        else:
            print(
                f"Info DOM Instagram: time_nodes={debug.get('timeCount')}, "
                f"li={debug.get('liCount')}, body_len={debug.get('bodyLength')}"
            )
    except Exception:
        pass


def _scrape_single_instagram_view(
    driver,
    target_view_url,
    canonical_post_url,
    clean_keyword,
    from_profile_seed,
    max_comments,
    seen_comment_ids,
    seen_comment_content_keys,
    seen_legacy_keys,
    published_after_ts=None,
    comment_scroll_rounds=25,
    emoji_only=False,
    include_replies=True,
):
    safe_get(driver, target_view_url, "Instagram post")
    time.sleep(4.5)
    remove_instagram_login_wall(driver)
    time.sleep(0.5)

    if from_profile_seed and not is_relevant_visible_post(driver, clean_keyword):
        print(f"Melewati post karena teks tidak berkaitan dengan keyword '{clean_keyword}': {canonical_post_url}")
        return [], True

    post_timestamp = extract_post_timestamp(driver)
    post_ts = parse_date_to_timestamp(post_timestamp)
    if published_after_ts and post_ts and post_ts < published_after_ts:
        print(f"Melewati post lama ({post_timestamp}): {canonical_post_url}")
        return [], True

    post_owner = detect_post_owner(driver)
    if post_owner:
        print(f"Akun pemilik post: @{post_owner}")

    clicked_entrypoints = open_comments_panel_if_needed(driver, target_view_url)
    if clicked_entrypoints:
        time.sleep(2.0)
        remove_instagram_login_wall(driver)

    scroll_comments(
        driver,
        rounds=comment_scroll_rounds,
        target_comments=max_comments,
        include_replies=include_replies,
        post_owner=post_owner,
    )

    js_rows = extract_comments_with_js(
        driver,
        canonical_post_url,
        post_owner=post_owner,
        emoji_only=emoji_only,
    )

    comments_found = []
    local_seen = set()
    for row in js_rows:
        row["keyword"] = clean_keyword
        content_key = instagram_comment_content_key(row)
        legacy_key = f"{canonical_post_url}|{normalize_comment_for_dedupe(row.get('comment_text', ''))}"
        if (
            row["comment_id"] in seen_comment_ids
            or row["comment_id"] in local_seen
            or content_key in seen_comment_content_keys
            or legacy_key in seen_legacy_keys
            or content_key in local_seen
        ):
            continue
        seen_comment_ids.add(row["comment_id"])
        if content_key:
            seen_comment_content_keys.add(content_key)
            local_seen.add(content_key)
        if legacy_key:
            seen_legacy_keys.add(legacy_key)
        local_seen.add(row["comment_id"])
        comments_found.append(row)
        if len(comments_found) >= max_comments:
            break

    return comments_found, False


def scrape_instagram_comments(
    driver,
    url,
    keyword,
    max_comments,
    seen_comment_ids,
    seen_comment_content_keys,
    seen_legacy_keys=None,
    published_after_ts=None,
    allow_public_scrape=False,
    comment_scroll_rounds=25,
    emoji_only=False,
    include_replies=True,
):
    if seen_legacy_keys is None:
        seen_legacy_keys = set()

    print(f"\nMembuka URL Instagram: {url}")
    from_profile_seed = keyword.startswith(PROFILE_SEED_PREFIX)
    clean_keyword = keyword.replace(PROFILE_SEED_PREFIX, "", 1)

    # For /reel/SHORTCODE/ links, /p/SHORTCODE/ renders comments directly in the standard right panel
    # without needing a Reels video overlay drawer! Try the given URL first, and if it's a /reel/ that
    # yielded 0 comments, automatically try /p/SHORTCODE/ as a seamless fallback.
    comments, skipped_intentionally = _scrape_single_instagram_view(
        driver=driver,
        target_view_url=url,
        canonical_post_url=url,
        clean_keyword=clean_keyword,
        from_profile_seed=from_profile_seed,
        max_comments=max_comments,
        seen_comment_ids=seen_comment_ids,
        seen_comment_content_keys=seen_comment_content_keys,
        seen_legacy_keys=seen_legacy_keys,
        published_after_ts=published_after_ts,
        comment_scroll_rounds=comment_scroll_rounds,
        emoji_only=emoji_only,
        include_replies=include_replies,
    )

    if not comments and not skipped_intentionally and "/reel/" in url:
        shortcode = shortcode_from_url(url)
        alt_post_url = f"https://www.instagram.com/p/{shortcode}/"
        print(f"Mencoba tampilan post standar untuk Reel: {alt_post_url}")
        comments, _ = _scrape_single_instagram_view(
            driver=driver,
            target_view_url=alt_post_url,
            canonical_post_url=url,
            clean_keyword=clean_keyword,
            from_profile_seed=from_profile_seed,
            max_comments=max_comments,
            seen_comment_ids=seen_comment_ids,
            seen_comment_content_keys=seen_comment_content_keys,
            seen_legacy_keys=seen_legacy_keys,
            published_after_ts=published_after_ts,
            comment_scroll_rounds=comment_scroll_rounds,
            emoji_only=emoji_only,
            include_replies=include_replies,
        )

    if not comments and not skipped_intentionally:
        if not is_probably_logged_in(driver) and not allow_public_scrape:
            raise RuntimeError(
                "Sesi login Instagram terputus atau belum login sehingga komentar tidak dapat dibuka.\n"
                "Solusi mudah:\n"
                "  1. Jalankan login sekali: python collect_instagram_comments.py --login-only\n"
                "  2. Atau jalankan dengan browser terlihat: python collect_instagram_comments.py --no-headless"
            )
        print_instagram_debug_snapshot(driver)

    return comments


def discover_posts_from_profile(driver, profile_url, keyword, limit=20, scroll_rounds=8, filter_by_keyword=False):
    print(f"Mengambil daftar post/reel terbaru dari profil: {profile_url}")
    safe_get(driver, profile_url, "Instagram profile")
    time.sleep(4.5)
    remove_instagram_login_wall(driver)
    posts = []
    seen = set()
    prefix = PROFILE_SEED_PREFIX if filter_by_keyword else ""
    for _ in range(max(1, scroll_rounds)):
        for link in driver.find_elements(By.TAG_NAME, "a"):
            try:
                href = normalize_instagram_url(link.get_attribute("href"))
            except StaleElementReferenceException:
                continue
            if href and href not in seen:
                seen.add(href)
                posts.append((f"{prefix}{keyword}", href))
                if len(posts) >= limit:
                    print(f"Ditemukan {len(posts)} post/reel dari profil {profile_url}.")
                    return posts
        for href in extract_instagram_urls_from_text(driver.page_source):
            if href and href not in seen:
                seen.add(href)
                posts.append((f"{prefix}{keyword}", href))
                if len(posts) >= limit:
                    print(f"Ditemukan {len(posts)} post/reel dari profil {profile_url}.")
                    return posts
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(1.5)
    print(f"Ditemukan {len(posts)} post/reel dari profil {profile_url}.")
    return posts


def expand_profile_seeds(driver, records, posts_per_profile=20, profile_scrolls=8, filter_by_keyword=True):
    expanded = []
    for keyword, url in records:
        normalized = normalize_instagram_url(url)
        if normalized:
            expanded.append((keyword, normalized))
        else:
            profile_url = normalize_instagram_profile_url(url)
            if profile_url:
                expanded.extend(
                    discover_posts_from_profile(
                        driver,
                        profile_url,
                        keyword,
                        limit=posts_per_profile,
                        scroll_rounds=profile_scrolls,
                        filter_by_keyword=filter_by_keyword,
                    )
                )
    return expanded


def prompt_input(prompt_text, default=""):
    suffix = f" [{default}]" if default != "" else ""
    try:
        value = input(f"{prompt_text}{suffix}: ").strip()
    except EOFError:
        return str(default)
    return value if value else str(default)


def run_interactive_wizard(args):
    print("=" * 66)
    print("  INSTAGRAM COMMENT SCRAPER - MODE MUDAH (INTERAKTIF)")
    print("=" * 66)
    print("Pilih cara pengambilan data:")
    print("  [1] Dari Link Post / Reel Instagram (tempel link atau instagram_urls.txt)")
    print("  [2] Dari Akun / Profil Instagram (@username atau instagram_profiles.txt)")
    print("  [3] Dari Hashtag atau Keyword Pencarian (#hashtag / instagram_keywords.txt)")
    print("  [4] Login Instagram saja (simpan sesi login di Chrome untuk seterusnya)")
    choice = prompt_input("Masukkan pilihan (1/2/3/4)", "1")

    args.headless = False  # Default visible browser in interactive mode so login/monitoring is effortless

    if choice == "4":
        args.login_only = True
        return args

    if choice == "1":
        args.mode = "urls"
        args.urls_only = True
        raw_links = prompt_input(
            f"Tempel link post/reel Instagram (pisahkan koma jika banyak, atau tekan Enter untuk pakai {args.urls_file})",
            "",
        )
        if raw_links:
            args.post_url.extend([p.strip() for p in raw_links.split(",") if p.strip()])
    elif choice == "2":
        args.mode = "profiles"
        raw_profiles = prompt_input(
            f"Masukkan @username atau link profil (pisahkan koma, atau Enter untuk pakai {args.profiles_file})",
            "",
        )
        if raw_profiles:
            args.profile.extend([p.strip() for p in raw_profiles.split(",") if p.strip()])
        posts_limit = prompt_input("Maksimal post terbaru per akun", str(args.fallback_posts_per_profile))
        if posts_limit.isdigit():
            args.fallback_posts_per_profile = max(1, int(posts_limit))
    else:
        raw_kw = prompt_input(
            f"Masukkan #hashtag atau keyword (pisahkan koma, atau Enter untuk pakai {args.keywords_file})",
            "",
        )
        if raw_kw:
            for token in [p.strip() for p in raw_kw.split(",") if p.strip()]:
                if token.startswith("#") and " " not in token:
                    args.hashtag.append(token)
                else:
                    args.keyword.append(token)
        use_ig = prompt_input("Cari langsung di dalam Instagram tanpa Google/Yahoo? (y/n)", "y").lower()
        if use_ig.startswith("y"):
            args.mode = "instagram"
            args.use_instagram_search = True
        else:
            args.mode = "search"

    emoji_ans = prompt_input("Ambil hanya komentar yang ada EMOJI saja? (y/n)", "n").lower()
    args.emoji_only = emoji_ans.startswith("y")

    max_new = prompt_input("Target jumlah komentar BARU yang ingin diambil", "100")
    if max_new.isdigit():
        args.max_new_comments = max(1, int(max_new))

    per_post = prompt_input("Maksimal komentar per post/reel", str(args.max_comments_per_post))
    if per_post.isdigit():
        args.max_comments_per_post = max(1, int(per_post))

    out_path = prompt_input("Simpan ke file CSV", args.output)
    args.output = out_path

    if Path(args.output).exists():
        fresh_ans = prompt_input("File output sudah ada. Timpa dari baru (fresh)? (y/n)", "n").lower()
        args.fresh = fresh_ans.startswith("y")

    vis_ans = prompt_input("Tampilkan jendela Chrome saat berjalan? (y/n)", "y").lower()
    args.headless = not vis_ans.startswith("y")

    print("-" * 66)
    return args


def resolve_effective_mode(args):
    if args.urls_only:
        return "urls"
    if args.mode:
        return args.mode
    if args.use_instagram_search:
        return "instagram"
    has_cli_direct_targets = bool(args.post_url or args.profile or args.hashtag)
    if has_cli_direct_targets and not args.keyword:
        return "urls"
    return "auto"


def main(argv=None):
    args = parse_args(argv)
    if args.interactive:
        args = run_interactive_wizard(args)

    if args.attach_chrome and not args.debugger_address:
        args.debugger_address = "127.0.0.1:9222"

    if args.login_only:
        args.headless = False

    attached_to_existing_chrome = bool(args.debugger_address)

    if args.login_only:
        print("Membuka Chrome untuk menyimpan sesi login Instagram...")
        driver = setup_driver(
            headless=False,
            user_data_dir=args.user_data_dir,
            profile_directory=args.profile_directory,
            debugger_address=args.debugger_address,
        )
        try:
            logged_in = ensure_instagram_session(
                driver,
                login_wait=max(args.login_wait, 300),
                headless=False,
                allow_public_scrape=False,
                login_only=True,
            )
            if logged_in:
                print(
                    f"\nSukses! Sesi login Instagram sudah tersimpan di '{args.user_data_dir}'.\n"
                    "Selanjutnya kamu bisa langsung menjalankan scraper tanpa perlu login ulang."
                )
                return 0
            print("\nWaktu tunggu habis dan sesi login belum terdeteksi. Silakan coba lagi.")
            return 1
        finally:
            if not attached_to_existing_chrome:
                try:
                    driver.quit()
                except Exception:
                    pass

    effective_mode = resolve_effective_mode(args)

    output_path = Path(args.output)
    if args.fresh and output_path.exists():
        output_path.unlink()
        print(f"Mode --fresh aktif: file output lama dihapus ({args.output}).")

    seen_comment_ids = existing_values(args.output, "comment_id", args.csv_delimiter)
    seen_comment_content_keys, seen_legacy_keys = existing_comment_content_keys(
        args.output, args.csv_delimiter
    )
    existing_unique_count = len(seen_comment_content_keys)
    print(f"Memuat {len(seen_comment_ids)} baris komentar lama dari {args.output}")

    explicit_direct_run = bool(
        args.post_url
        or args.profile
        or args.hashtag
        or args.urls_only
        or effective_mode in {"urls", "profiles"}
    )

    max_new_comments = args.max_new_comments
    if max_new_comments <= 0:
        if existing_unique_count >= args.target_total_comments:
            if explicit_direct_run and not args.strict_total_target:
                max_new_comments = max(1, args.target_total_comments)
                print(
                    f"Catatan: File {args.output} sudah berisi {existing_unique_count} komentar. "
                    f"Karena target URL/profil diberikan langsung, script tetap mengambil hingga {max_new_comments} komentar baru."
                )
            else:
                print(
                    f"Target total komentar ({args.target_total_comments}) sudah terpenuhi di {args.output} "
                    f"({existing_unique_count} komentar unik). Gunakan --max-new-comments N atau --fresh jika ingin menambah lagi."
                )
                return 0

    def target_reached(total_new_saved):
        if max_new_comments > 0:
            return total_new_comments_reached(total_new_saved, max_new_comments)
        return len(seen_comment_content_keys) >= args.target_total_comments

    def total_new_comments_reached(total_new_saved, limit_new):
        return total_new_saved >= limit_new

    published_after_ts = parse_date_to_timestamp(args.published_after)
    driver = setup_driver(
        headless=args.headless,
        user_data_dir=args.user_data_dir,
        profile_directory=args.profile_directory,
        debugger_address=args.debugger_address,
    )
    total_new_saved = 0
    inspected_posts = 0

    try:
        logged_in = ensure_instagram_session(
            driver,
            login_wait=args.login_wait,
            headless=args.headless,
            allow_public_scrape=args.allow_public_scrape,
            auto_login_wait_when_visible=not args.no_auto_login_wait,
            login_only=False,
        )
        if not logged_in and not args.allow_public_scrape:
            print(
                "\n[!] Sesi login Instagram belum aktif.\n"
                "Agar mudah dan tidak menghasilkan 0 komentar, lakukan login sekali saja dengan perintah:\n"
                "    python collect_instagram_comments.py --login-only\n"
                "Atau jalankan dengan browser terlihat:\n"
                "    python collect_instagram_comments.py --no-headless\n"
                "(Tambahkan --allow-public-scrape jika tetap ingin memaksa tanpa login.)"
            )
            return 1

        processed_urls = set()

        def scrape_records(post_records, source_label):
            nonlocal total_new_saved, inspected_posts
            prepared = []
            for keyword, post_url in post_records:
                if post_url in processed_urls:
                    continue
                processed_urls.add(post_url)
                prepared.append((keyword, post_url))

            if not prepared:
                return 0

            print(f"\nMenyiapkan {len(prepared)} post/reel Instagram dari {source_label}.")
            saved_this_batch = 0
            for idx, (keyword, post_url) in enumerate(prepared, start=1):
                if target_reached(total_new_saved):
                    print("Target jumlah komentar telah tercapai! Menghentikan proses.")
                    break

                remaining_needed = args.max_comments_per_post
                if max_new_comments > 0:
                    remaining_needed = min(remaining_needed, max_new_comments - total_new_saved)
                else:
                    remaining_needed = min(
                        remaining_needed,
                        max(1, args.target_total_comments - len(seen_comment_content_keys)),
                    )

                print(f"[{idx}/{len(prepared)}] Memproses post ({source_label})...")
                inspected_posts += 1
                comments = scrape_instagram_comments(
                    driver=driver,
                    url=post_url,
                    keyword=keyword,
                    max_comments=remaining_needed,
                    seen_comment_ids=seen_comment_ids,
                    seen_comment_content_keys=seen_comment_content_keys,
                    seen_legacy_keys=seen_legacy_keys,
                    published_after_ts=published_after_ts,
                    allow_public_scrape=args.allow_public_scrape,
                    comment_scroll_rounds=args.comment_scroll_rounds,
                    emoji_only=args.emoji_only,
                    include_replies=args.include_replies,
                )

                if comments:
                    append_rows(args.output, comments, COMMENT_FIELDNAMES, args.csv_delimiter)
                    total_new_saved += len(comments)
                    saved_this_batch += len(comments)
                    print(
                        f"-> Tersimpan {len(comments)} komentar baru dari {post_url} "
                        f"(total sesi ini: {total_new_saved}, total CSV: {len(seen_comment_content_keys)})."
                    )
                else:
                    filter_note = " (filter --emoji-only aktif)" if args.emoji_only else ""
                    print(f"-> Tidak ada komentar baru yang cocok dari {post_url}{filter_note}.")

                if not target_reached(total_new_saved) and idx < len(prepared):
                    time.sleep(2.5)
            return saved_this_batch

        # 1. Collect explicit CLI & file URL/profile/hashtag seeds
        direct_posts = []
        direct_profiles = []
        direct_hashtags = []

        for raw_item in split_cli_items(args.post_url):
            norm_post = normalize_instagram_url(raw_item)
            if norm_post:
                direct_posts.append(("manual Instagram URL", norm_post))
                continue
            norm_prof = normalize_instagram_profile_url(raw_item)
            if norm_prof:
                uname = norm_prof.rstrip("/").split("/")[-1]
                direct_profiles.append((f"@{uname}", norm_prof))
                continue
            print(f"Peringatan: URL Instagram tidak valid dilewati: {raw_item}")

        for raw_prof in split_cli_items(args.profile):
            norm_prof = normalize_instagram_profile_url(raw_prof)
            if norm_prof:
                uname = norm_prof.rstrip("/").split("/")[-1]
                direct_profiles.append((f"@{uname}", norm_prof))
            else:
                norm_post = normalize_instagram_url(raw_prof)
                if norm_post:
                    direct_posts.append(("manual Instagram URL", norm_post))
                else:
                    print(f"Peringatan: Profil Instagram tidak valid dilewati: {raw_prof}")

        for raw_tag in split_cli_items(args.hashtag):
            tag = normalize_hashtag(raw_tag)
            if tag:
                direct_hashtags.append((f"#{tag}", tag))

        # Load instagram_urls.txt unless user passed explicit CLI --url/--profile/--hashtag
        if effective_mode in {"auto", "urls"} and not (direct_posts or direct_profiles or direct_hashtags):
            file_posts, file_profiles, file_hashtags = read_targets_file(args.urls_file)
            if file_posts or file_profiles or file_hashtags:
                print(
                    f"Memuat target dari {args.urls_file}: "
                    f"{len(file_posts)} post/reel, {len(file_profiles)} profil, {len(file_hashtags)} hashtag."
                )
                direct_posts.extend(file_posts)
                direct_profiles.extend(file_profiles)
                direct_hashtags.extend(file_hashtags)
        elif effective_mode == "profiles" and not direct_profiles:
            direct_profiles.extend(fallback_instagram_urls(args.profiles_file))
            print(f"Memuat {len(direct_profiles)} profil dari {args.profiles_file}.")

        if direct_posts:
            scrape_records(direct_posts, "link langsung")

        if direct_profiles and not target_reached(total_new_saved):
            expanded_from_profiles = expand_profile_seeds(
                driver,
                direct_profiles,
                posts_per_profile=args.fallback_posts_per_profile,
                profile_scrolls=args.fallback_profile_scrolls,
                filter_by_keyword=(effective_mode not in {"urls", "profiles"} and not args.profile),
            )
            scrape_records(expanded_from_profiles, "halaman profil Instagram")

        if direct_hashtags and not target_reached(total_new_saved):
            for kw_label, tag in direct_hashtags:
                if target_reached(total_new_saved):
                    break
                tag_posts = harvest_posts_from_hashtag(
                    driver,
                    tag,
                    label=kw_label,
                    limit=args.fallback_posts_per_profile * 2,
                    scroll_rounds=args.fallback_profile_scrolls,
                )
                scrape_records(tag_posts, f"hashtag #{tag}")

        # 2. Stop here if mode is urls or profiles
        if effective_mode in {"urls", "profiles"}:
            if inspected_posts == 0:
                print(
                    f"\nBelum ada link/profil untuk diproses! "
                    f"Tambahkan link post/reel/profil ke '{args.urls_file}' atau gunakan --url / --profile / -i."
                )
        else:
            # 3. Keyword search rounds (auto / instagram / search)
            keywords = load_keywords(
                args.keywords_file if not args.keyword else "",
                extra_keywords=args.keyword,
            )
            if not keywords:
                print(
                    f"Tidak ada keyword ditemukan di '{args.keywords_file}'. "
                    "Tambahkan keyword atau gunakan --url / --profile."
                )
            consecutive_no_progress = 0
            for search_round in range(args.max_search_rounds):
                if not keywords or target_reached(total_new_saved):
                    break

                if effective_mode == "instagram" or args.use_instagram_search:
                    raw_urls = harvest_instagram_urls_from_instagram_search(
                        driver,
                        keywords=keywords,
                        max_urls=max(30, args.fallback_posts_per_profile * 3),
                        search_round=search_round,
                    )
                    if not raw_urls:
                        raw_urls = fallback_instagram_urls(args.profiles_file)
                else:
                    raw_urls = harvest_instagram_urls(
                        driver,
                        keywords=keywords,
                        profiles_file=args.profiles_file,
                        captcha_wait=args.captcha_wait,
                        search_round=search_round,
                        headless=args.headless,
                    )

                post_records = expand_profile_seeds(
                    driver,
                    raw_urls,
                    posts_per_profile=args.fallback_posts_per_profile,
                    profile_scrolls=args.fallback_profile_scrolls,
                    filter_by_keyword=True,
                )
                if not post_records:
                    print(f"Tidak ada URL post baru pada putaran pencarian {search_round + 1}.")
                    consecutive_no_progress += 1
                    if consecutive_no_progress >= 3:
                        print("3 putaran berturut-turut tidak menemukan post baru. Menghentikan pencarian.")
                        break
                    continue

                before_saved = total_new_saved
                scrape_records(post_records, f"pencarian putaran {search_round + 1}")
                gained = total_new_saved - before_saved
                if gained == 0:
                    print(f"Putaran {search_round + 1} belum menambah komentar baru.")
                    consecutive_no_progress += 1
                else:
                    consecutive_no_progress = 0

                if consecutive_no_progress >= 3:
                    print("3 putaran berturut-turut belum menambah komentar baru. Menghentikan pencarian.")
                    break

    except KeyboardInterrupt:
        print("\nDihentikan oleh pengguna (Ctrl+C). Semua komentar yang sudah diambil telah aman tersimpan.")
    except WebDriverException as exc:
        if is_browser_closed_error(exc):
            print("\nJendela Chrome ditutup saat proses berjalan. Semua komentar yang sudah diambil tetap aman tersimpan.")
        else:
            raise
    finally:
        if not attached_to_existing_chrome:
            try:
                driver.quit()
            except Exception:
                pass

    print("\n" + "=" * 66)
    print(f"Selesai! Post diperiksa        : {inspected_posts}")
    print(f"Komentar baru berhasil disimpan: {total_new_saved}")
    print(f"Total komentar unik di CSV     : {len(seen_comment_content_keys)}")
    print(f"Lokasi file output             : {args.output}")
    print("=" * 66)
    return 0


if __name__ == "__main__":
    sys.exit(main())
