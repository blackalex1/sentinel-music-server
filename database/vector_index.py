import json
from typing import List, Optional, Set
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy import text, func

from database.models import Track
from core.vectors import deserialize_vector, cosine_similarity
from database.mood import apply_mood_filter


_HAS_PGVECTOR = False


def init_vector_index(engine: Engine):
    """
    Инициализирует аппаратный векторный поиск PostgreSQL (расширение pgvector):
    - Создает расширение vector (если поддерживается СУБД)
    - Добавляет столбец embedding_vec vector(16)
    - Создает индекс HNSW по косинусному расстоянию (vector_cosine_ops)
    - Синхронизирует существующие спектральные векторы
    """
    global _HAS_PGVECTOR
    if engine.dialect.name != "postgresql":
        _HAS_PGVECTOR = False
        return

    with engine.connect() as conn:
        try:
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector;")
            conn.commit()
            _HAS_PGVECTOR = True
            print("[VectorIndex] PostgreSQL расширение pgvector успешно подключено.")
        except Exception as e:
            _HAS_PGVECTOR = False
            print(f"[VectorIndex] PostgreSQL pgvector расширение недоступно: {e}")
            return

        try:
            conn.exec_driver_sql("ALTER TABLE tracks ADD COLUMN IF NOT EXISTS embedding_vec vector(16);")
            conn.commit()
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS idx_tracks_embedding_hnsw ON tracks "
                "USING hnsw (embedding_vec vector_cosine_ops);"
            )
            conn.commit()
        except Exception as ie:
            try:
                conn.rollback()
            except Exception:
                pass
            print(f"[VectorIndex] Инициализация HNSW индекса: {ie}")

        # Синхронизация треков, у которых есть embedding_json, но не заполнен embedding_vec
        try:
            conn.exec_driver_sql("""
                UPDATE tracks 
                SET embedding_vec = embedding_json::vector 
                WHERE embedding_json IS NOT NULL 
                  AND embedding_vec IS NULL 
                  AND length(embedding_json) > 10;
            """)
            conn.commit()
        except Exception:
            pass


def is_pgvector_active(db: Session) -> bool:
    """Проверяет, доступен ли аппаратный векторный поиск pgvector в текущей сессии БД."""
    global _HAS_PGVECTOR
    try:
        if db.bind and db.bind.dialect.name == "postgresql" and _HAS_PGVECTOR:
            return True
    except Exception:
        pass
    return False


def sync_track_embedding_vec(db: Session, track: Track) -> None:
    """Синхронизирует embedding_vec pgvector для одного трека после анализа/обновления."""
    if not is_pgvector_active(db) or not track or not track.embedding_json:
        return
    vec = deserialize_vector(track.embedding_json)
    if not vec or len(vec) != 16:
        return
    vec_str = "[" + ",".join(str(round(x, 4)) for x in vec) + "]"
    sp = None
    try:
        sp = db.begin_nested()
        with db.no_autoflush:
            db.execute(
                text("UPDATE tracks SET embedding_vec = CAST(:vec AS vector) WHERE id = :tid"),
                {"vec": vec_str, "tid": track.id},
            )
        sp.commit()
    except Exception:
        if sp:
            try:
                sp.rollback()
            except Exception:
                pass


def find_nearest_tracks(
    db: Session,
    target_vector: List[float],
    limit: int = 100,
    mood: Optional[str] = None,
    exclude_ids: Optional[Set[int]] = None
) -> List[Track]:
    """
    Выполняет аппаратный векторный поиск ближайших треков (Nearest Neighbors).
    В PostgreSQL использует оператор косинусного расстояния `<=>` и индекс HNSW.
    В SQLite автоматически переключается на встроенный программный расчет косинуса.
    """
    if not target_vector or len(target_vector) != 16:
        return []

    exclude_set = exclude_ids or set()

    # 1. Аппаратный поиск через pgvector (PostgreSQL), фильтр настроения до LIMIT
    if is_pgvector_active(db):
        sp = None
        try:
            sp = db.begin_nested()
            vec_str = "[" + ",".join(str(round(x, 4)) for x in target_vector) + "]"
            pg_q = db.query(Track.id).filter(
                Track.is_discovery == False,
                text("embedding_vec IS NOT NULL"),
            )
            safe_ints = [int(x) for x in exclude_set if isinstance(x, (int, str)) and str(x).lstrip("-").isdigit()]
            if safe_ints:
                pg_q = pg_q.filter(~Track.id.in_(safe_ints))
            if mood and mood not in ("default", "all"):
                pg_q = apply_mood_filter(pg_q, mood)

            found_ids = [
                r[0]
                for r in pg_q.order_by(text("embedding_vec <=> CAST(:vec AS vector)"))
                .params(vec=vec_str)
                .limit(limit)
                .all()
            ]
            sp.commit()
            if found_ids:
                tracks = db.query(Track).filter(Track.id.in_(found_ids)).all()
                id_map = {t.id: t for t in tracks}
                ordered = [id_map[tid] for tid in found_ids if tid in id_map]
                if ordered:
                    return ordered[:limit]
            has_pg_vectors = db.query(Track.id).filter(
                Track.is_discovery == False,
                text("embedding_vec IS NOT NULL"),
            ).limit(1).first() is not None
            if has_pg_vectors:
                return []
        except Exception:
            if sp:
                try:
                    sp.rollback()
                except Exception:
                    pass

    # 2. Программный фоллбэк (SQLite / fallback): сканируем всю библиотеку облегчённо без потолка limit(500)
    query = (
        db.query(Track.id, Track.embedding_json)
        .filter(Track.is_discovery == False)
        .filter(Track.embedding_json.isnot(None))
    )
    if exclude_set:
        query = query.filter(~Track.id.in_(exclude_set))
    if mood and mood not in ("default", "all"):
        query = apply_mood_filter(query, mood)

    rows = query.all()
    if not rows:
        return []

    scored = []
    for tid, emb_json in rows:
        v = deserialize_vector(emb_json)
        if v and len(v) == 16:
            sim = cosine_similarity(target_vector, v)
            scored.append((sim, tid))

    if not scored:
        return []

    scored.sort(key=lambda x: x[0], reverse=True)
    top_ids = [tid for _, tid in scored[:limit]]
    tracks = db.query(Track).filter(Track.id.in_(top_ids)).all()
    id_map = {t.id: t for t in tracks}
    return [id_map[tid] for tid in top_ids if tid in id_map]
