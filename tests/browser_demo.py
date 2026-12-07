"""Real Chromium checkpoint-2 acceptance.

Install the application requirements, then `pip install playwright==1.62.0` and
`python -m playwright install chromium`. Run `python tests/browser_demo.py`.
Set --browser to use an existing Chromium and --app-python for a separate venv.
Use --screenshot and --evidence to save a fresh result outside the source tree.
"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def running_app(python):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    command = [python, "-m", "streamlit", "run", "app.py", "--server.address", "127.0.0.1",
               "--server.port", str(port), "--server.headless", "true",
               "--browser.gatherUsageStats", "false"]
    proc = subprocess.Popen(command, cwd=ROOT)
    try:
        opener = build_opener(ProxyHandler({}))
        for _ in range(200):
            if proc.poll() is not None:
                raise RuntimeError(f"Streamlit exited with code {proc.returncode}")
            try:
                with opener.open(base + "/_stcore/health", timeout=1) as response:
                    if response.read() == b"ok":
                        break
            except OSError:
                pass
            time.sleep(.1)
        else:
            raise RuntimeError("Streamlit health check timed out")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def select(page, label, option):
    control = page.get_by_role("combobox", name=re.compile(label))
    control.click()
    page.get_by_role("option", name=option, exact=True).click()
    expect(control).to_have_accessible_name(re.compile(re.escape(option)))


def no_result(page):
    expect(page.get_by_role("heading", name="Результат бэктеста")).to_have_count(0)
    expect(page.get_by_test_id("stVegaLiteChart")).to_have_count(0)
    expect(page.get_by_role("button", name="Скачать результат JSON")).to_have_count(0)


def test_path(page, symbol, mode, screenshot=None):
    source, reply = json.loads((ROOT / "examples" / f"demo-{symbol.lower()}.json").read_text("utf-8"))["history"]
    text = page.get_by_role("textbox", name="Торговое правило")
    expect(text).to_have_value(source)
    confirm = page.get_by_role("button", name="Подтвердить и рассчитать")
    expect(confirm).to_have_count(0)
    no_result(page)
    page.get_by_role("button", name="Разобрать правило").click()
    answer = page.get_by_role("textbox", name="Ваш ответ")
    expect(answer).to_be_visible()
    expect(confirm).to_have_count(0)
    no_result(page)
    answer.fill(reply)
    page.get_by_role("button", name="Отправить уточнение").click()
    expect(confirm).to_be_visible()
    expect(page.get_by_text(re.compile(f"Держать {symbol}, пока закрытие"))).to_be_visible()
    no_result(page)
    return confirm_and_check(page, symbol, mode, [source, reply], screenshot=screenshot)


def confirm_and_check(page, symbol, mode, history, *, screenshot=None, revision=None):
    page.get_by_role("button", name="Подтвердить и рассчитать").click()
    result = page.get_by_role("heading", name="Результат бэктеста")
    expect(result).to_be_visible()
    expect(page.get_by_text(re.compile(f"{symbol} · Независимая сверка пройдена"))).to_be_visible()
    expect(page.get_by_test_id("stVegaLiteChart")).to_have_count(2)
    # Both market examples have changing prices and non-zero drawdowns. A chart
    # placeholder or a collapsed Y axis is a visible regression even if its SVG exists.
    for chart in page.get_by_test_id("stVegaLiteChart").all():
        paths = chart.locator("g.mark-line path")
        expect(paths).to_have_count(2)
        heights = paths.evaluate_all("paths => paths.map(path => path.getBBox().height)")
        assert min(heights) > 1, f"Flat rendered series for {symbol}: {heights}"
    expect(page.get_by_text("Стратегия. Максимальная просадка", exact=False)).to_be_visible()
    expect(page.get_by_text("Не является инвестиционной рекомендацией.", exact=False)).to_be_visible()
    if screenshot:
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        page.get_by_role("heading", name="Подтвердите правило").evaluate(
            "el => el.scrollIntoView({block:'start',behavior:'instant'})"
        )
        page.screenshot(path=str(screenshot), animations="disabled")
    page.get_by_text("Журнал исполнений и сверка", exact=True).click()
    expect(page.get_by_test_id("stExpander").get_by_text("SHA-256 среза", exact=False)).to_be_visible()
    expect(page.get_by_test_id("stExpander").get_by_test_id("stDataFrame").first).to_be_visible()
    # Download the actual bytes returned to the user, also check which data they refer to.
    with page.expect_download() as event:
        page.get_by_role("button", name="Скачать результат JSON").click()
    download = event.value
    report = json.loads(Path(download.path()).read_text("utf-8"))
    assert report["rule"]["symbol"] == symbol and report["parse_mode"] == mode
    assert report["history"] == history and report["verification"]["status"] == "passed"
    assert report.get("user_revision") == revision
    assert report["data_mode"] == "market"
    assert report["data_sha256"] in page.get_by_test_id("stExpander").inner_text()
    assert len(report["strategy"]["equity"]) == len(report["buy_hold"]["equity"]) > 2
    return {"symbol": symbol, "mode": mode, "window": report["rule"]["window"],
            "slice_sha256": report["data_sha256"], "equity_points": len(report["strategy"]["equity"]),
            "strategy_fills": len(report["strategy"]["fills"]),
            "hold_fills": len(report["buy_hold"]["fills"]), "verification": "passed"}


def explicit_rule_after_clarification(page):
    # Start from an SBER question and deliberately pick a different stock.
    select(page, "Пример для бумаги", "SBER")
    original = json.loads((ROOT / "examples/demo-sber.json").read_text("utf-8"))["history"][0]
    expect(page.get_by_role("textbox", name="Торговое правило")).to_have_value(original)
    expect(page.get_by_role("alert")).to_have_count(0)
    page.get_by_role("button", name="Разобрать правило").click()
    expect(page.get_by_role("textbox", name="Ваш ответ")).to_be_visible()
    question = page.get_by_role("alert").inner_text().strip()
    assert question
    page.get_by_text("Задать правило явно", exact=True).click()
    editor = page.get_by_test_id("stExpander")
    expect(editor.get_by_text("Выберите бумагу", exact=True)).to_be_visible()
    expect(editor.get_by_text("Выберите окно", exact=True)).to_be_visible()
    replace = page.get_by_role("button", name="Использовать это правило в шаблонном режиме")
    expect(replace).to_be_disabled()
    select(page, "Бумага нового правила", "GAZP")
    expect(replace).to_be_disabled()
    select(page, "Окно нового правила", "10")
    expect(replace).to_be_enabled()
    displayed = editor.get_by_text(re.compile(r"держи GAZP, пока закрытие выше SMA\(10\)"))
    expect(displayed).to_be_visible()
    canonical = displayed.inner_text()
    no_result(page)
    replace.click()
    expect(page.get_by_role("combobox", name=re.compile("Режим разбора"))).to_have_accessible_name(re.compile("Шаблон"))
    expect(page.get_by_role("textbox", name="Торговое правило")).to_have_value(canonical)
    expect(page.get_by_text("Вы задали новое правило в форме уточнения.", exact=False)).to_be_visible()
    expect(page.get_by_text("Держать GAZP, пока закрытие строго выше простой средней за 10 сессий.", exact=False)).to_be_visible()
    no_result(page)
    expected_revision = {"from_mode": "replay", "from_history": [original],
                         "from_question": question, "user_selected": {"symbol": "GAZP", "window": 10}}
    result = confirm_and_check(page, "GAZP", "template", [canonical], revision=expected_revision)
    assert result["window"] == 10
    return {**result, "origin": "explicit_revision_after_replay_clarification"}


def run(page, url, screenshot):
    page.goto(url)
    evidence = []
    report = test_path(page, "SBER", "replay", screenshot)
    assert report["window"] == 5
    evidence.append(report)

    select(page, "Пример для бумаги", "GAZP")
    evidence.append(test_path(page, "GAZP", "replay"))
    assert report["slice_sha256"] != evidence[-1]["slice_sha256"]

    select(page, "Режим разбора", "Шаблон")
    evidence.append(test_path(page, "GAZP", "template"))

    source = page.get_by_role("textbox", name="Торговое правило")
    source.fill("Тестовый запрос, для которого нет записи.")
    source.press("Tab")
    expect(page.get_by_role("button", name="Подтвердить и рассчитать")).to_have_count(0)
    no_result(page)

    select(page, "Режим разбора", "Запись вызова LLM")
    page.get_by_role("button", name="Разобрать правило").click()
    expect(page.get_by_role("alert")).to_contain_text("нет подходящей записи")
    expect(page.get_by_role("button", name="Подтвердить и рассчитать")).to_have_count(0)
    no_result(page)
    evidence.append(explicit_rule_after_clarification(page))
    return {"status": "passed", "cases": evidence,
            "checks": ["two_turns", "confirmation_required", "nonflat_rendered_price_and_drawdown", "ledger_and_json",
                       "ticker_change_reset", "mode_change_reset", "text_change_reset", "missing_replay",
                       "explicit_revision_no_defaults", "separate_confirmation_and_revision_trace"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-python", default=sys.executable)
    parser.add_argument("--browser", help="Path to an installed Chromium executable")
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    with running_app(args.app_python) as url, sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=args.browser, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1400},
                                device_scale_factor=1, locale="ru-RU", reduced_motion="reduce")
        try:
            result = run(page, url, args.screenshot)
            result["chromium_version"] = browser.version
        finally:
            browser.close()
    encoded = json.dumps(result, indent=2, ensure_ascii=False)
    print(encoded)
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
