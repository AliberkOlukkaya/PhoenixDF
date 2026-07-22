"""Platform-independent runtime paths and non-destructive legacy migration."""
import os
import shutil
from pathlib import Path

PROJECT_ROOT=Path(__file__).resolve().parent
def _path(name:str,default:Path)->Path:
    raw=os.getenv(name)
    value=Path(raw).expanduser() if raw else default
    return value if value.is_absolute() else (PROJECT_ROOT/value).resolve()

DATA_DIR=_path("DATA_DIR",PROJECT_ROOT/"data")
UPLOAD_DIR=_path("UPLOAD_DIR",DATA_DIR/"uploads")
INDEX_DIR=_path("INDEX_DIR",DATA_DIR/"indexes")
LOG_DIR=_path("LOG_DIR",DATA_DIR/"logs")
DATABASE_PATH=_path("DATABASE_PATH",DATA_DIR/"database"/"phoenixdf.db")

def ensure_runtime_dirs():
    for path in (DATA_DIR,UPLOAD_DIR,INDEX_DIR,LOG_DIR,DATABASE_PATH.parent):path.mkdir(parents=True,exist_ok=True)

def migrate_legacy_runtime():
    """Copy, never delete, legacy runtime data when the new target is empty."""
    ensure_runtime_dirs()
    legacy_db=PROJECT_ROOT/"project_phoenix.db"
    if legacy_db.exists() and not DATABASE_PATH.exists():shutil.copy2(legacy_db,DATABASE_PATH)
    for legacy,target in ((PROJECT_ROOT/"uploads",UPLOAD_DIR),(PROJECT_ROOT/"indexes",INDEX_DIR),(PROJECT_ROOT/"logs",LOG_DIR)):
        if legacy.resolve()==target.resolve() or not legacy.exists():continue
        for source in legacy.iterdir():
            if source.is_file() and not (target/source.name).exists():shutil.copy2(source,target/source.name)

migrate_legacy_runtime()
