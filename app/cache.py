import json

from redis import Redis
from redis.exceptions import RedisError

from app.config import settings


class CacheService:
    def __init__(self) -> None:
        self.client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
        )
        self.enabled = True

    def get_json(self, key: str) -> list[dict] | None:
        if not self.enabled:
            return None
        try:
            payload = self.client.get(key)
        except RedisError:
            self.enabled = False
            return None
        if payload is None:
            return None
        return json.loads(payload)

    def set_json(self, key: str, value: list[dict]) -> None:
        if not self.enabled:
            return
        try:
            self.client.setex(key, settings.cache_ttl_seconds, json.dumps(value, default=str))
        except RedisError:
            self.enabled = False

    def delete_many(self, *keys: str) -> None:
        if not self.enabled or not keys:
            return
        try:
            self.client.delete(*keys)
        except RedisError:
            self.enabled = False


cache_service = CacheService()
