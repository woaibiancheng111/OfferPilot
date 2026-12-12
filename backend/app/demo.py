"""Run the API with a local SQLite database and a synthetic provider, without API keys."""

import os
from pathlib import Path


def main():
    import uvicorn

    data = Path(__file__).resolve().parents[1] / "var"
    data.mkdir(exist_ok=True)
    os.environ["DEMO_MODE"] = "true"
    os.environ["LLM_VENDOR"] = "demo"
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + (data / "demo.sqlite").as_posix()
    from app.config import get_settings

    get_settings.cache_clear()
    print("Offline synthetic demo: http://127.0.0.1:18088/docs", flush=True)
    uvicorn.run("app.main:app", host="127.0.0.1", port=18088)


if __name__ == "__main__":
    main()
