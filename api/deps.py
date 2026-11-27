from datetime import datetime, timezone
from typing import Optional
from fastapi import Header, Query, Depends, HTTPException, status
from sqlalchemy.orm import Session

from core.security import decrypt_encrypted_token
from database.db import get_db
from database.models import User, SessionToken


def get_current_user(
    authorization: Optional[str] = Header(None),
    token: Optional[str] = Query(None),
    db: Session = Depends(get_db)
) -> User:
    """
    Зависимость FastAPI для защиты эндпоинтов:
    Проверяет токен в заголовке Authorization: Bearer <token> или query-параметре ?token=<token>.
    """
    extracted_token = None

    if authorization and authorization.startswith("Bearer "):
        extracted_token = authorization.split("Bearer ", 1)[1].strip()
    elif token:
        extracted_token = token.strip()

    if not extracted_token or "\x00" in extracted_token or len(extracted_token) > 2048:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Необходима авторизация (отсутствует токен доступа)",
            headers={"WWW-Authenticate": "Bearer"},
        )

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

    if session_record.expires_at:
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        if session_record.expires_at < now_utc:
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

    return session_record.user


def get_current_user_optional(
    authorization: Optional[str] = Header(None),
    token: Optional[str] = Query(None),
    db: Session = Depends(get_db)
) -> Optional[User]:
    """Опциональная авторизация (возвращает User или None)."""
    try:
        return get_current_user(authorization, token, db)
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
