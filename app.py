"""Streamlit interface to the same parsing and confirmation boundary as the CLI."""
import json
import os
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from moex_agent.parser import parse
from moex_agent.report_facts import DISCLAIMER
from moex_agent.workflow import make_proposal, simulate

ROOT = Path(__file__).parent
st.set_page_config(page_title="MOEX · Проверка стратегии", layout="wide")
state = st.session_state
# Без локальной модели по умолчанию показываем запись: так проходит весь путь до отчёта.
MODES = {"replay": "Запись вызова LLM", "template": "Шаблон", "live": "Новый вызов LLM"}
HAS_LLM = bool(os.environ.get("MOEX_LLM_BASE_URL", "").strip())
COSTS = "Начальный капитал 100 000 ₽ · комиссия 0,05% с каждой стороны · проскальзывание 0,10% · без дивидендов"
EXAMPLES = {}
for symbol in ["SBER", "GAZP"]:
    path = ROOT / "examples" / f"demo-{symbol.lower()}.json"
    if path.exists():
        EXAMPLES[symbol] = json.loads(path.read_text(encoding="utf-8"))["history"]
    else:
        EXAMPLES[symbol] = [f"С 1 февраля по 31 марта 2024 держать {symbol}, пока закрытие выше SMA(5), иначе деньги."]


def clear_decision():
    for key in ("parsed", "proposal", "outcome", "error"):
        state.pop(key, None)


def reset():
    clear_decision()
    state.history = []
    state.reply = ""
    for key in ("editor_symbol", "editor_window"):
        state.pop(key, None)


def choose():
    reset()
    state.source = EXAMPLES[state.example][0]


def run_recorded_demo():
    """Пройти сохранённый двухходовый диалог. Вызывать только через on_click."""
    symbol = state.get("example", "SBER")
    if symbol not in EXAMPLES:
        symbol = "SBER"
    history = list(EXAMPLES[symbol])
    reset()
    # Callback выполняется до виджетов, поэтому ключи mode/example/source можно задать.
    state.mode = "replay"
    state.example = symbol
    state.source = history[0]
    interpret(history)


def use_recorded_reply():
    history = EXAMPLES.get(state.get("example", "SBER"), [])
    if len(state.history) < len(history):
        interpret([*state.history, history[len(state.history)]])
        state.reply = ""


def interpret(history, revision=None):
    clear_decision()
    state.history = list(history)
    try:
        parsed = parse(history, state.mode)
        state.parsed = parsed
        if parsed["status"] == "ready":
            state.proposal = make_proposal(history, state.mode, parsed, revision=revision)
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        state.error = str(exc)


def submit_reply():
    value = state.reply
    if value.strip():
        interpret([*state.history, value])
    state.reply = ""


def canonical_rule(symbol, window):
    return f"За февраль и март 2024 держи {symbol}, пока закрытие выше SMA({window}), иначе деньги."


def use_explicit_rule():
    symbol, window = state.editor_symbol, state.editor_window
    if symbol not in scope["symbols"] or window not in scope["windows"]:
        return
    revision = {"from_mode": state.mode, "from_history": list(state.history),
                "from_question": state.parsed["question"], "user_selected": {"symbol": symbol, "window": window}}
    reset()
    state.source = canonical_rule(symbol, window)
    state.mode = "template"
    state.example = symbol
    interpret([state.source], revision=revision)


def readable(day):
    if day == "initial":
        return "до первой сессии"
    return day or "-"


def current_stage():
    if state.get("outcome"):
        return 4
    if state.get("proposal"):
        return 3
    if state.get("parsed"):
        status = state.parsed.get("status")
        if status == "clarify":
            return 2
        if status in ("unsupported", "error", "abstain"):
            return 1
        return 3
    if state.get("error"):
        return 1
    return 0


def render_stages():
    labels = ["Ввод правила", "Уточнение", "Подтверждение", "Расчёт и отчёт"]
    stage = current_stage()
    if state.get("parsed") and state.parsed.get("status") == "clarify":
        active = 1
    elif stage >= 4:
        active = 3
    elif stage >= 3:
        active = 2
    elif stage >= 1 and state.get("parsed"):
        active = 0 if state.parsed.get("status") in ("unsupported", "error", "abstain") else 1
    else:
        active = 0
    cols = st.columns(len(labels))
    for index, (column, label) in enumerate(zip(cols, labels)):
        marker = "●" if index == active else ("✓" if index < active else "○")
        column.markdown(f"**{marker} {label}**" if index == active else f"{marker} {label}")


def render_weak_spots(facts):
    st.subheader("Где стратегия выглядела слабее")
    if not facts["weak_spots"]:
        st.info("Отдельных слабых окон по просадке и отставанию от удержания не выделено.")
        return
    rows = []
    for spot in facts["weak_spots"]:
        if spot["kind"] == "max_drawdown":
            rows.append({
                "Тип": "Просадка стратегии",
                "Начало": spot["start"],
                "Конец": spot["end"],
                "Величина": f"{spot['drawdown_pct']:.3f}%",
                "Восстановление": readable(spot.get("recovery_date")),
            })
        elif spot["kind"] == "lag_vs_buy_hold":
            rows.append({
                "Тип": "Отставание от удержания",
                "Начало": spot["start"],
                "Конец": spot["end"],
                "Величина": f"+{spot['lag_growth_pp']:.3f} п.п.",
                "Восстановление": f"к концу окна {_fmt_lag(spot['lag_at_end_pp'])} п.п.",
            })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def _fmt_lag(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def render_large_moves(facts):
    st.subheader("Крупные движения цены")
    moves = facts.get("large_moves") or []
    if not moves:
        st.write("За период не найдено дневных движений от 3% по закрытию.")
    else:
        frame = pd.DataFrame([
            {"Дата": item["date"], "Движение, %": item["move_pct"], "Закрытие": item["close"],
             "Публикации": "нет данных" if not item.get("news") else len(item["news"])}
            for item in moves
        ])
        st.dataframe(frame, hide_index=True, width="stretch")
    st.caption(facts["news"]["note"])


def render_explanation(report):
    explanation = report.get("explanation") or {}
    facts = report.get("report_facts") or {}
    st.subheader("Объяснение")
    if explanation.get("fallback"):
        st.warning(
            "Ответ модели не прошёл проверку на галлюцинации или недоступен. "
            "Показан шаблонный текст только по фактам расчёта."
        )
        if attempt := explanation.get("llm_attempt"):
            with st.expander("Почему отклонён ответ модели"):
                st.json({
                    "fallback_reason": explanation.get("fallback_reason"),
                    "validation": attempt.get("validation"),
                    "error": attempt.get("error"),
                    "raw": attempt.get("raw"),
                })
    st.write(explanation.get("text") or "Текст объяснения недоступен.")
    validation = explanation.get("validation") or {}
    if validation and not validation.get("ok", True):
        st.error("Проверка текста нашла числа или формулировки вне фактов расчёта.")
        st.json(validation)
    else:
        st.caption(
            f"Режим объяснения: {explanation.get('mode', '-')} · "
            f"цифры только из report_facts · run_id {report.get('run_id', '-')}"
        )
    if facts:
        with st.expander("Факты отчёта (JSON)"):
            st.json(facts)


def render_result(report):
    st.warning(DISCLAIMER)
    verification = report["verification"]
    if verification["status"] != "passed":
        st.error("Независимый расчёт выявил расхождение. Успешный отчёт не сформирован.")
        st.json(verification)
        if explanation := report.get("explanation"):
            st.subheader("Что известно до устранения расхождения")
            st.write(explanation.get("text", ""))
        return

    facts = report.get("report_facts")
    st.header("Результат бэктеста")
    st.caption(
        f"{report['rule']['symbol']} · SMA({report['rule']['window']}) · "
        f"режим разбора: {report.get('parse_mode', '-')} · независимая сверка пройдена · "
        f"рыночные данные MOEX ISS"
    )
    series = []
    stats = []
    for key, title in (("strategy", "Стратегия"), ("buy_hold", "Купить и держать")):
        leg = report[key]
        stats.append({
            "Портфель": title, "Доходность, %": round(leg["return_pct"], 3),
            "Макс. просадка, %": round(leg["max_drawdown_pct"], 3),
            "Годовая экстраполяция, %": round(leg["annualized_return_pct"], 2) if leg["annualized_return_pct"] is not None else None,
            "Завершённые сделки": leg["closed_trades"], "Исполнения": len(leg["fills"]),
            "Остаток, акций": round(leg["open_qty"], 6),
        })
        peak = 0.0
        for index, point in enumerate(leg["equity"]):
            peak = max(peak, point["equity"])
            series.append({"Портфель": title, "Сессия": index, "Дата": readable(point["date"]),
                           "Капитал, ₽": point["equity"], "Просадка, %": 100*(1-point["equity"]/peak)})
    frame = pd.DataFrame(series)
    for field in ("Капитал, ₽", "Просадка, %"):
        chart = alt.Chart(frame).mark_line(strokeWidth=2.6).encode(
            x=alt.X("Сессия:Q", title="Торговая сессия от начала периода"),
            y=alt.Y(f"{field}:Q", scale=alt.Scale(zero=field == "Просадка, %")),
            color=alt.Color("Портфель:N", scale=alt.Scale(domain=["Стратегия", "Купить и держать"],
                                                         range=["#106457", "#ab5b23"])),
            tooltip=["Дата:N", "Портфель:N", alt.Tooltip(f"{field}:Q", format=",.2f")],
        ).properties(height=320 if field == "Капитал, ₽" else 280, title=field)
        st.altair_chart(chart, width="stretch")
    st.dataframe(pd.DataFrame(stats), hide_index=True, width="stretch")
    for key, label in (("strategy", "Стратегия"), ("buy_hold", "Удержание")):
        leg = report[key]
        if leg["max_drawdown_pct"] > 0:
            recovery = readable(leg["recovery_date"]) if leg["recovery_date"] else "до конца периода не достигнуто"
            st.write(f"{label}. Максимальная просадка {leg['max_drawdown_pct']:.2f}%. "
                     f"Пик {readable(leg['peak_date'])}, минимум {readable(leg['trough_date'])}, восстановление - {recovery}.")

    if facts:
        render_weak_spots(facts)
        render_large_moves(facts)
        render_explanation(report)
    else:
        st.info("Блок объяснения недоступен: в результате нет report_facts.")

    with st.expander("Журнал исполнений и сверка"):
        for key, label in (("strategy", "Стратегия"), ("buy_hold", "Купить и держать")):
            st.write(label)
            if report[key]["fills"]:
                st.dataframe(pd.DataFrame(report[key]["fills"]), hide_index=True, width="stretch")
            else:
                st.write("Исполнений за период нет.")
        st.json(report["verification"])
        st.caption(f"SHA-256 среза {report['data_sha256']} · запуск {report['run_id']}")
    st.caption(" ".join(report["limits"]))
    st.warning(DISCLAIMER)
    st.download_button("Скачать результат JSON", json.dumps(report, ensure_ascii=False, indent=2),
                       file_name=f"{report['rule']['symbol']}-{report['run_id']}.json", mime="application/json")


st.title("Проверка стратегии на Московской бирже")
st.write("Опишите, когда держать акцию, а когда выходить в деньги. Перед расчётом вы увидите точное правило.")
scope = json.loads((ROOT / "configs/scope.json").read_text(encoding="utf-8"))
st.caption(f"TQBR · {', '.join(scope['symbols'])} · {scope['from']} - {scope['to']} · окна SMA {', '.join(map(str, scope['windows']))} сессий")
st.caption(DISCLAIMER)
render_stages()
if "mode" not in state:
    state.mode = "live" if HAS_LLM else "replay"
left, right = st.columns(2)
left.selectbox("Режим разбора", list(MODES), format_func=MODES.get, key="mode", on_change=reset)
right.selectbox("Пример для бумаги", list(EXAMPLES), key="example", on_change=choose)
if state.mode == "replay":
    st.caption("Запись воспроизводит сохранённый ответ модели для точной фразы и истории диалога.")
elif state.mode == "live":
    if HAS_LLM:
        st.caption("Новый запрос отправляется настроенной модели.")
    else:
        st.warning(
            "Для «Новый вызов LLM» нужен MOEX_LLM_BASE_URL. "
            "Сейчас выберите «Запись вызова LLM» или «Шаблон»."
        )
else:
    st.caption("Фразу разбирает шаблон. Этот режим демонстрирует работу без модели.")
if "source" not in state:
    state.source = EXAMPLES[state.example][0]
st.text_area("Торговое правило", key="source", height=95, on_change=reset)
actions = st.columns(2)
if actions[0].button("Разобрать правило", type="primary", disabled=not state.source.strip()):
    interpret([state.source])
actions[1].button(
    "Пройти демо из записи",
    help="Сброс и точный двухходовый диалог SBER/GAZP без ручных уточнений",
    on_click=run_recorded_demo,
)
if user_error := state.get("error"):
    st.error(user_error)
    st.info("Проверьте формулировку, доступность данных или режим разбора, затем повторите шаг.")
if parsed := state.get("parsed"):
    status = parsed["status"]
    if len(state.history) > 1:
        st.caption("Уточнения пользователя · " + " / ".join(state.history[1:]))
    if status == "clarify":
        st.info(parsed["question"])
        recorded_available = (
            state.mode == "replay"
            and len(EXAMPLES.get(state.example, [])) > len(state.history)
        )
        if recorded_available:
            st.caption("Ответ из записи: " + EXAMPLES[state.example][len(state.history)])
            st.button("Подставить ответ из записи", on_click=use_recorded_reply)
        st.text_input("Ваш ответ", key="reply")
        st.button("Отправить уточнение", on_click=submit_reply)
        with st.expander("Задать правило явно"):
            st.write("Здесь можно заменить исходный запрос поддерживаемым правилом. Выберите бумагу и окно SMA самостоятельно.")
            col_a, col_b = st.columns(2)
            symbol = col_a.selectbox("Бумага нового правила", scope["symbols"], index=None,
                                     placeholder="Выберите бумагу", key="editor_symbol")
            window = col_b.selectbox("Окно нового правила, сессий", scope["windows"], index=None,
                                     placeholder="Выберите окно", key="editor_window")
            if symbol and window:
                st.write(canonical_rule(symbol, window))
                st.caption("Исполнение на следующем открытии. " + COSTS)
            st.button("Использовать это правило в шаблонном режиме", on_click=use_explicit_rule,
                      disabled=not (symbol and window))
    elif status in ("unsupported", "error", "abstain"):
        reasons = {
            "symbol": "Эта бумага отсутствует в проверенном срезе.",
            "multiple_symbols": "Можно проверить одну бумагу за запуск.",
            "period": "Доступен период с 1 февраля по 31 марта 2024 года.",
            "window": "Для простой средней доступны окна 2, 5 и 10 сессий.",
            "on_equal": "При равенстве прототип поддерживает выход в деньги.",
            "short": "Короткие позиции выходят за область ЧП2.",
            "short_and_rsi": "Короткие позиции и RSI выходят за область ЧП2.",
            "indicator": "Поддерживается простая скользящая средняя по закрытиям.",
            "crossing": "Прототип проверяет положение закрытия относительно SMA. События пересечения требуют другой стратегии.",
            "condition": "Такое сочетание условий пока не поддерживается.",
        }
        reason = parsed.get("reason", "")
        message = (parsed.get("question") or parsed.get("message") or parsed.get("error")
                   or reasons.get(reason, reason) or "Разбор недоступен.")
        st.warning(message)
        if "MOEX_LLM_BASE_URL" in str(message) or parsed.get("error_type") == "not_configured":
            st.info(
                "Локальная модель не подключена. Нажмите «Пройти демо из записи» "
                "или переключитесь на «Шаблон» с полным правилом SMA(5)."
            )
        elif "нет подходящей записи" in str(message):
            st.info(
                "В режиме записи история должна совпасть буквально. "
                "После лишних уточнений запись не находится. Нажмите «Пройти демо из записи» "
                "или выберите «Шаблон» и фразу с SMA(5)."
            )
            st.button("Сбросить и пройти демо из записи", on_click=run_recorded_demo)
        else:
            st.info("Расчёт не запускался. Измените правило или задайте поддерживаемый вариант в форме уточнения.")
    elif proposal := state.get("proposal"):
        rule = proposal["rule"]
        st.subheader("Подтвердите правило")
        if "user_revision" in proposal:
            st.caption("Вы задали новое правило в форме уточнения. Показан разбор по шаблону.")
        st.write(f"Держать {rule['symbol']}, пока закрытие строго выше простой средней за {rule['window']} сессий. "
                 "При равенстве или ниже - деньги. Сделка на следующем открытии.")
        st.caption(f"{rule['from']} - {rule['to']} · {COSTS}")
        if st.button("Подтвердить и рассчитать", type="primary"):
            state.pop("outcome", None)
            try:
                with st.status("Считаем стратегию и сверяем два движка…", expanded=True) as status_box:
                    status_box.write("Проверка среза котировок")
                    status_box.write("Основной расчёт и независимое удержание")
                    state.outcome = simulate(proposal, proposal["confirmation_id"])
                    status_box.write("Сборка фактов отчёта и объяснения")
                    status_box.update(label="Готово", state="complete")
            except (ValueError, OSError, RuntimeError, KeyError) as exc:
                st.error(str(exc))
                st.info("Подтверждение сброшено ошибкой. Исправьте условие и разберите правило снова.")
        if outcome := state.get("outcome"):
            render_result(outcome)
