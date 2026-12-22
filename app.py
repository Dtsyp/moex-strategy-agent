"""Streamlit-интерфейс: фраза -> правило на подтверждение -> бэктест -> отчёт."""

from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

from moex_agent import explain, llm, logs, workflow
from moex_agent.data import HISTORY_START, DataError
from moex_agent.engine import Costs
from moex_agent.parser import parse
from moex_agent.strategies import EXITS, STRATEGIES, count, defaults, describe, plural, sessions, validate_rule
from moex_agent.universe import STOCKS, name

st.set_page_config(page_title="Проверка торговых правил на акциях Мосбиржи", layout="wide")
logs.setup()

ASSUMED_LABELS = {"dates": "период: последние 3 года", "end_date": "конец периода: сегодня",
                  "strategy": "правило: купить и держать (в запросе названы только тейк-профит или стоп)",
                  "confirm": "стоп срабатывает по одному закрытию"}
PARSE_MODES = {"hybrid": "Правила + модель", "rules": "Только правила", "llm": "Модель с проверкой"}
GREEN, RED, GREY = "#2e7d32", "#c62828", "#9e9e9e"


def fmt(value, digits=1, sign=False, suffix="%"):
    if value is None:
        return "-"
    text = f"{value:+.{digits}f}" if sign else f"{value:.{digits}f}"
    return text.replace(".", ",") + suffix


def set_form(rule, assumed=()):
    """Заполнить карточку подтверждения правилом из разбора."""
    st.session_state.f_ticker = rule["ticker"]
    st.session_state.f_strategy = rule["strategy"]
    st.session_state.f_start = date.fromisoformat(rule["start"])
    st.session_state.f_end = date.fromisoformat(rule["end"])
    for key, value in rule["params"].items():
        st.session_state[f"p_{rule['strategy']}_{key}"] = value
    exits = rule.get("exits") or {}
    for key in EXITS:
        st.session_state[f"e_{key}"] = exits.get(key, 1 if key == "confirm" else 0.0)
    st.session_state.assumed = list(assumed)


def handle_parse(history):
    st.session_state.result = None
    with logs.trace(st.session_state.run_id):
        result = parse(history, st.session_state.get("parse_mode", "hybrid"))
    st.session_state.history = history
    st.session_state.parsed = result
    if result["status"] == "ready":
        if "include_dividends" in result:
            st.session_state.include_dividends = result["include_dividends"]
        set_form(result["rule"], result["assumed"])


def reset_request():
    st.session_state.update(run_id=logs.new_id(), parsed=None, result=None, history=[], answer="", assumed=[])


def on_submit_request():
    reset_request()
    text = st.session_state.request.strip()
    if text:
        handle_parse([text])


def on_answer():
    text = st.session_state.answer.strip()
    if text:
        # После проваленной сверки противоречие сидит в прежних репликах, поэтому ответ - новый запрос.
        restart = st.session_state.parsed.get("missing") == ["check"]
        handle_parse([text] if restart else st.session_state.history + [text])
        st.session_state.answer = ""


def on_example(kind):
    reset_request()
    st.session_state.request = STRATEGIES[kind].example


def form_rule():
    kind = st.session_state.f_strategy
    params = {key: st.session_state[f"p_{kind}_{key}"] for key in defaults(kind)}
    exits = {key: st.session_state[f"e_{key}"] for key in EXITS if key != "confirm" and st.session_state[f"e_{key}"]}
    if exits:
        exits["confirm"] = int(st.session_state.e_confirm)
    return {"ticker": st.session_state.f_ticker, "start": st.session_state.f_start.isoformat(),
            "end": st.session_state.f_end.isoformat(), "strategy": kind, "params": params, "exits": exits}


def run_backtest(rule, fee, slippage, cash):
    with logs.trace(st.session_state.run_id):
        return workflow.run(rule, Costs(cash=cash, fee=fee, slippage=slippage),
                            include_dividends=st.session_state.include_dividends)


def init_state():
    if "run_id" not in st.session_state:
        reset_request()
    if "f_ticker" in st.session_state:
        return
    today = date.today()
    set_form({"ticker": "SBER", "strategy": "price_ma", "start": date(today.year - 3, today.month, 1).isoformat(),
              "end": today.isoformat(), "params": defaults("price_ma")})
    for kind in STRATEGIES:
        for key, value in defaults(kind).items():
            st.session_state.setdefault(f"p_{kind}_{key}", value)


def sidebar():
    with st.sidebar:
        st.header("Настройки")
        if llm.configured():
            st.radio("Как разбирать фразу", list(PARSE_MODES), format_func=PARSE_MODES.get, key="parse_mode", on_change=reset_request,
                     help="Правила ищут названия, числа и условия. Модель разбирает "
                          "свободный текст, но её ответ сверяется с вашей фразой.")
            st.toggle("Пересказ отчёта моделью", key="llm_explain",
                      help="Модель пересказывает факты своими словами. Текст проверяется: числа и даты только "
                           "из отчёта, без «из-за» и советов. При нарушении показывается шаблонный вывод.")
            st.caption(f"Модель: {llm.model_name()}")
        else:
            st.session_state.parse_mode = "rules"
            st.caption("Модель не подключена: фраза разбирается правилами, вывод строится по шаблону. "
                       "Как подключить - в README.")
        st.toggle("Учитывать дивиденды", value=True, key="include_dividends",
                  help="На обеих кривых с первой сессии без права на дивиденд. Без налогов и реинвестирования.")
        st.subheader("Издержки")
        fee = st.number_input("Комиссия брокера, %", 0.0, 1.0, 0.05, 0.01, format="%.2f") / 100
        slippage = st.number_input("Проскальзывание, %", 0.0, 1.0, 0.1, 0.05, format="%.2f",
                                   help="Насколько цена исполнения хуже цены открытия.") / 100
        cash = st.number_input("Стартовый капитал, ₽", 10_000, 100_000_000, 100_000, 10_000)
        with st.expander(f"Доступные акции ({len(STOCKS)})"):
            st.markdown("\n".join(f"- **{ticker}** - {stock}" for ticker, (stock, _) in STOCKS.items()))
    return fee, slippage, float(cash)


def strategy_cards():
    items = list(STRATEGIES.items())
    cells = [column for _ in range(0, len(items), 3) for column in st.columns(3)]
    for column, (kind, spec) in zip(cells, items):
        with column.container(border=True, height="stretch"):
            st.markdown(f"**{spec.title}**")
            st.caption(spec.idea)
            st.button("Подставить пример", key=f"example_{kind}", on_click=on_example, args=(kind,),
                      help=spec.example)


def request_block():
    st.text_area("Ваше правило", key="request", height=92, on_change=reset_request,
                 placeholder="Например: Лукойл, покупать когда RSI ниже 30, продавать выше 70, с 2022 по 2024 год")
    st.button("Разобрать", type="primary", on_click=on_submit_request)
    with st.expander("Примеры для пяти типов стратегий"):
        strategy_cards()
    parsed = st.session_state.parsed
    if not parsed:
        return
    st.caption(f"ID запроса {st.session_state.run_id} · {PARSE_MODES[parsed['mode']]}")
    if parsed.get("llm_error"):
        st.caption(f"Ошибка модели при разборе. {parsed['llm_error']}")
    if parsed["status"] == "clarify":
        st.info(parsed["question"])
        st.text_input("Ответ", key="answer", on_change=on_answer,
                      placeholder="Например: Сбербанк" if "ticker" in parsed["missing"] else
                      "Например: стоп 5%" if "exits" in parsed["missing"] else
                      "Например: с 2022 по 2026" if "dates" in parsed["missing"] else "Например: RSI")
    elif parsed["status"] == "unsupported":
        st.warning(parsed["message"])
    elif parsed["status"] == "error":
        st.error(parsed["message"])
    elif parsed["status"] == "ready":
        st.success("Фраза разобрана. Проверьте параметры ниже: их можно поправить перед запуском.")
    for note in parsed.get("notes", []):
        st.info(note)
    if parsed.get("retried"):
        st.caption("Первая попытка модели не прошла сверку с фразой ("
                   + "; ".join(parsed.get("retry_problems", [])) + "), выполнен повторный запрос.")
    if parsed.get("rejected"):
        st.caption("Не взяли из ответа модели, потому что этого нет в вашей фразе: " + ", ".join(parsed["rejected"]))


def confirmation_card():
    st.subheader("Параметры расчёта")
    with st.container(border=True):
        left, middle, right, far = st.columns([2, 2, 1, 1])
        left.selectbox("Акция", list(STOCKS), key="f_ticker", format_func=lambda t: f"{name(t)} ({t})")
        middle.selectbox("Правило", list(STRATEGIES), key="f_strategy", format_func=lambda k: STRATEGIES[k].title)
        right.date_input("С", key="f_start", min_value=HISTORY_START, max_value=date.today(), format="DD.MM.YYYY")
        far.date_input("По", key="f_end", min_value=HISTORY_START, max_value=date.today(), format="DD.MM.YYYY")
        kind = st.session_state.f_strategy
        spec = STRATEGIES[kind]
        columns = st.columns(4)
        for column, (key, param) in zip(columns, spec.params.items()):
            column.number_input(param.label, param.low, param.high, key=f"p_{kind}_{key}", step=1)
        if kind in ("price_ma", "ma_cross"):
            columns[len(spec.params)].radio(
                "Тип средней", ["sma", "ema"], key=f"p_{kind}_ma", horizontal=True,
                format_func={"sma": "простая (SMA)", "ema": "экспоненциальная (EMA)"}.get,
                help="Простая средняя (SMA) одинаково учитывает все дни окна. Экспоненциальная (EMA) "
                     "придаёт больший вес последним дням и быстрее реагирует на разворот.")
        st.markdown("**Тейк-профит и стоп** (необязательно, 0 - не использовать)")
        columns = st.columns(4)
        for column, key in zip(columns[:3], ("take_profit_pct", "stop_loss_pct", "stop_price")):
            column.number_input(EXITS[key][0], 0.0, EXITS[key][2], key=f"e_{key}", step=0.5, format="%g")
        columns[3].number_input(EXITS["confirm"][0], 1, 10, key="e_confirm", step=1,
                                help="Сколько закрытий подряд цена должна быть на уровне стопа или ниже. "
                                     "Внутридневные проколы не считаются: проверяется только цена закрытия.")
        rule = form_rule()
        try:
            validate_rule(rule)
        except ValueError as exc:
            st.error(str(exc))
            return None
        st.markdown(f"**{describe(rule)}**")
        assumed = [ASSUMED_LABELS.get(key) or f"{spec.params[key].label.lower()}: {spec.params[key].default}"
                   for key in st.session_state.assumed if key in ASSUMED_LABELS or key in spec.params]
        if assumed:
            st.caption("В запросе этого не было, взято по умолчанию: " + "; ".join(assumed) + ".")
        st.caption("Решение принимается по цене закрытия, сделка - на открытии следующего дня. Тейк-профит и стоп "
                   "считаются от цены открытия дня покупки; если цена утром откроется с разрывом, продажа будет "
                   "по этой цене открытия, а не точно по уровню стопа.")
    return rule


def metrics_block(facts):
    s, b = facts["strategy"], facts["buy_hold"]
    row = st.columns(4)
    row[0].metric("Доходность стратегии", fmt(s["return_pct"], sign=True),
                  delta=fmt(facts["difference_pp"], sign=True, suffix=" п.п. к удержанию"),
                  help="Изменение капитала за период с учётом комиссий и проскальзывания.")
    row[1].metric("Удержание акции", fmt(b["return_pct"], sign=True),
                  help="Купить в первый день и держать до конца. Режим дивидендов общий для обеих стратегий.")
    row[2].metric("Худшая просадка", fmt(-s["max_drawdown_pct"]),
                  delta=fmt(b["max_drawdown_pct"] - s["max_drawdown_pct"], sign=True, suffix=" п.п. к удержанию"),
                  help="Самое большое падение капитала от пика до дна. У удержания: "
                       f"{fmt(-b['max_drawdown_pct'])}.")
    row[3].metric("Время в акции", fmt(s["exposure_pct"], 0),
                  help="Доля торговых дней, когда стратегия держала акцию. Остальное время акция продана, деньги не работают.")
    row = st.columns(4)
    row[0].metric("Сделок", s["trades"], help="Покупка и продажа считаются одной сделкой.")
    row[1].metric("Прибыльных сделок", fmt(s["win_rate_pct"], 0), help="Доля закрытых сделок с плюсом.")
    row[2].metric("Годовая доходность", fmt(s["cagr_pct"]), help="Среднегодовой темп роста (CAGR). Удержание: "
                  f"{fmt(b['cagr_pct'])}. Не считается для периодов короче полугода.")
    row[3].metric("Коэффициент Шарпа", fmt(s["sharpe"], 2, suffix=""),
                  help="Доходность на единицу риска (волатильности), без учёта безрисковой ставки. "
                       f"Больше - лучше. Удержание: {fmt(b['sharpe'], 2, suffix='')}.")


def price_chart(run):
    rule = run["rule"]
    prices = pd.DataFrame(run["bars"])[["date", "close"]]
    prices["date"] = pd.to_datetime(prices["date"])
    base = alt.Chart(prices).encode(x=alt.X("date:T", title=None))
    layers = []
    holding = pd.DataFrame([{"start": t["entry_date"], "end": t["exit_date"] or run["bars"][-1]["date"]}
                            for t in run["strategy"]["trades"]])
    if not holding.empty:
        layers.append(alt.Chart(holding).mark_rect(color=GREEN, opacity=0.08).encode(x="start:T", x2="end:T"))
    layers.append(base.mark_line(color="#37474f", strokeWidth=1.2).encode(
        y=alt.Y("close:Q", title="Цена, ₽", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("date:T", title="Дата"), alt.Tooltip("close:Q", title="Закрытие")]))
    overlay = {k: v for k, v in run["indicators"].items() if not k.startswith("RSI")}
    if overlay:
        lines = pd.DataFrame({"date": prices["date"], **overlay}).melt("date", var_name="Линия", value_name="value")
        layers.append(alt.Chart(lines.dropna()).mark_line(strokeWidth=1.2).encode(
            x="date:T", y="value:Q", color=alt.Color("Линия:N", legend=alt.Legend(orient="top", title=None))))
    fills = pd.DataFrame(run["strategy"]["fills"])
    if not fills.empty:
        fills["date"] = pd.to_datetime(fills["date"])
        fills["Сделка"] = fills["side"].map({"buy": "покупка", "sell": "продажа"})
        layers.append(alt.Chart(fills).mark_point(filled=True, size=90).encode(
            x="date:T", y="price:Q",
            shape=alt.Shape("Сделка:N", scale=alt.Scale(domain=["покупка", "продажа"],
                                                        range=["triangle-up", "triangle-down"]), legend=None),
            fill=alt.Fill("Сделка:N", scale=alt.Scale(domain=["покупка", "продажа"], range=[GREEN, RED]),
                          legend=None),
            tooltip=[alt.Tooltip("date:T", title="Дата"), "Сделка:N", alt.Tooltip("price:Q", title="Цена", format=".2f")]))
    chart = alt.layer(*layers).properties(height=340, width="container")
    if rule["strategy"] == "rsi":
        p = rule["params"]
        label, values = next(iter(run["indicators"].items()))
        frame = pd.DataFrame({"date": prices["date"], "rsi": values}).dropna()
        levels = pd.DataFrame({"level": [p["buy_below"], p["sell_above"]]})
        rsi_chart = alt.layer(
            alt.Chart(frame).mark_line(color="#6a1b9a", strokeWidth=1).encode(
                x=alt.X("date:T", title=None), y=alt.Y("rsi:Q", title=label, scale=alt.Scale(domain=[0, 100]))),
            alt.Chart(levels).mark_rule(strokeDash=[4, 4], color=GREY).encode(y="level:Q"),
        ).properties(height=140, width="container")
        chart = alt.vconcat(chart, rsi_chart).resolve_scale(x="shared")
    st.altair_chart(chart, width="stretch")
    st.caption("Зелёная заливка - дни, когда стратегия держала акцию. Треугольники - покупки и продажи.")


def equity_chart(run, facts):
    s = pd.DataFrame(run["strategy"]["equity"])[["date", "equity"]].assign(Кривая="Стратегия")
    b = pd.DataFrame(run["buy_hold"]["equity"])[["date", "equity"]].assign(Кривая="Удержание акции")
    frame = pd.concat([s, b])
    frame["date"] = pd.to_datetime(frame["date"])
    layers = []
    windows = pd.DataFrame([{"start": w["start"], "end": w["end"], "Окно": title}
                            for w, title in ((w, {"drawdown": "Худшая просадка", "lag": "Сильнее всего отставала"}
                                              .get(w["kind"])) for w in facts["weak_spots"]) if title])
    if not windows.empty:
        layers.append(alt.Chart(windows).mark_rect(opacity=0.12).encode(
            x="start:T", x2="end:T",
            color=alt.Color("Окно:N", scale=alt.Scale(domain=["Худшая просадка", "Сильнее всего отставала"],
                                                      range=[RED, "#ef6c00"]), legend=alt.Legend(orient="top"))))
    layers.append(alt.Chart(frame).mark_line(strokeWidth=1.4).encode(
        x=alt.X("date:T", title=None), y=alt.Y("equity:Q", title="Капитал, ₽", scale=alt.Scale(zero=False)),
        color=alt.Color("Кривая:N", scale=alt.Scale(range=["#1565c0", GREY]), legend=alt.Legend(orient="top")),
        tooltip=[alt.Tooltip("date:T", title="Дата"), "Кривая:N", alt.Tooltip("equity:Q", title="Капитал", format=",.0f")]))
    st.altair_chart(alt.layer(*layers).resolve_scale(color="independent").properties(height=320),
                    width="stretch")


def trades_table(run):
    trades = run["strategy"]["trades"]
    if not trades:
        st.write("Правило ни разу не открыло позицию за этот период.")
        return
    st.dataframe(pd.DataFrame([{
        "Покупка": t["entry_date"], "Цена покупки": round(t["entry_price"], 2),
        "Продажа": t["exit_date"] or "открыта", "Цена продажи": round(t["exit_price"], 2) if t["exit_price"] else None,
        "Результат, %": round(t["return_pct"], 2), "Причина выхода": t.get("reason")} for t in trades]),
        hide_index=True)


def weak_spots(facts):
    st.markdown("#### Где правило было слабым")
    spots = facts["weak_spots"]
    if not spots:
        st.write("Заметных слабых мест не найдено.")
        return
    for column, spot in zip(st.columns(len(spots)), spots):
        with column.container(border=True, height="stretch"):
            if spot["kind"] == "drawdown":
                st.markdown(f"**Худшая просадка: {fmt(-spot['depth_pct'])}**")
                recovery = (f"Капитал вернулся к прежнему пику {spot['recovery']}." if spot["recovery"]
                            else "До конца периода капитал к пику не вернулся.")
                st.write(f"С {spot['start']} по {spot['end']}. {recovery}")
                st.caption("Столько потерял бы тот, кто начал в худший момент. Проверьте, готовы ли вы это пережить.")
            elif spot["kind"] == "lag":
                st.markdown(f"**Отставание от удержания: {fmt(spot['growth_pp'], suffix=' п.п.')}**")
                st.write(f"С {spot['start']} по {spot['end']} ({sessions(spot['sessions'])}) акция дала "
                         f"{fmt(spot['buy_hold_pct'], sign=True)}, стратегия {fmt(spot['strategy_pct'], sign=True)}.")
                st.caption("Обычно это рост, который правило пропустило: акция была продана или куплена поздно.")
            else:
                st.markdown(f"**Пила: {count(spot['count'], 'быстрая убыточная сделка', 'быстрые убыточные сделки', 'быстрых убыточных сделок')}**")
                ended = plural(spot["count"], "закончилась", "закончились", "закончились")
                st.write(f"Из {count(spot['closed'], 'закрытой сделки', 'закрытых сделок', 'закрытых сделок')} "
                         f"{spot['count']} {ended} убытком быстрее чем за {sessions(spot['sessions'])}, "
                         f"в сумме {fmt(spot['loss_pct'], sign=True)}.")
                st.caption("Так бывает на боковом рынке: цена ходит вокруг уровня сигнала, и правило покупает и вскоре продаёт.")


def moves_block(facts):
    st.markdown("#### Крупные движения цены и новости рядом")
    if not facts["moves"]:
        st.write("Дней с движением сильнее обычного не было.")
        return
    st.caption(f"Самые сильные дневные изменения цены закрытия (не меньше {fmt(facts['move_threshold_pct'])}). "
               "Рядом - заголовки за день до и после. Это контекст для вашего анализа: совпадение по времени "
               "не означает, что новость стала причиной движения.")
    for move in facts["moves"]:
        position = "акция была куплена" if move["in_market"] else "акции не было в позиции"
        effect = f", капитал стратегии {fmt(move['strategy_pct'], sign=True)}" if move["in_market"] and move["strategy_pct"] is not None else ""
        icon = "🔺" if move["move_pct"] > 0 else "🔻"
        with st.expander(f"{icon} {move['date']}: {fmt(move['move_pct'], sign=True)} - {position}{effect}"):
            if move["news"] is None:
                st.write("Новости не загрузились: нет доступа к Google News.")
            elif not move["news"]:
                st.write("Заголовков о компании или рынке рядом с этой датой не нашлось.")
            for item in move["news"] or []:
                st.markdown(f"- {item['date']} · [{item['title']}]({item['link']}) · *{item['source']}*")


def explanation_block(facts):
    st.markdown("#### Вывод словами")
    use_llm = bool(st.session_state.get("llm_explain")) and llm.configured()
    # Не отправлять данные повторно при каждом обновлении интерфейса.
    cache = st.session_state.result.setdefault("explanations", {})
    key = (use_llm, llm.model_name())
    if key not in cache:
        with logs.trace(st.session_state.run_id), st.spinner("Готовим пояснение"):
            cache[key] = explain.explain(facts, use_llm)
    out = cache[key]
    if out["text"] is None:
        st.error("Вывод словами не прошёл автопроверку и не показывается: " + "; ".join(out["problems"]))
        return
    st.markdown(out["text"])
    if out["source"] == "llm":
        note = "Пересказ модели прошёл проверку: все числа и даты взяты из отчёта, нет причинных формулировок и советов."
        if out.get("retried"):
            note += " (Понадобилась повторная попытка после ошибок: " + "; ".join(out.get("retry_problems", [])) + ".)"
        st.caption(note)
    elif use_llm:
        title = ("Пересказ модели не прошёл проверку даже после повтора, показан шаблонный вывод"
                 if out.get("retried") else "Пересказ модели не прошёл проверку, показан шаблонный вывод")
        with st.expander(title):
            st.markdown("\n".join(f"- {problem}" for problem in out["problems"]))
            if out.get("rejected"):
                st.caption("Отклонённый текст:")
                st.text(out["rejected"])


def assumptions(run):
    costs = run["costs"]
    with st.expander("Как считается и чего расчёт не учитывает"):
        st.markdown(
            "- Данные: дневные свечи режима TQBR с Мосбиржи (ISS), без дополнительной корректировки цен.\n"
            "- Решение принимается после закрытия дня, сделка исполняется на открытии следующего, "
            "поэтому правило не подглядывает в будущее.\n"
            f"- Комиссия {fmt(costs.fee * 100, 2)} и проскальзывание {fmt(costs.slippage * 100, 2)} на каждую сделку. "
            "Налоги не учитываются.\n"
            "- Покупка на весь торговый остаток, продажа - всей позиции. Пока акция продана, деньги лежат без процентов.\n"
            "- При включённом учёте дивидендов право признаётся в первую сессию без дивиденда. Начисления не участвуют в покупках.\n"
            "- Индикаторы считаются с запасом истории до начала периода, чтобы сигнал был с первого дня.")


def verification_block(verification, rule, fee, slippage, cash):
    """Итог автопроверки. False - расчёт не подтверждён, отчёт показывать нельзя."""
    checks = verification["checks"]
    if verification["status"] != "passed":
        st.error("Автопроверка расчёта не пройдена, поэтому отчёт не показывается. Подробности записаны в "
                 "logs/app.log.\n\n" + "\n".join(f"- **{c['name']}**: {c['detail']}" for c in checks if not c["ok"]))
        if rule and st.button("Перезапустить расчёт", key="retry_backtest"):
            try:
                with st.spinner("Перезапускаю расчёт..."):
                    st.session_state.result = run_backtest(rule, fee, slippage, cash)
            except (DataError, ValueError) as exc:
                st.session_state.result = None
                st.error(str(exc))
            st.rerun()
        return False
    for warning in verification["warnings"]:
        st.warning(f"Необычные данные: {warning}. Проверьте, не было ли в этот день события с акцией.")
    with st.expander(f"Автопроверка расчёта пройдена ({len(checks)} из {len(checks)})"):
        st.markdown(
            "Каждый запуск пересчитывается вторым, независимым способом на pandas: другие формулы, "
            "тот же результат с точностью до 1e-9. Если хоть что-то расходится, отчёт не показывается.\n\n"
            + "\n".join(f"- ✓ {c['name']}" for c in checks))
    return True


def results(fee, slippage, cash, rule):
    st.subheader("Результат")
    if st.button("Запустить проверку", type="primary", disabled=rule is None):
        try:
            with st.spinner("Загружаю цены и считаю..."):
                st.session_state.result = run_backtest(rule, fee, slippage, cash)
        except (DataError, ValueError) as exc:
            st.session_state.result = None
            st.error(str(exc))
    run = st.session_state.result
    if not run:
        st.caption("Здесь появится отчёт после запуска.")
        return
    facts = run["facts"]
    if (not rule or run["rule"] != validate_rule(rule) or run["costs"] != Costs(cash, fee, slippage)
            or run["dividends"] != st.session_state.include_dividends):
        st.info("Параметры в карточке изменились. Нажмите «Запустить проверку», чтобы пересчитать.")
        return
    if not verification_block(run["verification"], rule, fee, slippage, cash):
        return
    st.markdown(f"**{describe(run['rule'])}** Период {facts['first_session']} - {facts['last_session']}, "
                f"{sessions(facts['sessions'])}.")
    for warning in facts.get("rule_warnings", []):
        st.warning(warning)
    st.caption(f"Комиссия {fmt(fee * 100, 2)}, проскальзывание {fmt(slippage * 100, 2)} на каждую операцию. "
               + ("С дивидендами без налогов и реинвестирования." if run["dividends"] else "Без дивидендов и налогов."))
    metrics_block(facts)
    price, capital, deals = st.tabs(["Цена и сигналы", "Капитал: стратегия и удержание", "Сделки"])
    with price:
        price_chart(run)
    with capital:
        equity_chart(run, facts)
    with deals:
        trades_table(run)
    if run["dividends"]:
        with st.expander("Начисленные дивиденды"):
            st.write(f"Стратегия — {facts['strategy']['dividend_income']:,.2f} ₽, "
                     f"удержание — {facts['buy_hold']['dividend_income']:,.2f} ₽.")
            rows = [{"Последняя покупка с правом": a["last_buy"], "Экс-дата": a["ex_date"],
                     "Реестр": a["record_date"], "На акцию, ₽": a["rub_per_share"],
                     "Стратегия, ₽": a["amount"], "Удержание, ₽": b["amount"]}
                    for a, b in zip(run["strategy"]["accruals"], run["buy_hold"]["accruals"])]
            if rows:
                st.dataframe(rows, hide_index=True)
            else:
                st.caption("За этот период дивидендных событий нет.")
    weak_spots(facts)
    moves_block(facts)
    explanation_block(facts)
    assumptions(run)
    st.caption(explain.DISCLAIMER)


init_state()
costs = sidebar()
st.title("Бэктест на акциях Мосбиржи")
st.caption("Дневные свечи TQBR · 24 акции · сравнение с покупкой и удержанием")
manual = st.toggle("Задать параметры вручную", key="manual", on_change=reset_request)
if manual:
    st.caption(f"ID запроса {st.session_state.run_id} · ручной ввод")
else:
    request_block()
    if not st.session_state.parsed or st.session_state.parsed["status"] != "ready":
        st.stop()
confirmed = confirmation_card()
results(*costs, confirmed)
