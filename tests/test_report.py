import io
import json
from unittest.mock import patch

import pytest

from moex_agent import explain, news, report, workflow

RULES = [json.loads(line) for line in open("eval/explain_rules.jsonl", encoding="utf-8")]


def points(values, in_market=True):
    return [{"date": f"2024-01-{i + 1:02d}", "equity": v, "in_market": in_market} for i, v in enumerate(values)]


def test_lag_window_finds_largest_growth_of_gap():
    strategy = points([100, 100, 100, 100, 104])
    buy_hold = points([100, 95, 110, 120, 121])
    lag = report.lag_window(strategy, buy_hold, 100)
    assert (lag["start"], lag["end"], round(lag["growth_pp"], 6)) == ("2024-01-02", "2024-01-04", 25)


def test_whipsaw_needs_several_short_losses():
    equity = points([100] * 30)
    trade = lambda a, b, r: {"entry_date": equity[a]["date"], "exit_date": equity[b]["date"], "return_pct": r}
    assert report.whipsaw([trade(0, 2, -1), trade(3, 5, -1)], equity) is None
    spot = report.whipsaw([trade(0, 2, -1), trade(3, 5, -2), trade(6, 8, -1), trade(9, 29, -5)], equity)
    assert spot["count"] == 3 and spot["loss_pct"] == -4


def test_large_moves_are_sorted_and_flag_position():
    closes = [100, 101, 100] * 8 + [110, 99]
    bars = [{"close": c} for c in closes]
    equity = points([100] * (len(closes) - 1), in_market=False)
    moves, threshold = report.large_moves(bars, equity)
    assert threshold >= report.MOVE_MIN_PCT
    assert [round(m["move_pct"], 1) for m in moves] == [10.0, -10.0]
    assert moves[0]["in_market"] is False and moves[0]["date"] == equity[-2]["date"]


@pytest.fixture(scope="module")
def runs():
    return [workflow.run(rule, with_news=False, refresh=False) for rule in RULES]


def test_strategy_and_buy_hold_share_sessions(runs):
    for run in runs:
        assert [p["date"] for p in run["strategy"]["equity"]] == [p["date"] for p in run["buy_hold"]["equity"]]
        assert run["bars"][0]["date"] >= run["rule"]["start"]
        assert all(len(line) == len(run["bars"]) for line in run["indicators"].values())


def test_template_passes_its_own_check(runs):
    for run in runs:
        facts = run["facts"]
        assert explain.check(explain.template(facts), explain.facts_for_model(facts), facts["difference_pp"]) == []


def test_check_catches_hallucinations(runs):
    facts = runs[0]["facts"]
    model_input = explain.facts_for_model(facts)
    gap = explain.num(abs(facts["difference_pp"]))
    wrong_side = "обогнала" if facts["difference_pp"] < 0 else "отстала от"
    bad = (f"Стратегия {wrong_side} удержание на {gap} п.п. и заработала 777,7% из-за новостей 2019-05-05. "
           "Рекомендую купить.")
    problems = " | ".join(explain.check(bad, model_input, facts["difference_pp"]))
    for expected in ("перепутано", "777,7", "2019-05-05", "из-за", "Рекомендую", "оговорки"):
        assert expected in problems


def test_gap_inside_another_number_is_not_a_swap():
    text = f"Стратегия отставала: акция дала +223,5%. {explain.DISCLAIMER}"
    assert explain.check(text, {"numbers": [223.5]}, 3.5) == []
    assert explain.check(f"Стратегия отставала на 3,5 п.п. {explain.DISCLAIMER}", {"n": [3.5]}, 3.5) != []


def test_bad_model_text_falls_back_to_template(runs, monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://127.0.0.1:9")
    facts = runs[0]["facts"]
    with patch.object(explain.llm, "chat_json", return_value={"text": "Доходность 999%. " + explain.DISCLAIMER}):
        out = explain.explain(facts, use_llm=True)
    assert out["source"] == "template" and out["text"] == explain.template(facts) and out["problems"]


RSS = """<rss><channel>
<item><title>Сбербанк отчитался о прибыли - РБК</title><source url="https://rbc.ru">РБК</source>
<link>https://example.com/1</link><pubDate>Thu, 11 Jul 2024 09:00:00 GMT</pubDate></item>
<item><title>Рецепт пирога - Кухня</title><source url="https://k.ru">Кухня</source>
<link>https://example.com/2</link><pubDate>Thu, 11 Jul 2024 09:00:00 GMT</pubDate></item>
<item><title>Индекс Мосбиржи снизился - Интерфакс</title><source url="https://if.ru">Интерфакс</source>
<link>https://example.com/3</link><pubDate>Wed, 10 Jul 2024 09:00:00 GMT</pubDate></item>
<item><title>Сбер запустил сервис - Ведомости</title><source url="https://v.ru">Ведомости</source>
<link>https://example.com/4</link><pubDate>Mon, 01 Jul 2024 09:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_news_keeps_relevant_headlines_near_the_date(tmp_path, monkeypatch):
    monkeypatch.setattr(news, "CACHE", tmp_path)
    with patch.object(news.request, "urlopen", return_value=io.BytesIO(RSS.encode())) as urlopen:
        items = news.headlines("SBER", "2024-07-11")
        assert news.headlines("SBER", "2024-07-11") == items
    assert urlopen.call_count == 1
    assert [item["title"] for item in items] == ["Сбербанк отчитался о прибыли", "Индекс Мосбиржи снизился"]


def test_news_failure_is_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(news, "CACHE", tmp_path)
    with patch.object(news.request, "urlopen", side_effect=OSError("offline")):
        assert news.attach("SBER", [{"date": "2024-07-11"}]) == [{"date": "2024-07-11", "news": None}]


def test_spelled_dates_must_match_facts(runs):
    facts = runs[0]["facts"]
    model_input = explain.facts_for_model(facts)
    day = facts["first_session"]
    months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
              "октября", "ноября", "декабря"]
    spelled = f"{int(day[8:])} {months[int(day[5:7]) - 1]} {day[:4]}"
    ok = explain.check(f"Период начался {spelled}. {explain.DISCLAIMER}", model_input, facts["difference_pp"])
    bad = explain.check(f"Обвал случился 31 декабря 2019. {explain.DISCLAIMER}", model_input, facts["difference_pp"])
    assert ok == [] and bad == ["дата не из фактов: 31 декабря 2019"]
