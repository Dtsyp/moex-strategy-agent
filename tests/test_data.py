import pytest

from moex_agent import data
from moex_agent.universe import find_tickers


def candle(day, price):
    return {"date": day, "open": price, "high": price, "low": price, "close": price, "volume": 10.0}


def test_split_is_adjusted_back_in_time():
    rows = [candle("2024-01-01", 15000), candle("2024-01-02", 15200), candle("2024-01-03", 151)]
    adjusted, splits = data.adjust_splits(rows)
    assert splits == [{"date": "2024-01-03", "factor": 100}]
    assert [r["close"] for r in adjusted] == [150, 152, 151]
    assert adjusted[0]["volume"] == 1000


def test_reverse_split_and_normal_moves():
    rows = [candle("2024-01-01", 0.02), candle("2024-01-02", 100.0), candle("2024-01-03", 70.0)]
    adjusted, splits = data.adjust_splits(rows)
    assert splits == [{"date": "2024-01-02", "factor": 1 / 5000}]
    assert adjusted[0]["close"] == pytest.approx(100.0)
    assert adjusted[2]["close"] == 70.0  # падение на 30% не сплит


def test_load_bars_warmup_and_range(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "CACHE", tmp_path)
    days = [f"2024-01-{d:02d}" for d in range(1, 31)]
    data.write_cache("SBER", [candle(day, 100 + i) for i, day in enumerate(days)])
    bars, meta = data.load_bars("SBER", "2024-01-10", "2024-01-20", warmup=5, refresh=False)
    assert bars[0]["date"] == "2024-01-05" and bars[-1]["date"] == "2024-01-20"
    assert meta["first_session"] == "2024-01-10"
    with pytest.raises(data.DataError, match="не хватает истории"):
        data.load_bars("SBER", "2024-01-03", "2024-01-20", warmup=5, refresh=False)
    with pytest.raises(data.DataError, match="нет торгов"):
        data.load_bars("SBER", "2025-01-01", "2025-02-01", refresh=False)


def test_tickers_in_text():
    assert find_tickers("Держи акции Сбербанка и Лукойла") == ["SBER", "LKOH"]
    assert find_tickers("Проверь на Мосбирже Газпром нефть") == ["SIBN"]
    assert find_tickers("ММК и Магнит") == ["MAGN", "MGNT"]
    assert find_tickers("сбережения в деньгах") == []
