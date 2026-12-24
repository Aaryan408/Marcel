from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")
    gemini_api_key: str = ""  # one key, or a comma separated list; the next one is used when one is used up
    database_url: str = "postgresql://docqa:docqa@localhost:5433/docqa"
    data_dir: Path = ROOT / "data"
    # Tried in order. Provider free-tier numbers are account specific, so they are configuration.
    llm_models: str = "gemini:gemini-3.5-flash-lite,gemini:gemini-3.1-flash-lite"
    llm_rpm: int = 15
    llm_tpm: int = 200_000
    llm_rpd: int = 500
    first_reply_seconds: int = 8  # a question tries the next model when one stays silent this long; 97 of 100 whole replies are faster
    answer_seconds: int = 30  # how long one question may wait for the AI service in all; then it shows what can be proven without it
    query_reserve: float = 0.3  # share of the daily quota that ingestion may not touch
    marcel_email: str = ""  # the account that runs the scripts; only it may add documents for everyone
    app_url: str = "http://localhost:8000"  # used in emailed links
    # A real mail server. When it is set, a new account must confirm its email before the first log-in.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    test_mail_host: str = "localhost"
    test_mailbox_url: str = "http://localhost:8025"
    max_upload_mb: int = 60
    max_pages: int = 500
    lease_seconds: int = 180
    unit_seconds: int = 900  # one page or stage that takes longer hangs; the worker stops, and the unit counts as crashed
    max_attempts: int = 5
    worker_threads: int = 4
    pipeline_version: str = "1"
    retrieval_mode: str = "hybrid"  # "text" or "facts" switch one half off, to measure what each contributes


settings = Settings()
