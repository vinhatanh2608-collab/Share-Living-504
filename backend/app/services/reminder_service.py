"""Deliver short reminders through approved channels without sending financial details."""
import asyncio
import logging
import re
from datetime import datetime, timedelta
from functools import partial

import httpx
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from ..models.living import DebtSplit, GroupExpense, GroupMember, MonthlyReminder, ReminderDispatch
from ..models.mysql_models import User, now
from .debt_simplifier import BALANCE_CHUNK, simplify_groups
from .email_service import send_email
from .monthly_reminders import LOCAL, run_due

logger = logging.getLogger(__name__)
MESSAGE = "Bạn có khoản cần xem lại. Hãy mở Shared Living và vào Công nợ & VietQR để kiểm tra."


async def claim(resources, key):
    try:
        async with resources.sql.begin() as sql:
            sql.add(ReminderDispatch(key=key))
        return True
    except IntegrityError:
        return False


async def telegram(http, cfg, chat_id, *, group_id=None, user_id=None):
    token = cfg.telegram_bot_token.get_secret_value() if cfg.telegram_bot_token else ""
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"-?[0-9]{1,20}", chat_id or ""):
        log_failure("telegram", group_id, user_id, "invalid_configuration")
        return False
    try:
        response = await http.post(f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": MESSAGE})
        response.raise_for_status()
        result = response.json()
        if isinstance(result, dict) and result.get("ok") is True:
            return True
        log_failure("telegram", group_id, user_id, "delivery_rejected")
    except (httpx.HTTPError, ValueError) as exc:
        log_failure("telegram", group_id, user_id, type(exc).__name__)
    return False


def log_failure(job, group_id, user_id, exc):
    logger.warning("Reminder job failed", extra=dict(job=job, group_id=group_id, user_id=user_id, exc=exc))


async def send_once(resources, key, deliver, *, job, group_id, user_id):
    if not await claim(resources, key):
        return False
    try:
        if await deliver():
            return True
        if job != "telegram":
            log_failure(job, group_id, user_id, "delivery_returned_false")
    except Exception as exc:
        log_failure(job, group_id, user_id, type(exc).__name__)
    async with resources.sql.begin() as sql:
        await sql.execute(delete(ReminderDispatch).where(ReminderDispatch.key == key))
    return False


async def dispatch(resources, manager, cfg, http, *, catch_up=False):
    local = datetime.now(LOCAL)
    previous = local.replace(day=1, hour=23, minute=59) - timedelta(days=1)
    if catch_up and local.day == 1:
        await run_due(resources, manager, previous)
    async with resources.sql() as sql:
        overdue = (await sql.execute(select(GroupExpense.group_id, User).join(
            DebtSplit, DebtSplit.expense_id == GroupExpense.id).join(User, User.id == DebtSplit.debtor_id)
            .join(GroupMember, (GroupMember.group_id == GroupExpense.group_id) & (GroupMember.user_id == User.id))
            .where(DebtSplit.status == "UNPAID", GroupExpense.created_at <= now() - timedelta(days=3),
                   User.active.is_(True), GroupMember.status == "APPROVED").distinct())).all()
        records = ()
        if cfg.smtp_host or cfg.telegram_bot_token:
            records = await sql.scalars(select(MonthlyReminder).where(MonthlyReminder.period.in_(
                (local.strftime("%Y-%m"), previous.strftime("%Y-%m")))))
        recipients = {(record.group_id, edge["debtor_id"], record.period) for record in records
                      for edge in record.transfers}
        people = {}
        approved = set()
        if recipients:
            people = {row.id: row for row in await sql.scalars(select(User).where(
                User.id.in_({uid for _, uid, _ in recipients}), User.active.is_(True)))}
        if people:
            approved = set(await sql.execute(select(GroupMember.group_id, GroupMember.user_id).where(
                GroupMember.status == "APPROVED", GroupMember.user_id.in_(people),
                GroupMember.group_id.in_({gid for gid, _, _ in recipients}))))
        monthly = [(gid, uid, period) for gid, uid, period in sorted(recipients) if (gid, uid) in approved]
        actual_debtors = {}
        group_ids = sorted({gid for gid, _ in overdue} | {gid for gid, _, _ in monthly})
        for start in range(0, len(group_ids), BALANCE_CHUNK):
            balances = await simplify_groups(sql, group_ids[start:start + BALANCE_CHUNK])
            actual_debtors.update({gid: {edge["debtor_id"] for edge in result["transfers"]}
                                   for gid, result in balances.items()})

        deliveries = [(f"monthly:{gid}:{uid}:{period}", gid, people[uid], False) for gid, uid, period in monthly
                      if uid in actual_debtors[gid]]
        deliveries += [(f"overdue:{gid}:{user.id}:{local.date()}", gid, user, True) for gid, user in overdue
                       if user.id in actual_debtors[gid]]
        keys = [key + suffix for key, _, _, _ in deliveries for suffix in ("", ":app", ":email", ":telegram")]
        dispatched = set()
        for start in range(0, len(keys), 400):
            dispatched.update(await sql.scalars(select(ReminderDispatch.key).where(
                ReminderDispatch.key.in_(keys[start:start + 400]))))

    sent = 0
    for key, gid, user, overdue_notice in deliveries:
        if key in dispatched:
            continue
        notified = False
        if overdue_notice and key + ":app" not in dispatched and await claim(resources, key + ":app"):
            manager.publish({"type": "group_debt_reminder", "group_id": gid}, [user.id])
            notified = True
        if cfg.smtp_host and user.email_verified and user.email and key + ":email" not in dispatched:
            email = partial(send_email, cfg, user.email, "Nhắc kiểm tra công nợ Shared Living", MESSAGE)
            notified = await send_once(resources, key + ":email", email,
                                       job="email", group_id=gid, user_id=user.id) or notified
        if cfg.telegram_bot_token and user.telegram_chat_id and key + ":telegram" not in dispatched:
            notify = partial(telegram, http, cfg, user.telegram_chat_id, group_id=gid, user_id=user.id)
            notified = await send_once(resources, key + ":telegram", notify,
                                       job="telegram", group_id=gid, user_id=user.id) or notified
        sent += int(notified)
    return sent


async def run_forever(resources, manager, cfg, http):
    while True:
        try:
            await dispatch(resources, manager, cfg, http, catch_up=True)
        except Exception as exc:
            log_failure("dispatch", None, None, type(exc).__name__)
        await asyncio.sleep(900)
