"""
Модуль полнотекстового индексирования и безопасного поиска в PostgreSQL.
Поддерживает:
- Расширение pg_trgm (word_similarity): нечеткий поиск опечаток и подстрок;
- Нормализация е/ё и регистронезависимость;
- Стемминг русских окончаний;
- Двусторонняя транслитерация (кириллица <-> латиница);
- Конъюнктивный (AND) поиск между словами запроса и дизъюнктивный (OR) по их вариантам;
- Высокоточное многоуровневое ранжирование.
"""

import re
from typing import List, Set, Optional, Tuple
from sqlalchemy import or_, and_, func, case
from sqlalchemy.orm import Session, defer
from sqlalchemy.engine import Engine

from database.models import Track
from recommendations.mood import apply_mood_filter

# Окончания русских слов для стемминга
RUSSIAN_ENDINGS = (
    "ому", "ему", "ыми", "ими", "ого", "его", "ых", "их",
    "ую", "юю", "ая", "яя", "ое", "ее", "ые", "ие", "ым", "им",
    "ом", "ем", "ой", "ей", "ий", "ый", "ах", "ях", "ам", "ям",
    "ов", "ев", "ей", "ия", "ие", "ии", "ию",
    "а", "е", "и", "й", "о", "у", "ы", "ь", "я"
)

CYRILLIC_TO_LATIN = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sh',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya'
}

LATIN_TO_CYRILLIC = {
    'zh': 'ж', 'ts': 'ц', 'ch': 'ч', 'sh': 'ш', 'yu': 'ю', 'ya': 'я',
    'a': 'а', 'b': 'б', 'c': 'к', 'd': 'д', 'e': 'е', 'f': 'ф', 'g': 'г',
    'h': 'х', 'i': 'и', 'j': 'дж', 'k': 'к', 'l': 'л', 'm': 'м', 'n': 'н',
    'o': 'о', 'p': 'п', 'q': 'к', 'r': 'р', 's': 'с', 't': 'т', 'u': 'у',
    'v': 'в', 'w': 'в', 'x': 'кс', 'y': 'и', 'z': 'з'
}

EN_TO_RU_LAYOUT = {
    'q': 'й', 'w': 'ц', 'e': 'у', 'r': 'к', 't': 'е', 'y': 'н', 'u': 'г', 'i': 'ш', 'o': 'щ', 'p': 'з',
    '[': 'х', '{': 'Х', ']': 'ъ', '}': 'Ъ', 'a': 'ф', 's': 'ы', 'd': 'в', 'f': 'а', 'g': 'п', 'h': 'р',
    'j': 'о', 'k': 'л', 'l': 'д', ';': 'ж', ':': 'Ж', "'": 'э', '"': 'Э', 'z': 'я', 'x': 'ч', 'c': 'с',
    'v': 'м', 'b': 'и', 'n': 'т', 'm': 'ь', ',': 'б', '<': 'Б', '.': 'ю', '>': 'Ю', '`': 'ё', '~': 'Ё',
    '@': '"', '#': '№', '$': ';', '^': ':', '&': '?'
}

RU_TO_EN_LAYOUT = {
    'й': 'q', 'ц': 'w', 'у': 'e', 'к': 'r', 'е': 't', 'н': 'y', 'г': 'u', 'ш': 'i', 'щ': 'o', 'з': 'p',
    'х': '[', 'ъ': ']', 'ф': 'a', 'ы': 's', 'в': 'd', 'а': 'f', 'п': 'g', 'р': 'h', 'о': 'j', 'л': 'k',
    'д': 'l', 'ж': ';', 'э': "'", 'я': 'z', 'ч': 'x', 'с': 'c', 'м': 'v', 'и': 'b', 'т': 'n', 'ь': 'm',
    'б': ',', 'ю': '.', 'ё': '`'
}


def switch_keyboard_layout(text: str) -> str:
    """
    Инвертирует клавиатурную раскладку (QWERTY <-> ЙЦУКЕН).
    Например: 'ghjlb' -> 'проди', 'rbyj' -> 'кино', 'цаукен' -> 'qwerty'.
    """
    res = []
    for ch in text:
        low = ch.lower()
        is_upper = ch.isupper()
        if low in EN_TO_RU_LAYOUT:
            swapped = EN_TO_RU_LAYOUT[low]
            res.append(swapped.upper() if is_upper else swapped)
        elif low in RU_TO_EN_LAYOUT:
            swapped = RU_TO_EN_LAYOUT[low]
            res.append(swapped.upper() if is_upper else swapped)
        else:
            res.append(ch)
    return "".join(res)


def init_search_index(engine: Engine):
    """
    Инициализирует поисковые структуры PostgreSQL:
    подключает расширение pg_trgm и создаёт GIN-триграммные индексы
    на нормализованные поля artist, title, album, combined_text и lyrics.
    """
    if engine.dialect.name != "postgresql":
        return

    with engine.connect() as conn:
        try:
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
            conn.commit()
            print("[SearchIndex] PostgreSQL расширение pg_trgm успешно подключено.")
        except Exception as e:
            print(f"[SearchIndex] PostgreSQL pg_trgm инициализация: {e}")

        trgm_indexes = [
            ("idx_tracks_artist_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_artist_trgm ON tracks USING gin (artist gin_trgm_ops);"),
            ("idx_tracks_title_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_title_trgm ON tracks USING gin (title gin_trgm_ops);"),
            ("idx_tracks_album_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_album_trgm ON tracks USING gin (album gin_trgm_ops);"),
            ("idx_tracks_artist_norm_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_artist_norm_trgm ON tracks USING gin ((replace(lower(artist), 'ё', 'е')) gin_trgm_ops);"),
            ("idx_tracks_title_norm_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_title_norm_trgm ON tracks USING gin ((replace(lower(title), 'ё', 'е')) gin_trgm_ops);"),
            ("idx_tracks_album_norm_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_album_norm_trgm ON tracks USING gin ((replace(lower(coalesce(album, '')), 'ё', 'е')) gin_trgm_ops);"),
            ("idx_tracks_lyrics_norm_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_lyrics_norm_trgm ON tracks USING gin ((replace(lower(coalesce(nullif(lyrics_plain, ''), lyrics_synced, '')), 'ё', 'е')) gin_trgm_ops);"),
            ("idx_tracks_combined_norm_trgm", "CREATE INDEX IF NOT EXISTS idx_tracks_combined_norm_trgm ON tracks USING gin (((replace(lower(artist), 'ё', 'е') || ' ' || replace(lower(title), 'ё', 'е'))) gin_trgm_ops);"),
        ]
        for idx_name, sql in trgm_indexes:
            try:
                conn.exec_driver_sql(sql)
                conn.commit()
            except Exception as e:
                try:
                    conn.rollback()
                except Exception:
                    pass
                print(f"[SearchIndex] Не удалось создать индекс {idx_name}: {e}")


def _escape_like(value: str) -> str:
    """Экранирует спецсимволы LIKE (% и _ и \\)."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _expand_token_variants(tok: str) -> List[str]:
    """Строит список морфологических и транслитерационных вариантов для одного токена."""
    variants: List[str] = [tok]

    if len(tok) >= 4:
        for end in RUSSIAN_ENDINGS:
            if tok.endswith(end) and len(tok) - len(end) >= 3:
                variants.append(tok[:-len(end)])
                break

    latin_translit = "".join(CYRILLIC_TO_LATIN.get(c, c) for c in tok)
    if latin_translit != tok and len(latin_translit) >= 2:
        variants.append(latin_translit)

    cyr_acc = tok
    for lat_k, cyr_v in LATIN_TO_CYRILLIC.items():
        cyr_acc = cyr_acc.replace(lat_k, cyr_v)
    if cyr_acc != tok and len(cyr_acc) >= 2:
        variants.append(cyr_acc)

    return list(dict.fromkeys(variants))


def _extract_token_groups(query_str: str) -> Tuple[List[List[str]], List[List[str]]]:
    """
    Возвращает (raw_groups, switched_groups), где каждая группа соответствует
    одному токену исходного (или инвертированного по раскладке) запроса.
    """
    norm_q = query_str.strip().lower().replace("ё", "е")
    raw_tokens = re.findall(r"\w+", norm_q[:100], re.UNICODE)
    raw_groups = [_expand_token_variants(tok) for tok in raw_tokens]

    switched_groups: List[List[str]] = []
    switched_q = switch_keyboard_layout(norm_q)
    if switched_q != norm_q:
        switched_tokens = re.findall(r"\w+", switched_q[:100], re.UNICODE)
        switched_groups = [_expand_token_variants(tok) for tok in switched_tokens]

    return raw_groups, switched_groups


def extract_search_terms(query_str: str) -> Set[str]:
    """
    Генерирует плоский набор поисковых терминов (совместимость внешнего API):
    нормализация е/ё, раскладка, стемминг и транслитерация.
    """
    norm_q = query_str.strip().lower().replace("ё", "е")
    raw_groups, switched_groups = _extract_token_groups(query_str)
    if not raw_groups:
        return set()

    terms: Set[str] = set()
    for g in raw_groups:
        terms.update(g)
    if len(raw_groups) > 1:
        terms.add(norm_q)

    switched_q = switch_keyboard_layout(norm_q)
    if switched_groups:
        terms.add(switched_q)
        for g in switched_groups:
            terms.update(g)
    return terms


def search_tracks(
    db: Session,
    query_str: str,
    limit: int = 50,
    offset: int = 0,
    mood: Optional[str] = None,
    sort: Optional[str] = None,
) -> List[Track]:
    """
    Выполняет умный поиск треков в PostgreSQL/SQLite:
    - AND между словами запроса и OR по вариантам (стемминг/транслит/опечатки) внутри каждого слова;
    - поддержка инверсии ошибочной раскладки клавиатуры (QWERTY <-> ЙЦУКЕН);
    - GIN pg_trgm индексы по нормализованным полям artist, title, album, combined_text и lyrics;
    - детерминированное многоуровневое ранжирование и отложенная загрузка тяжёлых полей.
    """
    if not query_str or not query_str.strip():
        return []

    safe_limit = max(1, min(limit, 50000))
    safe_offset = max(0, offset)

    raw_groups, switched_groups = _extract_token_groups(query_str)
    if not raw_groups and not switched_groups:
        return []

    norm_q = query_str.strip().lower().replace("ё", "е")
    switched_q = switch_keyboard_layout(norm_q)
    raw_tokens = re.findall(r"\w+", norm_q[:100], re.UNICODE)
    switched_tokens = re.findall(r"\w+", switched_q[:100], re.UNICODE) if switched_q != norm_q else []

    norm_title = func.replace(func.lower(Track.title), "ё", "е")
    norm_artist = func.replace(func.lower(Track.artist), "ё", "е")
    norm_album = func.replace(func.lower(func.coalesce(Track.album, "")), "ё", "е")
    norm_lyrics = func.replace(
        func.lower(func.coalesce(func.nullif(Track.lyrics_plain, ""), Track.lyrics_synced, "")),
        "ё",
        "е",
    )
    combined_text = norm_artist + " " + norm_title

    is_postgres = False
    try:
        bind = db.get_bind()
        is_postgres = bool(bind and bind.dialect.name == "postgresql")
    except Exception:
        pass

    def _variant_match_expr(variant: str):
        esc = _escape_like(variant)
        parts = [
            norm_artist.like(f"%{esc}%", escape="\\"),
            norm_title.like(f"%{esc}%", escape="\\"),
            norm_album.like(f"%{esc}%", escape="\\"),
            norm_lyrics.like(f"%{esc}%", escape="\\"),
            combined_text.like(f"%{esc}%", escape="\\"),
        ]
        if is_postgres:
            parts.append(func.word_similarity(variant, combined_text) > 0.38)
        return or_(*parts)

    def _group_and_expr(groups: List[List[str]]):
        return and_(*[or_(*[_variant_match_expr(v) for v in grp]) for grp in groups if grp])

    match_branches = []
    if raw_groups:
        match_branches.append(_group_and_expr(raw_groups))
    if switched_groups:
        match_branches.append(_group_and_expr(switched_groups))

    # Релевантное ранжирование: точные и мульти-токенные совпадения идут первыми
    esc_norm_q = _escape_like(norm_q)
    esc_switched_q = _escape_like(switched_q)

    score_clauses = [
        case((norm_artist.like(f"{esc_norm_q}%", escape="\\"), 100), else_=0),
        case((norm_artist.like(f"%{esc_norm_q}%", escape="\\"), 60), else_=0),
        case((norm_title.like(f"{esc_norm_q}%", escape="\\"), 80), else_=0),
        case((norm_title.like(f"%{esc_norm_q}%", escape="\\"), 40), else_=0),
        case((norm_album.like(f"%{esc_norm_q}%", escape="\\"), 20), else_=0),
        case((norm_lyrics.like(f"%{esc_norm_q}%", escape="\\"), 15), else_=0),
        case((combined_text.like(f"%{esc_norm_q}%", escape="\\"), 70), else_=0),
    ]

    if switched_q != norm_q:
        score_clauses.extend([
            case((norm_artist.like(f"{esc_switched_q}%", escape="\\"), 80), else_=0),
            case((norm_artist.like(f"%{esc_switched_q}%", escape="\\"), 50), else_=0),
            case((norm_title.like(f"{esc_switched_q}%", escape="\\"), 70), else_=0),
            case((norm_title.like(f"%{esc_switched_q}%", escape="\\"), 35), else_=0),
            case((combined_text.like(f"%{esc_switched_q}%", escape="\\"), 55), else_=0),
        ])

    if len(raw_tokens) > 1:
        score_clauses.append(case((and_(*[combined_text.like(f"%{_escape_like(tok)}%", escape="\\") for tok in raw_tokens]), 120), else_=0))
    if len(switched_tokens) > 1:
        score_clauses.append(case((and_(*[combined_text.like(f"%{_escape_like(tok)}%", escape="\\") for tok in switched_tokens]), 100), else_=0))

    if is_postgres:
        score_clauses.append(func.word_similarity(norm_q, combined_text) * 35)

    flat_terms = extract_search_terms(query_str)
    for term in flat_terms:
        esc_term = _escape_like(term)
        score_clauses.append(case((norm_artist.like(f"{esc_term}%", escape="\\"), 60), else_=0))
        score_clauses.append(case((norm_artist.like(f"%{esc_term}%", escape="\\"), 40), else_=0))
        score_clauses.append(case((norm_title.like(f"{esc_term}%", escape="\\"), 50), else_=0))
        score_clauses.append(case((norm_title.like(f"%{esc_term}%", escape="\\"), 30), else_=0))
        score_clauses.append(case((norm_lyrics.like(f"%{esc_term}%", escape="\\"), 10), else_=0))
        if is_postgres:
            score_clauses.append(func.word_similarity(term, combined_text) * 20)

    rank_score = sum(score_clauses)

    query = (
        db.query(Track)
        .options(
            defer(Track.embedding_json),
            defer(Track.lyrics_synced),
            defer(Track.lyrics_plain),
        )
        .filter(Track.is_discovery == False)
        .filter(or_(*match_branches))
    )
    if mood and mood not in ("default", "all"):
        query = apply_mood_filter(query, mood)

    if sort == "recent":
        query = query.order_by(Track.created_at.desc(), Track.id.desc())
    elif sort == "oldest":
        query = query.order_by(Track.id.asc())
    elif sort == "title":
        query = query.order_by(func.lower(Track.title).asc(), Track.id.asc())
    elif sort == "artist":
        query = query.order_by(func.lower(Track.artist).asc(), Track.id.asc())
    else:
        query = query.order_by(rank_score.desc(), Track.id.asc())

    return query.offset(safe_offset).limit(safe_limit).all()
