"""Command line entry point. A digest explicitly approves the printed proposal."""
import argparse
import json
import sys
from pathlib import Path

from .parser import parse
from .workflow import make_proposal, simulate


def main(argv=None):
    cli = argparse.ArgumentParser(description="Проверка торгового правила на MOEX")
    cli.add_argument("--mode", choices=["live", "replay", "template"], default=None, help="По умолчанию шаблон для текста или режим сохранённой карточки")
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="Исходное правило")
    source.add_argument("--proposal", type=Path, help="Сохранённый вывод разбора")
    cli.add_argument("--reply", action="append", default=[], help="Ответ на уточнение")
    cli.add_argument("--confirm", metavar="ID", help="ID показанного правила")
    cli.add_argument("--output", type=Path, help="Сохранить вывод в JSON")
    args = cli.parse_args(argv)
    history = [args.text]
    try:
        if args.proposal:
            if not args.confirm or args.reply:
                raise ValueError("Для сохранённой карточки укажите только её --confirm ID.")
            proposal = json.loads(args.proposal.read_text(encoding="utf-8"))
            if proposal.pop("status", None) != "awaiting_confirmation":
                raise ValueError("Файл не содержит карточку для подтверждения.")
            if args.mode is not None and args.mode != proposal.get("parse_mode"):
                raise ValueError("Режим разбора изменился. Заново разберите текст и подтвердите правило.")
            result = simulate(proposal, args.confirm)
        else:
            if args.confirm:
                raise ValueError("Подтвердите сохранённую карточку через --proposal.")
            mode = args.mode or "template"
            parsed = parse(history.copy(), mode)
            for reply in args.reply:
                if parsed.get("status") != "clarify":
                    raise ValueError("Уточнение можно отправить только после вопроса приложения.")
                history.append(reply)
                parsed = parse(history.copy(), mode)
            result = parsed
            if parsed.get("status") == "ready":
                result = {"status": "awaiting_confirmation", **make_proposal(history, mode, parsed)}
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        result = {"status": "error", "reason": str(exc)}
    encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return int(result.get("status") == "error" or result.get("verification", {}).get("status") == "failed")


if __name__ == "__main__":
    sys.exit(main())
