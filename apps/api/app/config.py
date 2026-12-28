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
    email_provider: str = "gmail_smtp"  # gmail_smtp | resend (invalid/unconfigured -> MOCK fallback, never crashes)
    resend_api_key: str = ""  # used only when email_provider=resend
    resend_from_email: str = ""  # verified custom-domain sender, e.g. hello@erstermond.com (resend only)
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
    deployment_mode: str = "local"  # local (single business, own machine) | cloud (multi-tenant VPS)
    upload_max_mb: int = 16  # template attachment size cap
    # Safe-sending policy (anti-spam guardrails)
    email_daily_cap: int = 30  # hard daily cap per sender (warn at email_daily_warn)
    email_daily_warn: int = 20
    email_min_delay_sec: int = 30  # randomized pacing between live SMTP sends (X-Y)
    email_max_delay_sec: int = 90
    whatsapp_min_delay_sec: int = 45  # randomized pacing between live WAHA sends (X-Y)
    whatsapp_max_delay_sec: int = 120
    email_warmup_mode: bool = True  # ramp: 5/day week 1, 15/day week 2, then email_daily_cap
    email_warmup_start_date: str = ""  # YYYY-MM-DD; empty = first-ever email send day
    opt_out_footer: str = "Reply STOP if you prefer no further follow-ups."
    # Internal 2-operator setup (Tamesh + Pratham) — alerts, qualification, WAHA webhooks
    operator_tamesh_phone: str = "+917020536632"
    operator_pratham_phone: str = "+919370746512"
    operator_alert_emails: str = ""  # comma-separated optional alert recipients
    hot_sla_hours: float = 2.0  # HOT lead untouched this long -> SLA alert
    alert_scan_interval_sec: int = 60
    alert_fail_threshold: int = 3  # failed sends/day per lead -> delivery alert
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"  # configurable Flash model (free tier)
    gemini_enabled: bool = True  # when no key: rule-based scoring only
    waha_webhook_url: str = "http://host.docker.internal:8000/webhooks/waha"  # Docker compose overrides to http://labha:8000/...
    waha_webhook_secret: str = ""  # optional shared secret required on /webhooks/waha
    test_contact_1_name: str = "Tamesh Bhave"
    test_contact_1_phone: str = "+917020536632"
    test_contact_2_name: str = "Pratham"
    test_contact_2_phone: str = "+919370746512"
    labha_behind_proxy: bool = False  # never auto-trust loopback peer when serving through a local proxy
    tracker_reminder_secret: str = ""  # optional HMAC secret for /webhooks/form-submit

    model_config = SettingsConfigDict(
        env_file=[str(p) for p in _ENV_CANDIDATES],
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
