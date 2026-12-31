import subprocess
import sys
import time

from playwright.sync_api import sync_playwright


def run():
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            "App.py",
            "--server.headless=true",
            "--server.port=8511"
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )
    try:
        time.sleep(5)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto("http://127.0.0.1:8511", wait_until="networkidle", timeout=60000)
            page.wait_for_selector("text=StudySmarter", timeout=60000)
            print("Browser smoke test passed")
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    run()
