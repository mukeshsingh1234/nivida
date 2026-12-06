"""Checks every portal. Run this file directly for a single check."""
import threading
import time
import traceback
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

import notifier
from collectors import SOURCE_NAMES, collect
from processor import connect, now, process, record_run

INTERVAL_MINUTES = 10
next_check = None
lock = threading.Lock()


def run_all():
    if not lock.acquire(blocking=False):
        return  # a check is already running
    try:
        db = connect()
        read_today = {row["source"] for row in db.execute(
            "SELECT DISTINCT source FROM runs WHERE status='ok' AND started_at >= ?", (now()[:10],))}
        with ThreadPoolExecutor(8) as pool:
            jobs = {pool.submit(collect, s, full=s not in read_today): s for s in SOURCE_NAMES}
            for job in as_completed(jobs):
                source = jobs[job]
                try:
                    count = process(db, source, job.result(), ["dashboard"])
                    print(f"{SOURCE_NAMES[source]}: {count} new", flush=True)
                except Exception as error:  # one bad portal must not stop the others
                    db.rollback()
                    record_run(db, source, getattr(error, "status", "error"), error=str(error))
                    print(f"{SOURCE_NAMES[source]}: {error}", flush=True)
        try:
            notifier.send_alerts(db)
        except Exception as error:
            print(f"Email alerts failed: {error}", flush=True)
        db.close()
    finally:
        lock.release()


def run_forever():
    global next_check
    while True:
        try:
            run_all()
        except Exception:  # keep checking, whatever went wrong this time
            traceback.print_exc()
        next_check = (datetime.now() + timedelta(minutes=INTERVAL_MINUTES)).isoformat(timespec="seconds")
        time.sleep(INTERVAL_MINUTES * 60)


if __name__ == "__main__":
    run_all()
