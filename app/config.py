from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    beyond_presence_api_key: str = ""
    beyond_presence_agent_id: str = ""
    database_url: str = "sqlite:///./ai_interviewer.db"
    session_ttl_hours: int = 24
    session_rate_limit: int = 30
    llm_timeout_seconds: int = 15
    llm_max_retries: int = 2
    max_resume_mb: int = 5
    max_resume_pages: int = 10
    llm_provider: str = "mock"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
