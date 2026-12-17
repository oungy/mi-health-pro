import json
from unittest.mock import AsyncMock

from mihp import cli
from mihp.services.sync import SyncEngine
from mihp.xiaomi.client import MiCloudError


def test_cli_sync_keeps_independent_progress_per_metric_and_run(
    settings, db, auth, monkeypatch, capsys,
):
    auth.save_credentials("u1", "fixture")
    monkeypatch.setattr(auth, "ensure_session", AsyncMock())
    cloud = AsyncMock()
    cloud.fetch_key.return_value = []
    engine = SyncEngine(settings, db, auth, cloud)
    monkeypatch.setattr(cli, "_services", lambda _: (db, auth, cloud, engine))
    args = cli.build_parser().parse_args([
        "sync", "spo2", "stress", "--start", "2026-01-01", "--end", "2026-01-01",
    ])
    for _ in range(2):
        assert cli.cmd_sync(settings, args) == 0
        results = json.loads(capsys.readouterr().out)["results"]
        assert [result["data_type"] for result in results] == ["spo2", "stress"]

    assert [call.args[0] for call in cloud.fetch_key.await_args_list] == [
        "spo2", "stress", "spo2", "stress",
    ]
    jobs = db.list_jobs(user_id="u1")
    assert len(jobs) == 4
    assert all(job["status"] == "done" for job in jobs)
    assert all(len(db.job_detail(job["id"])["chunks"]) == 1 for job in jobs)


def test_cli_records_a_failed_sync_and_signals_failure(settings, db, auth, monkeypatch):
    auth.save_credentials("u1", "fixture")
    monkeypatch.setattr(auth, "ensure_session", AsyncMock())
    cloud = AsyncMock()
    cloud.fetch_key.side_effect = MiCloudError("fixture failure")
    engine = SyncEngine(settings, db, auth, cloud)
    monkeypatch.setattr("mihp.services.sync.asyncio.sleep", AsyncMock())
    monkeypatch.setattr(cli, "_services", lambda _: (db, auth, cloud, engine))
    args = cli.build_parser().parse_args(["sync", "spo2"])
    assert cli.cmd_sync(settings, args) == 1
    assert db.job_counts("u1") == {"error": 1}
