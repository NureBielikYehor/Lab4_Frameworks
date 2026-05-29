from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./university.db"
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_seconds: int = 120
    auth_secret_key: str = "change-me-teacher-auth-secret"
    auth_token_ttl_seconds: int = 3600

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings()
