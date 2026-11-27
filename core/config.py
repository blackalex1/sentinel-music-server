import os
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

    # Фоновый Watchdog автообнаружения файлов
    WATCHDOG_ENABLED: bool = True
    WATCHDOG_DEBOUNCE_SECONDS: float = 2.0

    # Каталог данных и автогенерация администратора
    DATA_DIR: str = os.getenv("DATA_DIR", "./data")
    AUTO_GENERATE_ADMIN: bool = True
    CREDENTIALS_FILE: str = os.getenv("CREDENTIALS_FILE", "credentials.txt")

    # Автономный буфер Потока (Discovery Buffer)
    STREAM_BUFFER_SIZE: int = int(os.getenv("STREAM_BUFFER_SIZE", "10"))

    # Внешний коллаборативный граф схожести треков
    CROWD_GRAPH_API_KEY: str = os.getenv("CROWD_GRAPH_API_KEY", "")

    # Секретный ключ для криптографии, подписи и AES-256-GCM шифрования
    SECRET_KEY: str = os.getenv("SECRET_KEY", "sentinel-music-master-secret-key-32-bytes")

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
