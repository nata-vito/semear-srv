import asyncio
import sys

import uvicorn

from app.core.config import get_settings


def main() -> None:
    settings = get_settings()
    if sys.platform == "win32" and not settings.async_database_url.startswith("sqlite"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=settings.DEBUG,
    )


if __name__ == "__main__":
    main()
