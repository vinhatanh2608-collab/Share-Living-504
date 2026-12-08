import argparse
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
from itertools import chain
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from dotenv import dotenv_values
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[1]
BACKUPS = Path(os.environ.get("BACKUP_DIRECTORY", BACKEND / "backups"))
LEGACY_BACKUPS = BACKEND.parent / "backups"
LOCAL = timezone(timedelta(hours=7))
ARCHIVE = re.compile(r"shared_living_(\d{8}_\d{6})\.zip")
logger = logging.getLogger(__name__)


def archives(directory=BACKUPS):
    result = []
    for path in sorted(directory.glob("shared_living_*.zip"), reverse=True):
        match = ARCHIVE.fullmatch(path.name)
        if match and path.is_file() and not path.is_symlink():
            try:
                stamp = datetime.strptime(match[1], "%Y%m%d_%H%M%S").replace(tzinfo=LOCAL)
                result.append({"filename": path.name, "timestamp": stamp.isoformat(), "size": path.stat().st_size})
            except (ValueError, FileNotFoundError):
                continue
    return result


def read_state(path):
    try:
        return json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
    except FileNotFoundError:
        return {}


def write_state(path, state):
    target = path.with_suffix(".json")
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf8")
    temporary.replace(target)


def retained(items, daily, weekly):
    days, weeks = set(), set()
    for item in items:
        day = datetime.fromisoformat(item["timestamp"]).date()
        week = day.isocalendar()[:2]
        if len(days) < daily and day not in days:
            days.add(day)
            yield item["filename"]
        elif len(weeks) < weekly and week not in weeks and day not in days:
            weeks.add(week)
            yield item["filename"]


def retention(config):
    daily = int(config.get("BACKUP_KEEP_DAILY") or config.get("BACKUP_KEEP_COUNT") or 14)
    weekly = int(config.get("BACKUP_KEEP_WEEKLY") or 4)
    if daily < 1 or weekly < 0:
        raise ValueError("Invalid backup retention counts")
    return daily, weekly


def prune(directory, daily, weekly):
    items = [item for item in archives(directory)
             if read_state(directory / item["filename"]).get("status") == "complete"]
    keep = set(retained(items, daily, weekly))
    for item in items:
        path = directory / item["filename"]
        if path.name not in keep and read_state(path).get("offsite") != "pending":
            path.unlink()
            path.with_suffix(".json").unlink(missing_ok=True)


@contextmanager
def backup_lock(directory):
    # OS releases the lock on process exit, including after a crash.
    with (directory / ".backup.lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def run_command(args, target, env=None):
    with target.open("wb") as output:
        subprocess.run(args, cwd=BACKEND, env=env, stdout=output, stderr=subprocess.DEVNULL,
                       check=True, timeout=300)


def mysql_command(tool, config, options=()):
    url = make_url(config.get("BACKUP_MYSQL_URL") or config.get("DATABASE_URL") or config["MYSQL_URL"])
    if not url.database or not url.username:
        raise ValueError("Missing MySQL database or user")
    return ([tool, *options, "--protocol=TCP", "--host", url.host or "127.0.0.1",
             "--port", str(url.port or 3306), "--user", url.username, "--", url.database],
            {**os.environ, "MYSQL_PWD": url.password or ""})


def mysql_dump(target, config):
    options = ["--single-transaction", "--triggers", "--quick", "--no-tablespaces",
               "--set-gtid-purged=OFF", "--column-statistics=0"]
    if config.get("BACKUP_MYSQL_ROUTINES", "true") == "true":
        options.append("--routines")
    args, env = mysql_command("mysqldump", config, options)
    run_command(args, target, env)


def mongo_command(tool, config, scratch):
    uri = config.get("BACKUP_MONGO_URL") or config["MONGO_URL"]
    if not uri:
        raise ValueError("Missing MongoDB URL")
    path = Path(scratch) / "mongo-config.yml"
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump({"uri": uri}, stream)
    return [tool, "--config", str(path), "--archive"]


def receipt_refs(config, scratch):
    output = scratch / "refs.tsv"
    args, env = mysql_command("mysql", config, (
        "--batch", "--skip-column-names", "--execute",
        "SELECT HEX(object_key) FROM group_payment_proofs UNION SELECT HEX(object_key) FROM proofs"))
    run_command(args, output, env)
    return [bytes.fromhex(line).decode("utf8") for line in output.read_text(encoding="ascii").splitlines()]


def receipt_client(config):
    import boto3
    from botocore.config import Config

    return boto3.client("s3", endpoint_url=config.get("S3_ENDPOINT"),
                        aws_access_key_id=config.get("S3_ACCESS_KEY") or None,
                        aws_secret_access_key=config.get("S3_SECRET_KEY") or None,
                        region_name=config.get("S3_REGION") or "us-east-1",
                        config=Config(connect_timeout=4, read_timeout=30))


def fingerprint(path):
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"size": path.stat().st_size, "sha256": digest.hexdigest()}


def capture_receipts(config, scratch):
    bucket = config["S3_BUCKET"]
    if not bucket:
        raise ValueError("Missing receipt bucket")
    client = receipt_client(config)
    client.head_bucket(Bucket=bucket)
    for index, key in enumerate(sorted(set(receipt_refs(config, scratch)))):
        target = scratch / f"receipt-{index}"
        response = client.get_object(Bucket=bucket, Key=key)
        with response["Body"] as body, target.open("wb") as output:
            shutil.copyfileobj(body, output)
        if target.stat().st_size != response["ContentLength"]:
            raise ValueError("Incomplete receipt download")
        yield target, {"store": "s3", "key": key, "content_type": response.get("ContentType", "application/octet-stream")}


def upload_offsite(path, config, *, client=None):
    bucket = config.get("BACKUP_S3_BUCKET")
    if not bucket:
        return False
    if client is None:
        import boto3
        from botocore.config import Config

        client = boto3.client("s3", endpoint_url=config.get("BACKUP_S3_ENDPOINT") or config.get("S3_ENDPOINT"),
            aws_access_key_id=config.get("BACKUP_S3_ACCESS_KEY") or config.get("S3_ACCESS_KEY"),
            aws_secret_access_key=config.get("BACKUP_S3_SECRET_KEY") or config.get("S3_SECRET_KEY"),
            region_name=config.get("S3_REGION") or "us-east-1",
            config=Config(connect_timeout=4, read_timeout=15, retries={"total_max_attempts": 2}))
    prefix = (config.get("BACKUP_S3_PREFIX") or "backups").strip("/") + "/"
    counts = retention(config)
    client.upload_file(str(path), bucket, prefix + path.name, ExtraArgs={"ServerSideEncryption": "AES256"})
    items = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix + "shared_living_"):
        for obj in page.get("Contents", []):
            name = obj["Key"][len(prefix):]
            match = ARCHIVE.fullmatch(name)
            if match:
                stamp = datetime.strptime(match[1], "%Y%m%d_%H%M%S").replace(tzinfo=LOCAL)
                items.append({"filename": name, "timestamp": stamp.isoformat()})
    items.sort(key=lambda row: row["filename"], reverse=True)
    keep = set(retained(items, *counts))
    for item in items:
        if item["filename"] not in keep:
            client.delete_object(Bucket=bucket, Key=prefix + item["filename"])
    return True


def retry_pending(directory, config):
    if not config.get("BACKUP_S3_BUCKET"):
        return
    for item in archives(directory):
        path = directory / item["filename"]
        state = read_state(path)
        if state.get("status") != "complete" or state.get("offsite") not in {"pending", "disabled"}:
            continue
        try:
            upload_offsite(path, config)
        except Exception as exc:
            logger.warning("Off-site backup pending (%s)", type(exc).__name__)
            state["offsite"] = "pending"
        else:
            state["offsite"] = "uploaded"
        write_state(path, state)


def build_archive(path, config, stamp):
    with TemporaryDirectory(dir=path.parent) as scratch:
        tmp = Path(scratch)
        mysql = tmp / "mysql.sql"
        mysql_dump(mysql, config)
        if not mysql.stat().st_size:
            raise ValueError("Empty MySQL dump")
        files = [(mysql, {"store": "mysql"})]
        if config.get("BACKUP_MONGO_URL") or config.get("MONGO_URL"):
            mongo = tmp / "mongo.archive.gz"
            run_command(mongo_command("mongodump", config, tmp) +
                        ["--gzip", "--db", config.get("MONGO_DATABASE") or "dorm"], mongo)
            with gzip.open(mongo, "rb") as stream:
                if not stream.read(1):
                    raise ValueError("Empty MongoDB dump")
            files.append((mongo, {"store": "mongo", "database": config.get("MONGO_DATABASE") or "dorm"}))
        manifest = {"version": 1, "timestamp": stamp.isoformat(),
                    "stores": [entry["store"] for _, entry in files] + ["s3"], "files": []}
        with ZipFile(tmp / path.name, "w", ZIP_DEFLATED) as archive:
            for file, entry in chain(files, capture_receipts(config, tmp)):
                manifest["files"].append({**entry, "file": file.name, **fingerprint(file)})
                archive.write(file, file.name)
                if entry["store"] == "s3":
                    file.unlink()
            archive.writestr("backup_manifest.json", json.dumps(manifest, indent=2))
        with ZipFile(tmp / path.name) as archive:
            if archive.testzip() is not None:
                raise ValueError("ZIP integrity check failed")
        (tmp / path.name).replace(path)


def create_backup(directory=BACKUPS, *, daily=False, config=None):
    if config is None:
        config = {**dotenv_values(BACKEND / ".env"), **os.environ}
    daily_keep, weekly_keep = retention(config)
    directory.mkdir(parents=True, exist_ok=True)
    with backup_lock(directory):
        retry_pending(directory, config)
        now = datetime.now(LOCAL)
        if daily and (now.hour < 2 or any(
            datetime.fromisoformat(row["timestamp"]).date() == now.date()
            and read_state(directory / row["filename"]).get("status") == "complete"
            for row in archives(directory)
        )):
            return None
        stamp = now.replace(microsecond=0)
        path = directory / stamp.strftime("shared_living_%Y%m%d_%H%M%S.zip")
        while path.exists() or path.with_suffix(".json").exists():
            stamp += timedelta(seconds=1)
            path = directory / stamp.strftime("shared_living_%Y%m%d_%H%M%S.zip")
        state = {"timestamp": stamp.isoformat(), "status": "running"}
        write_state(path, state)
        try:
            build_archive(path, config, stamp)
        except Exception as exc:
            write_state(path, {**state, "status": "failed", "exc": type(exc).__name__})
            raise
        write_state(path, {**state, "status": "complete",
                           "offsite": "pending" if config.get("BACKUP_S3_BUCKET") else "disabled"})
        retry_pending(directory, config)
        prune(directory, daily_keep, weekly_keep)
        return {"filename": path.name, "timestamp": stamp.isoformat(), "size": path.stat().st_size,
                **({"offsite": read_state(path)["offsite"]} if config.get("BACKUP_S3_BUCKET") else {})}


def backup_forever():
    while True:
        try:
            result = create_backup(daily=True)
            if result:
                logger.info("Backup created: %s", result["filename"])
        except Exception as exc:
            logger.warning("Daily database backup failed (%s)", type(exc).__name__)
        time.sleep(300)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--daily", action="store_true")
    mode.add_argument("--manual", action="store_true", help="Create one backup immediately")
    mode.add_argument("--schedule", action="store_true")
    mode.add_argument("--restore", type=Path)
    parser.add_argument("--confirm-replace", action="store_true")
    args = parser.parse_args()
    try:
        os.umask(0o077)
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        if args.schedule:
            backup_forever()
        elif args.restore:
            from scripts.restore_db import restore_backup

            if not args.confirm_replace:
                parser.error("Restore replaces existing data. Stop the API and pass --confirm-replace.")
            BACKUPS.mkdir(parents=True, exist_ok=True)
            with backup_lock(BACKUPS):
                restore_backup(args.restore.resolve())
            print("Database restore finished.")
        else:
            print(json.dumps(create_backup(daily=args.daily)))
    except Exception as exc:
        raise SystemExit(f"Database backup operation failed ({type(exc).__name__}).") from None


if __name__ == "__main__":
    main()
