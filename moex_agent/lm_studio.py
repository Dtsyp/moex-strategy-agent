"""Локальная проверка Qwen и запуск API с тем же идентификатором модели."""

import argparse
import json
import os
from http.client import HTTPException
from urllib import request

from . import evaluation


def choose_model(models, requested):
    if requested:
        if requested not in models:
            raise ValueError("Такого ID нет в /v1/models. Проверьте --model.")
        return requested
    candidates = [m for m in models if "qwen" in m.lower() and "embed" not in m.lower()]
    if len(candidates) != 1:
        raise ValueError("Укажите точный ID из LM Studio через --model.")
    return candidates[0]


def configure(port, requested):
    base = f"http://127.0.0.1:{port}/v1"
    req = request.Request(base + "/models")
    if key := os.environ.get("MOEX_LLM_API_KEY"):
        req.add_unredirected_header("Authorization", "Bearer " + key)
    with request.urlopen(req, timeout=10) as response:
        entries = json.loads(response.read(256 * 1024))["data"]
    ids = [entry["id"] for entry in entries if isinstance(entry, dict) and isinstance(entry.get("id"), str)]
    model = choose_model(ids, requested)
    os.environ.update(MOEX_LLM_BASE_URL=base, MOEX_LLM_MODEL=model)
    os.environ.setdefault("MOEX_LLM_MAX_TOKENS", "4096")
    return model


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=1234, help="порт локального сервера LM Studio")
    cli.add_argument("--model", help="точный ID модели из /v1/models")
    cli.add_argument("--serve", action="store_true", help="запустить API на 8090 вместо проверки")
    args = cli.parse_args()
    if not 1 <= args.port <= 65535:
        cli.error("Порт должен быть от 1 до 65535.")
    try:
        model = configure(args.port, args.model or os.getenv("MOEX_LLM_MODEL"))
    except (OSError, HTTPException, KeyError, TypeError, json.JSONDecodeError):
        cli.error("Не удалось прочитать /v1/models. Проверьте сервер LM Studio и порт.")
    except ValueError as exc:
        cli.error(str(exc))
    print(f"Выбран ID из LM Studio: {model}", flush=True)
    if args.serve:
        import uvicorn
        uvicorn.run("moex_agent.api:app", host="127.0.0.1", port=8090)
        return

    evaluation.check_model("lm-studio")


if __name__ == "__main__":
    main()
