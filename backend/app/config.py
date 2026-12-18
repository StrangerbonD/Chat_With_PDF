from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache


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
    brevo_sender_email: str = "bondhondas16@gmail.com"
    brevo_sender_name: str = "Chat with PDF"
    gas_mail_url: str = ""
    gas_mail_secret: str = ""
    gas_reply_to: str = "bondhondas016@gmail.com"
    resend_api_key: str = ""

    @property
    def is_cookie_secure(self) -> bool:
        if self.cookie_secure:
            return True
        return self.environment.lower() == "production"

    @property
    def allowed_origins(self) -> list[str]:
        origins = [orig.strip() for orig in self.frontend_origin.split(",") if orig.strip()]
        return origins or ["http://localhost:5173"]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
