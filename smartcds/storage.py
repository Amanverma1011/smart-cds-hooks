"""Short-lived shared state: SMART sessions, started launches and used JWT ids.

All of it expires. Redis when there is more than one process, a dictionary otherwise.

Created On 29 December 2026
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Protocol, cast

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from redis.asyncio import Redis
from redis.exceptions import RedisError


class StorageError(Exception):
    """The store cannot be reached. Callers must refuse, not carry on without it."""


class Store(Protocol):
    async def add(self, key: str, value: bytes, ttl: int) -> bool:
        """Store unless the key exists. True if it was stored."""
        ...

    async def get(self, key: str) -> bytes | None: ...

    async def pop(self, key: str) -> bytes | None: ...

    async def ping(self) -> None: ...

    async def close(self) -> None: ...


class MemoryStore:
    def __init__(self, max_items: int = 100_000) -> None:
        self.max_items = max_items
        self._items: dict[str, tuple[float, bytes]] = {}

    async def add(self, key: str, value: bytes, ttl: int) -> bool:
        now = time.monotonic()
        if len(self._items) >= self.max_items:
            self._items = {k: v for k, v in self._items.items() if v[0] > now}
            if len(self._items) >= self.max_items:
                raise StorageError("memory store is full")
        if key in self._items and self._items[key][0] > now:
            return False
        self._items[key] = (now + ttl, value)
        return True

    async def get(self, key: str) -> bytes | None:
        item = self._items.get(key)
        return item[1] if item and item[0] > time.monotonic() else None

    async def pop(self, key: str) -> bytes | None:
        value = await self.get(key)
        self._items.pop(key, None)
        return value

    async def ping(self) -> None: ...

    async def close(self) -> None: ...


class RedisStore:
    def __init__(self, url: str) -> None:
        self._redis = Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    async def add(self, key: str, value: bytes, ttl: int) -> bool:
        try:
            return bool(await self._redis.set(f"smartcds:{key}", value, ex=ttl, nx=True))
        except (RedisError, OSError) as exc:
            raise StorageError(type(exc).__name__) from exc

    async def get(self, key: str) -> bytes | None:
        try:
            return cast(bytes | None, await self._redis.get(f"smartcds:{key}"))
        except (RedisError, OSError) as exc:
            raise StorageError(type(exc).__name__) from exc

    async def pop(self, key: str) -> bytes | None:
        try:
            return cast(bytes | None, await self._redis.getdel(f"smartcds:{key}"))
        except (RedisError, OSError) as exc:
            raise StorageError(type(exc).__name__) from exc

    async def ping(self) -> None:
        try:
            await self._redis.ping()
        except (RedisError, OSError) as exc:
            raise StorageError(type(exc).__name__) from exc

    async def close(self) -> None:
        await self._redis.aclose()


class Vault:
    """Encrypted JSON in a store. The store sees neither the secret that opens an entry nor the
    access tokens inside, so a copy of Redis gives nobody access to patient records."""

    def __init__(self, store: Store, keys: tuple[str, ...] = ()) -> None:
        self.store = store
        self._box = MultiFernet([Fernet(k) for k in keys or (Fernet.generate_key(),)])

    @staticmethod
    def _key(kind: str, secret: str) -> str:
        return f"{kind}:{hashlib.sha256(secret.encode()).hexdigest()}"

    async def put(self, kind: str, secret: str, data: dict[str, Any], ttl: int) -> None:
        if not await self.store.add(self._key(kind, secret), self._box.encrypt(json.dumps(data).encode()), ttl):
            raise StorageError("key exists")

    def _open(self, value: bytes | None) -> dict[str, Any] | None:
        try:
            return json.loads(self._box.decrypt(value)) if value else None
        except InvalidToken:
            return None  # written with a key that is no longer in use

    async def get(self, kind: str, secret: str) -> dict[str, Any] | None:
        return self._open(await self.store.get(self._key(kind, secret)))

    async def pop(self, kind: str, secret: str) -> dict[str, Any] | None:
        """Read and delete in one step, so it can be used only once."""
        return self._open(await self.store.pop(self._key(kind, secret)))
