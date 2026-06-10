import os
import time
from pathlib import Path

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys


def load_social_accounts(path="social_accounts.env"):
    env_path = Path(path)
    if not env_path.exists():
        return

    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value and not os.environ.get(key, "").strip():
            os.environ[key] = value


def _first(driver, selectors):
    for selector in selectors:
        try:
            elements = driver.find_elements(By.CSS_SELECTOR, selector)
            for element in elements:
                if element.is_displayed() and element.is_enabled():
                    return element
        except Exception:
            continue
    return None


def _click_text(driver, texts):
    texts = [text.lower() for text in texts]
    try:
        elements = driver.find_elements(By.CSS_SELECTOR, "button, div[role='button'], span[role='button'], a")
        for element in elements:
            label = ((element.text or "") + " " + (element.get_attribute("aria-label") or "")).strip().lower()
            if label and any(text in label for text in texts):
                element.click()
                time.sleep(1.5)
                return True
    except Exception:
        return False
    return False


def _type(element, value):
    element.click()
    time.sleep(0.3)
    element.send_keys(Keys.CONTROL, "a")
    element.send_keys(value)


def auto_login_instagram(driver):
    load_social_accounts()
    username = os.getenv("INSTAGRAM_USERNAME", "").strip()
    password = os.getenv("INSTAGRAM_PASSWORD", "").strip()
    if not username or not password:
        return False

    driver.get("https://www.instagram.com/accounts/login/")
    time.sleep(4)
    user_input = _first(driver, ["input[name='username']", "input[autocomplete='username']"])
    pass_input = _first(driver, ["input[name='password']", "input[type='password']"])
    if not user_input or not pass_input:
        return False

    _type(user_input, username)
    _type(pass_input, password)
    pass_input.send_keys(Keys.ENTER)
    time.sleep(8)
    _click_text(driver, ["not now", "nanti", "simpan info", "save info"])
    return True


def auto_login_facebook(driver):
    load_social_accounts()
    username = (
        os.getenv("FACEBOOK_USERNAME", "").strip()
        or os.getenv("FACEBOOK_EMAIL", "").strip()
    )
    password = os.getenv("FACEBOOK_PASSWORD", "").strip()
    if not username or not password:
        return False

    driver.get("https://www.facebook.com/login")
    time.sleep(4)
    user_input = _first(driver, ["input[name='email']", "input#email"])
    pass_input = _first(driver, ["input[name='pass']", "input#pass", "input[type='password']"])
    if not user_input or not pass_input:
        return False

    _type(user_input, username)
    _type(pass_input, password)
    pass_input.send_keys(Keys.ENTER)
    time.sleep(8)
    return True


def auto_login_twitter(driver):
    load_social_accounts()
    username = (
        os.getenv("TWITTER_USERNAME", "").strip()
        or os.getenv("X_USERNAME", "").strip()
    )
    password = (
        os.getenv("TWITTER_PASSWORD", "").strip()
        or os.getenv("X_PASSWORD", "").strip()
    )
    if not username or not password:
        return False

    driver.get("https://x.com/i/flow/login")
    time.sleep(5)
    user_input = _first(driver, ["input[autocomplete='username']", "input[name='text']", "input[type='text']"])
    if not user_input:
        return False
    _type(user_input, username)
    user_input.send_keys(Keys.ENTER)
    time.sleep(4)

    pass_input = _first(driver, ["input[name='password']", "input[type='password']"])
    if not pass_input:
        extra_input = _first(driver, ["input[data-testid='ocfEnterTextTextInput']", "input[name='text']", "input[type='text']"])
        if extra_input:
            _type(extra_input, username)
            extra_input.send_keys(Keys.ENTER)
            time.sleep(4)
            pass_input = _first(driver, ["input[name='password']", "input[type='password']"])

    if not pass_input:
        return False
    _type(pass_input, password)
    pass_input.send_keys(Keys.ENTER)
    time.sleep(8)
    return True


def auto_login_tiktok(driver):
    load_social_accounts()
    username = (
        os.getenv("TIKTOK_USERNAME", "").strip()
        or os.getenv("TIKTOK_EMAIL", "").strip()
    )
    password = os.getenv("TIKTOK_PASSWORD", "").strip()
    if not username or not password:
        return False

    driver.get("https://www.tiktok.com/login/phone-or-email/email")
    time.sleep(5)
    user_input = _first(driver, ["input[name='username']", "input[type='text']", "input[autocomplete='username']"])
    pass_input = _first(driver, ["input[type='password']", "input[autocomplete='current-password']"])
    if not user_input or not pass_input:
        return False

    _type(user_input, username)
    _type(pass_input, password)
    pass_input.send_keys(Keys.ENTER)
    time.sleep(10)
    return True


def auto_login_threads(driver):
    load_social_accounts()
    username = os.getenv("THREADS_USERNAME", "").strip()
    password = os.getenv("THREADS_PASSWORD", "").strip()
    if not username or not password:
        # Threads can use Instagram login credentials
        username = os.getenv("INSTAGRAM_USERNAME", "").strip()
        password = os.getenv("INSTAGRAM_PASSWORD", "").strip()

    if not username or not password:
        return False

    driver.get("https://www.threads.net/login")
    time.sleep(5)
    user_input = _first(driver, [
        "input[placeholder*='username']",
        "input[placeholder*='Username']",
        "input[type='text']",
        "input[autocomplete='username']"
    ])
    pass_input = _first(driver, [
        "input[type='password']",
        "input[placeholder*='password']",
        "input[placeholder*='Password']"
    ])
    if not user_input or not pass_input:
        return False

    _type(user_input, username)
    _type(pass_input, password)
    pass_input.send_keys(Keys.ENTER)
    time.sleep(8)
    return True
