from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from mihp.api.app import create_app
from mihp.db import Database
from mihp.desktop_import import import_directory, recover_import
from mihp.security import CredentialCipher


def _source(directory: Path) -> tuple[Database, CredentialCipher]:
    directory.mkdir()
    key = Fernet.generate_key().decode()
    (directory / "master.key").write_text(key, encoding="utf-8")
    db = Database(directory / "mihp.db")
    db.init()
    return db, CredentialCipher(key)


def _bind(db, cipher, user):
    payload = {"user_id": user, "region": "cn", "pass_token": f"fixture-{user}"}
    db.save_credentials(user, "cn", cipher.encrypt_json(payload))


def test_import_includes_uncheckpointed_history_and_keeps_account_boundaries(settings, tmp_path):
    source = tmp_path / "旧 数据 [fixture]"
    old_db, cipher = _source(source)
    desktop_data = tmp_path / "desktop" / "data"
    desktop_data.mkdir(parents=True)
    (desktop_data / "master.key").write_text("existing desktop key", encoding="utf-8")
    day = "2026-12-01"
    try:
        _bind(old_db, cipher, "active")
        old_db.set_setting("auto_sync_enabled", "0")
        old_db.set_setting("desktop_mcp", '{"enabled":true,"keys":[]}')
        old_db.upsert("daily_activity", [
            {
                "user_id": user, "id": f"mi:act:{day}", "date": day,
                "steps": steps, "distance_m": 0, "active_kcal": 0,
            }
            for user, steps in [("active", 2222), ("previous", 9999)]
        ])
        old_job = old_db.create_job("previous", "heart_rate", priority=10)
        active_job = old_db.create_job("active", "daily_activity")
        binding = old_db.load_credentials()["binding_id"]
        assert old_db.path.with_suffix(".db-wal").stat().st_size > 0
        original_main_file = old_db.path.read_bytes()

        backup = import_directory(source, desktop_data)

        assert backup is not None
        assert (backup / "master.key").read_text(encoding="utf-8") == "existing desktop key"
        assert old_db.path.read_bytes() == original_main_file
        assert (desktop_data / "master.key").read_bytes() == (source / "master.key").read_bytes()

        desktop_settings = settings.from_env(
            data_dir=desktop_data, db_path=desktop_data / "mihp.db", master_key=None,
        )
        app = create_app(desktop_settings)
        assert app.state.db.get_setting("desktop_mcp") is None
        assert old_db.get_setting("desktop_mcp") is not None
        try:
            with TestClient(app) as client:
                credentials = app.state.auth.stored_credentials()
                assert credentials["user_id"] == "active"
                assert credentials["pass_token"] == "fixture-active"
                assert app.state.db.load_credentials()["binding_id"] == binding
                records = client.get(f"/api/daily?start={day}&end={day}").json()["data"]["days"]
                assert [record["steps"] for record in records] == [2222]
                assert client.get(f"/api/sync/jobs/{old_job}").status_code == 404
                assert app.state.db.claim_job(user_id="active")["id"] == active_job
                assert app.state.db.job_detail(old_job)["status"] == "pending"

                app.state.auth.save_credentials("previous", "fixture-previous")
                records = client.get(f"/api/daily?start={day}&end={day}").json()["data"]["days"]
                assert [record["steps"] for record in records] == [9999]
                assert client.get(f"/api/sync/jobs/{active_job}").status_code == 404
                assert client.get(f"/api/sync/jobs/{old_job}").status_code == 200
        finally:
            app.state.db.close()
    finally:
        old_db.close()


def test_import_rejects_a_mismatched_key_before_touching_current_data(tmp_path):
    source = tmp_path / "old"
    db, cipher = _source(source)
    _bind(db, cipher, "active")
    db.close()
    (source / "master.key").write_bytes(Fernet.generate_key())
    data = tmp_path / "desktop" / "data"
    data.mkdir(parents=True)
    (data / "master.key").write_text("keep me", encoding="utf-8")

    with pytest.raises(ValueError, match="不匹配"):
        import_directory(source, data)

    assert (data / "master.key").read_text(encoding="utf-8") == "keep me"
    assert not (data.parent / "import-backups").exists()


def test_import_recovers_the_previous_directory_if_interrupted_before_activation(tmp_path):
    data = tmp_path / "data"
    previous = tmp_path / ".data-before-import"
    previous.mkdir()
    (previous / "master.key").write_text("keep me", encoding="utf-8")

    assert recover_import(data) is None
    assert (data / "master.key").read_text(encoding="utf-8") == "keep me"
    assert not previous.exists()
