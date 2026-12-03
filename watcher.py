"""Poll the chain for pending order deposits.

    python watcher.py --once      # single pass, good for cron
    python watcher.py             # loop every 60 seconds

On Vercel use the cron route instead: GET /api/cron/check-deposits
"""
import sys
import time

from app import create_app
from deposits import check_pending

app = create_app()


def run_once() -> dict:
    with app.app_context():
        result = check_pending()
    print(f"scanned {result['scanned']} pending orders, detected {len(result['detected'])}")
    for ref in result["detected"]:
        print(f"  deposit detected: {ref}")
    return result


if __name__ == "__main__":
    if "--once" in sys.argv:
        run_once()
    else:
        while True:
            run_once()
            time.sleep(60)
