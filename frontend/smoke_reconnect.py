"""The first health request fails. Check that the next one restores hybrid without a POST."""

import os
from time import monotonic

from playwright.sync_api import sync_playwright


def check(page):
    attempts = []
    posts = []

    def health(route):
        attempts.append(monotonic())
        if len(attempts) == 1:
            route.abort()
        else:
            route.fulfill(json={"status": "ok", "model": "test", "provider": "NeuralDeep"},
                          headers={"Access-Control-Allow-Origin": "http://127.0.0.1:5173"})

    page.route("**/health?web=1", health)
    page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
    page.goto("http://127.0.0.1:5173/")
    warning = page.get_by_text("Нет связи с сервером", exact=False)
    warning.wait_for(timeout=8000)
    text = "Сбер, цена выше SMA 22 в 2024 году"
    page.locator("#prompt").fill(text)
    page.get_by_text("Текст запроса получит NeuralDeep", exact=False).wait_for(timeout=30000)
    assert page.locator("#prompt").input_value() == text
    assert len(attempts) == 2 and attempts[1] - attempts[0] >= 14
    assert not warning.count() and not posts
    print("Reconnected without sending a strategy or erasing the input.")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        check(browser.new_page(locale="ru-RU"))
        browser.close()
