"""python -m secure_hub      (from the hub folder; stop it with Ctrl+C)"""
import os
import sys

import uvicorn

from . import config, sandbox
from .web import create_app
from .workflows import Hub


def run(settings: config.Config) -> None:
    """Serve until interrupted. The lifespan in web.py locks the vault and stops the subsystems on the way out."""
    os.umask(0o077)
    app = create_app(Hub(settings))
    if not sandbox.available():
        print("Warning: there is no working OS sandbox here. " + (
            "No subsystem will be started. ALLOW_NO_SANDBOX=1 in hub/.env accepts the risk of running without it."
            if sys.platform == "darwin" and not settings.allow_no_sandbox else
            "Subsystems are only held back by an in-process guard."))
    print("Open this address in a browser on this computer. It holds the key to this run, so do not share it.\n"
          f"  http://127.0.0.1:{settings.port}/#key={app.state.launch_key}\nCtrl+C stops the hub.", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=settings.port, access_log=False,
                server_header=False, proxy_headers=False, ws="none", log_level="warning",
                timeout_graceful_shutdown=5)


def main() -> int:
    try:
        run(config.load())
    except config.ConfigError as e:
        print(f"Not started: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
