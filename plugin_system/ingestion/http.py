"""
Потокобезопасный HTTP-клиент с ограничением частоты запросов (rate limiting),
защитой внешних сервисов от 429 и безопасной потоковой загрузкой бинарных данных.
"""

import time
import threading
import urllib.parse
from typing import Optional, Dict
import requests

MAX_AUDIO_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


class PoliteSession:
    """
    Обертка над requests.Session с гарантированным интервалом между сетевыми вызовами
    и автоматическим восстановлением при получении 429 статуса без удержания блокировки во время сна/I/O.
    """

    def __init__(
        self,
        name: str,
        min_interval: float = 0.35,
        default_headers: Optional[Dict[str, str]] = None
    ):
        self.name = name
        self.min_interval = min_interval
        self.lock = threading.Lock()
        self.last_request_time = 0.0
        self._cooldown_until = 0.0
        self.session = requests.Session()

        adapter = requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=1)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if default_headers:
            headers.update(default_headers)
        self.session.headers.update(headers)

    def _wait_slot(self) -> None:
        while True:
            with self.lock:
                now = time.time()
                earliest = max(self.last_request_time + self.min_interval, self._cooldown_until)
                if now >= earliest:
                    self.last_request_time = now
                    return
                wait_for = earliest - now
            time.sleep(min(wait_for, 1.0))

    def request(self, method: str, url: str, **kwargs) -> Optional[requests.Response]:
        try:
            self._wait_slot()
            resp = self.session.request(method, url, **kwargs)
            if resp.status_code == 429:
                print(f"[{self.name}] [!] 429 Too Many Requests: пауза 5 сек...")
                resp.close()
                with self.lock:
                    self._cooldown_until = max(self._cooldown_until, time.time() + 5.0)
                self._wait_slot()
                resp = self.session.request(method, url, **kwargs)
            return resp
        except Exception as e:
            print(f"[{self.name}] Ошибка сети при запросе {url}: {e}")
            return None

    def get(self, url: str, **kwargs) -> Optional[requests.Response]:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> Optional[requests.Response]:
        return self.request("POST", url, **kwargs)


def download_limited_bytes(
    session: PoliteSession,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 25.0,
    max_bytes: int = MAX_AUDIO_DOWNLOAD_BYTES,
    min_bytes: int = 100000,
) -> Optional[bytes]:
    """Потоково скачивает ресурс с SSRF-валидацией редиректов, защитой от DNS rebinding и лимитом объема в памяти."""
    from api.candidates import (
        is_safe_download_url,
        _verify_connected_peer_ip,
        _strip_cross_origin_headers,
    )

    current_url = url
    current_headers = dict(headers) if headers else None
    resp = None
    try:
        for _ in range(4):
            if not is_safe_download_url(current_url):
                return None
            r = session.get(current_url, headers=current_headers, stream=True, timeout=timeout, allow_redirects=False)
            if r is None:
                return None
            if not _verify_connected_peer_ip(r):
                r.close()
                return None
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("Location")
                r.close()
                if not loc:
                    return None
                next_url = urllib.parse.urljoin(current_url, loc)
                if current_headers is not None:
                    current_headers = _strip_cross_origin_headers(current_headers, current_url, next_url)
                current_url = next_url
                continue
            resp = r
            break

        if resp is None or resp.status_code != 200:
            if resp is not None:
                resp.close()
            return None

        cl = resp.headers.get("Content-Length")
        if cl and str(cl).isdigit() and int(cl) > max_bytes:
            resp.close()
            return None

        chunks = []
        total = 0
        try:
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
        finally:
            resp.close()

        if total < min_bytes:
            return None
        return b"".join(chunks)
    except Exception:
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        return None
