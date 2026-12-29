import os
import sys
import logging

# Принудительная кодировка UTF-8 для консоли (предотвращает краш cp1251 charmap на Unicode/японских символах в тегах треков)
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.utils import get_openapi

from core.config import settings, get_music_dir, get_data_dir
from core.updater import get_current_app_version
from database.db import engine, Base, SessionLocal
from database.bootstrap import bootstrap_admin_user
from plugin_system.manager import plugin_manager
from streaming.watcher import music_watcher
from database.search_index import init_search_index
from database.vector_index import init_vector_index
from api import api_router

logger = logging.getLogger("sentinel.server")


def _ensure_database_schema_and_migrations() -> None:
    """Создает недостающие таблицы, индексы и выполняет безопасные миграции для SQLite и PostgreSQL."""
    Base.metadata.create_all(bind=engine)
    init_search_index(engine)
    init_vector_index(engine)

    from sqlalchemy import text, inspect
    inspector = inspect(engine)
    dialect = engine.dialect.name

    with engine.connect() as conn:
        if dialect == "postgresql":
            conn.execute(text(
                "ALTER TABLE tracks "
                "ADD COLUMN IF NOT EXISTS loudness_lufs FLOAT, "
                "ADD COLUMN IF NOT EXISTS gain_db FLOAT, "
                "ADD COLUMN IF NOT EXISTS peak_db FLOAT, "
                "ADD COLUMN IF NOT EXISTS is_discovery BOOLEAN DEFAULT FALSE, "
                "ADD COLUMN IF NOT EXISTS analysis_error VARCHAR;"
            ))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tracks_is_discovery ON tracks (is_discovery);"))
            conn.execute(text("ALTER TABLE playlists ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_playlists_user_id ON playlists (user_id);"))
            conn.execute(text("ALTER TABLE play_history ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_play_history_user_id ON play_history (user_id);"))
            conn.execute(text("ALTER TABLE user_reactions DROP CONSTRAINT IF EXISTS user_reactions_track_id_key;"))
            conn.execute(text("ALTER TABLE user_reactions ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_reactions_user_id ON user_reactions (user_id);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_reactions_track_user ON user_reactions (track_id, user_id);"))
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_user_reaction_user_track ON user_reactions (user_id, track_id);"))
            conn.commit()
        elif dialect == "sqlite":
            track_cols = {c["name"] for c in inspector.get_columns("tracks")}
            for col_name, col_type in (
                ("loudness_lufs", "FLOAT"),
                ("gain_db", "FLOAT"),
                ("peak_db", "FLOAT"),
                ("is_discovery", "BOOLEAN DEFAULT 0"),
                ("analysis_error", "TEXT"),
            ):
                if col_name not in track_cols:
                    conn.execute(text(f"ALTER TABLE tracks ADD COLUMN {col_name} {col_type};"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tracks_is_discovery ON tracks (is_discovery);"))

            pl_cols = {c["name"] for c in inspector.get_columns("playlists")}
            if "user_id" not in pl_cols:
                conn.execute(text("ALTER TABLE playlists ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_playlists_user_id ON playlists (user_id);"))

            ph_cols = {c["name"] for c in inspector.get_columns("play_history")}
            if "user_id" not in ph_cols:
                conn.execute(text("ALTER TABLE play_history ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_play_history_user_id ON play_history (user_id);"))

            rx_cols = {c["name"] for c in inspector.get_columns("user_reactions")}
            if "user_id" not in rx_cols:
                conn.execute(text("""
                    CREATE TABLE user_reactions_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                        track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
                        is_liked BOOLEAN,
                        is_disliked BOOLEAN,
                        updated_at DATETIME,
                        CONSTRAINT uq_user_reaction_user_track UNIQUE (user_id, track_id)
                    );
                """))
                conn.execute(text("""
                    INSERT INTO user_reactions_new (id, user_id, track_id, is_liked, is_disliked, updated_at)
                    SELECT id, NULL, track_id, is_liked, is_disliked, updated_at FROM user_reactions;
                """))
                conn.execute(text("DROP TABLE user_reactions;"))
                conn.execute(text("ALTER TABLE user_reactions_new RENAME TO user_reactions;"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_reactions_user_id ON user_reactions (user_id);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_reactions_track_user ON user_reactions (track_id, user_id);"))
            conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Управление жизненным циклом сервера, плагинов, фонового Watchdog и учетных данных."""
    try:
        _ensure_database_schema_and_migrations()
    except Exception as e:
        logger.exception(f"[Server Startup] Критическая ошибка инициализации/миграции БД: {e}")
        if not (os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TESTING")):
            raise

    # Автоматическая генерация учетных данных администратора при первом старте (Zero Hardcode)
    if settings.AUTO_GENERATE_ADMIN:
        credentials_file = os.path.join(get_data_dir(), settings.CREDENTIALS_FILE)
        with SessionLocal() as db:
            bootstrap_admin_user(db, credentials_path=credentials_file)

    if not plugin_manager.list_plugins(include_disabled=True):
        plugin_manager.load_plugins()
    print(f"[Server] Активно расширений и плагинов: {len(plugin_manager.list_plugins())}")
    await plugin_manager.startup({"engine": engine})

    music_dir = get_music_dir()
    if settings.WATCHDOG_ENABLED and os.path.exists(music_dir):
        music_watcher.start(
            music_dir=music_dir,
            debounce_seconds=settings.WATCHDOG_DEBOUNCE_SECONDS
        )

    # Фоновая очистка фантомных записей (файлы которых отсутствуют на диске)
    try:
        from streaming.scanner import cleanup_missing_tracks
        with SessionLocal() as db:
            cleaned = cleanup_missing_tracks(music_dir, db)
            if cleaned > 0:
                print(f"[Server Startup] Очищено фантомных треков: {cleaned}")
    except Exception as e:
        print(f"[Server Startup] Очистка отсутствующих треков: {e}")

    # Автоматическое фоновое сканирование новых треков при старте
    import asyncio
    async def run_startup_scan():
        await asyncio.sleep(1)
        try:
            from streaming.scanner import scan_directory
            def do_scan():
                with SessionLocal() as db:
                    return scan_directory(get_music_dir(), db)
            added = await asyncio.to_thread(do_scan)
            if added > 0:
                print(f"[Server Startup] Автосканирование завершено: добавлено {added} новых треков")
            # Автоматический запуск фонового психоакустического анализа для неразмеченных треков
            try:
                library_analyzer.start_analysis()
            except Exception as e:
                print(f"[Server Startup] Фоновый запуск анализатора: {e}")
        except Exception as e:
            print(f"[Server Startup] Ошибка автосканирования: {e}")

    from recommendations.analyzer import library_analyzer
    startup_scan_task = asyncio.create_task(run_startup_scan())

    # Запуск фонового воркера автономного буфера новинок (Discovery Buffer & TTL Retention)
    from recommendations.buffer_manager import discovery_buffer_manager
    from streaming.streamer import is_track_streaming, schedule_delayed_removal
    discovery_buffer_manager.ensure_session_factory(SessionLocal)
    discovery_buffer_manager.configure_stream_hooks(is_track_streaming, schedule_delayed_removal)
    discovery_buffer_manager.start_worker()

    try:
        yield
    finally:
        if not startup_scan_task.done():
            startup_scan_task.cancel()
            try:
                await startup_scan_task
            except asyncio.CancelledError:
                pass
        library_analyzer.stop_analysis()
        discovery_buffer_manager.stop_worker()
        music_watcher.stop()
        await plugin_manager.shutdown()


app = FastAPI(
    title="Self-Hosted Music Service API",
    version=get_current_app_version(),
    lifespan=lifespan
)

# Безопасная настройка CORS для клиентов Sentinel Music (Tauri Desktop на Windows/macOS/Linux, Web и локальный доступ)
cors_origins = settings.get_cors_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|100\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+|([a-z0-9-]+\.)?localhost)(:\d+)?|tauri://localhost)$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Добавляет базовые защитные HTTP-заголовки к ответам сервера и предотвращает устаревание статики."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self' 'unsafe-inline' data: blob:; "
        "img-src 'self' data: blob: https: http:; "
        "media-src 'self' data: blob: https: http:; "
        "connect-src 'self' ws: wss: http: https:; "
        "font-src 'self' data:; "
        "style-src 'self' 'unsafe-inline';"
    )

    # Удаляем заголовок Server для предотвращения раскрытия версии сервера (OWASP ZAP 10036)
    if "server" in response.headers:
        del response.headers["server"]
    if "Server" in response.headers:
        del response.headers["Server"]

    # Для интерфейсных файлов отключаем агрессивный кэш браузера, чтобы обновления применялись сразу
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"

    return response

# Подключение модульного API роутера
app.include_router(api_router, prefix="/api", responses={401: {"description": "Unauthorized"}})


def custom_openapi():
    """Генерирует схему OpenAPI с гарантированным документированием 401 для всех эндпоинтов API (Schemathesis ST103)."""
    if app.openapi_schema:
        return app.openapi_schema
    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    for path, path_item in openapi_schema.get("paths", {}).items():
        for method, operation in path_item.items():
            if method.lower() in ("get", "post", "put", "delete", "patch"):
                responses = operation.setdefault("responses", {})
                if "401" not in responses and path.startswith("/api"):
                    responses["401"] = {"description": "Unauthorized"}
    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi

# Маршрут ACME HTTP-01 челленджа для Let's Encrypt (позволяет валидацию через reverse proxy или порт 8000)
@app.get("/.well-known/acme-challenge/{token}", include_in_schema=False)
def serve_acme_challenge(token: str):
    from core.ssl.challenge_server import ACME_CHALLENGES
    from fastapi.responses import PlainTextResponse
    from fastapi import HTTPException

    key_auth = ACME_CHALLENGES.get(token)
    if key_auth:
        return PlainTextResponse(key_auth, media_type="text/plain")
    raise HTTPException(status_code=404, detail="Challenge token not found")

# Загрузка плагинов и монтирование их ассетов и API роутеров
plugin_manager.load_plugins()
plugin_manager.mount_plugin_assets(app)
plugin_manager.mount_plugin_routers(app)

# Подключение фронтенда (Web / Tauri WebView)
frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
if os.path.exists(frontend_dir):
    from fastapi import Request
    from fastapi.responses import FileResponse, RedirectResponse
    from core.themes import resolve_theme_id, get_theme_entry_path

    def _serve_themed_entry(request: Request, page: str, fallback_rel: str):
        requested_theme = request.query_params.get("theme") or request.cookies.get("sentinel_ui_theme")
        theme_id = resolve_theme_id(requested_theme)
        custom_entry = get_theme_entry_path(theme_id, page)
        target_path = str(custom_entry) if custom_entry else os.path.join(frontend_dir, fallback_rel)
        if os.path.exists(target_path):
            res = FileResponse(target_path)
            res.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            res.headers["Pragma"] = "no-cache"
            res.headers["Expires"] = "0"
            return res
        return None

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
    async def index_page(request: Request):
        res = _serve_themed_entry(request, "index.html", "index.html")
        if res is not None:
            return res
        return RedirectResponse(url="/login")

    @app.api_route("/login", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/login.html", methods=["GET", "HEAD"], include_in_schema=False)
    async def login_page(request: Request):
        res = _serve_themed_entry(request, "login.html", "login.html")
        if res is not None:
            return res
        return RedirectResponse(url="/")

    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn
    ssl_data_dir = get_data_dir()
    ssl_cert = os.path.join(ssl_data_dir, "cert.pem")
    ssl_key = os.path.join(ssl_data_dir, "key.pem")
    ssl_opts = {}
    if os.path.exists(ssl_cert) and os.path.exists(ssl_key):
        try:
            # Проверяем доступность чтения файлов перед передачей в uvicorn
            with open(ssl_cert, "rb"), open(ssl_key, "rb"):
                pass
            print(f"[Server] Обнаружен SSL-сертификат: запуск по HTTPS на порту {settings.PORT}")
            ssl_opts["ssl_certfile"] = ssl_cert
            ssl_opts["ssl_keyfile"] = ssl_key
        except PermissionError as e:
            print(f"[Server ERROR] Ошибка доступа к файлу SSL ({e.filename}): {e}")
            print("[Server ERROR] Контейнер запущен от непривилегированного пользователя appuser (UID 1000).")
            print(f"[Server ERROR] Файлы тома на хосте принадлежат root. Выполните на хосте:")
            print(f"               sudo chown -R 1000:1000 {ssl_data_dir}")
            raise

    is_reload = os.getenv("UVICORN_RELOAD", "false").lower() == "true"
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=is_reload, server_header=False, **ssl_opts)
