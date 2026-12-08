import json
import os
import subprocess

import pytest
from pymongo import MongoClient
from sqlalchemy.engine import make_url

from scripts.backup_db import create_backup, mysql_command, receipt_client
from scripts.restore_db import restore_backup


@pytest.mark.skipif(not os.getenv("BACKUP_DRILL_CONFIG"), reason="requires scratch MySQL, MongoDB and LocalStack")
def test_restore_drill(tmp_path):
    config = json.loads(os.environ["BACKUP_DRILL_CONFIG"])
    source, target = config["source"], config["target"]
    for key in ("BACKUP_MYSQL_URL", "BACKUP_MONGO_URL", "MONGO_DATABASE", "S3_BUCKET", "S3_ENDPOINT"):
        assert source[key] and target[key]
    for cfg in (source, target):
        assert make_url(cfg["BACKUP_MYSQL_URL"]).database.startswith("backup_drill_")
        assert cfg["MONGO_DATABASE"].startswith("backup_drill_")
        assert cfg["S3_BUCKET"].startswith("backup-drill-")
        assert not cfg.get("BACKUP_S3_BUCKET")
    assert make_url(source["BACKUP_MYSQL_URL"]).database != make_url(target["BACKUP_MYSQL_URL"]).database
    assert source["MONGO_DATABASE"] != target["MONGO_DATABASE"]
    assert source["S3_BUCKET"] != target["S3_BUCKET"]

    def sql(cfg, query):
        args, env = mysql_command("mysql", cfg, ("--batch", "--skip-column-names", "--execute", query))
        return subprocess.check_output(args, env=env, stderr=subprocess.DEVNULL, timeout=30).decode().splitlines()

    key = "receipts/1/drill.png"
    source_s3, target_s3 = receipt_client(source), receipt_client(target)
    with MongoClient(source["BACKUP_MONGO_URL"], serverSelectionTimeoutMS=5000) as src, \
            MongoClient(target["BACKUP_MONGO_URL"], serverSelectionTimeoutMS=5000) as dst:
        for cfg, mongo, s3 in ((source, src, source_s3), (target, dst, target_s3)):
            assert not sql(cfg, "SHOW TABLES")
            assert not mongo[cfg["MONGO_DATABASE"]].list_collection_names()
            assert not s3.list_objects_v2(Bucket=cfg["S3_BUCKET"]).get("Contents")
        sql(source, "CREATE TABLE proofs (object_key VARCHAR(255));"
                    "CREATE TABLE group_payment_proofs (object_key VARCHAR(255));"
                    "INSERT INTO group_payment_proofs VALUES ('receipts/1/drill.png');"
                    "CREATE TABLE drill_rows (id INT PRIMARY KEY); INSERT INTO drill_rows VALUES (1), (2)")
        src[source["MONGO_DATABASE"]].group_messages.insert_many([{"n": 1}, {"n": 2}])
        source_s3.put_object(Bucket=source["S3_BUCKET"], Key=key, Body=b"drill receipt", ContentType="image/png")
        archive = create_backup(tmp_path, config=source)
        restore_backup(tmp_path / archive["filename"], config=target)
        assert sql(target, "SELECT COUNT(*) FROM drill_rows") == ["2"]
        assert sql(target, "SELECT COUNT(*) FROM group_payment_proofs") == ["1"]
        assert dst[target["MONGO_DATABASE"]].group_messages.count_documents({}) == 2
        restored_key, = sql(target, "SELECT object_key FROM group_payment_proofs")
        with target_s3.get_object(Bucket=target["S3_BUCKET"], Key=restored_key)["Body"] as body:
            assert body.read() == b"drill receipt"
