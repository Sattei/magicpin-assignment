from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Vera"
    app_version: str = "1.0.0"

    database_path: str = "data/vera.db"
    enforce_trigger_expiry: bool = True
    llm_provider: str = "groq"
    llm_model: str = "openai/gpt-oss-120b"
    composer_mode: str = "legacy"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-2.5-flash"
    judge_api_key: SecretStr = SecretStr("")
    judge_provider: str = "groq"
    judge_model: str = ""
    groq_api_key: SecretStr = SecretStr("")
    team_name: str = "Vera"
    team_members: list[str] = []
    contact_email: str = ""
    approach: str = "Hybrid rule-based decision engine and LLM composer"
    submitted_at: str = ""

    @model_validator(mode="after")
    def validate_configuration(self):
        if self.llm_provider == "gemini" and "llm_model" not in self.model_fields_set:
            self.llm_model = self.gemini_model
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()

def default_model(provider):
    return "gemini-2.5-flash" if provider == "gemini" else "openai/gpt-oss-120b"
