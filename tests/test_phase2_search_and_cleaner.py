import pytest
from database.models import Track
from database.search_index import search_tracks
from plugin_system.ingestion.cleaner import normalize_tokens, score_candidate_match


def test_search_tracks_conjunctive_and_lyrics_synced_fallback(db_session):
    t1 = Track(
        title="Bohemian Rhapsody",
        artist="Queen",
        album="A Night at the Opera",
        file_path="/music/queen_bohemian.flac",
        audio_format="flac",
        duration=354.0,
        lyrics_plain="",
        lyrics_synced="[00:12.00] Mama just killed a man",
        is_discovery=False,
    )
    t2 = Track(
        title="We Will Rock You",
        artist="Queen",
        album="News of the World",
        file_path="/music/queen_rock.flac",
        audio_format="flac",
        duration=122.0,
        lyrics_plain=None,
        lyrics_synced="[00:05.00] Buddy you are a boy",
        is_discovery=False,
    )
    db_session.add_all([t1, t2])
    db_session.commit()

    # Мультисловный запрос должен требовать все смысловые группы (Queen AND Bohemian)
    res_bohemian = search_tracks(db_session, "Queen Bohemian")
    ids_bohemian = [t.id for t in res_bohemian]
    assert t1.id in ids_bohemian
    assert t2.id not in ids_bohemian

    # Пустая строка lyrics_plain="" не должна блокировать поиск по lyrics_synced
    res_lyrics = search_tracks(db_session, "Mama")
    ids_lyrics = [t.id for t in res_lyrics]
    assert t1.id in ids_lyrics
    assert t2.id not in ids_lyrics


def test_search_tracks_deterministic_sort_case_insensitive(db_session):
    a = Track(title="zeta", artist="Artist", file_path="/m/1.mp3", duration=10.0, is_discovery=False)
    b = Track(title="Alpha", artist="Artist", file_path="/m/2.mp3", duration=10.0, is_discovery=False)
    db_session.add_all([a, b])
    db_session.commit()

    res = search_tracks(db_session, "Artist", sort="title")
    assert [t.title for t in res] == ["Alpha", "zeta"]


def test_cleaner_no_substring_rain_in_brainless_and_single_char_handling():
    # rain не должно совпадать с brainless
    score_bad = score_candidate_match(
        q_art="Artist",
        q_tit="Rain",
        c_art="Artist",
        c_tit="Brainless",
        c_path="Artist - Brainless.flac",
    )
    assert score_bad < 0

    # Одиночные символы не теряются при allow_single_char_fallback=True и отсеиваются по умолчанию
    assert normalize_tokens("U") == []
    assert normalize_tokens("U", allow_single_char_fallback=True) == ["u"]

    # Подчеркивания в модификаторах вроде _remix_ корректно блокируются
    score_remix = score_candidate_match(
        q_art="Daft Punk",
        q_tit="Get Lucky",
        c_art="Daft Punk",
        c_tit="Get Lucky_remix_2025",
        c_path="Daft Punk - Get Lucky_remix_2025.mp3",
    )
    assert score_remix < 0
