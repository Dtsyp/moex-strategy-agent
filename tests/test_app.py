import pytest
from streamlit.testing.v1 import AppTest

from moex_agent import news, workflow


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "")
    monkeypatch.setattr(news, "attach", lambda ticker, moves: [{**move, "news": []} for move in moves])
    return AppTest.from_file("app.py", default_timeout=60).run()


def click(app, label):
    next(button for button in app.button if button.label == label).click().run()


def test_clarification_then_full_report(app):
    app.text_area(key="request").input("Покупать на пробое 30-дневного максимума, выход ниже 15-дневного минимума, с 2021 по 2024")
    click(app, "Разобрать")
    assert "акцию" in app.info[0].value
    app.text_input(key="answer").input("Магнит").run()
    assert app.session_state.f_ticker == "MGNT" and app.session_state.f_strategy == "breakout"
    assert app.session_state["p_breakout_entry"] == 30 and app.session_state["p_breakout_exit"] == 15
    click(app, "Запустить проверку")
    assert not app.exception and not app.error
    labels = [metric.label for metric in app.metric]
    assert "Доходность стратегии" in labels and "Худшая просадка" in labels
    assert any("Вывод словами" in block.value for block in app.markdown)
    assert any("Автопроверка расчёта пройдена" in block.label for block in app.expander)


def test_buy_and_hold_with_stop_and_take_profit(app):
    app.text_area(key="request").input(
        "Лукойл купить на открытии и держать, тейк-профит 10%, стоп -5% после 2 закрытий подряд, 2023-2024")
    click(app, "Разобрать")
    state = app.session_state
    assert state.f_strategy == "buy_hold" and state.e_take_profit_pct == 10.0
    assert state.e_stop_loss_pct == 5.0 and state.e_confirm == 2
    click(app, "Запустить проверку")
    assert not app.exception and not app.error
    assert any("Автопроверка расчёта пройдена" in block.label for block in app.expander)
    table = app.dataframe[0].value
    assert "Причина выхода" in table.columns
    text = "\n".join(block.value for block in app.markdown)
    assert "Как закрылись сделки: по стопу - " in text and "по сигналу правила" not in text
    assert "в деньгах" not in text and "Иначе" not in text


def test_tomorrow_shows_history_note(app):
    app.text_area(key="request").input("Лукойл покупать завтра на открытии")
    click(app, "Разобрать")
    assert any("на истории" in block.value for block in app.info)
    assert app.session_state.f_strategy == "buy_hold"


def test_failed_verification_hides_the_report_and_allows_retry(app, monkeypatch):
    failed = {"status": "failed", "warnings": [],
              "checks": [{"name": "бэктест стратегии", "ok": False, "detail": "капитал не совпал"}]}
    real_verify = workflow.verify
    calls = {"n": 0}

    def flaky(*args):
        calls["n"] += 1
        return failed if calls["n"] == 1 else real_verify(*args)

    monkeypatch.setattr(workflow, "verify", flaky)
    app.text_area(key="request").input("Татнефть, цена выше SMA 33, с 2022 по 2023 год")
    click(app, "Разобрать")
    click(app, "Запустить проверку")
    assert "Автопроверка расчёта не пройдена" in app.error[0].value and "капитал не совпал" in app.error[0].value
    assert not app.metric and not any("Вывод словами" in block.value for block in app.markdown)
    click(app, "Перезапустить расчёт")
    assert not app.error and any("Вывод словами" in block.value for block in app.markdown)


def test_defaults_are_shown_and_bad_params_block_the_run(app):
    app.text_area(key="request").input("Сбер, RSI, 2024 год")
    click(app, "Разобрать")
    assert any("по умолчанию" in caption.value for caption in app.caption)
    app.session_state["p_rsi_buy_below"] = 50
    app.session_state["p_rsi_sell_above"] = 50
    app.run()
    assert "ниже уровня продажи" in app.error[0].value
    assert next(button for button in app.button if button.label == "Запустить проверку").disabled
