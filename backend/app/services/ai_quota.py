from datetime import datetime, timedelta, timezone
from threading import Lock

from fastapi import HTTPException

LOCAL = timezone(timedelta(hours=7))
LIMIT = """
local n=tonumber(redis.call('GET',KEYS[1]) or '0')
if n < tonumber(ARGV[1]) then
  n=redis.call('INCR',KEYS[1])
  if n==1 then redis.call('EXPIRE',KEYS[1],86400) end
  return n
end
return -1
"""


async def consume(request, uid):
    state = request.app.state
    cfg = state.config
    limit = cfg.ai_daily_quota_per_user
    now = datetime.now(LOCAL)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    key = f"{cfg.redis_namespace}:ai_quota:{uid}:{now.date()}"
    cache = getattr(state, "cache", None)
    count = await cache.call("eval", LIMIT, 1, key, limit) if cache else None
    shared = count is not None
    with state.ai_quota_lock:
        current_day, counters = state.ai_quota
        if current_day != now.date():
            counters = {}
            state.ai_quota = (now.date(), counters)
        remote, local = counters.get(uid, (0, 0))
        if shared and count < 0:
            # Keep a Redis rejection authoritative if this worker loses Redis next.
            remote = max(remote, limit)
            if uid in counters or len(counters) < 50000:
                counters[uid] = (remote, local)
        known = remote + local
        if count is None:
            count = known + 1 if known < limit and (uid in counters or len(counters) < 50000) else -1
        elif count >= 0 and count + local > limit:
            count = -1
        if count >= 0 and (uid in counters or len(counters) < 50000):
            if not shared:
                local += 1
            else:
                remote = max(remote, count)
            counters[uid] = (remote, local)
        remaining = max(0, limit - max(remote, count if shared else 0) - local) if count >= 0 else 0
    headers = {"X-AI-Remaining-Quota": str(remaining), "X-AI-Daily-Limit": str(limit)}
    if count < 0:
        headers["Retry-After"] = str(max(1, int((midnight - now).total_seconds())))
        raise HTTPException(429, "Bạn đã dùng hết lượt hỏi Trợ lý hôm nay. Hãy thử lại vào ngày mai.", headers=headers)
    return {"remaining_quota": remaining, "daily_limit": limit}, headers


def initialize(state):
    state.ai_quota_lock = Lock()
    state.ai_quota = (None, {})


async def current(request, uid):
    state = request.app.state
    limit = state.config.ai_daily_quota_per_user
    day = datetime.now(LOCAL).date()
    cache = getattr(state, "cache", None)
    value = await cache.call("get", f"{state.config.redis_namespace}:ai_quota:{uid}:{day}") if cache else None
    with state.ai_quota_lock:
        recorded, counters = state.ai_quota
        remote, local = counters.get(uid, (0, 0)) if recorded == day else (0, 0)
    return {"remaining_quota": max(0, limit - max(remote, int(value or 0)) - local), "daily_limit": limit}
