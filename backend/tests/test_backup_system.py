import gzip
import json
import pytest
from datetime import datetime, timedelta
from zipfile import ZipFile

from app.api import routes_monthly
from scripts import backup_db
from test_living import account, client  # noqa: F401


def test_archive_and_retention(tmp_path, monkeypatch):
    old = datetime.now(backup_db.LOCAL) - timedelta(days=15)
    expired = tmp_path / old.strftime("shared_living_%Y%m%d_%H%M%S.zip")
    expired.write_bytes(b"expired")
    backup_db.write_state(expired, {"status": "complete", "offsite": "disabled"})
    unrelated = tmp_path / "other.zip"
    unrelated.write_bytes(b"other")
    config = {"BACKUP_KEEP_DAILY": "1", "BACKUP_KEEP_WEEKLY": "0",
              "BACKUP_MONGO_URL": "mongodb://user:secret@mongo:27017/"}
    monkeypatch.setattr(backup_db, "capture_receipts", lambda *_: ())
    monkeypatch.setattr(backup_db, "mysql_dump",
                        lambda path, *_: path.write_bytes(b"CREATE TABLE example ();\n"))
    def dump_mongo(args, path):
        assert args[0] == "mongodump"
        assert "secret" not in " ".join(args)
        return path.write_bytes(gzip.compress(b"mongo archive"))
    monkeypatch.setattr(backup_db, "run_command", dump_mongo)
    item = backup_db.create_backup(tmp_path, config=config)
    with ZipFile(tmp_path / item["filename"]) as archive:
        assert set(archive.namelist()) == {"mysql.sql", "mongo.archive.gz", "backup_manifest.json"}
        manifest = json.loads(archive.read("backup_manifest.json"))
        assert manifest["stores"] == ["mysql", "mongo", "s3"]
        assert gzip.decompress(archive.read("mongo.archive.gz")) == b"mongo archive"
        from hashlib import sha256
        mongo = next(entry for entry in manifest["files"] if entry["store"] == "mongo")
        assert mongo["size"] == archive.getinfo("mongo.archive.gz").file_size
        assert mongo["sha256"] == sha256(archive.read("mongo.archive.gz")).hexdigest()
    assert not expired.exists()
    assert unrelated.exists()
    assert backup_db.archives(tmp_path) == [item]


def test_backup_failure_and_upload_retry(tmp_path, monkeypatch):
    from unittest.mock import Mock

    build = Mock(side_effect=ValueError("missing receipt"))
    monkeypatch.setattr(backup_db, "build_archive", build)
    config = {"BACKUP_S3_BUCKET": "offsite"}
    with pytest.raises(ValueError):
        backup_db.create_backup(tmp_path, config=config)
    assert backup_db.archives(tmp_path) == []
    state, = tmp_path.glob("*.json")
    assert json.loads(state.read_text())["status"] == "failed"
    build.side_effect = lambda path, *_: path.write_bytes(b"archive")
    upload = Mock(side_effect=[OSError(), True])
    monkeypatch.setattr(backup_db, "upload_offsite", upload)
    item = backup_db.create_backup(tmp_path, config=config)
    assert item["offsite"] == "pending"
    assert backup_db.create_backup(tmp_path, daily=True, config=config) is None
    assert backup_db.read_state(tmp_path / item["filename"])["offsite"] == "uploaded"
    assert build.call_count == 2


def test_restore_verification_rejects_changed_bytes(tmp_path):
    from hashlib import sha256

    from scripts.restore_db import verify_archive

    archive = tmp_path / "backup.zip"
    manifest = {"version": 1, "stores": ["mysql", "s3"], "files": [
        {"file": "mysql.sql", "store": "mysql", "size": 4, "sha256": sha256(b"good").hexdigest()},
    ]}
    with ZipFile(archive, "w") as output:
        output.writestr("backup_manifest.json", json.dumps(manifest))
        output.writestr("mysql.sql", b"evil")
    with pytest.raises(ValueError, match="hash or size"):
        verify_archive(archive, tmp_path)


def test_system_owner_required(client, monkeypatch):
    from app.core.config import settings

    _, owner = account(client, settings().owner_username)
    _, other = account(client, "backup-other")
    item = {"filename": "test.zip", "timestamp": "2026-01-01T02:00:00+07:00", "size": 42}
    monkeypatch.setattr(routes_monthly.backup_db, "archives", lambda *args: [] if args else [item])
    url = "/api/v1/system/backups"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=other).status_code == 403
    assert client.post(url + "/run", headers=other).status_code == 403
    assert client.get(url, headers=owner).json() == [item]
    response = client.post(url + "/run", headers=owner)
    assert response.status_code == 410
