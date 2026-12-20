"""Redis queue driver (optional: ``pip install redis``).

Reliable-queue design - a job is never only "in a worker's hands"; it always
lives in exactly one sorted set until it is completed or failed:

* ``<p>:jobs``                hash   id -> job JSON (payload, attempts, ...)
* ``<p>:q:<queue>:ready``     zset   id scored ``(9 - priority) * 1e13 + available_ms``
* ``<p>:q:<queue>:delayed``   zset   id scored by ``available_ms``
* ``<p>:q:<queue>:reserved``  zset   id scored by the reservation deadline (ms)
* ``<p>:failed`` / ``<p>:failed:index``  failed-job hash and time index

Every state change is one Lua script (atomic on the server), so two workers can
never reserve the same job, and a crash can never lose one. *Reserve* first
promotes due delayed jobs, then returns expired reservations (a crashed worker's
job) to ``ready``, then moves the best ready job into ``reserved`` with a
deadline (``max(timeout, min_lease)`` + grace) - the visibility timeout. There is
no pop-and-delete: only ``complete``/``fail`` remove a job.

The key prefix is ``<CACHE_PREFIX>_queue`` - deliberately not ``<CACHE_PREFIX>:``,
so ``CacheManager.clear()`` can never delete queue data. Single-node Redis only
(scripts touch several keys); Redis Cluster is not supported.

``redis`` is imported lazily and the connection opens on first use.
"""

from collections.abc import Callable, Sequence
from datetime import datetime
import json
import logging
import threading
from types import ModuleType
from typing import Any

from fastapi_modular_framework.queue.contracts import (
    FailedRecord,
    JobRecord,
    QueueDriver,
    QueueStats,
    as_utc,
    utcnow,
)
from fastapi_modular_framework.queue.exceptions import (
    QueueConnectionError,
    QueueDriverError,
    QueueDriverUnavailableError,
)
from fastapi_modular_framework.queue.serializers import decode_envelope

logger = logging.getLogger(__name__)

_SCORE = "(9 - %s) * 10000000000000 + %s"

_PUSH = """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
if tonumber(ARGV[4]) <= tonumber(ARGV[5]) then
  redis.call('ZADD', KEYS[2], ARGV[3], ARGV[1])
else
  redis.call('ZADD', KEYS[3], ARGV[4], ARGV[1])
end
return 1
"""

# KEYS: jobs, ready, delayed, reserved   ARGV: now_ms, min_lease_ms, grace_ms
_RESERVE = """
local function score(rec)
  return string.format('%.0f', (9 - (rec.priority or 0)) * 10000000000000 + rec.available_ms)
end
local now = tonumber(ARGV[1])
for _, id in ipairs(redis.call('ZRANGEBYSCORE', KEYS[3], '-inf', now, 'LIMIT', 0, 100)) do
  redis.call('ZREM', KEYS[3], id)
  local raw = redis.call('HGET', KEYS[1], id)
  if raw then redis.call('ZADD', KEYS[2], score(cjson.decode(raw)), id) end
end
for _, id in ipairs(redis.call('ZRANGEBYSCORE', KEYS[4], '-inf', now, 'LIMIT', 0, 100)) do
  redis.call('ZREM', KEYS[4], id)
  local raw = redis.call('HGET', KEYS[1], id)
  if raw then redis.call('ZADD', KEYS[2], score(cjson.decode(raw)), id) end
end
for _ = 1, 10 do
  local ids = redis.call('ZRANGE', KEYS[2], 0, 0)
  if #ids == 0 then return false end
  local id = ids[1]
  redis.call('ZREM', KEYS[2], id)
  local raw = redis.call('HGET', KEYS[1], id)
  if raw then
    local rec = cjson.decode(raw)
    rec.attempts = (rec.attempts or 0) + 1
    rec.reserved_ms = now
    local lease = math.max((rec.timeout or 60) * 1000, tonumber(ARGV[2])) + tonumber(ARGV[3])
    local out = cjson.encode(rec)
    redis.call('HSET', KEYS[1], id, out)
    redis.call('ZADD', KEYS[4], string.format('%.0f', now + lease), id)
    return out
  end
end
return false
"""

# KEYS: jobs, reserved   ARGV: id
_COMPLETE = """
redis.call('ZREM', KEYS[2], ARGV[1])
redis.call('HDEL', KEYS[1], ARGV[1])
return 1
"""

# KEYS: jobs, ready, delayed, reserved   ARGV: id, available_ms, now_ms
_RELEASE = """
local raw = redis.call('HGET', KEYS[1], ARGV[1])
if not raw then return 0 end
if redis.call('ZREM', KEYS[4], ARGV[1]) == 0 then return 0 end
local rec = cjson.decode(raw)
rec.available_ms = tonumber(ARGV[2])
rec.reserved_ms = nil
redis.call('HSET', KEYS[1], ARGV[1], cjson.encode(rec))
if tonumber(ARGV[2]) <= tonumber(ARGV[3]) then
  redis.call('ZADD', KEYS[2], string.format('%.0f', (9 - (rec.priority or 0)) * 10000000000000 + rec.available_ms), ARGV[1])
else
  redis.call('ZADD', KEYS[3], ARGV[2], ARGV[1])
end
return 1
"""

# KEYS: jobs, reserved, failed, failed_index   ARGV: id, failed_json, failed_ms
_FAIL = """
redis.call('ZREM', KEYS[2], ARGV[1])
redis.call('HDEL', KEYS[1], ARGV[1])
redis.call('HSET', KEYS[3], ARGV[1], ARGV[2])
redis.call('ZADD', KEYS[4], ARGV[3], ARGV[1])
return 1
"""

# KEYS: jobs, ready, delayed   ARGV: id      (a reserved job is never cancelled)
_CANCEL = """
local removed = redis.call('ZREM', KEYS[2], ARGV[1]) + redis.call('ZREM', KEYS[3], ARGV[1])
if removed > 0 then redis.call('HDEL', KEYS[1], ARGV[1]); return 1 end
return 0
"""

# KEYS: jobs, ready, delayed, failed, failed_index   ARGV: id, record_json, now_ms, ready_score
_REQUEUE = """
if redis.call('HEXISTS', KEYS[4], ARGV[1]) == 0 then return 0 end
redis.call('HDEL', KEYS[4], ARGV[1])
redis.call('ZREM', KEYS[5], ARGV[1])
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('ZADD', KEYS[2], ARGV[4], ARGV[1])
return 1
"""

# KEYS: failed, failed_index   ARGV: id
_FORGET = """
redis.call('ZREM', KEYS[2], ARGV[1])
return redis.call('HDEL', KEYS[1], ARGV[1])
"""

# KEYS: failed, failed_index
_FLUSH = """
local n = redis.call('HLEN', KEYS[1])
redis.call('DEL', KEYS[1], KEYS[2])
return n
"""

_SCRIPTS = {
    "push": _PUSH, "reserve": _RESERVE, "complete": _COMPLETE, "release": _RELEASE,
    "fail": _FAIL, "cancel": _CANCEL, "requeue": _REQUEUE, "forget": _FORGET, "flush": _FLUSH,
}


def _import_redis() -> ModuleType:
    try:
        import redis  # noqa: PLC0415 - optional dependency, imported lazily
    except ImportError as exc:
        raise QueueDriverUnavailableError(
            "The Redis queue driver needs the 'redis' package. Install it with: pip install redis"
        ) from exc
    return redis


def _ms(value: datetime) -> int:
    return int(as_utc(value).timestamp() * 1000)


def _from_ms(value: float | int) -> datetime:
    from datetime import timezone

    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def ready_score(priority: int, available_ms: int) -> str:
    return "%.0f" % ((9 - priority) * 10_000_000_000_000 + available_ms)


class RedisQueueDriver(QueueDriver):
    name = "redis"

    def __init__(
        self,
        *,
        prefix: str,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        password: str | None = None,
        socket_timeout: float = 5.0,
        client: Any = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._prefix = prefix
        self.host, self.port, self.db = host, port, db
        self.socket_timeout = socket_timeout
        self._password = password or None  # never exposed by repr/str
        self._client = client
        self._scripts: dict[str, Any] = {}
        self._clock = clock
        self._lock = threading.Lock()
        self._closed = False

    def __repr__(self) -> str:
        return f"RedisQueueDriver(host={self.host!r}, port={self.port}, db={self.db})"

    # -- keys ---------------------------------------------------------------------------
    def _k(self, *parts: str) -> str:
        return ":".join((self._prefix, *parts))

    def _q(self, queue: str, state: str) -> str:
        return self._k("q", queue, state)

    # -- connection --------------------------------------------------------------------
    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        with self._lock:
            if self._closed:
                raise QueueDriverError("The queue driver has been closed.")
            if self._client is None:
                redis = _import_redis()
                self._client = redis.Redis(
                    host=self.host, port=self.port, db=self.db, password=self._password,
                    socket_timeout=self.socket_timeout, socket_connect_timeout=self.socket_timeout,
                    decode_responses=True,
                )
            return self._client

    def _run(self, operation: Callable[[Any], Any]) -> Any:
        client = self._get_client()
        redis = _import_redis()
        try:
            return operation(client)
        except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError) as exc:
            raise QueueConnectionError(
                f"Could not reach the Redis queue at {self.host}:{self.port}."
            ) from exc
        except redis.exceptions.RedisError as exc:
            raise QueueDriverError("A Redis queue operation failed.") from exc

    def _script(self, client: Any, name: str) -> Any:
        script = self._scripts.get(name)
        if script is None:
            script = self._scripts[name] = client.register_script(_SCRIPTS[name])
        return script

    def _call(self, name: str, keys: list[str], args: list[Any]) -> Any:
        return self._run(lambda c: self._script(c, name)(keys=keys, args=args))

    # -- record <-> json ---------------------------------------------------------------------
    @staticmethod
    def _dump(record: JobRecord) -> str:
        return json.dumps(
            {
                "id": record.id, "queue": record.queue, "name": record.name, "payload": record.payload,
                "priority": record.priority, "timeout": record.timeout, "attempts": record.attempts,
                "created_ms": _ms(record.created_at), "available_ms": _ms(record.available_at),
            },
            separators=(",", ":"),
        )

    @staticmethod
    def _load(raw: str) -> JobRecord:
        data = json.loads(raw)
        return JobRecord(
            id=data["id"], queue=data["queue"], name=data["name"], payload=data["payload"],
            priority=int(data["priority"]), timeout=int(data["timeout"]),
            available_at=_from_ms(data["available_ms"]), created_at=_from_ms(data["created_ms"]),
            attempts=int(data.get("attempts", 0)),
            reserved_at=_from_ms(data["reserved_ms"]) if data.get("reserved_ms") else None,
        )

    # -- queued jobs --------------------------------------------------------------------------------
    def push(self, record: JobRecord) -> None:
        available = _ms(record.available_at)
        self._call(
            "push",
            [self._k("jobs"), self._q(record.queue, "ready"), self._q(record.queue, "delayed")],
            [record.id, self._dump(record), ready_score(record.priority, available), available, _ms(self._clock())],
        )

    def reserve(self, queues: Sequence[str], *, worker_id: str, min_lease: int = 0) -> JobRecord | None:
        from fastapi_modular_framework.queue.contracts import RESERVATION_GRACE_SECONDS

        for queue in queues:
            raw = self._call(
                "reserve",
                [self._k("jobs"), self._q(queue, "ready"), self._q(queue, "delayed"), self._q(queue, "reserved")],
                [_ms(self._clock()), min_lease * 1000, RESERVATION_GRACE_SECONDS * 1000],
            )
            if raw:
                return self._load(raw)
        return None

    def complete(self, job_id: str) -> None:
        # The job's queue is unknown here, so remove it from every reserved set via its record.
        record = self._queue_of(job_id)
        if record is None:
            return
        self._call("complete", [self._k("jobs"), self._q(record, "reserved")], [job_id])

    def _queue_of(self, job_id: str) -> str | None:
        raw = self._run(lambda c: c.hget(self._k("jobs"), job_id))
        return json.loads(raw)["queue"] if raw else None

    def release(self, job_id: str, *, available_at: datetime) -> None:
        queue = self._queue_of(job_id)
        if queue is None:
            return
        self._call(
            "release",
            [self._k("jobs"), self._q(queue, "ready"), self._q(queue, "delayed"), self._q(queue, "reserved")],
            [job_id, _ms(available_at), _ms(self._clock())],
        )

    def fail(self, job_id: str, failure: FailedRecord) -> None:
        body = json.dumps(
            {
                "id": failure.id, "queue": failure.queue, "name": failure.name, "payload": failure.payload,
                "attempts": failure.attempts, "exception_class": failure.exception_class,
                "error_message": failure.error_message, "failed_ms": _ms(failure.failed_at),
            },
            separators=(",", ":"),
        )
        self._call(
            "fail",
            [self._k("jobs"), self._q(failure.queue, "reserved"), self._k("failed"), self._k("failed", "index")],
            [job_id, body, _ms(failure.failed_at)],
        )

    def cancel(self, job_id: str) -> bool:
        queue = self._queue_of(job_id)
        if queue is None:
            return False
        return bool(
            self._call(
                "cancel",
                [self._k("jobs"), self._q(queue, "ready"), self._q(queue, "delayed")],
                [job_id],
            )
        )

    def stats(self, queue: str) -> QueueStats:
        def read(client: Any) -> tuple[int, int, int]:
            pipe = client.pipeline()
            now = _ms(self._clock())
            pipe.zcount(self._q(queue, "ready"), "-inf", "+inf")
            pipe.zcount(self._q(queue, "delayed"), "-inf", "+inf")
            pipe.zcount(self._q(queue, "delayed"), "-inf", now)  # due, awaiting promotion
            pipe.zcard(self._q(queue, "reserved"))
            ready, delayed, due, reserved = pipe.execute()
            return int(ready) + int(due), int(delayed) - int(due), int(reserved)

        ready, delayed, reserved = self._run(read)
        return QueueStats(ready=ready, delayed=delayed, reserved=reserved)

    def peek(self, queue: str, limit: int = 20) -> list[JobRecord]:
        def read(client: Any) -> list[Any]:
            ids = client.zrange(self._q(queue, "ready"), 0, max(limit - 1, 0))
            return client.hmget(self._k("jobs"), ids) if ids else []

        return [self._load(raw) for raw in self._run(read) if raw]

    # -- failed jobs ------------------------------------------------------------------------------------
    @staticmethod
    def _load_failed(raw: str) -> FailedRecord:
        data = json.loads(raw)
        return FailedRecord(
            id=data["id"], queue=data["queue"], name=data["name"], payload=data["payload"],
            attempts=int(data["attempts"]), exception_class=data["exception_class"],
            error_message=data["error_message"], failed_at=_from_ms(data["failed_ms"]),
        )

    def failed(self, limit: int = 100) -> list[FailedRecord]:
        def read(client: Any) -> list[Any]:
            ids = client.zrevrange(self._k("failed", "index"), 0, max(limit - 1, 0))
            return client.hmget(self._k("failed"), ids) if ids else []

        return [self._load_failed(raw) for raw in self._run(read) if raw]

    def get_failed(self, job_id: str) -> FailedRecord | None:
        raw = self._run(lambda c: c.hget(self._k("failed"), job_id))
        return self._load_failed(raw) if raw else None

    def requeue_failed(self, job_id: str, *, available_at: datetime) -> bool:
        failed = self.get_failed(job_id)
        if failed is None:
            return False
        envelope = decode_envelope(failed.payload)
        available = _ms(available_at)
        record = JobRecord(
            id=failed.id, queue=failed.queue, name=failed.name, payload=failed.payload,
            priority=envelope.priority, timeout=envelope.timeout, available_at=available_at,
            created_at=self._clock(), attempts=0,
        )
        return bool(
            self._call(
                "requeue",
                [self._k("jobs"), self._q(failed.queue, "ready"), self._q(failed.queue, "delayed"),
                 self._k("failed"), self._k("failed", "index")],
                [job_id, self._dump(record), _ms(self._clock()), ready_score(envelope.priority, available)],
            )
        )

    def forget_failed(self, job_id: str) -> bool:
        return bool(self._call("forget", [self._k("failed"), self._k("failed", "index")], [job_id]))

    def flush_failed(self) -> int:
        return int(self._call("flush", [self._k("failed"), self._k("failed", "index")], []))

    def count_failed(self) -> int:
        return int(self._run(lambda c: c.hlen(self._k("failed"))))

    # -- lifecycle -------------------------------------------------------------------------------------------
    def ping(self) -> None:
        if not self._run(lambda c: c.ping()):
            raise QueueConnectionError("The Redis queue did not answer the health check.")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            client, self._client = self._client, None
            self._scripts.clear()
        if client is None:
            return
        try:
            client.close()
        except Exception:  # noqa: BLE001 - closing must never raise during shutdown
            logger.warning("Error closing the Redis queue client.", exc_info=True)
