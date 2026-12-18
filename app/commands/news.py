from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from pathlib import Path

from app.core.logging import configure_logging
from app.core.scheduler import ApplicationScheduler
from app.modules.news.collector import PipelineResult
from app.modules.news.config import NewsSettings, load_topics, load_watchlist
from app.modules.news.digest import build_digest
from app.modules.news.factory import create_pipeline
from app.modules.news.sources.sample import SampleNewsSource
from app.core.config import PROJECT_ROOT
from app.operations.safety import require_isolated_database


LOGGER = logging.getLogger(__name__)
NEWS_COMMANDS = frozenset({"run", "check-once", "digest", "test-discord"})


def register_news_commands(subparsers: argparse._SubParsersAction) -> None:
    """Register the prototype-compatible news CLI surface."""
    subparsers.add_parser("run", help="Continuously monitor news and send alerts")
    check = subparsers.add_parser("check-once", help="Run one news collection cycle")
    check.add_argument(
        "--sample",
        action="store_true",
        help="Use safe built-in sample stories instead of live providers",
    )
    check.add_argument(
        "--no-alerts",
        action="store_true",
        help="Print and store stories without sending Discord alerts",
    )
    digest = subparsers.add_parser("digest", help="Print the latest 24-hour news digest")
    digest.add_argument("--send", action="store_true", help="Also send the digest to Discord")
    subparsers.add_parser("test-discord", help="Send a harmless webhook test")


def print_result(result: PipelineResult) -> None:
    print(
        f"Collected {result.collected}; new {result.new_articles}; "
        f"relevant stories {result.relevant_stories}; "
        f"duplicates {result.duplicate_stories}; alerts sent {result.alerts_sent}."
    )
    for story in result.stories:
        article = story.primary
        related = article.related_tickers + article.related_topics
        print(f"\n[{article.importance}/5] {article.headline}")
        print(f"Category: {article.category} | Related: {', '.join(related)}")
        print(article.summary)
        print(f"Why it matters: {article.why_matters}")
        print(article.url)
        if len(story.source_links) > 1:
            print(f"Covered by {len(story.source_links)} sources in this check.")
    if result.failures:
        print("\nUnavailable services (the check continued):")
        for failure in result.failures:
            print(f"- {failure}")


def run_news_command(args: argparse.Namespace) -> int:
    try:
        settings = NewsSettings.from_env()
        configure_logging(settings)
        watchlist = load_watchlist()
        topics = load_topics()
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    sample_directory: tempfile.TemporaryDirectory[str] | None = None
    if getattr(args, "sample", False):
        sample_directory = tempfile.TemporaryDirectory(prefix="personal-ops-news-")
        settings.database_path = Path(sample_directory.name) / "sample.db"
        require_isolated_database(settings.database_path, PROJECT_ROOT / "data" / "personal_ops.db")
        sources = [SampleNewsSource()]
    else:
        sources = None
    pipeline, database, notifier = create_pipeline(settings, watchlist, topics, sources)

    if args.command == "check-once":
        try:
            result = pipeline.check_once(
                send_alerts=not args.no_alerts and not args.sample
            )
            print_result(result)
            return 0
        finally:
            if sample_directory is not None:
                sample_directory.cleanup()

    if args.command == "digest":
        text = build_digest(database, watchlist, settings.timezone)
        print(text)
        if args.send and settings.offline:
            print("Provider unavailable: offline mode blocks Discord delivery.", file=sys.stderr)
            return 4
        if args.send:
            try:
                notifier.send_message(text)
                print("\nDigest sent to Discord.")
            except Exception as exc:
                print(f"Could not send digest: {exc}", file=sys.stderr)
                return 1
        return 0

    if args.command == "test-discord":
        if settings.offline:
            print("Provider unavailable: offline mode blocks Discord delivery.", file=sys.stderr)
            return 4
        try:
            notifier.send_message(
                "✅ Personal Ops news module is connected. "
                "This is a harmless test message."
            )
            print("Test message sent successfully.")
            return 0
        except Exception as exc:
            print(f"Could not send test message: {exc}", file=sys.stderr)
            return 1

    def scheduled_check() -> None:
        LOGGER.info("Starting scheduled news check")
        print_result(pipeline.check_once(send_alerts=True))

    def scheduled_digest() -> None:
        text = build_digest(database, watchlist, settings.timezone)
        if notifier.configured:
            try:
                notifier.send_message(text)
                LOGGER.info("Daily digest sent")
            except Exception as exc:
                LOGGER.warning("Could not send daily digest: %s", exc)
        else:
            LOGGER.info("Daily digest (Discord is not configured):\n%s", text)

    scheduler = ApplicationScheduler(settings.timezone)
    scheduler.add_interval_job(
        "news-check", settings.poll_interval_minutes, scheduled_check
    )
    scheduler.add_daily_job(
        "daily-news-digest",
        settings.digest_hour,
        settings.digest_minute,
        scheduled_digest,
    )
    print(
        f"Monitoring every {settings.poll_interval_minutes} minutes. "
        f"Daily digest: {settings.digest_hour:02d}:{settings.digest_minute:02d} "
        f"{settings.timezone}. Press Ctrl+C to stop."
    )
    scheduled_check()
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("\nStopped.")
    return 0
