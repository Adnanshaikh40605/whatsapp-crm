"""Shared CORS defaults for WhatsFlow + external embed CRMs (PestControl CRM, etc.)."""

# Always allowed — merged with CORS_ALLOWED_ORIGINS from Railway / .env
DEFAULT_CORS_ORIGINS = (
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
    # Production CRM frontends
    "https://whatsap-crm-frontend.vercel.app",
    "https://www.driveronhire.ai",
    "https://driveronhire.ai",
    # External / embed CRM frontends
    "https://pestcontrol-crm-frontend.vercel.app",
    "https://dohadminpanel.vercel.app",
)

# Allow Vercel preview deployments of the CRM frontend (whatsap-crm-frontend-*.vercel.app)
DEFAULT_CORS_ORIGIN_REGEXES = (
    r"^https://whatsap-crm-frontend(-[a-z0-9-]+)?\.vercel\.app$",
    r"^https://pestcontrol-crm-frontend(-[a-z0-9-]+)?\.vercel\.app$",
)


def merge_cors_origins(env_list: list[str] | tuple[str, ...] | None = None) -> list[str]:
    """Combine hardcoded embed origins with values from the CORS_ALLOWED_ORIGINS env var."""
    extra = [origin.strip() for origin in (env_list or []) if origin and origin.strip()]
    return sorted({*DEFAULT_CORS_ORIGINS, *extra})


def merge_cors_origin_regexes(env_list: list[str] | tuple[str, ...] | None = None) -> list[str]:
    """Combine hardcoded preview regexes with CORS_ALLOWED_ORIGIN_REGEXES from env."""
    extra = [pattern.strip() for pattern in (env_list or []) if pattern and pattern.strip()]
    return list({*DEFAULT_CORS_ORIGIN_REGEXES, *extra})
