import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from dotenv import dotenv_values

from scripts.backup_db import BACKEND, BACKUPS, backup_lock, fingerprint, mongo_command, mysql_command, receipt_client, receipt_refs


def verify_archive(path, scratch):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("backup_manifest.json"))
        entries = manifest["files"]
        names = [entry["file"] for entry in entries] + ["backup_manifest.json"]
        if manifest.get("version") != 1 or len(set(names)) != len(names) or sorted(names) != sorted(archive.namelist()):
            raise ValueError("Unexpected backup entries")
        stores = {"mysql", "s3"}
        receipts = set()
        for entry in entries:
            name, store = entry["file"], entry["store"]
            if store == "mongo" and name == "mongo.archive.gz":
                stores.add(store)
            elif store == "s3" and re.fullmatch(r"receipt-[0-9]+", name):
                if not entry["key"] or entry["key"] in receipts:
                    raise ValueError("Invalid receipt key")
                receipts.add(entry["key"])
            elif store != "mysql" or name != "mysql.sql":
                raise ValueError("Unexpected store or filename")
            target = scratch / name
            with archive.open(name) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            if fingerprint(target) != {key: entry[key] for key in ("size", "sha256")}:
                raise ValueError("Backup hash or size mismatch")
        if set(manifest["stores"]) != stores or "mysql.sql" not in names:
            raise ValueError("Missing required backup store")
        return entries


def restore_backup(path, *, config=None):
    if config is None:
        config = {**dotenv_values(BACKEND / ".env"), **os.environ}
    with TemporaryDirectory() as directory:
        scratch = Path(directory)
        entries = verify_archive(path, scratch)
        mysql, env = mysql_command("mysql", config)
        mongo = next((entry for entry in entries if entry["store"] == "mongo"), None)
        if mongo:
            mongo_args = mongo_command("mongorestore", config, scratch)
        client = receipt_client(config)
        bucket = config["S3_BUCKET"]
        client.head_bucket(Bucket=bucket)
        for entry in entries:
            if entry["store"] == "s3":
                client.upload_file(str(scratch / entry["file"]), bucket, entry["key"],
                                   ExtraArgs={"ContentType": entry["content_type"]})
        with (scratch / "mysql.sql").open("rb") as stream:
            subprocess.run(mysql, env=env, stdin=stream, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=600)
        if mongo:
            source = mongo["database"]
            destination = config.get("MONGO_DATABASE") or "dorm"
            args = mongo_args + ["--gzip", "--drop", "--stopOnError", "--nsInclude", f"{source}.*",
                                 "--nsFrom", f"{source}.*", "--nsTo", f"{destination}.*"]
            with (scratch / mongo["file"]).open("rb") as stream:
                subprocess.run(args, stdin=stream, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=True, timeout=600)
        restored_keys = {entry["key"] for entry in entries if entry["store"] == "s3"}
        for key in receipt_refs(config, scratch):
            if key not in restored_keys:
                raise ValueError("Restored receipt reference is missing from the archive")
            client.head_object(Bucket=bucket, Key=key)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--confirm-replace", action="store_true", required=True)
    args = parser.parse_args()
    try:
        BACKUPS.mkdir(parents=True, exist_ok=True)
        with backup_lock(BACKUPS):
            restore_backup(args.archive)
    except Exception as exc:
        raise SystemExit(f"Database restore failed ({type(exc).__name__}).") from None
    print("Database restore finished.")


if __name__ == "__main__":
    main()
