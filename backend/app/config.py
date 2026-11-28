from dataclasses import dataclass, field
import os


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./data/agent360.db"
    checkpoint_path: str = "./data/checkpoints.sqlite"
    checkpoint_database_url: str | None = None
    frontend_origin: str = "http://localhost:5173"
    cookie_secure: bool = False
    mock_delay: float = 0.025
    document_root: str = "./data/documents"
    max_upload_bytes: int = 8 * 1024 * 1024

    llm_enabled: bool = False
    groq_api_key: str | None = field(default=None, repr=False)
    gemini_api_key: str | None = field(default=None, repr=False)
    groq_model: str = "openai/gpt-oss-20b"
    gemini_model: str = "gemini-3.6-flash"
    llm_timeout_seconds: float = 12
    llm_max_output_tokens: int = 1024

    vector_path: str | None = None

    mcp_allowed_origins: tuple[str, ...] = ()
    gmail_oauth_client_id: str | None = None
    gmail_oauth_client_secret: str | None = field(default=None,repr=False)
    github_oauth_client_id: str | None = None
    github_oauth_client_secret: str | None = field(default=None,repr=False)
    telegram_bot_token: str | None = field(default=None,repr=False)
    telegram_bot_username: str | None = None

    @classmethod
    def from_environment(cls):
        # Deliberately never discover or automatically load .env credentials.
        enabled = os.getenv("LLM_ENABLED", "true").lower() == "true"
        return cls(
            llm_enabled=enabled,
            llm_timeout_seconds=max(.1,min(60,float(os.getenv("LLM_TIMEOUT_SECONDS", "12")))),
            llm_max_output_tokens=max(1,min(8192,int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "1024")))),
            groq_api_key=os.getenv("GROQ_API_KEY") if enabled else None,
            gemini_api_key=os.getenv("GEMINI_API_KEY") if enabled else None,
            groq_model=os.getenv("GROQ_MODEL", cls.groq_model),
            gemini_model=os.getenv("GEMINI_MODEL", cls.gemini_model),
            database_url=os.getenv("DATABASE_URL", cls.database_url),
            checkpoint_path=os.getenv("CHECKPOINT_PATH", cls.checkpoint_path),
            checkpoint_database_url=os.getenv("CHECKPOINT_DATABASE_URL"),
            frontend_origin=os.getenv("FRONTEND_ORIGIN", cls.frontend_origin),
            cookie_secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
            mcp_allowed_origins=tuple(x.strip() for x in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",") if x.strip()),
            gmail_oauth_client_id=os.getenv("GMAIL_OAUTH_CLIENT_ID"),
            gmail_oauth_client_secret=os.getenv("GMAIL_OAUTH_CLIENT_SECRET"),
            github_oauth_client_id=os.getenv("GITHUB_OAUTH_CLIENT_ID"),
            github_oauth_client_secret=os.getenv("GITHUB_OAUTH_CLIENT_SECRET"),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN"),
            telegram_bot_username=os.getenv("TELEGRAM_BOT_USERNAME"),
            vector_path=os.getenv("VECTOR_DB_PATH"),
            document_root=os.getenv("DOCUMENT_ROOT", cls.document_root),
        )
