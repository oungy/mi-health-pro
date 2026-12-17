"""Stage and validate a Mi Health Pro data directory before activating it."""

from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .db import SCHEMA_VERSION, Database
from .security import CredentialCipher, SecurityError


def _previous_directory(data_dir: Path) -> Path:
    return data_dir.parent / ".data-before-import"


def recover_import(data_dir: Path) -> Path | None:
    """Restore the previous data if a process stopped between the two renames."""
    previous = _previous_directory(data_dir)
    if not previous.exists():
        return None
    if not data_dir.exists():
        previous.rename(data_dir)
        return None

    backups = data_dir.parent / "import-backups"
    backups.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backups / f"{stamp}-{uuid4().hex[:8]}"
    previous.rename(backup)
    return backup


def _snapshot(source: Path, target: Path) -> None:
    with (
        closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as source_db,
        closing(sqlite3.connect(target)) as snapshot,
    ):
        source_db.backup(snapshot)
        if snapshot.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("源数据库完整性检查失败。请从可用的备份重新导入。")
        tables = {row[0] for row in snapshot.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"schema_meta", "credentials", "sync_jobs", "app_settings"}.issubset(tables):
            raise ValueError("所选 mihp.db 不是可识别的 Mi Health Pro 数据库。")
        schema = snapshot.execute("SELECT version FROM schema_meta").fetchone()
        if schema is None or not isinstance(schema[0], int) or schema[0] > SCHEMA_VERSION:
            raise ValueError("无法识别数据库版本。请使用兼容该备份的 Mi Health Pro 版本。")


def import_directory(source_dir: Path, data_dir: Path) -> Path | None:
    """Import a SQLite snapshot and matching key, leaving the source data in place."""
    source_dir = source_dir.resolve(strict=True)
    data_dir = data_dir.resolve()
    if source_dir.is_relative_to(data_dir) or data_dir.is_relative_to(source_dir):
        raise ValueError("请选择桌面版数据目录以外的旧数据目录。")
    source_db = source_dir / "mihp.db"
    source_key = source_dir / "master.key"
    if not source_db.is_file() or not source_key.is_file():
        raise ValueError("请选择同时包含 mihp.db 和对应 master.key 的目录。")
    try:
        key = source_key.read_text(encoding="utf-8-sig").strip()
        cipher = CredentialCipher(key)
    except (SecurityError, UnicodeError) as exc:
        raise ValueError("无法读取有效的 master.key。请检查旧部署的原始主密钥。") from exc

    data_dir.parent.mkdir(parents=True, exist_ok=True)
    recover_import(data_dir)
    with tempfile.TemporaryDirectory(prefix=".import-", dir=data_dir.parent) as temporary:
        staged = Path(temporary) / "data"
        staged.mkdir()
        db_path = staged / "mihp.db"
        _snapshot(source_db, db_path)

        db = Database(db_path)
        try:
            db.init()
            credential = db.load_credentials()
            if credential is not None:
                cipher.decrypt_json(credential["secret"])
            # Import health history, never a listening port or agent grants.
            with db.transaction() as conn:
                conn.execute("DELETE FROM app_settings WHERE key = 'desktop_mcp'")
        except SecurityError as exc:
            raise ValueError("master.key 与数据库中的账号凭据不匹配。") from exc
        finally:
            db.close()
        (staged / "master.key").write_text(key, encoding="utf-8")

        if data_dir.exists():
            data_dir.rename(_previous_directory(data_dir))
        try:
            staged.rename(data_dir)
        except OSError:
            recover_import(data_dir)
            raise
        return recover_import(data_dir)
