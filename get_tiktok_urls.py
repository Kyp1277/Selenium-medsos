import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from webdriver_manager.chrome import ChromeDriverManager

def setup_driver():
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1280,1024")
    # Anti-bot
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_options)
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {
            "source": "const newProto = navigator.__proto__; delete newProto.webdriver; navigator.__proto__ = newProto;"
        },
    )
    return driver

def test_google():
    driver = setup_driver()
    try:
        url = "https://www.google.com/search?q=site:tiktok.com+Nadiem+Chromebook"
        driver.get(url)
        time.sleep(3)
        print("Page Title:", driver.title)
        driver.save_screenshot("google_debug.png")
        print("Saved screenshot to google_debug.png")

        # Check if captcha
        if "captcha" in driver.title.lower() or "sorry" in driver.title.lower():
            print("Google Search blocked by CAPTCHA!")

        links = driver.find_elements(By.TAG_NAME, "a")
        for idx, link in enumerate(links[:20]):
            href = link.get_attribute("href")
            text = link.text
            if href:
                print(f"{idx}: {text} -> {href[:60]}")
    finally:
        driver.quit()

if __name__ == "__main__":
    test_google()
