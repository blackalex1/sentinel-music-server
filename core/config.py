import os
import secrets
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Централизованная конфигурация сервера.
    Все параметры конфигурируются через переменные окружения или .env файл.
    Никакие IP-адреса и учетные данные не хардкодятся.
    """
    # База данных (по умолчанию локальная SQLite, в продакшене переопределяется через .env на PostgreSQL)
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./data/music_library.db")

    # Каталог фонотеки для стриминга и автосканирования
    MUSIC_DIR: str = os.getenv("MUSIC_DIR", "./music")

    # Сетевые настройки и CORS
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    SERVER_LAN_IP: str | None = os.getenv("SERVER_LAN_IP", None)
    ALLOWED_ORIGINS: str = os.getenv("ALLOWED_ORIGINS", "")
    TRUST_PROXY_HEADERS: bool = os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("1", "true", "yes")
    SESSION_TTL_DAYS: int = int(os.getenv("SESSION_TTL_DAYS", "90"))

    # Фоновый Watchdog автообнаружения файлов
    WATCHDOG_ENABLED: bool = True
    WATCHDOG_DEBOUNCE_SECONDS: float = 2.0

    # Каталог данных и автогенерация администратора
    DATA_DIR: str = os.getenv("DATA_DIR", "./data")
    AUTO_GENERATE_ADMIN: bool = True
    CREDENTIALS_FILE: str = os.getenv("CREDENTIALS_FILE", "credentials.txt")

    # Автономный буфер Потока (Discovery Buffer)
    STREAM_BUFFER_SIZE: int = int(os.getenv("STREAM_BUFFER_SIZE", "10"))

    # Внешний коллаборативный граф схожести треков и опциональные cookies провайдеров текстов
    CROWD_GRAPH_API_KEY: str = os.getenv("CROWD_GRAPH_API_KEY", "")
    NETEASE_COOKIE: str = os.getenv("NETEASE_COOKIE", "")
    GENIUS_OBUID: str = os.getenv("GENIUS_OBUID", "")

    # Секретный ключ для криптографии, подписи и AES-256-GCM шифрования
    SECRET_KEY: str = os.getenv("SECRET_KEY", "")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    DEFAULT_CLIENT_ORIGINS: list[str] = [
        "http://localhost",
        "http://localhost:8000",
        "http://127.0.0.1",
        "http://127.0.0.1:8000",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    ]

    def get_cors_origins(self) -> list[str]:
        """Возвращает объединённый список разрешённых CORS-источников."""
        raw = self.ALLOWED_ORIGINS or os.getenv("ALLOWED_ORIGINS", "")
        if raw.strip():
            user_origins = [o.strip() for o in raw.split(",") if o.strip()]
            return list(dict.fromkeys(self.DEFAULT_CLIENT_ORIGINS + user_origins))
        return list(self.DEFAULT_CLIENT_ORIGINS)


settings = Settings()

_INITIAL_ENV_MUSIC_DIR = os.getenv("MUSIC_DIR")
_INITIAL_ENV_DATA_DIR = os.getenv("DATA_DIR")
_RUNTIME_EPHEMERAL_SECRET: str | None = None


def get_music_dir() -> str:
    """Возвращает актуальный каталог фонотеки, учитывая .env и динамические переопределения окружения."""
    cur_env = os.getenv("MUSIC_DIR")
    if cur_env and cur_env != _INITIAL_ENV_MUSIC_DIR:
        return cur_env
    return settings.MUSIC_DIR or cur_env or "./music"


def get_data_dir() -> str:
    """Возвращает актуальный каталог данных, учитывая .env и динамические переопределения окружения."""
    cur_env = os.getenv("DATA_DIR")
    if cur_env and cur_env != _INITIAL_ENV_DATA_DIR:
        return cur_env
    return settings.DATA_DIR or cur_env or "./data"


def get_runtime_secret_key() -> str:
    """
    Возвращает криптостойкий секретный ключ:
    1. Из settings.SECRET_KEY / переменной окружения SECRET_KEY;
    2. Либо из локально сгенерированного файла DATA_DIR/.secret_key (с правами 0o600);
    3. При невозможности записи — эфемерный случайный ключ на время жизни процесса.
    """
    global _RUNTIME_EPHEMERAL_SECRET
    configured = (getattr(settings, "SECRET_KEY", None) or os.getenv("SECRET_KEY") or "").strip()
    if configured:
        return configured

    if _RUNTIME_EPHEMERAL_SECRET:
        return _RUNTIME_EPHEMERAL_SECRET

    secret_file = os.path.join(get_data_dir(), ".secret_key")
    try:
        if os.path.exists(secret_file):
            with open(secret_file, "r", encoding="utf-8") as f:
                existing = f.read().strip()
                if len(existing) >= 32:
                    _RUNTIME_EPHEMERAL_SECRET = existing
                    return existing

        os.makedirs(os.path.dirname(os.path.abspath(secret_file)), exist_ok=True)
        generated = secrets.token_urlsafe(48)
        with open(secret_file, "w", encoding="utf-8") as f:
            f.write(generated)
        try:
            os.chmod(secret_file, 0o600)
        except Exception:
            pass
        _RUNTIME_EPHEMERAL_SECRET = generated
        return generated
    except Exception:
        _RUNTIME_EPHEMERAL_SECRET = secrets.token_urlsafe(48)
        return _RUNTIME_EPHEMERAL_SECRET
