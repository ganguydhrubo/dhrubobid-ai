import hmac

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: str = Field(..., alias="ANTHROPIC_API_KEY")
    mongodb_uri: str = Field(..., alias="MONGODB_URI")
    mongo_db_name: str = Field("dhrubobid", alias="MONGO_DB_NAME")
    ted_api_base: str = Field("https://api.ted.europa.eu/v3", alias="TED_API_BASE")
    # ISO 3166 alpha-3 buyer country filter for TED; empty = all countries
    ted_buyer_country: str = Field("GRC", alias="TED_BUYER_COUNTRY")

    tender_pdf_hosts: str = Field(
        "ted.europa.eu,gem.gov.in,www.gem.gov.in,bidplus.gem.gov.in,bidplus-global.gem.gov.in,"
        "eprocure.gov.in,www.eprocure.gov.in,etenders.gov.in,www.etenders.gov.in",
        alias="TENDER_PDF_HOSTS",
    )
    india_feed_hosts: str = Field("", alias="INDIA_FEED_HOSTS")
    gem_feed_url: str = Field("", alias="GEM_FEED_URL")
    cppp_feed_url: str = Field("", alias="CPPP_FEED_URL")
    gem_feed_token: SecretStr | None = Field(None, alias="GEM_FEED_TOKEN")
    cppp_feed_token: SecretStr | None = Field(None, alias="CPPP_FEED_TOKEN")
    tender_pdf_max_bytes: int = Field(
        20 * 1024 * 1024, alias="TENDER_PDF_MAX_BYTES", ge=1024, le=50 * 1024 * 1024
    )

    # matching weights
    weight_semantic: float = Field(0.6, alias="WEIGHT_SEMANTIC")
    weight_rule: float = Field(0.4, alias="WEIGHT_RULE")
    match_top_k: int = Field(20, alias="MATCH_TOP_K")
    match_max_candidates: int = Field(300, alias="MATCH_MAX_CANDIDATES")
    # soft warning when the tender reads unlike the capacity tags
    semantic_warn_below: float = Field(0.40, alias="SEMANTIC_WARN_BELOW")
    # share of the tender's CPV codes the profile must cover; one stray code in a large
    # unrelated tender (1 of 15 in a food supply) is not a fit
    min_cpv_coverage: float = Field(0.15, alias="MIN_CPV_COVERAGE")

    # multilingual ONNX model via fastembed; changing it needs scripts/reindex_tenders.py
    embedding_model: str = Field(
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", alias="EMBEDDING_MODEL"
    )
    embedding_cache_dir: str = Field("./models", alias="EMBEDDING_CACHE_DIR")
    budget_feasibility_factor: float = Field(2.0, alias="BUDGET_FEASIBILITY_FACTOR")

    # ingestion schedule (cron expression)
    ingest_cron: str = Field("0 6 * * *", alias="INGEST_CRON")
    # Keep off in production when the host runs one external ingest cron.
    scheduler_enabled: bool = Field(True, alias="SCHEDULER_ENABLED")

    log_level: str = Field("INFO", alias="LOG_LEVEL")
    environment: str = Field("development", alias="ENVIRONMENT")
    # Empty disables Sentry. Set SENTRY_RELEASE in the deployment environment if used.
    sentry_dsn: str = Field("", alias="SENTRY_DSN")

    # Drafting agent model; override via AGENT_MODEL env var.
    agent_model: str = Field("claude-sonnet-4-5", alias="AGENT_MODEL")

    # auth
    secret_key: str = Field(..., alias="SECRET_KEY", min_length=32)
    access_token_expire_minutes: int = Field(60, alias="ACCESS_TOKEN_EXPIRE_MINUTES", ge=5, le=1440)

    platform_operator_emails: str = Field("", alias="PLATFORM_OPERATOR_EMAILS")
    company_registration_key: SecretStr | None = Field(None, alias="COMPANY_REGISTRATION_KEY")
    rate_limit_enabled: bool = Field(True, alias="RATE_LIMIT_ENABLED")

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        if self.environment.lower() == "production" and not self.rate_limit_enabled:
            raise ValueError("Rate limiting cannot be disabled in production")
        registration = self.company_registration_key
        if registration and registration.get_secret_value():
            reg_value = registration.get_secret_value().encode()
            if len(reg_value) < 32 or hmac.compare_digest(reg_value, self.secret_key.encode()):
                raise ValueError("Registration requires a separate key of at least 32 bytes")
        return self

    # comma-separated list of allowed browser origins
    cors_origins: str = Field("http://localhost:5173", alias="CORS_ORIGINS")

    # public demo account; empty DEMO_EMAIL disables POST /auth/demo
    demo_email: str = Field("", alias="DEMO_EMAIL")
    demo_daily_drafts: int = Field(2, alias="DEMO_DAILY_DRAFTS")
    demo_daily_matches: int = Field(10, alias="DEMO_DAILY_MATCHES")

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
