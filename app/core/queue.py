from arq.connections import RedisSettings

from app.core.config import Settings


def arq_redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)
