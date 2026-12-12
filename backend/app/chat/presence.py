"""Quem está em cada sala do chat, somando todos os processos da API.

Cada conexão WebSocket é registrada como `"<user_id>|<conn_id>"` com o horário do último
sinal de vida. A conexão renova o registro periodicamente (`REFRESH_INTERVAL_S`); registros
sem renovação há mais de `ENTRY_TTL_S` são descartados. Assim, se um processo cair sem
limpar suas conexões, elas somem sozinhas, sem apagar as dos outros processos.

`member_count` conta pessoas, não conexões: a mesma pessoa em dois aparelhos conta uma vez.
`join` devolve se esta é a primeira conexão da pessoa na sala e `leave`, se era a última;
o chat só anuncia entrada e saída nessas transições.

Com REDIS_URL os dados ficam num sorted set do Redis (`hist:chat:presence:{room}`); sem ele,
em memória (válido para um único processo).
"""
import time

ENTRY_TTL_S = 90
REFRESH_INTERVAL_S = 30
KEY_PREFIX = "hist:chat:presence:"


def _member(user_id: str, conn_id: str) -> str:
    return f"{user_id}|{conn_id}"


def _summarize(members, user_id: str) -> tuple[int, int]:
    """(conexões desta pessoa, pessoas distintas na sala)."""
    users = [m.split("|", 1)[0] for m in members]
    return users.count(user_id), len(set(users))


class InMemoryPresence:
    def __init__(self) -> None:
        self._rooms: dict[str, dict[str, float]] = {}

    def _alive(self, room: str) -> dict[str, float]:
        entries = self._rooms.setdefault(room, {})
        cutoff = time.time() - ENTRY_TTL_S
        for member in [m for m, seen in entries.items() if seen < cutoff]:
            del entries[member]
        return entries

    async def join(self, room: str, user_id: str, conn_id: str) -> tuple[bool, int]:
        entries = self._alive(room)
        entries[_member(user_id, conn_id)] = time.time()
        mine, count = _summarize(entries, user_id)
        return mine == 1, count

    async def refresh(self, room: str, user_id: str, conn_id: str) -> None:
        self._alive(room)[_member(user_id, conn_id)] = time.time()

    async def leave(self, room: str, user_id: str, conn_id: str) -> tuple[bool, int]:
        entries = self._alive(room)
        entries.pop(_member(user_id, conn_id), None)
        mine, count = _summarize(entries, user_id)
        if not entries:
            self._rooms.pop(room, None)
        return mine == 0, count

    async def close(self) -> None:
        self._rooms.clear()


class RedisPresence:
    def __init__(self, url: str) -> None:
        from redis import asyncio as aioredis

        self._redis = aioredis.from_url(url, decode_responses=True)

    async def _update(self, room: str, *, add: str | None = None, remove: str | None = None) -> list[str]:
        key = KEY_PREFIX + room
        now = time.time()
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(key, "-inf", now - ENTRY_TTL_S)
            if add is not None:
                pipe.zadd(key, {add: now})
            if remove is not None:
                pipe.zrem(key, remove)
            pipe.zrange(key, 0, -1)
            pipe.expire(key, ENTRY_TTL_S * 2)
            results = await pipe.execute()
        return results[-2]

    async def join(self, room: str, user_id: str, conn_id: str) -> tuple[bool, int]:
        members = await self._update(room, add=_member(user_id, conn_id))
        mine, count = _summarize(members, user_id)
        return mine == 1, count

    async def refresh(self, room: str, user_id: str, conn_id: str) -> None:
        await self._update(room, add=_member(user_id, conn_id))

    async def leave(self, room: str, user_id: str, conn_id: str) -> tuple[bool, int]:
        members = await self._update(room, remove=_member(user_id, conn_id))
        mine, count = _summarize(members, user_id)
        return mine == 0, count

    async def close(self) -> None:
        await self._redis.aclose()


def build_presence(redis_url: str):
    return RedisPresence(redis_url) if redis_url else InMemoryPresence()
