import sys
from core.config import get_music_dir
from database.db import SessionLocal, Base, engine
from streaming.scanner import scan_directory

Base.metadata.create_all(bind=engine)
music_dir = sys.argv[1] if len(sys.argv) > 1 else get_music_dir()
print(f"[Scanner] Сканирование директории {music_dir}...")
db = SessionLocal()
try:
    count = scan_directory(music_dir, db)
    print(f"[Scanner] Сканирование завершено. Добавлено новых треков: {count}")
finally:
    db.close()
