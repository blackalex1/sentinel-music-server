from datetime import datetime, timezone
from typing import Optional
from fastapi import Header, Query, Depends, HTTPException, status
from sqlalchemy.orm import Session

from core.security import decrypt_encrypted_token, verify_media_token_claims
from database.db import get_db
from database.models import User, SessionToken


def _extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.startswith("Bearer "):
        return authorization.split("Bearer ", 1)[1].strip()
    return None


def _is_session_expired(session_record: SessionToken) -> bool:
    expires_at = getattr(session_record, "expires_at", None)
    if not expires_at:
        return False
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if expires_at.tzinfo is not None:
        expires_cmp = expires_at.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        expires_cmp = expires_at
    return expires_cmp < now_utc


def _authenticate_session_token(raw_token: Optional[str], db: Session) -> User:
    if not raw_token or "\x00" in raw_token or len(raw_token) > 2048:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Необходима авторизация (отсутствует токен доступа)",
            headers={"WWW-Authenticate": "Bearer"},
        )

    extracted_token = raw_token
    if extracted_token.startswith("enc:v1:"):
        decrypted_session_token = decrypt_encrypted_token(extracted_token)
        if not decrypted_session_token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Недействительный или поврежденный крипто-токен (нарушена целостность шифра)",
                headers={"WWW-Authenticate": "Bearer"},
            )
        extracted_token = decrypted_session_token

    session_record = db.query(SessionToken).filter(SessionToken.token == extracted_token).first()
    if not session_record or not session_record.user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный или истекший токен сессии",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if _is_session_expired(session_record):
        try:
            db.delete(session_record)
            db.commit()
        except Exception:
            db.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Срок действия токена сессии истек",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = session_record.user
    try:
        setattr(user, "_session_id", session_record.id)
    except Exception:
        pass
    return user


def get_current_user(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> User:
    """
    Зависимость FastAPI для защиты эндпоинтов:
    Проверяет токен строго в заголовке Authorization: Bearer <token>.
    """
    return _authenticate_session_token(_extract_bearer_token(authorization), db)


def get_media_user(
    authorization: Optional[str] = Header(None),
    mt: Optional[str] = Query(None, description="Короткоживущий подписанный media-токен для тегов <audio>/<img>"),
    db: Session = Depends(get_db)
) -> User:
    """
    Авторизация для медиа-ресурсов (/api/stream, /api/covers, /api/tracks/candidates/preview):
    принимает либо Authorization: Bearer <session_token>, либо короткоживущий ?mt=<media_token>.
    """
    bearer = _extract_bearer_token(authorization)
    if bearer:
        return _authenticate_session_token(bearer, db)

    if mt:
        claims = verify_media_token_claims(mt)
        if claims is not None:
            user_id, session_id = claims
            if session_id is not None:
                sess = (
                    db.query(SessionToken)
                    .filter(SessionToken.id == session_id, SessionToken.user_id == user_id)
                    .first()
                )
                if not sess or _is_session_expired(sess) or not sess.user:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Медиа-токен отозван или срок сессии истек",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                return sess.user
            user = db.query(User).filter(User.id == user_id).first()
            if user:
                return user

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Необходима авторизация для доступа к медиа-ресурсу",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user_optional(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> Optional[User]:
    """Опциональная авторизация по заголовку Authorization (возвращает User или None)."""
    try:
        return get_current_user(authorization, db)
    except HTTPException:
        return None


def get_current_admin_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """Зависимость FastAPI для защищенных административных эндпоинтов."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Недостаточно прав (требуются права администратора)",
        )
    return current_user
