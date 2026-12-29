import os
import subprocess
import pytest
from streaming.scanner import scan_directory, extract_metadata
from database.models import Track


def _make_audio(path, extra_args=None, duration=0.4):
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", str(duration)]
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True)


def test_scan_directory_and_avoid_duplicates(tmp_path, db_session):
    # Создаем валидные аудиофайлы в тестовой директории
    song1 = tmp_path / "artist1 - song1.mp3"
    _make_audio(song1, ["-c:a", "libmp3lame", "-b:a", "128k"])

    song2 = tmp_path / "artist2 - song2.flac"
    _make_audio(song2)

    # Неподдерживаемый файл (должен игнорироваться)
    ignore_file = tmp_path / "readme.txt"
    ignore_file.write_text("Hello world", encoding="utf-8")

    # Поврежденный неаудио-файл (должен отклоняться без 0:00-мусора)
    corrupt_file = tmp_path / "bad - file.mp3"
    corrupt_file.write_bytes(b"NOT_REAL_AUDIO_DATA")

    # 1. Первое сканирование: должно найти ровно 2 валидных трека
    added = scan_directory(str(tmp_path), db_session)
    assert added == 2
    assert db_session.query(Track).count() == 2

    # 2. Повторное сканирование той же папки: должно вернуть 0 (дубликаты не создаются)
    added_again = scan_directory(str(tmp_path), db_session)
    assert added_again == 0
    assert db_session.query(Track).count() == 2


def test_scan_single_file_upgrades_existing_track_and_removes_old_file(tmp_path, db_session, monkeypatch):
    """
    Проверяет сценарий лайка из потока:
    1. Трек добавлен как MP3 в Saved_Discoveries (ID 1).
    2. Позже скачивается FLAC версия того же трека.
    3. Сканер обновляет существующий трек до FLAC, не создает дубликат и удаляет старый MP3.
    """
    from streaming.scanner import scan_single_file
    from core.config import settings
    from database.models import UserReaction

    monkeypatch.setattr(settings, "MUSIC_DIR", str(tmp_path))

    saved_dir = tmp_path / "Saved_Discoveries"
    saved_dir.mkdir(parents=True, exist_ok=True)

    old_mp3 = saved_dir / "T-Fest - Song.mp3"
    old_mp3.write_bytes(b"dummy mp3 content")

    track = Track(
        title="Song",
        artist="T-Fest",
        duration=180.0,
        audio_format="mp3",
        bitrate=320,
        file_size=5_000_000,
        file_path=str(old_mp3)
    )
    db_session.add(track)
    db_session.commit()

    reaction = UserReaction(track_id=track.id, is_liked=True, is_disliked=False)
    db_session.add(reaction)
    db_session.commit()

    # Скачивается FLAC файл с другим именем (например, с префиксом треклиста)
    new_flac = saved_dir / "02. T-Fest - Song.flac"
    new_flac.write_bytes(b"dummy flac content")

    # Мокаем extract_metadata для new_flac
    def mock_extract(path):
        if "flac" in path:
            return {
                "title": "Song",
                "artist": "T-Fest",
                "album": "Madonnina",
                "year": 2024,
                "duration": 182.0,
                "audio_format": "flac",
                "bitrate": 930,
                "file_size": 25_000_000,
                "file_path": str(new_flac),
                "lyrics_synced": None
            }
        return None

    monkeypatch.setattr("streaming.scanner.extract_metadata", mock_extract)

    # Сканируем новый FLAC файл
    result_track = scan_single_file(str(new_flac), db_session)

    assert result_track is not None
    # ID трека сохранился (тот же самый трек, не дубликат!)
    assert result_track.id == track.id
    assert db_session.query(Track).count() == 1

    # Метаданные обновлены до FLAC
    assert result_track.audio_format == "flac"
    assert result_track.bitrate == 930
    assert result_track.album == "Madonnina"
    assert result_track.file_path == str(new_flac)

    # Старый MP3 файл был удален с диска
    assert not os.path.exists(str(old_mp3))
    # Новый FLAC файл существует
    assert os.path.exists(str(new_flac))

    # Лайк сохранился
    rx = db_session.query(UserReaction).filter(UserReaction.track_id == track.id).first()
    assert rx is not None
    assert rx.is_liked is True



def test_scan_single_file_preserves_library_duplicate(tmp_path, db_session, monkeypatch):
    from streaming.scanner import scan_single_file

    music_dir = tmp_path / 'music'
    music_dir.mkdir(parents=True, exist_ok=True)

    old_mp3 = music_dir / 'Artist - Song.mp3'
    old_mp3.write_bytes(b'dummy mp3 content')

    track_mp3 = Track(
        title='Song',
        artist='Artist',
        duration=180.0,
        audio_format='mp3',
        bitrate=192,
        file_size=4_000_000,
        file_path=str(old_mp3),
        is_discovery=False
    )
    db_session.add(track_mp3)
    db_session.commit()

    new_flac = music_dir / 'Artist - Song.flac'
    new_flac.write_bytes(b'dummy flac content')

    def mock_extract(path):
        if 'flac' in path:
            return {
                'title': 'Song',
                'artist': 'Artist',
                'album': 'Album',
                'year': 2024,
                'duration': 180.0,
                'audio_format': 'flac',
                'bitrate': 1000,
                'file_size': 20_000_000,
                'file_path': str(new_flac),
                'lyrics_synced': None
            }
        return None

    monkeypatch.setattr('streaming.scanner.extract_metadata', mock_extract)

    result = scan_single_file(str(new_flac), db_session)

    assert result is not None
    assert result.id != track_mp3.id
    assert result.audio_format == 'flac'
    assert old_mp3.exists()
    tracks = db_session.query(Track).filter(Track.title == 'Song', Track.artist == 'Artist').all()
    assert len(tracks) == 2


def test_extract_metadata_universal_formats_and_repairs_zero_duration(tmp_path, db_session):
    """Универсальный парсер ffprobe читает FLAC без тегов (с подсказкой из папки релиза), несовпадающие контейнеры, Opus и лечит записи."""
    # 1. Полностью лишённый тегов FLAC внутри каталога "[2021] Оттепель (MiyaGi & Andy Panda feat. TumaniYO)"
    rel_dir = tmp_path / "[2021] Оттепель (MiyaGi & Andy Panda feat. TumaniYO)"
    rel_dir.mkdir(parents=True, exist_ok=True)
    untagged_flac = rel_dir / "01. Оттепель.flac"
    _make_audio(untagged_flac, ["-map_metadata", "-1"], duration=0.6)
    meta_flac = extract_metadata(str(untagged_flac))
    assert meta_flac is not None
    assert meta_flac["audio_format"] == "flac"
    assert meta_flac["duration"] >= 0.5
    assert meta_flac["bitrate"] is not None and meta_flac["bitrate"] > 0
    assert meta_flac["artist"] == "MiyaGi & Andy Panda feat. TumaniYO"
    assert meta_flac["title"] == "Оттепель"
    assert meta_flac["album"] == "Оттепель"
    assert meta_flac["year"] == 2021

    # 2. Файл с ведущим номером трека в названии ("01 - Artist - Title.flac") не превращает '01' в артиста
    numbered_mp3 = tmp_path / "06 - Григорий Лепс - Водопадом.mp3"
    _make_audio(numbered_mp3, ["-c:a", "libmp3lame", "-b:a", "128k"], duration=0.5)
    meta_num = extract_metadata(str(numbered_mp3))
    assert meta_num is not None
    assert meta_num["artist"] == "Григорий Лепс"
    assert meta_num["title"] == "Водопадом"

    # 3. AAC в MP4-контейнере, сохранённый с расширением .flac
    fake_ext_flac = tmp_path / "Misnamed.flac"
    _make_audio(fake_ext_flac, ["-f", "mp4", "-c:a", "aac", "-b:a", "128k"], duration=0.5)
    meta_misnamed = extract_metadata(str(fake_ext_flac))
    assert meta_misnamed is not None
    assert meta_misnamed["audio_format"] == "aac"
    assert meta_misnamed["duration"] >= 0.4

    # 4. Ogg Opus с тегами в потоке (stream.tags)
    opus_file = tmp_path / "stream_tags.opus"
    _make_audio(
        opus_file,
        ["-c:a", "libopus", "-metadata:s:a:0", "title=Stream Title", "-metadata:s:a:0", "artist=Opus Artist", "-metadata:s:a:0", "date=2025"],
        duration=0.5,
    )
    meta_opus = extract_metadata(str(opus_file))
    assert meta_opus is not None
    assert meta_opus["audio_format"] == "opus"
    assert meta_opus["title"] == "Stream Title"
    assert meta_opus["artist"] == "Opus Artist"
    assert meta_opus["year"] == 2025
    assert meta_opus["duration"] >= 0.4

    # 5. Автопочинка записей с duration=0.0 или числовым артистом ('01') без дубликатов
    broken_row = Track(
        title="01. Оттепель",
        artist="Unknown Artist",
        duration=0.0,
        audio_format="flac",
        bitrate=None,
        file_path=str(untagged_flac.resolve()),
    )
    digit_artist_row = Track(
        title="Григорий Лепс - Водопадом",
        artist="06",
        duration=0.5,
        audio_format="mp3",
        file_path=str(numbered_mp3.resolve()),
    )
    db_session.add_all([broken_row, digit_artist_row])
    db_session.commit()
    broken_id = broken_row.id

    added = scan_directory(str(tmp_path), db_session)
    db_session.refresh(broken_row)
    db_session.refresh(digit_artist_row)
    assert broken_row.id == broken_id
    assert broken_row.duration >= 0.5
    assert broken_row.bitrate > 0
    assert broken_row.artist == "MiyaGi & Andy Panda feat. TumaniYO"
    assert broken_row.title == "Оттепель"
    assert digit_artist_row.artist == "Григорий Лепс"
    assert digit_artist_row.title == "Водопадом"
    assert added == 2  # добавились только fake_ext_flac и opus_file, а существующие починены на месте
