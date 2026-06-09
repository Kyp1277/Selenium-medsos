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

def main():
    driver = setup_driver()
    try:
        url = "https://www.tiktok.com/search?q=Nadiem%20Chromebook"
        print(f"Opening TikTok Search: {url}")
        driver.get(url)
        time.sleep(5)

        driver.save_screenshot("tiktok_search.png")
        print("Saved screenshot to tiktok_search.png")
        print("Page Title:", driver.title)

        links = driver.find_elements(By.TAG_NAME, "a")
        print(f"Found {len(links)} link elements on the page.")
        for idx, link in enumerate(links):
            href = link.get_attribute("href")
            if href and "tiktok.com/@" in href and "/video/" in href:
                print(f"Match: {href}")
    finally:
        driver.quit()

if __name__ == "__main__":
    main()
