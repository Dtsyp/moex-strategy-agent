import pytest

from moex_agent import data
from moex_agent.universe import find_tickers


def candle(day, price):
    return {"date": day, "open": price, "high": price, "low": price, "close": price, "volume": 10.0}


def test_cache_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "CACHE", tmp_path)
    data.write_cache("VTBR", [candle("2024-01-01", 117.14999999999999)])
    assert data.read_cache("VTBR")[0]["close"] == 117.15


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


def test_warmup_larger_than_cache_is_a_data_error(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "CACHE", tmp_path)
    data.write_cache("YDEX", [candle("2025-01-20", 111)])
    with pytest.raises(data.DataError, match="Уменьшите окно"):
        data.load_bars("YDEX", "2025-01-01", "2025-12-01", warmup=200, refresh=False)
