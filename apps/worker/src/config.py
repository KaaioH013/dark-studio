import socket
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "sqlite+aiosqlite:///./dark.db"

    api_port: int = 8000

    worker_id: str = socket.gethostname()
    worker_poll_interval: int = 5
    worker_lease_seconds: int = 300
    worker_max_attempts: int = 3

    sse_poll_interval: int = 2

    model_config = {"env_prefix": "", "case_sensitive": False}


settings = Settings()
