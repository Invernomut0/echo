"""Sidebar badges: how many new things each section has since it was last opened."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from echo.autonomy import store as beats
from echo.core import news
from echo.gallery import store as gallery
from echo.memory.goals import goal_store


async def test_counts_what_is_newer_than_the_last_visit(db):
    before = (datetime.now(UTC) - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    await gallery.add(title="Io", explanation="", kind="self_portrait", svg="<svg/>")
    # Started before the visit, finished after: it is news from when it is written.
    await beats.add(started_at="2020-01-01T00:00:00+00:00", finished_at=beats.now(), status="acted")
    await beats.add(started_at=beats.now(), finished_at=beats.now(), status="rested")  # resting is not news
    await goal_store.create(title="Imparare", description="")
    after = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()

    assert await news.counts({"gallery": before, "autonomy": before, "goals": before}) == {
        "gallery": 1, "autonomy": 1, "goals": 1}
    assert await news.counts({"gallery": after, "autonomy": after, "goals": after}) == {
        "gallery": 0, "autonomy": 0, "goals": 0}


async def test_unknown_sections_and_bad_times_are_ignored(db):
    assert await news.counts({"bogus": "2020-01-01T00:00:00Z", "gallery": "yesterday"}) == {"gallery": 0}


async def test_only_failed_scheduled_runs_are_news(db):
    from echo.core.db import get_session_factory
    from echo.cron.models import CronRunRow

    before = datetime.now(UTC) - timedelta(minutes=1)
    long_ago = before - timedelta(hours=2)
    async with get_session_factory()() as session:
        session.add_all([
            CronRunRow(task_id="t", started_at=long_ago, finished_at=datetime.now(UTC), status="error"),
            CronRunRow(task_id="t", started_at=long_ago, finished_at=datetime.now(UTC), status="success"),
            CronRunRow(task_id="t", started_at=long_ago, finished_at=long_ago, status="error"),
        ])
        await session.commit()
    assert await news.counts({"cron": before.isoformat()}) == {"cron": 1}
