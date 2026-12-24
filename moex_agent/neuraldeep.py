"""Проверка NeuralDeep без локального сервера и без резервной подмены провайдера."""

import os

from . import evaluation, llm


def main():
    if not os.environ.get("NEURALDEEP_API_KEY", "").strip():
        raise SystemExit("Для проверки задайте NEURALDEEP_API_KEY.")
    if llm.endpoint() != llm.NEURALDEEP_URL:
        raise SystemExit("Выбран другой сервер. Для проверки NeuralDeep уберите MOEX_LLM_BASE_URL.")
    print(f"NeuralDeep — {llm.model_name()}", flush=True)
    evaluation.check_model("neuraldeep")


if __name__ == "__main__":
    main()
