import asyncio
from datetime import timedelta
from hashlib import sha256
import logging

from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from ..models.living import PersonalExpenseRequest
from ..models.mysql_models import now

logger = logging.getLogger(__name__)
TTL = timedelta(hours=24)


async def reserve(sql, user_id, key, data):
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    values = dict(user_id=user_id, key=str(key), request_hash=digest, expires_at=now() + TTL)
    if sql.bind.dialect.name == "sqlite":
        query = sqlite_insert(PersonalExpenseRequest).values(**values).on_conflict_do_nothing()
    else:
        insert = mysql_insert(PersonalExpenseRequest).values(**values)
        query = insert.on_duplicate_key_update(request_hash=PersonalExpenseRequest.request_hash)
    # The unique-key insert serializes competing requests before they can create an expense.
    await sql.execute(query)
    record = await sql.get(PersonalExpenseRequest, (user_id, str(key)), with_for_update=True)
    stamp = now()
    if record.expires_at <= stamp:
        record.request_hash = digest
        record.result_id = None
        record.expires_at = stamp + TTL
    elif record.request_hash != digest:
        raise HTTPException(409, "Idempotency key already used with a different expense")
    return record


async def purge_expired(resources):
    async with resources.sql.begin() as sql:
        await sql.execute(delete(PersonalExpenseRequest).where(PersonalExpenseRequest.expires_at <= now()))


async def cleanup_forever(resources):
    while True:
        try:
            await purge_expired(resources)
        except SQLAlchemyError as exc:
            logger.warning("Personal idempotency cleanup failed (%s)", type(exc).__name__)
        await asyncio.sleep(900)
