import os
import sys
import re
import time
import inspect
import importlib.util
import asyncio
from collections import defaultdict
from typing import List, Dict, Any, Optional, Tuple, Set

from plugin_system.base import BasePlugin

SAFE_PLUGIN_NAME_REGEX = re.compile(r"^[a-zA-Z0-9_-]+$")


class CircuitBreakerState:
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class PluginCircuitBreaker:
    """
    Предохранитель (Circuit Breaker) для изоляции медленных или сбоящих плагинов.
    Предотвращает зависание сервера и задержки заполнения буфера при падении внешних источников.
    """
    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 300.0):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.failure_count: Dict[str, int] = defaultdict(int)
        self.state: Dict[str, str] = defaultdict(lambda: CircuitBreakerState.CLOSED)
        self.last_failure_time: Dict[str, float] = {}

    def can_execute(self, plugin_name: str) -> bool:
        curr_state = self.state[plugin_name]
        if curr_state == CircuitBreakerState.CLOSED:
            return True
        if curr_state == CircuitBreakerState.OPEN:
            now = time.time()
            if now - self.last_failure_time.get(plugin_name, 0) >= self.cooldown_seconds:
                self.state[plugin_name] = CircuitBreakerState.HALF_OPEN
                return True
            return False
        if curr_state == CircuitBreakerState.HALF_OPEN:
            return True
        return True

    def record_success(self, plugin_name: str):
        self.failure_count[plugin_name] = 0
        self.state[plugin_name] = CircuitBreakerState.CLOSED

    def record_failure(self, plugin_name: str):
        self.failure_count[plugin_name] += 1
        self.last_failure_time[plugin_name] = time.time()
        if self.failure_count[plugin_name] >= self.failure_threshold:
            self.state[plugin_name] = CircuitBreakerState.OPEN
            print(f"[CircuitBreaker] Плагин '{plugin_name}' превысил порог сбоев ({self.failure_threshold}) и переведен в состояние OPEN (кулдаун {self.cooldown_seconds}s).")


def _is_safe_plugin_path(path: str, trusted_base_dir: str) -> bool:
    """Проверяет, что канонический путь находится строго внутри доверенной базовой директории."""
    try:
        real_path = os.path.realpath(os.path.abspath(path))
        real_base = os.path.realpath(os.path.abspath(trusted_base_dir))
        return os.path.commonpath([real_path, real_base]) == real_base
    except (ValueError, OSError):
        return False


def _match_plugin(plugin: BasePlugin, target_plugin: str, target_source: str) -> bool:
    """Точное сопоставление плагина без коллизий подстрок (например, hitmo vs hitmos)."""
    p_name = getattr(plugin, "name", "") or ""
    if target_plugin:
        return p_name == target_plugin
    if not target_source:
        return False
    ts = target_source.lower().strip()
    pn_low = p_name.lower()
    p_short = pn_low
    for suffix in ("ingestionplugin", "plugin"):
        if p_short.endswith(suffix):
            p_short = p_short[: -len(suffix)]
            break
    p_src = str(getattr(plugin, "source", "") or "").lower().strip()
    return ts in {pn_low, p_short, p_src}


class PluginManager:
    """
    Менеджер динамической загрузки плагинов из папки plugins/.
    Изолирует сторонний и пользовательский функционал от ядра системы.
    """

    def __init__(self, plugins_dir: Optional[str] = None, allowed_plugins: Optional[List[str]] = None):
        if plugins_dir is None:
            # По умолчанию server/plugins
            plugins_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "plugins"))
        self.plugins_dir = os.path.abspath(plugins_dir)
        self.allowed_plugins: Optional[Set[str]] = set(allowed_plugins) if allowed_plugins is not None else None
        if self.allowed_plugins is None and "SENTINEL_ALLOWED_PLUGINS" in os.environ:
            env_val = os.environ.get("SENTINEL_ALLOWED_PLUGINS", "").strip()
            if env_val:
                self.allowed_plugins = {p.strip() for p in env_val.split(",") if p.strip()}
        self._plugins: List[BasePlugin] = []
        self._disabled_plugin_dirs: Set[str] = set()
        self.circuit_breaker = PluginCircuitBreaker()

    def set_plugins(self, plugins: List[BasePlugin]) -> None:
        """Заменяет список зарегистрированных плагинов (используется в тестах)."""
        self._plugins = list(plugins)

    def iter_enabled_plugins(self) -> List[BasePlugin]:
        """Возвращает список активных плагинов."""
        return [p for p in self._plugins if getattr(p, "enabled", False)]

    def list_plugins(self, include_disabled: bool = False) -> List[Dict[str, Any]]:
        """Возвращает метаданные загруженных плагинов."""
        return [
            {
                "name": p.name,
                "version": getattr(p, "version", "1.0.0"),
                "description": getattr(p, "description", ""),
                "priority": getattr(p, "priority", 100),
                "enabled": p.enabled,
                "has_ui": getattr(p, "has_ui", False),
                "ui_entry": getattr(p, "ui_entry", None),
                "ui_styles": getattr(p, "ui_styles", None),
            }
            for p in self._plugins
            if include_disabled or p.enabled
        ]

    def list_ingestion_plugin_names(self) -> List[str]:
        """Возвращает имена активных плагинов импорта треков (исключая batch)."""
        names: List[str] = []
        for p in self._plugins:
            if getattr(p, "enabled", False) and "batch" not in p.name.lower():
                import_method = getattr(p, "on_track_import_request", None)
                if import_method and getattr(import_method, "__func__", None) is not BasePlugin.on_track_import_request:
                    names.append(p.name)
        return names

    def load_plugins(self) -> int:
        """Сканирует папку plugins/ и загружает все найденные модули и пакеты."""
        self._plugins.clear()
        self._disabled_plugin_dirs.clear()
        if not os.path.exists(self.plugins_dir):
            return 0

        loaded_count = 0
        seen_names = set()

        for item in sorted(os.listdir(self.plugins_dir)):
            if item.startswith("_") or item.startswith(".") or item.endswith(".example"):
                continue

            item_path = os.path.join(self.plugins_dir, item)
            is_py_file = os.path.isfile(item_path) and item.endswith(".py")
            stem = item[:-3] if is_py_file else item

            # Валидация имени плагина: белый список символов против path traversal / инъекций
            if not SAFE_PLUGIN_NAME_REGEX.match(stem):
                print(f"[PluginManager] Предупреждение: имя плагина '{item}' содержит недопустимые символы. Пропуск.")
                continue

            # Проверка белого списка разрешенных плагинов (если настроен)
            if self.allowed_plugins is not None and item not in self.allowed_plugins and stem not in self.allowed_plugins:
                print(f"[PluginManager] Плагин '{item}' не входит в белый список разрешенных плагинов. Пропуск.")
                continue

            file_path = None
            search_locations = None
            pkg_name = None

            if os.path.isdir(item_path):
                init_file = os.path.join(item_path, "__init__.py")
                if os.path.exists(init_file):
                    file_path = init_file
                    pkg_name = f"plugins.{stem}"
                    search_locations = [item_path]
            elif is_py_file:
                file_path = item_path
                pkg_name = f"plugins.{stem}"

            if not pkg_name or not file_path:
                continue

            # Проверка безопасности: путь файла обязан лежать строго внутри доверенной папки plugins/
            if not _is_safe_plugin_path(file_path, self.plugins_dir):
                print(f"[PluginManager] Ошибка безопасности: путь плагина '{file_path}' выходит за пределы {self.plugins_dir}. Пропуск.")
                continue

            try:
                if search_locations:
                    spec = importlib.util.spec_from_file_location(
                        pkg_name,
                        file_path,
                        submodule_search_locations=search_locations
                    )
                else:
                    spec = importlib.util.spec_from_file_location(pkg_name, file_path)

                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[pkg_name] = module
                    spec.loader.exec_module(module)
                else:
                    continue

                # Алиас для обратной совместимости
                sys.modules[f"server_plugin_{stem}"] = module

                has_enabled_in_item = False
                has_any_plugin_class = False

                # Ищем все классы, наследующие BasePlugin (кроме самого BasePlugin)
                for _, obj in inspect.getmembers(module, inspect.isclass):
                    if issubclass(obj, BasePlugin) and obj is not BasePlugin:
                        has_any_plugin_class = True
                        if getattr(obj, "name", None) in seen_names:
                            continue
                        plugin_instance = obj()
                        if plugin_instance.enabled:
                            has_enabled_in_item = True
                            # Автоматическое обнаружение статических UI компонентов плагина
                            if os.path.isdir(item_path):
                                ui_dir = os.path.join(item_path, "ui")
                                if os.path.isdir(ui_dir):
                                    plugin_instance.has_ui = True
                                    if not getattr(plugin_instance, "ui_entry", None) and os.path.exists(os.path.join(ui_dir, "index.js")):
                                        plugin_instance.ui_entry = f"/plugins/{item}/index.js"
                                    if not getattr(plugin_instance, "ui_styles", None) and os.path.exists(os.path.join(ui_dir, "styles.css")):
                                        plugin_instance.ui_styles = f"/plugins/{item}/styles.css"
                            loaded_count += 1
                        else:
                            plugin_instance.has_ui = False

                        self._plugins.append(plugin_instance)
                        if getattr(obj, "name", None):
                            seen_names.add(obj.name)
                        if plugin_instance.enabled:
                            ui_info = f" [UI: {plugin_instance.ui_entry}]" if getattr(plugin_instance, "has_ui", False) else ""
                            print(f"[PluginManager] Загружен плагин: {plugin_instance.name} v{plugin_instance.version} (priority: {getattr(plugin_instance, 'priority', 100)}){ui_info}")
                        else:
                            print(f"[PluginManager] Плагин зарегистрирован как отключенный: {plugin_instance.name} v{plugin_instance.version}")
                if has_any_plugin_class and not has_enabled_in_item and os.path.isdir(item_path):
                    self._disabled_plugin_dirs.add(item)
            except Exception as e:
                print(f"[PluginManager] Ошибка загрузки плагина {item}: {e}")

        # Сортируем плагины по приоритету (меньшее число выполняется раньше)
        self._plugins.sort(key=lambda p: getattr(p, "priority", 100))
        return loaded_count

    def mount_plugin_assets(self, app) -> None:
        """
        Монтирует изолированные статические директории интерфейса плагинов (ui/)
        в FastAPI приложение по маршруту /plugins/<plugin_name>/.
        Исходные файлы Python (.py) никогда не отдаются наружу.
        """
        from fastapi.staticfiles import StaticFiles
        if not os.path.exists(self.plugins_dir):
            return

        for item in sorted(os.listdir(self.plugins_dir)):
            if item.startswith("_") or item.startswith("."):
                continue
            if not SAFE_PLUGIN_NAME_REGEX.match(item):
                continue
            if self.allowed_plugins is not None and item not in self.allowed_plugins:
                continue
            if item in self._disabled_plugin_dirs:
                continue

            item_path = os.path.join(self.plugins_dir, item)
            if os.path.isdir(item_path):
                ui_dir = os.path.join(item_path, "ui")
                if not _is_safe_plugin_path(ui_dir, self.plugins_dir):
                    continue
                if os.path.isdir(ui_dir):
                    mount_path = f"/plugins/{item}"
                    app.mount(mount_path, StaticFiles(directory=ui_dir), name=f"plugin_ui_{item}")
                    print(f"[PluginManager] Смонтирован UI плагина: {item} -> {mount_path}")

    def mount_plugin_routers(self, app) -> int:
        """
        Автоматически монтирует API роутеры всех активных плагинов в приложение FastAPI.
        Позволяет плагинам предоставлять собственные HTTP эндпоинты без изменения ядра.
        """
        mounted = 0
        for p in self._plugins:
            if p.enabled and hasattr(p, "get_router"):
                try:
                    router = p.get_router()
                    if router:
                        app.include_router(router)
                        mounted += 1
                        print(f"[PluginManager] Смонтирован API роутер плагина: {p.name}")
                except Exception as e:
                    print(f"[PluginManager] Ошибка монтирования роутера плагина {p.name}: {e}")
        return mounted

    async def startup(self, context: Dict[str, Any]) -> None:
        """Оповещает все активные плагины о запуске сервера."""
        for p in self.iter_enabled_plugins():
            try:
                await p.on_startup(context)
            except Exception as e:
                print(f"[PluginManager] Ошибка в on_startup плагина {p.name}: {e}")

    async def shutdown(self) -> None:
        """Оповещает все активные плагины об остановке."""
        for p in self.iter_enabled_plugins():
            try:
                await p.on_shutdown()
            except Exception as e:
                print(f"[PluginManager] Ошибка в on_shutdown плагина {p.name}: {e}")

    async def request_track_import(
        self,
        artist: str,
        title: str,
        destination: str = "",
        force_replace: bool = False,
        exclude_sources: Optional[List[str]] = None
    ) -> bool:
        """
        Опрашивает плагины на предмет импорта трека.
        Если хоть один плагин взял задачу в работу — возвращает True.
        Поддерживает исключение определенных источников (exclude_sources)
        и режим принудительной замены файла (force_replace).
        """
        excluded = {s.lower().strip() for s in (exclude_sources or []) if s}
        for p in self._plugins:
            if not getattr(p, "enabled", True):
                continue
            p_name = p.name.lower()
            p_short = p_name.removesuffix("ingestionplugin").removesuffix("plugin")
            p_src = str(getattr(p, "source", "") or "").lower().strip()
            if excluded and ({p_name, p_short, p_src} & excluded):
                print(f"[PluginManager] Пропуск плагина {p.name} (в списке исключений: {sorted(excluded)})")
                continue

            try:
                method = p.on_track_import_request
                params = inspect.signature(method).parameters
                accepts_kwargs = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())
                call_kwargs: Dict[str, Any] = {}
                if accepts_kwargs or "destination" in params:
                    call_kwargs["destination"] = destination
                if accepts_kwargs or "force_replace" in params:
                    call_kwargs["force_replace"] = force_replace
                if accepts_kwargs or "exclude_sources" in params:
                    call_kwargs["exclude_sources"] = exclude_sources

                handled = await method(artist, title, **call_kwargs)

                if handled:
                    return True
            except Exception as e:
                print(f"[PluginManager] Ошибка в on_track_import_request плагина {p.name}: {e}")
        return False

    def has_ingestion_plugins(self) -> bool:
        """Проверяет наличие активных плагинов для скачивания/импорта музыки."""
        from plugin_system.base import BasePlugin
        for p in self._plugins:
            if getattr(p, "enabled", False) and "batch" not in p.name.lower():
                import_method = getattr(p, "on_track_import_request", None)
                if import_method and getattr(import_method, "__func__", None) is not BasePlugin.on_track_import_request:
                    return True
        return False

    async def search_all_candidates(self, artist: str, title: str, limit_per_source: int = 5, limit: int = None) -> List[Dict[str, Any]]:
        """
        Параллельно опрашивает все активные плагины через asyncio.gather
        с индивидуальным таймаутом на каждый плагин, чтобы ни один медленный источник не блокировал остальные.
        """
        effective_limit = limit if limit is not None else limit_per_source

        async def _query_plugin(p: BasePlugin) -> List[Dict[str, Any]]:
            if not self.circuit_breaker.can_execute(p.name):
                return []

            try:
                # Ограничиваем время ожидания одного плагина до 7.5 сек (дает внешним источникам и P2P сетям время ответить)
                res = await asyncio.wait_for(p.search_candidates(artist, title, limit=effective_limit), timeout=7.5)
                if res and isinstance(res, list):
                    self.circuit_breaker.record_success(p.name)
                    for r in res:
                        if "plugin_name" not in r:
                            r["plugin_name"] = p.name
                    return res
                self.circuit_breaker.record_success(p.name)
            except asyncio.TimeoutError:
                self.circuit_breaker.record_failure(p.name)
                print(f"[PluginManager] Таймаут поиска (7.5s) в плагине {p.name}")
            except Exception as e:
                self.circuit_breaker.record_failure(p.name)
                print(f"[PluginManager] Ошибка в search_candidates плагина {p.name}: {e}")
            return []

        tasks = [_query_plugin(p) for p in self.iter_enabled_plugins()]
        gathered = await asyncio.gather(*tasks, return_exceptions=True)

        all_candidates = []
        seen_ids = set()
        for batch in gathered:
            if isinstance(batch, list):
                for item in batch:
                    cid = item.get("candidate_id") or item.get("id")
                    if cid:
                        if cid in seen_ids:
                            continue
                        seen_ids.add(cid)
                    all_candidates.append(item)

        # Ранжирование кандидатов по качеству звука: Lossless/FLAC -> 320k -> 256k -> 128k
        def _score_candidate_quality(candidate: Dict[str, Any]) -> int:
            score = 0
            fmt = str(candidate.get("format") or candidate.get("audio_format") or candidate.get("extension") or "").lower()
            bitrate_val = candidate.get("bitrate") or 0
            if isinstance(bitrate_val, str):
                try:
                    bitrate_val = int(re.sub(r"[^\d]", "", bitrate_val))
                except Exception:
                    bitrate_val = 0

            if "flac" in fmt or "lossless" in fmt or "wav" in fmt:
                score += 1000
            elif bitrate_val >= 320:
                score += 800
            elif bitrate_val >= 256:
                score += 500
            elif bitrate_val >= 192:
                score += 300
            elif bitrate_val >= 128:
                score += 150
            else:
                score += 50

            return score

        all_candidates.sort(key=_score_candidate_quality, reverse=True)
        return all_candidates

    async def download_selected_candidate(
        self,
        candidate: Dict[str, Any],
        destination: str = "",
        force_replace: bool = True
    ) -> bool:
        """
        Делегирует скачивание конкретного кандидата соответствующему плагину.
        """
        target_plugin = candidate.get("plugin_name", "")
        target_source = candidate.get("source", "").lower()

        for p in self.iter_enabled_plugins():
            # Находим нужный плагин по точному имени или источнику
            if _match_plugin(p, target_plugin, target_source):
                try:
                    return await p.download_candidate(
                        candidate,
                        destination=destination,
                        force_replace=force_replace
                    )
                except Exception as e:
                    print(f"[PluginManager] Ошибка в download_candidate плагина {p.name}: {e}")
                    return False

        print(f"[PluginManager] Не найден плагин для источника/плагина: {target_plugin or target_source}")
        return False

    async def get_candidate_preview_url(self, candidate: Dict[str, Any]) -> Optional[str]:
        """
        Запрашивает у соответствующего плагина прямую ссылку на аудиопоток для предпрослушивания.
        """
        target_plugin = candidate.get("plugin_name", "")
        target_source = candidate.get("source", "").lower()

        for p in self.iter_enabled_plugins():
            if _match_plugin(p, target_plugin, target_source):
                try:
                    if hasattr(p, "get_candidate_preview_url"):
                        res = await p.get_candidate_preview_url(candidate)
                        if res:
                            return res
                except Exception as e:
                    print(f"[PluginManager] Ошибка в get_candidate_preview_url плагина {p.name}: {e}")
                    return None

        # Прямой fallback: если у кандидата уже есть dl_url или preview_url
        return candidate.get("preview_url") or candidate.get("dl_url")

    async def notify_reaction(self, track_id: int, is_like: bool, is_dislike: bool) -> None:
        """Оповещает активные плагины о реакции пользователя."""
        for p in self.iter_enabled_plugins():
            try:
                await p.on_user_reaction(track_id, is_like, is_dislike)
            except Exception as e:
                print(f"[PluginManager] Ошибка в on_user_reaction плагина {p.name}: {e}")

    async def get_track_cover(self, track: Any) -> Tuple[Optional[bytes], Optional[str]]:
        """
        Опрашивает активные плагины для получения обложки трека.
        Первый плагин, вернувший (data, mime), выигрывает.
        """
        for p in self.iter_enabled_plugins():
            try:
                if hasattr(p, "get_cover_for_track"):
                    data, mime = await p.get_cover_for_track(track)
                    if data and mime:
                        return data, mime
            except Exception as e:
                print(f"[PluginManager] Ошибка в get_cover_for_track плагина {p.name}: {e}")
        return None, None

    async def get_track_lyrics(self, track: Any) -> Tuple[bool, List[dict], str]:
        """
        Опрашивает активные плагины для получения текста песни (синхронизированного караоке или обычного).
        Первый плагин, вернувший непустой текст, выигрывает.
        """
        for p in self.iter_enabled_plugins():
            try:
                if hasattr(p, "get_lyrics_for_track"):
                    is_synced, lines, raw = await p.get_lyrics_for_track(track)
                    if raw:
                        return is_synced, lines, raw
            except Exception as e:
                print(f"[PluginManager] Ошибка в get_lyrics_for_track плагина {p.name}: {e}")
        return False, [], ""

    def get_plugin(self, name: str, include_disabled: bool = False) -> Optional[BasePlugin]:
        """Возвращает экземпляр зарегистрированного плагина по его имени."""
        pool = self._plugins if include_disabled else self.iter_enabled_plugins()
        for p in pool:
            if p.name.lower() == name.lower():
                return p
        return None

    def resolve_candidate(self, candidate_id: str) -> Optional[Dict[str, Any]]:
        """
        Восстанавливает информацию о кандидате через плагины, если запись устарела в кэше.
        Устраняет необходимость жесткого кодирования префиксов ID в ядре.
        """
        for p in self._plugins:
            if p.enabled and hasattr(p, "can_handle_candidate"):
                try:
                    if p.can_handle_candidate(candidate_id):
                        cand = p.resolve_candidate(candidate_id)
                        if cand:
                            if "plugin_name" not in cand:
                                cand["plugin_name"] = p.name
                            return cand
                except Exception as e:
                    print(f"[PluginManager] Ошибка в resolve_candidate плагина {p.name}: {e}")
        return None

    def can_preview_candidate(self, candidate: Dict[str, Any]) -> bool:
        """
        Проверяет, поддерживает ли плагин кандидата предпрослушивание аудио.
        Серверные плагины всегда приоритетнее клиентского поля can_preview.
        """
        if not candidate:
            return False

        target_plugin = candidate.get("plugin_name", "")
        target_source = candidate.get("source", "").lower()

        # Фоновые и P2P источники не поддерживают прямое потоковое превью
        if any(kw in target_source for kw in ("p2p", "torrent", "peer", "slskd", "soulseek")):
            return False

        for p in self.iter_enabled_plugins():
            if _match_plugin(p, target_plugin, target_source):
                if hasattr(p, "can_preview_candidate"):
                    try:
                        return bool(p.can_preview_candidate(candidate))
                    except Exception as e:
                        print(f"[PluginManager] Ошибка в can_preview_candidate плагина {p.name}: {e}")

        if "can_preview" in candidate:
            return bool(candidate["can_preview"])
        return True

    def get_candidate_preview_headers(self, candidate: Dict[str, Any]) -> Dict[str, str]:
        """
        Запрашивает у плагина заголовки запроса для обхода анти-хотлинка при предпрослушивании.
        """
        target_plugin = candidate.get("plugin_name", "")
        target_source = candidate.get("source", "").lower()

        for p in self.iter_enabled_plugins():
            if _match_plugin(p, target_plugin, target_source):
                if hasattr(p, "get_preview_headers"):
                    try:
                        return p.get_preview_headers(candidate)
                    except Exception as e:
                        print(f"[PluginManager] Ошибка в get_preview_headers плагина {p.name}: {e}")
        return {}

    async def get_candidate_preview_stream(self, candidate: Dict[str, Any], range_header: Optional[str] = None) -> Optional[Any]:
        """
        Запрашивает у плагина потоковое воспроизведение для предпрослушивания.
        Плагин сам инкапсулирует анти-хотлинк и сетевые заголовки.
        """
        target_plugin = candidate.get("plugin_name", "")
        target_source = candidate.get("source", "").lower()

        for p in self.iter_enabled_plugins():
            if _match_plugin(p, target_plugin, target_source):
                if hasattr(p, "get_preview_stream"):
                    try:
                        stream = await p.get_preview_stream(candidate, range_header=range_header)
                        if stream is not None:
                            return stream
                    except Exception as e:
                        print(f"[PluginManager] Ошибка в get_preview_stream плагина {p.name}: {e}")
        return None

    async def backfill_covers(self, db: Any, limit: int = 50) -> Dict[str, Any]:
        """
        Делегирует пакетное заполнение обложек плагину обложек без привязки к его конкретному имени.
        """
        for p in self._plugins:
            if p.enabled and hasattr(p, "backfill_covers"):
                try:
                    res = await p.backfill_covers(db, limit=limit)
                    if res and not res.get("supported") is False:
                        return res
                except Exception as e:
                    print(f"[PluginManager] Ошибка в backfill_covers плагина {p.name}: {e}")
        return {"status": "no_provider", "message": "Плагин автоматического заполнения обложек не активен"}

    def clear_cover_cache(self, track_id: int) -> bool:
        """
        Очищает дисковый кэш обложки трека через плагины обложек.
        """
        cleared = False
        for p in self._plugins:
            if p.enabled and hasattr(p, "clear_cover_cache"):
                try:
                    if p.clear_cover_cache(track_id):
                        cleared = True
                except Exception as e:
                    print(f"[PluginManager] Ошибка в clear_cover_cache плагина {p.name}: {e}")
        return cleared

    def clear_lyrics_cache(self, track_id: int) -> None:
        """Сбрасывает негативный кэш текстов песен в плагинах (при ручном обновлении)."""
        for p in self._plugins:
            if p.enabled and hasattr(p, "clear_lyrics_cache"):
                try:
                    p.clear_lyrics_cache(track_id)
                except Exception as e:
                    print(f"[PluginManager] Ошибка в clear_lyrics_cache плагина {p.name}: {e}")


# Глобальный синглтон менеджера плагинов
plugin_manager = PluginManager()
