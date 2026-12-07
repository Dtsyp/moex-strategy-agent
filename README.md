# MOEX Strategy Agent

Опишите по-русски, когда держать акцию и когда выходить в деньги. Приложение задаст уточнение, покажет формальное правило и после вашего подтверждения сравнит стратегию с удержанием той же акции.

**Демо без установки.** [Откройте демо в браузере](https://dtsyp.github.io/moex-strategy-agent/). Для показа без интернета можно скачать [тот же HTML](reports/demo.html) кнопкой **Download raw file**. Выберите SBER или GAZP и окно средней, подтвердите правило. Доступны шесть ранее рассчитанных сценариев. Для своей фразы и нового вызова LLM используйте приложение ниже.

[Отчёт ЧП2](reports/checkpoint-2.md) · [Оценка разбора](reports/checkpoint-2.md#разбор-фраз-и-первые-метрики) · [Скриншот приложения](reports/demo-screen.png)

## Запуск приложения

Проверенная среда — Python 3.12. Из корня репозитория создайте виртуальное окружение и активируйте его.

```bash
python -m venv .venv
```

В PowerShell выполните `.\.venv\Scripts\Activate.ps1`, в Linux или macOS — `source .venv/bin/activate`. Дальнейшие команды одинаковы.

```bash
python -m pip install -r requirements.lock
python -m moex_agent.data --fetch
python -m streamlit run app.py
```

Если ISS вернул HTTP 503, распакуйте комплект исходных страниц `moex-cp2-data.zip`, переданный с отчётом. Укажите путь к папке с четырьмя JSON и запустите приложение.

```bash
python -m moex_agent.data --raw-dir "ПУТЬ/К/moex-cp2-data" --offline
python -m streamlit run app.py
```

Откройте локальный адрес, который выведет Streamlit. Для первого показа оставьте «Запись вызова LLM» и пример SBER. Нажмите «Разобрать правило», введите подсказанный ответ про окно, прочитайте карточку и нажмите «Подтвердить и рассчитать». Смените бумагу на GAZP и повторите путь. В режиме записи произвольная фраза требует нового вызова модели. Для нового разбора выберите «Новый вызов LLM» и подключите модель по [инструкции](evidence/llm.md). Если приложение просит уточнение, можно ответить текстом или раскрыть «Задать правило явно». Выбор бумаги и окна заменит исходное описание видимой формулировкой. Этот путь использует шаблон и требует отдельного подтверждения перед расчётом.

## Данные и расчёт

Прототип работает с дневными свечами TQBR с 1 февраля по 31 марта 2024 года, с январской предысторией. Стратегия начинает со 100 000 ₽. Закрытие строго выше SMA(2), SMA(5) или SMA(10) даёт цель держать акцию, иначе — деньги. Исполнение на открытии следующей торговой сессии. Удержание покупает на первом открытии. Комиссия 0,05% с каждой стороны, проскальзывание 0,10%. Обе кривые ценовые. Дивиденды, налоги, лоты и проценты на остаток исключены. Новости запланированы к ЧП3.

- `moex_agent/data.py` проверяет исходные страницы, календарь и итоги торгов, формирует CSV. [Происхождение среза](evidence/iss.md).
- `moex_agent/parser.py` получает структуру правила, валидирует поля и обрабатывает уточнения. Эталоны, версии и команды оценки лежат в [eval](eval/README.md).
- `moex_agent/workflow.py` связывает подтверждение с конкретными параметрами и срезом. CLI и Streamlit используют эту же функцию.
- `engine.py` ведёт остатки денег и акций. `reference.py` независимо считает интервалы владения. `compare.py` проверяет каждое исполнение, дневную кривую и итоговые метрики.

## Воспроизведение

```bash
python -m pytest -q
python -m moex_agent.demo_cases --out runs/local/demo
python -m moex_agent.offline_demo --runs runs/local/demo --output runs/local/demo.html
python -m moex_agent.evaluation score --run eval/runs/cp2
python -m moex_agent.evaluation score --corpus eval/holdout-v2 --run eval/runs/holdout-v2
python -m moex_agent.evaluation score --corpus eval/holdout-v2 --run eval/runs/release-check
python -m moex_agent.evaluation rescore-guard --corpus eval/holdout-v2 --run eval/runs/release-check --check eval/runs/release-check/final-guard.json
```

Для отдельного запуска из консоли передайте исходную фразу и ответ на уточнение. Проверьте карточку в сохранённом JSON и вставьте её `confirmation_id` во вторую команду. Повторно вызывать модель для подтверждения не требуется.

```bash
python -m moex_agent.cli --mode replay --text "За февраль и март 2024 держи Сбер, пока закрытие выше простой скользящей средней, иначе деньги." --reply "Окно средней — 5 торговых сессий." --output proposal.json
python -m moex_agent.cli --proposal proposal.json --confirm ID_ИЗ_КАРТОЧКИ --output result.json
```
