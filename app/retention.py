"""Delete recordings' videos and frames once they are older than RETENTION_DAYS.

The row and its report stay, so an old link from Lark still opens and says the
video was deleted instead of a 404. Runs in a background thread started by main.
"""

import logging
import shutil
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import select

from app import config
from app.db import Session
from app.frames import frames_dir
from app.models import Recording
from app.storage import get_storage

log = logging.getLogger(__name__)

CHECK_EVERY_SECONDS = 3600


def purge_expired() -> int:
    """-> how many recordings had their video deleted."""
    if config.RETENTION_DAYS <= 0:
        return 0
    cutoff = datetime.utcnow() - timedelta(days=config.RETENTION_DAYS)
    count = 0
    with Session() as s:
        recs = s.scalars(
            select(Recording).where(Recording.created_at < cutoff, Recording.frames_status != "expired")
        ).all()
        for rec in recs:
            # The upload always keeps a local copy, even when the video also went to OSS.
            (config.LOCAL_STORAGE_DIR / f"recordings/{rec.slug}.mp4").unlink(missing_ok=True)
            if rec.video_key and config.STORAGE_BACKEND != "local":
                get_storage().delete(rec.video_key)
            shutil.rmtree(frames_dir(rec.slug), ignore_errors=True)
            rec.video_key, rec.frames_status, rec.frame_count = None, "expired", 0
            s.commit()
            count += 1
            log.info("retention: deleted the video of %s (recorded %s UTC)", rec.slug, rec.created_at)
    return count


def _loop() -> None:
    while True:
        try:
            purge_expired()
        except Exception:
            log.exception("retention: purge failed; will retry")
        time.sleep(CHECK_EVERY_SECONDS)


def start() -> None:
    if config.RETENTION_DAYS <= 0:
        log.info("retention: off (RETENTION_DAYS=0), videos are kept forever")
        return
    log.info("retention: videos older than %d days are deleted, checked every hour", config.RETENTION_DAYS)
    threading.Thread(target=_loop, name="retention", daemon=True).start()
