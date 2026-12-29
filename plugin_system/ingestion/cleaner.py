"""
Модуль нормализации запросов, генерации поисковых вариантов и скоринга кандидатов.
Единый алгоритм очистки и валидации для всех источников.
"""

import re
import difflib
from typing import List, Tuple


def clean_query(text: str) -> str:
    """Очищает строку от фитов, продюсеров и мусора в скобках."""
    if not text:
        return ""
    text = re.sub(r'\(.*?\b(?:feat|ft|prod|prod\sby|bonus)\b.*?\)', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\[.*?\b(?:feat|ft|prod|prod\sby|bonus)\b.*?\]', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\b(?:feat|ft|prod|prod\sby)\b.*', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\(\s*\)|\[\s*\]', '', text)
    text = re.sub(r'[^\w\s\-\.,]', ' ', text, flags=re.UNICODE)
    return " ".join(text.split()).strip()


def normalize_tokens(text: str, allow_single_char_fallback: bool = False) -> List[str]:
    """Разбивает строку на нормализованные токены (заменяя '_' и пунктуацию, с нормой 'ё'->'е')."""
    if not text:
        return []
    clean = re.sub(r'[\W_]+', ' ', text.lower().replace("ё", "е"), flags=re.UNICODE)
    words = [w for w in clean.split() if len(w) >= 2]
    if not words and allow_single_char_fallback:
        words = [w for w in clean.split() if w]
    return words


def detect_version_type(title: str) -> Tuple[str, str]:
    """
    Определяет тип и отображаемый лейбл версии по названию трека.
    Возвращает: (version_type, version_label)
    """
    t_lower = title.lower()
    if re.search(r'\bslowed\b', t_lower):
        return "slowed", "Slowed"
    elif re.search(r'\bspeed[\s_-]*up\b|\bsped[\s_-]*up\b', t_lower):
        return "speed_up", "Speed Up"
    elif re.search(r'\b(?:remix|mix)\b', t_lower):
        return "remix", "Remix"
    elif re.search(r'\bacoustic\b', t_lower):
        return "acoustic", "Acoustic"
    elif re.search(r'\blive\b', t_lower):
        return "live", "Live"
    elif re.search(r'\b(?:instrumental|минус)\b', t_lower):
        return "instrumental", "Instrumental"
    elif re.search(r'\bexplicit\b', t_lower):
        return "original_explicit", "Original (Explicit)"
    elif re.search(r'\bradio[\s_-]*edit\b', t_lower):
        return "radio_edit", "Radio Edit"
    return "original", "Original"


def generate_candidate_queries(artist: str, title: str) -> List[str]:
    """
    Генерирует поисковые варианты запросов:
    1. Исходный 'Артист Название'
    2. Очищенный 'Артист Название'
    3. Разделенные по отдельным артистам (если несколько через запятую)
    4. Чистое название трека (если достаточно длинное)
    """
    queries = []
    raw = f"{artist} {title}".strip()
    if raw:
        queries.append(raw)

    c_art = clean_query(artist)
    c_tit = clean_query(title)
    if f"{c_art} {c_tit}" not in queries and (c_art != artist or c_tit != title):
        queries.append(f"{c_art} {c_tit}")

    if ',' in artist or '&' in artist:
        parts = [a.strip() for a in re.split(r'[,&]', artist) if a.strip()]
        for single_art in parts:
            cand = f"{single_art} {title}"
            if cand not in queries:
                queries.append(cand)
            c_single = clean_query(single_art)
            if f"{c_single} {c_tit}" not in queries:
                queries.append(f"{c_single} {c_tit}")

    if c_tit and c_tit not in queries and len(c_tit.split()) >= 3:
        queries.append(c_tit)

    return queries


def score_candidate_match(
    q_art: str,
    q_tit: str,
    c_art: str,
    c_tit: str,
    c_path: str = ""
) -> int:
    """
    Оценивает релевантность кандидата запросу.
    Возвращает отрицательное число (< 0), если трек не подходит (штраф за нежелательные модификации,
    несовпадение артиста или названия). При совпадении возвращает положительный score (0..100).
    """
    c_tit_l = c_tit.lower().replace("ё", "е")
    q_tit_l = q_tit.lower().replace("ё", "е")
    c_art_l = c_art.lower().replace("ё", "е")
    q_art_l = q_art.lower().replace("ё", "е")
    comb_raw = f"{c_art_l} {c_tit_l} {c_path.lower().replace('ё', 'е')}".strip()
    comb_text = re.sub(r'[\W_]+', ' ', comb_raw, flags=re.UNICODE).strip()
    q_comb = re.sub(r'[\W_]+', ' ', f"{q_art_l} {q_tit_l}", flags=re.UNICODE).strip()
    comb_tokens = set(normalize_tokens(comb_text, allow_single_char_fallback=True))

    # 1. Запрещенные модификации (по границам слов), если их не было в исходном запросе
    unwanted = [
        "slowed", "slow", "speed up", "sped up", "speedup", "nightcore", "daycore",
        "bass boosted", "bassboost", "reverb", "mashup", "cover", "кавер",
        "karaoke", "караоке", "tribute", "instrumental", "минус", "минусовка", "remix"
    ]
    for mod in unwanted:
        mod_pat = rf'\b{re.escape(mod)}\b'
        if re.search(mod_pat, comb_text) and not re.search(mod_pat, q_comb):
            return -1

    # 2. Проверка схожести названия
    clean_q_tit = re.sub(r'[\W_]+', ' ', re.sub(r'\(.*?\)|\[.*?\]', ' ', q_tit_l)).strip()
    clean_q_tit = " ".join(clean_q_tit.split())
    clean_c_tit = re.sub(r'[\W_]+', ' ', re.sub(r'\(.*?\)|\[.*?\]', ' ', c_tit_l)).strip()
    clean_c_tit = " ".join(clean_c_tit.split())
    sim = difflib.SequenceMatcher(None, clean_q_tit, clean_c_tit).ratio()
    is_sub = bool(
        (len(clean_q_tit) >= 3 and re.search(rf'\b{re.escape(clean_q_tit)}\b', clean_c_tit))
        or (len(clean_c_tit) >= 3 and re.search(rf'\b{re.escape(clean_c_tit)}\b', clean_q_tit))
    )

    q_tit_tokens = normalize_tokens(clean_q_tit, allow_single_char_fallback=True)
    matched_tit_tokens = sum(1 for t in q_tit_tokens if t in comb_tokens or re.search(rf'\b{re.escape(t)}\b', comb_text))
    token_ok = bool(q_tit_tokens) and (
        (matched_tit_tokens == len(q_tit_tokens))
        if len(q_tit_tokens) <= 2
        else (matched_tit_tokens >= max(2, int(len(q_tit_tokens) * 0.7)))
    )

    if sim < 0.65 and not is_sub and not token_ok:
        return -1

    # 3. Строгая проверка артиста по границам токенов (если артист был задан в запросе)
    if q_art_l.strip():
        raw_arts = [a.strip() for a in re.split(r'[,&]|\bfeat\b|\bft\b', q_art_l) if a.strip()]
        art_matched = False
        for a in raw_arts:
            toks = [w for w in normalize_tokens(a, allow_single_char_fallback=True) if w not in ("feat", "ft", "prod")]
            if not toks:
                continue
            matched = sum(1 for t in toks if t in comb_tokens or re.search(rf'\b{re.escape(t)}\b', comb_text))
            if matched >= len(toks):
                art_matched = True
                break
        if not art_matched:
            return -1

    score = int(sim * 50) + (25 if is_sub else 0) + (25 if token_ok else 0)
    return score
