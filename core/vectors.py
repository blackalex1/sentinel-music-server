import json
from typing import List, Optional


def serialize_vector(vector: List[float]) -> str:
    """Сериализует вектор признаков в JSON-строку."""
    return json.dumps(vector)


def deserialize_vector(json_str: Optional[str]) -> List[float]:
    """Десериализует вектор признаков из JSON-строки."""
    if not json_str:
        return []
    try:
        return json.loads(json_str)
    except Exception:
        return []


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """Вычисляет косинусное сходство между двумя векторами признаков."""
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0

    dot = sum(a * b for a, b in zip(v1, v2))
    norm_a = sum(a * a for a in v1) ** 0.5
    norm_b = sum(b * b for b in v2) ** 0.5

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    return dot / (norm_a * norm_b)


def normalize_vector(v: List[float]) -> List[float]:
    """Нормализует вектор признаков до единичной сферы (L2 норма)."""
    if not v:
        return []
    norm = sum(x * x for x in v) ** 0.5
    if norm == 0.0:
        return [0.0] * len(v)
    return [round(x / norm, 4) for x in v]
