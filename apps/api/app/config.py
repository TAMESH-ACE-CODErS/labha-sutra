from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List
from pathlib import Path

# Resolve .env from common locations so it works whether launched from repo root or apps/api.
_HERE = Path(__file__).resolve()
_ENV_CANDIDATES = [
    Path.cwd() / ".env",
    _HERE.parents[2] / ".env",   # apps/api/.env
    _HERE.parents[3] / ".env",   # repo root .env
]


class Settings(BaseSettings):
    app_name: str = "Labha Sutra"
    env: str = "dev"
    debug: bool = True
    secret_key: str = "change-me-in-prod"
    admin_api_key: str = "labha-admin-dev-key"
    admin_pin: str = ""  # access code for admin hub (set in .env; never hardcode in frontend)
    session_secret: str = "change-me-session-secret"
    database_url: str = "sqlite+aiosqlite:///./labha_sutra.db"
    cors_origins: str = "http://localhost:8000,http://127.0.0.1:8000"
    quiet_hours_start: str = "21:30"  # IST
    quiet_hours_end: str = "09:30"    # IST
    default_timezone: str = "Asia/Kolkata"
    dry_run_default: bool = True
    gmail_smtp_host: str = "smtp.gmail.com"
    gmail_smtp_port: int = 587
    gmail_smtp_user: str = ""
    gmail_smtp_password: str = ""
    gmail_from_name: str = "Erster Mond"
    waha_base_url: str = "http://localhost:3000"
    waha_session: str = "default"
    waha_api_key: str = ""
    whatsapp_provider: str = "waha"  # waha | evolution | cloud_api
    evolution_base_url: str = ""
    evolution_api_key: str = ""
    evolution_instance: str = "default"
    meta_whatsapp_token: str = ""
    meta_whatsapp_phone_number_id: str = ""
    whatsapp_check_exists: bool = True
    max_send_per_minute: int = 30
    test_contact_1_name: str = "Tamesh Bhave"
    test_contact_1_phone: str = "+917020536632"
    test_contact_2_name: str = "Pratham"
    test_contact_2_phone: str = "+919370746512"

    model_config = SettingsConfigDict(
        env_file=[str(p) for p in _ENV_CANDIDATES],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
