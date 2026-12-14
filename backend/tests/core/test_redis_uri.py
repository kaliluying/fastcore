"""验证 REDIS_URI 优先读取 REDIS_URL 并对用户名/口令进行 URL 编码。"""

from app.config.setting import Settings


def test_redis_uri_prefers_redis_url_when_set() -> None:
    cfg = Settings(
        SECRET_KEY="test-secret-key-for-backend-tests-32-chars",
        REDIS_URL="redis://custom:secret@redis.internal:6380/2",
        REDIS_HOST="localhost",
        REDIS_PORT=6379,
    )
    assert cfg.REDIS_URI == "redis://custom:secret@redis.internal:6380/2"


def test_redis_uri_quotes_special_characters_in_credentials() -> None:
    cfg = Settings(
        SECRET_KEY="test-secret-key-for-backend-tests-32-chars",
        REDIS_URL="",
        REDIS_USER="user@org",
        REDIS_PASSWORD="p@ss/word:1#?",
        REDIS_HOST="127.0.0.1",
        REDIS_PORT=6379,
        REDIS_DB_NAME=3,
    )
    assert cfg.REDIS_URI == "redis://user%40org:p%40ss%2Fword%3A1%23%3F@127.0.0.1:6379/3"
