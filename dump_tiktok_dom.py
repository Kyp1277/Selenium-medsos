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
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_options)
    return driver

def main():
    driver = setup_driver()
    url = "https://www.tiktok.com/@officialinews/video/7646744032302992660"
    print(f"Opening video: {url}")
    driver.get(url)
    time.sleep(6)

    # Click comments
    driver.execute_script("""
        let commentIcon = document.querySelector('[data-e2e="comment-icon"], [class*="CommentIcon"]');
        if (commentIcon) commentIcon.click();
        let elements = document.querySelectorAll('div, span, p, h2');
        for (let el of elements) {
            let text = el.innerText ? el.innerText.trim() : '';
            if (text === 'Comments' || text === 'Komentar') {
                el.click();
                break;
            }
        }
    """)
    time.sleep(3)

    # Save a screenshot to verify comments are visible
    driver.save_screenshot("dom_test.png")
    print("Saved screenshot to dom_test.png")

    # Find element containing specific comment text
    target_phrase = "pahlawan untuk driver"
    print(f"Searching for element containing: '{target_phrase}'")

    elements = driver.find_elements(By.XPATH, f"//*[contains(text(), '{target_phrase}')]")
    if not elements:
        # Try finding elements manually
        all_elements = driver.find_elements(By.XPATH, "//*")
        for el in all_elements:
            try:
                txt = el.text
                if txt and target_phrase in txt:
                    elements.append(el)
            except:
                pass

    print(f"Found {len(elements)} matching elements.")
    for idx, el in enumerate(elements):
        try:
            tag = el.tag_name
            class_name = el.get_attribute("class")
            outer_html = el.get_attribute("outerHTML")[:200]
            print(f"Match {idx}: <{tag} class='{class_name}'> ... OuterHTML: {outer_html}")

            # Print parent elements hierarchy
            parent = el
            for i in range(5):
                parent = parent.find_element(By.XPATH, "..")
                p_tag = parent.tag_name
                p_class = parent.get_attribute("class")
                p_e2e = parent.get_attribute("data-e2e")
                print(f"  Parent {i+1}: <{p_tag} class='{p_class}' data-e2e='{p_e2e}'>")
        except Exception as e:
            print(f"  Error printing element details: {e}")

    driver.quit()

if __name__ == "__main__":
    main()
