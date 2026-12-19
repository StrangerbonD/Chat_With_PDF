from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str
    jwt_secret: str
    environment: str = "development"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    database_url: str = "sqlite+aiosqlite:///./chat_pdf.db"
    chroma_path: str = "./chroma_data"
    frontend_origin: str = "http://localhost:5173"
    cookie_secure: bool = False
    allow_insecure_cookies: bool = False
    cookie_samesite: str = ""
    smtp_host: str = "smtp.mailtrap.io"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "noreply@chatpdf.local"
    admin_email: str = ""
    admin_password: str = ""
    max_file_mb: int = 20
    max_pages: int = 200
    brevo_api_key: str = ""
    brevo_sender_email: str = ""
    brevo_sender_name: str = "Chat with PDF"
    gas_mail_url: str = ""
    gas_mail_secret: str = ""
    gas_reply_to: str = ""
    resend_api_key: str = ""
    email_signature_name: str = "Bondhon Das"
    send_login_alert_email: bool = True

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def is_cookie_secure(self) -> bool:
        if self.allow_insecure_cookies:
            return False
        if self.cookie_secure:
            return True
        return self.is_production

    @property
    def effective_cookie_samesite(self) -> Literal["lax", "strict", "none"]:
        raw = self.cookie_samesite.strip().lower()
        if raw in ("lax", "strict", "none"):
            if raw == "none" and not self.is_cookie_secure:
                return "lax"
            return raw  # type: ignore[return-value]
        return "none" if self.is_cookie_secure else "lax"

    @property
    def allowed_origins(self) -> list[str]:
        origins = [
            orig.strip().rstrip("/")
            for orig in self.frontend_origin.split(",")
            if orig.strip()
        ]
        return origins or ["http://localhost:5173"]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
