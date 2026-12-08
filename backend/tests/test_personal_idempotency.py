from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.living import PersonalExpenseRequest
from app.services import personal_idempotency
from test_living import account, client


PATH = "/api/v1/personal-expenses"
PAYLOAD = {"type": "EXPENSE", "category": "FOOD", "amount": 123, "spent_at": "2026-01-01"}


def test_personal_replay_and_payload_conflict(client):
    _, auth = account(client, "personal-replay")
    headers = {**auth, "Idempotency-Key": str(uuid4())}
    first = client.post(PATH, headers=headers, json=PAYLOAD)
    assert first.status_code == 201
    item = first.json()
    client.delete(f"{PATH}/{item['id']}", headers=auth).raise_for_status()
    replay = client.post(PATH, headers=headers, json=PAYLOAD)
    assert (replay.status_code, replay.json()) == (201, item)
    assert client.post(PATH, headers=headers, json={**PAYLOAD, "amount": 124}).status_code == 409
    assert client.get(PATH, headers=auth).json() == []


@pytest.mark.parametrize("client", ["file"], indirect=True)
def test_concurrent_personal_replay(client):
    _, auth = account(client, "personal-concurrent")
    headers = {**auth, "Idempotency-Key": str(uuid4())}
    barrier = Barrier(2)

    def submit():
        barrier.wait(timeout=5)
        return client.post(PATH, headers=headers, json=PAYLOAD)

    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(lambda _: submit(), range(2)))
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert client.get(PATH, headers=auth).json() == [first.json()]


def test_expired_key_is_purged_and_reusable(client, monkeypatch):
    _, auth = account(client, "personal-expiry")
    headers = {**auth, "Idempotency-Key": str(uuid4())}
    stamp = personal_idempotency.now()
    monkeypatch.setattr(personal_idempotency, "now", lambda: stamp)
    first = client.post(PATH, headers=headers, json=PAYLOAD)
    assert first.status_code == 201
    monkeypatch.setattr(personal_idempotency, "now", lambda: stamp + timedelta(hours=24))
    resources = client.app.state.resources
    client.portal.call(personal_idempotency.purge_expired, resources)

    async def count_keys():
        async with resources.sql() as sql:
            return list(await sql.scalars(select(PersonalExpenseRequest)))

    assert client.portal.call(count_keys) == []
    second = client.post(PATH, headers=headers, json={**PAYLOAD, "amount": 124})
    assert second.status_code == 201
    assert second.json()["id"] != first.json()["id"]
