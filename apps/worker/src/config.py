import socket
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "sqlite+aiosqlite:///./dark.db"

    api_port: int = 8000

    worker_id: str = socket.gethostname()
    worker_poll_interval: int = 5
    worker_lease_seconds: int = 300
    worker_max_attempts: int = 3
    worker_lease_heartbeat_interval: int = 30

    sse_poll_interval: int = 2

    llm_provider: str = "fake"  # fake|openai
    openai_api_key: str | None = None
    llm_model: str | None = None
    llm_temperature: float = 0.2
    llm_timeout_s: float = 60
    llm_max_retries: int = 2
    llm_retry_base_delay_seconds: float = 1.0
    llm_max_output_tokens: int = 4096
    llm_max_output_tokens_extract: int = 4096
    llm_max_output_tokens_consolidate: int = 4096
    llm_max_output_tokens_script: int = 6144
    llm_max_output_tokens_section: int = 2048

    # Pricing aliases used by OpenAI provider / cost recording
    llm_input_price_per_million: float = 0.15
    llm_output_price_per_million: float = 0.60
    llm_cached_input_price_per_million: float = 0.075
    default_input_token_price_per_1m: float = 0.15
    default_output_token_price_per_1m: float = 0.60

    reservation_ttl_seconds: int = 900
    cors_origins: str = "http://localhost:3000,http://localhost:3001"
    max_tokens_per_source: int = 20000

    chunk_max_chars: int = 3000
    chunk_overlap_chars: int = 200
    chunk_target_tokens: int = 750
    max_chunks_per_source: int = 20
    max_context_tokens_per_job: int = 100000
    min_source_content_chars: int = 50
    content_preview_chars: int = 280
    extractor_version: str = "2.0"
    words_per_minute: int = 150

    fetch_timeout_s: float = 15
    fetch_max_bytes: int = 2 * 1024 * 1024
    fetch_max_redirects: int = 3
    source_fetch_timeout_seconds: float = 15

    script_words_per_minute: int = 150

    model_config = {"env_prefix": "", "case_sensitive": False}


settings = Settings()
