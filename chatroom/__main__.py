import uvicorn

from .app import create_app
from .config import Config


def main():
    config = Config.from_env()
    print(f"\nCommon Room · open http://127.0.0.1:{config.port}\n", flush=True)
    uvicorn.run(create_app(config), host="127.0.0.1", port=config.port, timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
