"""Start Linuxplorer.

The bind address and port come from Settings (stored in .state/config.json). LINUXPLORER_HOST and
LINUXPLORER_PORT override them for one run, which is what tests and containers use.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

import uvicorn

from app import config

if __name__ == "__main__":
    host = os.getenv("LINUXPLORER_HOST") or config.get("host")
    try:
        port = int(os.getenv("LINUXPLORER_PORT") or config.get("port"))
    except ValueError:
        port = config.get("port")
    os.environ["LINUXPLORER_BOUND_HOST"] = host
    os.environ["LINUXPLORER_BOUND_PORT"] = str(port)
    shown = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    print(f"\n  Linuxplorer  →  http://{shown}:{port}\n", flush=True)
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=False,
        timeout_graceful_shutdown=5,
        timeout_keep_alive=15,
        limit_concurrency=256,
        server_header=False,
        proxy_headers=True,
    )
