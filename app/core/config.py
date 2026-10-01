from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_env: str = "development"
    database_url: str = "sqlite:///./data/database/engine.db"
    log_level: str = "INFO"
    worker_concurrency: int = 2
    api_host: str = "0.0.0.0"
    api_port: int = 8080

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
