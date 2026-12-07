import asyncio
import os
import signal
from app.database.database import initialize
from app.runtime.build import build_worker
from app.scheduler.scheduler import Scheduler

async def main():
    initialize()
    worker = build_worker()
    scheduler = Scheduler()
    scheduler.register_interval('release-poll', 'poll_releases', {}, int(os.getenv('RELEASE_POLL_SECONDS', '900')), priority=95)
    channel_id = os.getenv('YOUTUBE_CHANNEL_ID')
    oauth_ready = (
        bool(os.getenv("YOUTUBE_REFRESH_TOKEN") and os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET"))
        or os.path.exists("data/secrets/youtube_token.json")
    )
    if channel_id and oauth_ready:
        scheduler.register_interval('analytics-daily', 'collect_analytics', {'channel_id': channel_id}, int(os.getenv('ANALYTICS_POLL_SECONDS', '21600')), priority=40)
    scheduler.register_interval('content-planner', 'plan_content', {'limit': 20}, int(os.getenv('PLANNER_POLL_SECONDS', '1800')), priority=85)
    if os.getenv("MUSIC_ENABLED", "0") == "1":
        scheduler.register_interval('music-planner', 'plan_music', {'limit': int(os.getenv('MUSIC_BATCH_LIMIT', '3')), 'force': os.getenv('MUSIC_REPEAT_RELEASES', '0') == '1'}, int(os.getenv('MUSIC_POLL_SECONDS', '86400')), priority=70)
    # Mixes are built from already-published catalogue entries, so they remain
    # schedulable even when creation of new tracks is paused.
    if channel_id and oauth_ready:
        from app.content.music_genres import GENRES
        configured_genres = [
            item.strip().lower().replace("-", "_")
            for item in os.getenv("MUSIC_MIX_GENRES", ",".join(GENRES)).split(",")
            if item.strip()
        ]
        for genre in configured_genres:
            if genre not in GENRES:
                raise ValueError(f"Unsupported MUSIC_MIX_GENRES entry: {genre}")
            scheduler.register_monthly(
                f"monthly-music-mix-{genre}", "compile_monthly_music_mix",
                {"genre": genre, "channel_id": channel_id,
                 "target_seconds": int(os.getenv("MUSIC_MIX_TARGET_SECONDS", "1800"))},
                priority=60,
            )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, worker.stop)
        except (NotImplementedError, RuntimeError):
            pass

    async def tick():
        while not worker._stop.is_set():
            try:
                scheduler.run_due(limit=10)
            except Exception:
                import logging
                logging.getLogger(__name__).exception('scheduler tick failed')
            try:
                await asyncio.wait_for(worker._stop.wait(), timeout=float(os.getenv('SCHEDULER_TICK_SECONDS', '5')))
            except asyncio.TimeoutError:
                pass

    task = asyncio.create_task(tick())
    try:
        await worker.run_forever()
    finally:
        worker.stop()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

if __name__ == '__main__':
    asyncio.run(main())
