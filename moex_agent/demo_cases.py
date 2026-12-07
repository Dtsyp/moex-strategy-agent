"""Build the six pre-authorised acceptance scenarios from the fixed project scope."""
import argparse
import json
from pathlib import Path

from .parser import parse
from .workflow import ROOT, make_proposal, simulate


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    scope = json.loads((ROOT / "configs/scope.json").read_text(encoding="utf-8"))
    for symbol in scope["symbols"]:
        for window in scope["windows"]:
            text = f"За февраль и март 2024 держи {symbol}, пока закрытие выше SMA({window}), иначе деньги."
            parsed = parse([text], "template")
            proposal = make_proposal([text], "template", parsed)
            expected = {"symbol": symbol, "window": window, "from": scope["from"], "to": scope["to"],
                        "kind": "close_above_sma", "on_equal": "cash"}
            if proposal["rule"] != expected:
                raise ValueError("Правило расходится с заявленным контрольным примером")
            report = simulate(proposal, proposal["confirmation_id"])
            target = folder / f"{symbol}-{window}.json"
            target.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            print(symbol, window, report["verification"]["status"], report["strategy"]["return_pct"], report["buy_hold"]["return_pct"])
            if report["verification"]["status"] != "passed":
                raise ValueError(f"Расхождение в {target}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=ROOT / "runs/local/demo")
    generate(cli.parse_args().out)
