import argparse
import asyncio
import os

from dotenv import dotenv_values

from app.core.config import Settings
from app.services.integration_checks import VerificationError, r2_check, smtp_check, telegram_check
from scripts.backup_db import BACKEND


async def run(args):
    config = {**dotenv_values(BACKEND / ".env"), **os.environ}
    targets = [(args.smtp or config.get("VERIFY_SMTP_TO"), "SMTP", smtp_check),
               (args.telegram or config.get("VERIFY_TELEGRAM_CHAT_ID"), "Telegram", telegram_check)]
    failed = False
    for selected, (target, label, check) in zip((args.smtp, args.telegram), targets):
        if not (selected or args.all):
            continue
        try:
            if not target:
                raise VerificationError("Provide a destination flag or set VERIFY_SMTP_TO / VERIFY_TELEGRAM_CHAT_ID.")
            cfg = Settings(_env_file=BACKEND / ".env")
            await check(cfg, target, **({"identify": True} if label == "Telegram" else {}))
            print(f"PASS {label}")
        except VerificationError as exc:
            print(f"FAIL {label}: {exc}")
            failed = True
        except Exception:
            print(f"FAIL {label}: Check backend/.env and service configuration.")
            failed = True
    if args.r2 or args.all:
        try:
            await asyncio.to_thread(r2_check, config)
            print("PASS R2: write, read metadata, and delete")
        except VerificationError as exc:
            print(f"FAIL R2: {exc}")
            failed = True
        except Exception:
            print("FAIL R2: Check endpoint, bucket, credentials and write/read/delete permissions.")
            failed = True
    return int(failed)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Send live test notifications and verify R2.")
    parser.add_argument("--smtp", metavar="EMAIL")
    parser.add_argument("--telegram", metavar="CHAT_ID")
    parser.add_argument("--r2", action="store_true")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    if not any((args.smtp, args.telegram, args.r2, args.all)):
        parser.error("Select --smtp, --telegram, --r2, or --all.")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
