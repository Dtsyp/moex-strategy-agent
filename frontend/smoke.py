"""Exercise the published UI or a local production build against a real API."""

import json
import os
import sys

from playwright.sync_api import sync_playwright


def check(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.set_default_timeout(190_000)
    page.goto(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173/")

    def click(label):
        page.get_by_text(label, exact=True).click()

    def select(ticker):
        page.locator(".tile").filter(has_text=ticker).click()

    prompt = page.locator("#prompt")
    select("GAZP")
    select("LKOH")
    assert "Лукойл" in prompt.input_value()
    prompt.fill("Цена выше EMA 27, стоп 3% за 2024 год")
    click("Разобрать правило")
    page.get_by_placeholder("Ваш ответ").fill("Магнит")
    click("Ответить")
    click("Подтвердить и запустить")
    page.get_by_text("Независимая сверка пройдена").wait_for()
    with page.expect_download() as download:
        click("JSON")
    result = json.loads(download.value.path().read_text(encoding="utf8"))
    assert result["rule"]["ticker"] == "MGNT"
    assert result["rule"]["params"] == {"ma": "ema", "window": 27}
    assert result["rule"]["exits"]["stop_loss_pct"] == 3
    assert result["verification"]["status"] == "passed"
    assert result["dividends"] is True
    assert result["buy_hold"]["metrics"]["dividend_income"] > 0
    click("Дивиденды")
    page.get_by_role("columnheader", name="Экс-дата").wait_for()
    click("График")
    for tab in ["Просадка, %", "Цена и сделки", "Показатели"]:
        click(tab)
    page.get_by_text("Коэффициент Шарпа").wait_for()
    page.get_by_role("tab", name="Сделки").click()
    page.get_by_role("columnheader", name="Причина").wait_for()
    click("События")
    click("Разбор")
    page.get_by_text("Шаблон по расчётным данным").wait_for()
    click("График")
    select("SBER")
    assert not page.locator(".report").count()
    assert "SBER" in page.locator(".editor .ant-select").first.inner_text()
    click("Подтвердить и запустить")
    page.get_by_text("SBER · Результат").wait_for()
    page.get_by_role("switch", name="Учитывать дивиденды").click()
    assert not page.locator(".report").count()
    click("Подтвердить и запустить")
    page.get_by_text("SBER · Результат").wait_for()
    assert not page.get_by_role("tab", name="Дивиденды").count()
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_text("Независимая сверка пройдена").scroll_into_view_if_needed()
    assert page.locator("body").evaluate("el => el.scrollWidth <= window.innerWidth")
    assert not errors, errors
    print("Verified dialog, report, download, tabs, ticker switch, manual run and mobile layout")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        check(browser.new_page(locale="ru-RU"))
        browser.close()
