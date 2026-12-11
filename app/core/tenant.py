import time
from urllib.parse import urlparse

from fastapi import Request

# Simple in-memory TTL cache for tenant domain resolution (avoids Redis requirement in Free Tier MVP)
_TENANT_CACHE_TTL_SECONDS = 60.0
_tenant_domain_cache: dict[str, tuple[float, dict]] = {}


def extract_request_domain(request: Request) -> str:
    """Resolve the church custom domain from explicit header, Origin, or Host."""
    explicit = request.headers.get("X-Tenant-Domain")
    if explicit:
        return explicit.strip().lower().split(":")[0]

    origin = request.headers.get("Origin")
    if origin:
        parsed = urlparse(origin)
        if parsed.hostname:
            return parsed.hostname.lower()

    host = request.headers.get("Host", "localhost")
    return host.strip().lower().split(":")[0]


def get_cached_tenant_config(domain: str) -> dict | None:
    entry = _tenant_domain_cache.get(domain)
    if not entry:
        return None
    expires_at, data = entry
    if time.monotonic() > expires_at:
        _tenant_domain_cache.pop(domain, None)
        return None
    return data


def set_cached_tenant_config(domain: str, data: dict) -> None:
    _tenant_domain_cache[domain] = (time.monotonic() + _TENANT_CACHE_TTL_SECONDS, data)


def invalidate_tenant_cache(domain: str | None = None) -> None:
    if domain:
        _tenant_domain_cache.pop(domain.lower(), None)
    else:
        _tenant_domain_cache.clear()
