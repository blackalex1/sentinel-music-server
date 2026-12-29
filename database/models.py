from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey, Text, Index, UniqueConstraint, select, func, case, or_
from sqlalchemy.orm import relationship, column_property, validates
from sqlalchemy.orm.attributes import set_committed_value
from .db import Base


def utc_now():
    return datetime.now(timezone.utc)


class Track(Base):
    __tablename__ = "tracks"
    __table_args__ = (
        Index("idx_tracks_artist_title", "artist", "title"),
        Index("idx_tracks_album", "album"),
    )

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True, nullable=False)
    artist = Column(String, index=True, nullable=False)
    album = Column(String, nullable=True)
    year = Column(Integer, nullable=True)
    duration = Column(Float, nullable=False)  # В секундах
    file_path = Column(String, unique=True, nullable=False)
    audio_format = Column(String, default="flac")  # flac, mp3
    bitrate = Column(Integer, nullable=True)  # kbps
    file_size = Column(Integer, default=0, nullable=False)  # bytes

    bpm = Column(Float, nullable=True)
    energy = Column(Float, nullable=True)  # 0.0 - 1.0
    valence = Column(Float, nullable=True)  # 0.0 - 1.0 (Мажорность / Позитивность)
    danceability = Column(Float, nullable=True)  # 0.0 - 1.0
    embedding_json = Column(Text, nullable=True)  # Спектральный вектор признаков
    analysis_error = Column(String, nullable=True)  # Причина сбоя анализа (без фейковых заглушек)

    # Текст песни
    lyrics_synced = Column(Text, nullable=True)  # LRC формат
    lyrics_plain = Column(Text, nullable=True)

    # EBU R128 Нормализация громкости (Loudness Normalization)
    loudness_lufs = Column(Float, nullable=True)  # Интегральная громкость LUFS (-14.0 LUFS стандарт)
    gain_db = Column(Float, nullable=True)        # Поправка громкости в дБ
    peak_db = Column(Float, nullable=True)        # True Peak в dBFS

    # Флаг временного буфера Потока (Discovery Buffer)
    is_discovery = Column(Boolean, default=False, index=True)

    @validates("file_path")
    def validate_file_path(self, key, value):
        if value:
            parts_lower = {p.lower() for p in Path(str(value)).parts[:-1]}
            self.is_discovery = "discovery_buffer" in parts_lower
        return value

    created_at = Column(DateTime, default=utc_now, index=True)

    play_history_entries = relationship("PlayHistory", cascade="all, delete-orphan", passive_deletes=True)
    reactions = relationship("UserReaction", cascade="all, delete-orphan", passive_deletes=True)
    playlist_items = relationship("PlaylistTrack", back_populates="track", cascade="all, delete-orphan", passive_deletes=True)

    def to_playlist_item_dict(self, position: int = 0) -> dict:
        """Возвращает представление трека для элемента плейлиста."""
        return {
            "id": self.id,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "duration": self.duration,
            "audio_format": self.audio_format,
            "is_liked": bool(self.is_liked),
            "position": position,
        }

    def to_discovery_dict(self) -> dict:
        """Возвращает представление буферизованного трека для Потока."""
        return {
            "id": self.id,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "duration": self.duration,
            "audio_format": self.audio_format,
            "file_path": self.file_path,
            "bpm": self.bpm,
            "energy": self.energy,
            "valence": self.valence,
            "is_discovery": True,
            "discovery_reason": "🔥 Свежая новинка из сети",
            "is_buffer_track": True,
        }

    def apply_audio_features(self, features: dict, embedding_json: str) -> None:
        """Применяет психоакустические признаки и спектральный эмбеддинг к треку."""
        self.bpm = features["bpm"]
        self.energy = features["energy"]
        self.valence = features["valence"]
        self.danceability = features["danceability"]
        self.embedding_json = embedding_json
        self.analysis_error = None

    def apply_loudness(self, loudness_lufs: float, gain_db: float, peak_db: float) -> None:
        """Сохраняет измеренные параметры нормализации громкости EBU R128."""
        self.loudness_lufs = loudness_lufs
        self.gain_db = gain_db
        self.peak_db = peak_db


class PlayHistory(Base):
    __tablename__ = "play_history"
    __table_args__ = (
        Index("idx_play_history_track_id", "track_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    track_id = Column(Integer, ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False)
    played_at = Column(DateTime, default=utc_now)
    listened_duration = Column(Float, default=0.0)
    completed = Column(Boolean, default=False)
    skipped = Column(Boolean, default=False)


class UserReaction(Base):
    __tablename__ = "user_reactions"
    __table_args__ = (
        UniqueConstraint("user_id", "track_id", name="uq_user_reaction_user_track"),
        Index("idx_user_reactions_track_user", "track_id", "user_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    track_id = Column(Integer, ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False, index=True)
    is_liked = Column(Boolean, default=False)
    is_disliked = Column(Boolean, default=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


# Вычисляемые свойства реакций по умолчанию для треков (глобальный/legacy fallback без явного user_id):
# В пользовательских API-эндпоинтах переопределяются через apply_user_reactions_to_tracks() для изоляции между пользователями.
Track.is_liked = column_property(
    func.coalesce(
        select(UserReaction.is_liked)
        .where(UserReaction.track_id == Track.id)
        .order_by(UserReaction.user_id.is_(None).desc(), UserReaction.id.desc())
        .limit(1)
        .correlate_except(UserReaction)
        .scalar_subquery(),
        case((Track.is_discovery == True, False), else_=True)
    )
)

Track.is_disliked = column_property(
    func.coalesce(
        select(UserReaction.is_disliked)
        .where(UserReaction.track_id == Track.id)
        .order_by(UserReaction.user_id.is_(None).desc(), UserReaction.id.desc())
        .limit(1)
        .correlate_except(UserReaction)
        .scalar_subquery(),
        False
    )
)


def apply_user_reactions_to_tracks(db, tracks, user_id: Optional[int]):
    """Проставляет персональные реакции пользователя (с откатом на legacy user_id=None) в ORM-объектах Track."""
    if not tracks or user_id is None:
        return tracks
    track_list = list(tracks)
    track_ids = [t.id for t in track_list if getattr(t, "id", None) is not None]
    if not track_ids:
        return track_list

    rows = (
        db.query(UserReaction)
        .filter(
            UserReaction.track_id.in_(track_ids),
            or_(UserReaction.user_id == user_id, UserReaction.user_id.is_(None)),
        )
        .all()
    )
    user_map = {}
    legacy_map = {}
    for rx in rows:
        if rx.user_id == user_id:
            user_map[rx.track_id] = rx
        else:
            legacy_map[rx.track_id] = rx

    for track in track_list:
        rx = user_map.get(track.id) or legacy_map.get(track.id)
        if rx is not None:
            liked = bool(rx.is_liked)
            disliked = bool(rx.is_disliked)
        else:
            liked = not bool(track.is_discovery)
            disliked = False
        set_committed_value(track, "is_liked", liked)
        set_committed_value(track, "is_disliked", disliked)
    return track_list


class Playlist(Base):
    __tablename__ = "playlists"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    title = Column(String, nullable=False)
    description = Column(String, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    # Связь с треками через ассоциативную таблицу
    items = relationship("PlaylistTrack", back_populates="playlist", cascade="all, delete-orphan", order_by="PlaylistTrack.position")


class PlaylistTrack(Base):
    __tablename__ = "playlist_tracks"
    __table_args__ = (
        Index("idx_playlist_tracks_playlist_id", "playlist_id"),
        Index("idx_playlist_tracks_track_id", "track_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    playlist_id = Column(Integer, ForeignKey("playlists.id", ondelete="CASCADE"), nullable=False)
    track_id = Column(Integer, ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False)
    position = Column(Integer, default=0)
    added_at = Column(DateTime, default=utc_now)

    playlist = relationship("Playlist", back_populates="items")
    track = relationship("Track", back_populates="playlist_items")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    salt = Column(String, nullable=False)
    is_admin = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)

    sessions = relationship("SessionToken", back_populates="user", cascade="all, delete-orphan")
    devices = relationship("UserDevice", back_populates="user", cascade="all, delete-orphan")


class SessionToken(Base):
    __tablename__ = "session_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    device_name = Column(String, default="Unknown Device")
    created_at = Column(DateTime, default=utc_now)
    expires_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="sessions")


class UserDevice(Base):
    __tablename__ = "user_devices"
    __table_args__ = (
        Index("idx_user_devices_user_id", "user_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    device_id = Column(String, index=True, nullable=False)
    name = Column(String, default="Компьютер")
    device_type = Column(String, default="player")  # "player", "remote", "hybrid"
    last_seen_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="devices")

