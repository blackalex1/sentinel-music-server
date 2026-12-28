import os
import hmac
import time
import hashlib
import secrets
import json
import base64
from pathlib import Path
from typing import Optional, Tuple
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.config import get_music_dir, get_runtime_secret_key

MEDIA_TOKEN_TTL_SECONDS = 21600


def hash_password(password: str) -> Tuple[str, str]:
    """
    Хеширует пароль с криптостойкой солью через PBKDF2-HMAC-SHA256 (100 000 итераций).
    Возвращает (salt_hex, hash_hex).
    """
    salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        100000
    )
    return salt, key.hex()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    """Проверяет пароль с защитой от тайминг-атак (hmac.compare_digest)."""
    key = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        100000
    )
    return hmac.compare_digest(key.hex(), expected_hash)


def generate_session_token() -> str:
    """Генерирует уникальный криптостойкий токен сессии."""
    return secrets.token_urlsafe(32)


def get_cipher_key() -> bytes:
    """Получает 256-битный ключ для AES-256-GCM из SECRET_KEY."""
    key_material = get_runtime_secret_key()
    return hashlib.sha256(key_material.encode("utf-8")).digest()


def create_encrypted_token(session_token: str, username: str, user_id: int) -> str:
    """
    Создает криптографически защищенный и аутентифицированный токен на базе AES-256-GCM.
    Включает 96-битный случайный nonce и 128-битную метку аутентификации (integrity tag).
    Любая попытка модификации токена приводит к ошибке InvalidTag при расшифровке.
    """
    key = get_cipher_key()
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)  # 96-битный nonce
    payload = {
        "t": session_token,
        "u": username,
        "uid": user_id
    }
    plaintext = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    ciphertext = aesgcm.encrypt(nonce, plaintext, None)
    raw_blob = nonce + ciphertext
    return "enc:v1:" + base64.urlsafe_b64encode(raw_blob).decode('ascii')


def decrypt_encrypted_token(enc_token_str: str) -> Optional[str]:
    """
    Расшифровывает и проверяет аутентичность крипто-токена AES-256-GCM.
    Возвращает underlying session_token при успехе, либо None при нарушении целостности.
    """
    if not enc_token_str or not enc_token_str.startswith("enc:v1:"):
        return None
    # Защита от выделения памяти/CPU DoS при отправке аномально больших строк
    if len(enc_token_str) > 1024:
        return None
    raw_b64 = enc_token_str[len("enc:v1:"):]
    missing_padding = len(raw_b64) % 4
    if missing_padding:
        raw_b64 += '=' * (4 - missing_padding)
    try:
        raw_blob = base64.urlsafe_b64decode(raw_b64.encode('ascii'))
        if len(raw_blob) < 12 + 16:  # 12 байт nonce + 16 байт tag
            return None
        nonce = raw_blob[:12]
        ciphertext = raw_blob[12:]
        key = get_cipher_key()
        aesgcm = AESGCM(key)
        decrypted_bytes = aesgcm.decrypt(nonce, ciphertext, None)
        payload = json.loads(decrypted_bytes.decode('utf-8'))
        return payload.get("t")
    except Exception:
        return None


def create_media_token(
    user_id: int,
    ttl_seconds: int = MEDIA_TOKEN_TTL_SECONDS,
    session_id: Optional[int] = None,
) -> str:
    """
    Создает подписанный короткоживущий токен с ограниченной областью действия (только стриминг и обложки)
    для браузерных <audio> и <img> тегов без передачи мастер-токена сессии в URL.
    При передаче session_id токен отзывается мгновенно при удалении/истечении SessionToken.
    """
    exp = int(time.time()) + max(60, int(ttl_seconds))
    nonce = secrets.token_hex(6)
    if session_id is not None:
        body = f"m2.{int(user_id)}.{int(session_id)}.{exp}.{nonce}"
    else:
        body = f"m1.{int(user_id)}.{exp}.{nonce}"
    sig_bytes = hmac.new(get_cipher_key(), body.encode("ascii"), hashlib.sha256).digest()
    sig = base64.urlsafe_b64encode(sig_bytes).decode("ascii").rstrip("=")
    return f"{body}.{sig}"


def verify_media_token_claims(token_str: Optional[str]) -> Optional[Tuple[int, Optional[int]]]:
    """Проверяет подпись HMAC-SHA256 и срок действия media-токена, возвращая (user_id, session_id) или None."""
    if not token_str or not isinstance(token_str, str):
        return None
    clean = token_str.strip()
    if "\x00" in clean or len(clean) > 256:
        return None
    parts = clean.split(".")
    try:
        if len(parts) == 6 and parts[0] == "m2":
            user_id = int(parts[1])
            session_id: Optional[int] = int(parts[2])
            exp = int(parts[3])
            body = ".".join(parts[:5])
            provided_sig = parts[5]
        elif len(parts) == 5 and parts[0] == "m1":
            user_id = int(parts[1])
            session_id = None
            exp = int(parts[2])
            body = ".".join(parts[:4])
            provided_sig = parts[4]
        else:
            return None
    except ValueError:
        return None

    if exp < int(time.time()):
        return None
    expected_bytes = hmac.new(get_cipher_key(), body.encode("ascii"), hashlib.sha256).digest()
    expected_sig = base64.urlsafe_b64encode(expected_bytes).decode("ascii").rstrip("=")
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None
    return user_id, session_id


def verify_media_token(token_str: Optional[str]) -> Optional[int]:
    """Проверяет подпись HMAC-SHA256 и срок действия media-токена, возвращая user_id или None."""
    claims = verify_media_token_claims(token_str)
    return claims[0] if claims else None


# Константный фиктивный хеш для защиты от перебора логинов по времени ответа (Timing Attack / User Enumeration)
DUMMY_SALT = "0" * 32
DUMMY_HASH = "0" * 64


def dummy_verify_password(password: str) -> bool:
    """Выполняет идентичную по нагрузке проверку PBKDF2 для предотвращения тайминг-атак при неверном логине."""
    return verify_password(password, DUMMY_SALT, DUMMY_HASH)


def is_safe_track_file_path(file_path: Optional[str]) -> bool:
    """
    Защита от Path Traversal и доступа к произвольным файлам ОС:
    Проверяет, что путь к аудиофайлу безопасен, не содержит сегментов обхода каталогов '..'
    и строго ограничен каталогом фонотеки (MUSIC_DIR).
    """
    if not file_path or not isinstance(file_path, str):
        return False
    if "\x00" in file_path:
        return False
    if ".." in Path(file_path).parts:
        return False

    norm_case = (lambda p: p.lower()) if os.name == "nt" else (lambda p: p)

    abs_path_raw = os.path.realpath(os.path.abspath(file_path))
    abs_path_check = abs_path_raw.lower().replace("\\", "/")
    hard_forbidden_prefixes = (
        "/etc", "/proc", "/sys", "/dev", "/var/run", "/var/log", "/bin", "/sbin", "/lib",
        "/root", "/boot", "c:/windows", "c:/program files", "/windows", "system32"
    )
    if any(abs_path_check == p or abs_path_check.startswith(p + "/") for p in hard_forbidden_prefixes):
        return False

    abs_path = norm_case(abs_path_raw)
    music_dir = norm_case(os.path.realpath(os.path.abspath(get_music_dir())))

    try:
        if os.path.commonpath([abs_path, music_dir]) == music_dir:
            # Допускаем /var/media/... или /run/media/... если именно там расположена MUSIC_DIR, но не корень /var или /run
            music_norm = music_dir.replace("\\", "/").lower()
            if music_norm in ("/var", "/run"):
                return False
            return True
    except (ValueError, Exception):
        return False

    return False
