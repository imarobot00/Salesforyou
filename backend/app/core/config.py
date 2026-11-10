from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

# Repo-root .env for runs on the host; inside the container this path does not
# exist and settings come from the environment that Docker Compose injects.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    api_key: SecretStr = Field(min_length=16)

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5434

    # Any OpenAI-compatible chat completions API.
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: SecretStr | None = None
    llm_model: str = "openai/gpt-oss-120b"
    llm_timeout_seconds: float = Field(default=30, gt=0)
    # Extra tries after a network error, rate limit or server error.
    llm_max_retries: int = Field(default=2, ge=0)
    # Ask the provider to guarantee syntactically valid JSON; turn off if unsupported.
    llm_json_mode: bool = True

    # The same enquiry from the same sender within this window is a duplicate. 0 disables.
    rfq_duplicate_window_hours: int = Field(default=24, ge=0)

    # Quotations. The tax rate is a fraction: 0.13 is 13% VAT.
    currency: str = Field(default="NPR", pattern=r"^[A-Z]{3}$")
    tax_rate: Decimal = Field(default=Decimal("0.13"), ge=0, le=1, max_digits=5, decimal_places=4)
    quotation_validity_days: int = Field(default=15, ge=1)
    quotation_terms: str = (
        "1. Prices are valid until the date shown.\n"
        "2. Goods remain subject to availability until the order is confirmed.\n"
        "3. Payment: 50% in advance, balance before dispatch.\n"
        "4. Delivery charges are not included."
    )
    # Decides which calendar day "today" is when a validity date is worked out.
    business_timezone: str = "Asia/Kathmandu"

    # The fictional distributor, as it signs outgoing messages.
    company_name: str = "SalesPilot Apparel Wholesale"
    # Days after a quotation is sent on which a reminder falls due. JSON list in the environment.
    follow_up_days: list[int] = [3, 7]

    # Evaluation runs use their own database, so they never touch real RFQs.
    eval_database: str = Field(default="salespilot_eval", pattern=r"^[a-z_][a-z0-9_]*$")
    # Pause between cases, to stay within a free tier's tokens-per-minute limit.
    eval_pause_seconds: float = Field(default=8, ge=0)

    # An assumption, not a measurement: the minutes a person would spend reading
    # one enquiry and keying it in. Used only for the dashboard's time-saved estimate.
    manual_minutes_per_rfq: int = Field(default=15, ge=0)

    # Where the backend reaches n8n to resume a workflow that is waiting for a decision.
    n8n_internal_url: str = "http://n8n:5678"

    def now(self) -> datetime:
        """The current time in the business's own timezone."""
        return datetime.now(ZoneInfo(self.business_timezone))

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
