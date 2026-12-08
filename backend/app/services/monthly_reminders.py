import asyncio
import calendar
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from pymongo.errors import PyMongoError
from pymongo import ReplaceOne
from sqlalchemy import insert, or_, select
from sqlalchemy.exc import SQLAlchemyError

from ..models.living import GroupMember, LivingGroup, MonthlyReminder
from ..models.mysql_models import now
from .debt_simplifier import BALANCE_CHUNK, simplify_group, simplify_groups

# Vietnam observes UTC+07:00 year-round.
LOCAL = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")
logger = logging.getLogger(__name__)


async def queue_month(sql, group, at, *, manual=False):
    local = at.astimezone(LOCAL)
    period = local.strftime("%Y-%m")
    if not manual and (not group.auto_monthly_reminder or local.hour < group.reminder_hour
                       or local.day != calendar.monthrange(local.year, local.month)[1]
                       or group.last_reminded_period == period):
        return {"status": "skipped", "period": period}
    balances = await simplify_group(sql, group.id)
    record = await sql.get(MonthlyReminder, (group.id, period), with_for_update=True)
    return queue_balances(sql, group, period, balances, record)


def queue_balances(sql, group, period, balances, record, *, inserts=None):
    names = {member["user_id"]: member["name"] for member in balances["member_breakdown"]}
    transfers = [{"debtor_id": edge["debtor_id"], "creditor_id": edge["creditor_id"],
                  "debtor_name": names[edge["debtor_id"]], "creditor_name": names[edge["creditor_id"]],
                  "amount": edge["amount"]} for edge in balances["transfers"]]
    if not transfers:
        return {"status": "empty", "period": period}
    stamp = now()
    if record is None and inserts is not None:
        inserts.append(dict(group_id=group.id, period=period, sender_id=group.owner_id,
                            transfers=transfers, created_at=stamp, next_attempt=stamp, delivered=False))
        group.last_reminded_period = period
        return {"status": "sent", "period": period}
    if record is None:
        record = MonthlyReminder(group_id=group.id, period=period, sender_id=group.owner_id)
        sql.add(record)
    record.transfers = transfers
    record.created_at = record.next_attempt = stamp
    record.delivered = False
    group.last_reminded_period = period
    return {"status": "sent", "period": period}


async def project_monthly(resources, manager, key=None):
    return bool(await project_batch(resources, manager, key=key, limit=1))


async def project_batch(resources, manager, *, key=None, group_ids=None, period=None, limit=BALANCE_CHUNK):
    async with resources.sql.begin() as sql:
        query = select(MonthlyReminder).where(MonthlyReminder.delivered.is_(False),
                                               MonthlyReminder.next_attempt <= now())
        if key:
            query = query.where(MonthlyReminder.group_id == key[0], MonthlyReminder.period == key[1])
        if group_ids is not None:
            query = query.where(MonthlyReminder.group_id.in_(group_ids), MonthlyReminder.period == period)
        records = list(await sql.scalars(query.order_by(MonthlyReminder.next_attempt, MonthlyReminder.group_id)
                                         .limit(limit).with_for_update()))
        if not records:
            return 0
        rows = [monthly_message(record) for record in records]
        recipients = defaultdict(set)
        for gid, uid in await sql.execute(select(GroupMember.group_id, GroupMember.user_id).where(
                GroupMember.group_id.in_({record.group_id for record in records}), GroupMember.status == "APPROVED")):
            recipients[gid].add(uid)
        try:
            await resources.mongo.group_messages.bulk_write(
                [ReplaceOne({"_id": row["_id"]}, row, upsert=True) for row in rows], ordered=False)
        except PyMongoError as exc:
            for record in records:
                logger.warning("Monthly reminder projection delayed", extra={
                    "job": "monthly_projection", "group_id": record.group_id,
                    "user_id": record.sender_id, "exc": type(exc).__name__})
                record.next_attempt = now() + timedelta(seconds=10)
            return 0
        for record in records:
            record.delivered = True
    for row in rows:
        row["id"] = row.pop("_id")
        row["created_at"] = row["created_at"].replace(tzinfo=timezone.utc).isoformat()
        manager.publish({"type": "group_chat", "group_id": row["group_id"], "message": row}, recipients[row["group_id"]])
    return len(rows)


def monthly_message(record):
    year, month = record.period.split("-")
    return {"_id": f"monthly:{record.group_id}:{record.period}", "kind": "MONTHLY_REMINDER",
               "group_id": record.group_id, "sender_id": record.sender_id, "period": record.period,
               "title": f"Tổng kết & Nhắc nợ cuối tháng {month}/{year}", "created_at": record.created_at,
               "transfers": record.transfers, "total_amount": sum(edge["amount"] for edge in record.transfers)}


async def run_due(resources, manager, at=None):
    local = (at or datetime.now(LOCAL)).astimezone(LOCAL)
    if local.day != calendar.monthrange(local.year, local.month)[1]:
        return 0
    period = local.strftime("%Y-%m")
    sent = 0
    after = 0
    while True:
        async with resources.sql.begin() as sql:
            groups = list(await sql.scalars(select(LivingGroup).where(
                LivingGroup.id > after, LivingGroup.auto_monthly_reminder.is_(True),
                LivingGroup.reminder_hour <= local.hour, or_(LivingGroup.last_reminded_period.is_(None),
                    LivingGroup.last_reminded_period != period)).order_by(LivingGroup.id)
                .limit(BALANCE_CHUNK).with_for_update()))
            if not groups:
                break
            ids = [group.id for group in groups]
            after = ids[-1]
            balances = await simplify_groups(sql, ids)
            records = {record.group_id: record for record in await sql.scalars(select(MonthlyReminder).where(
                MonthlyReminder.group_id.in_(ids), MonthlyReminder.period == period).with_for_update())}
            inserts = []
            queued = [group.id for group in groups if queue_balances(
                sql, group, period, balances[group.id], records.get(group.id), inserts=inserts)["status"] == "sent"]
            if inserts:
                await sql.execute(insert(MonthlyReminder), inserts)
        if queued:
            await project_batch(resources, manager, group_ids=queued, period=period)
            sent += len(queued)
    return sent


async def monthly_forever(resources, manager):
    while True:
        try:
            await run_due(resources, manager)
        except (SQLAlchemyError, PyMongoError) as exc:
            logger.warning("Monthly reminder scan delayed", extra={
                "job": "monthly_scan", "group_id": None, "user_id": None, "exc": type(exc).__name__})
        await asyncio.sleep(15 * 60)
