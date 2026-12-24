"""Ограничения языка стратегий. Проверки расписания и направления сравнения."""

import re


WEEKDAY = r"\b(?:понедельник|вторник|сред(?:а|у|ы|ам|ах|е)\b|четверг|пятниц|суббот|воскресень|выходны|будн|(?:пн|вт|ср|чт|пт|сб|вс)\b)"
UNIT = r"(?:день|дн\w*|сесси\w*|сут\w*|недел\w*|месяц\w*|год\w*|лет|бар\w*|свеч\w*|закрыти\w*)\b"
DURATION = r"(?:\d{1,3}|пару|несколько|один|одного|одну|двое|трое)\s+(?:(?:торгов|календар|рабоч)\w*\s+)?" + UNIT
SCHEDULE = (
    r"\b(?:через|спустя|по\s+истечении|после)\s+(?:" + DURATION + "|" + UNIT + r"|полгода)"
    r"|\bна\s+(?:\d+-?(?:й|ый|ой)|[а-я]+ый|следующ\w*)\s+(?:торгов\w+\s+)?" + UNIT +
    r"|\b(?:держ\w*|удерж\w*|срок\w*|кажд\w*)\s+(?:позици\w*\s+)?(?:ровно\s+|не\s+более\s+)?" + DURATION
)
MA = r"(?:\b[es]?ma|средн|скользящ|мувинг|\d+\s*-?\s*днев[нк])"
PRICE = (r"(?:(?:текущ|рыночн|последн|сегодняшн|фактическ|дневн)\w+\s+)*"
         r"(?:цен[ауыеой]+\b|котировк\w*|закрыти\w*|акци\w*|close\b|price\b)")
ACTION = re.compile(r"\b(?:(?P<sell>прода|вых|вый|закро|закрыва|сбрас|фиксир|в\s+деньг)"
                    r"|куп|покуп|бер[уе]|держ|вх|вой|заход|откро|открыва|лонг|в\s+позици|в\s+акци)")
RELATION = re.compile(r"(?P<above>\bвыше|больше|>|\bнад\b|(?:снизу\s+)?вверх|превыш\w*)"
                      r"|\bниже|меньше|<|\bпод\b|(?:сверху\s+)?вниз")


def _is_sell(before, after):
    """Действие перед условием либо сразу после него, до следующего условия."""
    actions = list(ACTION.finditer(before))
    following = ACTION.search(after)
    if following and re.search(r"\b(?:если|когда|при|пока)\b", after[following.end():]):
        following = None
    if following and (not actions or not re.search(r"[,;]|\b(?:и|а|иначе)\b", after[:following.start()])):
        return bool(following["sell"])
    return bool(actions and actions[-1]["sell"])


CROSS = re.compile(r"\bпересе[кч]\w*")
PRICE_CROSS = re.compile(PRICE + r"(?:\s+закрытия)?\s+пересе[кч]|пересе[кч]\w*\s+"
                         r"(?:(?:снизу\s+вверх|сверху\s+вниз)\s+)?" + PRICE)


def _operands(left, right, direction):
    """У «А пересекает Б снизу вверх» оба операнда слева от направления."""
    lhs, rhs = left.split(",")[-1], right.split(",")[0]
    if direction.endswith(("вверх", "вниз")) and CROSS.search(lhs):
        first, second = CROSS.split(lhs, maxsplit=1)
        if re.search(MA, first) or re.search(PRICE, first):
            return first, second if second.strip() else rhs
    return lhs, rhs


def compares_multiple_averages(text):
    """Различить «A выше Б» и сравнения двух средних с одной ценой."""
    for relation in RELATION.finditer(text):
        if relation.group().endswith(("вверх", "вниз")):
            continue
        # Цена бывает по обе стороны знака, в том числе в двух отдельных
        # условиях «SMA 20 ниже цены и SMA 50 ниже цены».
        left, right = text[:relation.start()], text[relation.end():]
        if (re.search(r"\b" + PRICE + r"(?:\s+(?:стал|оказал|поднял|опустил|наход|торгу)\w*)?\s*$", left)
                or re.match(r"\s*" + PRICE, right)):
            return True
        clause = re.split(r"[,.;!?]", right, maxsplit=1)[0]
        operands = RELATION.split(clause, maxsplit=1)[0]
        pair = re.split(r"\bи\b|/", operands, maxsplit=1)
        if len(pair) == 2 and re.search(MA, operands) and all(re.search(r"\d", part) for part in pair):
            return True
    return False


def direction_problem(text):
    """Привести сравнение к виду «цена выше средней» или «короткая выше длинной»."""
    if not re.search(MA, text):
        return None
    for sentence in re.split(r"[.;!?]", text):
        relations = list(RELATION.finditer(sentence))
        for i, relation in enumerate(relations):
            left = sentence[relations[i - 1].end() if i else 0:relation.start()]
            right = sentence[relation.end():relations[i + 1].start() if i + 1 < len(relations) else None]
            lhs, rhs = _operands(left, right, relation.group())
            above = bool(relation["above"])
            if re.search(MA, lhs) and re.match(r"\s*" + PRICE, rhs):
                above = not above
            elif re.search(r"длинн|медленн", lhs) and re.search(r"коротк|быстр", rhs):
                above = not above
            elif re.search(MA, lhs) and re.search(MA, rhs):
                first, second = re.findall(r"\d+", lhs), re.findall(r"\d+", rhs)
                if first and second and int(first[-1]) >= int(second[0]):
                    above = not above
            # «Выше SMA, продаю ниже SMA» — глагол после запятой относится
            # к следующему сравнению. «Ниже SMA, продаю» — к единственному.
            if i + 1 < len(relations) and "," in right:
                right = right.rsplit(",", 1)[0]
            if i and "," in left:
                left = left.rsplit(",", 1)[-1]
            if above == _is_sell(left, right):
                return "Для входа цена должна быть выше средней или быстрая средняя выше медленной. Для выхода условие обратное."
    return None


def additional_condition(text):
    if re.search(r"%\s+от\s+(?:средн|[es]?ma|скользящ)|от\s+(?:локальн\w+\s+|последн\w+\s+|достигнут\w+\s+)?(?:максимум|пик|хай|вершин)|"
                 r"от\s+самой\s+высок\w+\s+цен", text):
        return "Стоп и тейк-профит в процентах считаются только от цены покупки."
    if re.search(r"(?:растущ|падающ|бычь|медвежь|восходящ|нисходящ)\w*\s+(?:рынк|рынок|тренд)|"
                 r"(?:рынок|индекс|тренд)\w*\s+(?:раст|пада|выше|ниже|восход|нисход)", text):
        return "Отдельный фильтр по состоянию рынка не поддерживается."
    if re.search(WEEKDAY, text):
        return "Фильтр по дням недели не поддерживается."
    if re.search(SCHEDULE, text):
        return "Выход по сроку или торговля по расписанию не поддерживаются."
    if re.search(r"подтяг\w*|передвиг\w*|перенос\w*|двиг\w*|динамическ\w*", text) and re.search(r"стоп|stop", text):
        return "Поддерживается только фиксированный стоп."
    return None
