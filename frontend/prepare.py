"""Generate the static quote snapshot and strategy form schema from the Python package."""
import json
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from moex_agent.data import CACHE, read_cache
from moex_agent.strategies import STRATEGIES, defaults
from moex_agent.universe import STOCKS

out = ROOT / "frontend/public"
stocks = {}
for ticker, (name, _) in STOCKS.items():
    rows = read_cache(ticker)
    stocks[ticker] = dict(name=name, first=rows[0]['date'], last=rows[-1]['date'],
                          prices=[r['close'] for r in rows[-31:]])
schema = {id: {**asdict(obj), "defaults": defaults(id)} for id, obj in STRATEGIES.items()}
(out / 'market.json').write_text(json.dumps(dict(stocks=stocks, strategies=schema), ensure_ascii=False),
                                 encoding='utf8')
(out / 'data').mkdir(exist_ok=True)
for ticker in STOCKS:
    shutil.copyfile(CACHE / f'{ticker}.csv', out / f'data/{ticker}.csv')
