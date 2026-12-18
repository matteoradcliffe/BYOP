import tempfile
import unittest
from pathlib import Path

from app.application.personal_plan import PersonalPlan, PersonalPlanReports
from app.core.actors import ActorContext, ActorSource, AuthorizationError, OwnerAuthorizationPolicy


class TimelineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        plan_path = Path(directory.name) / "plan.md"
        plan_path.write_text(
            "# Plan\n\n"
            "## Milestones\nFinish the prototype.\n\n"
            "## 2036\nStart the next project.\n\n"
            "## Autumn 2040\nReview long-term goals.\n\n"
            "## winter 2040–2041 break\nSchedule a planning session.\n\n"
            "## Planning notes\nKeep goals flexible.\n\n"
            "## Spring 2042\n<!-- private -->\nPrivate milestone.\n\n"
            "## Purchase wishlist\nReplacement notebook.\n\n"
            "## Reference material\nUnrelated notes.\n",
            encoding="utf-8",
        )
        self.actor = ActorContext.local_cli()
        self.reports = PersonalPlanReports(PersonalPlan(plan_path), OwnerAuthorizationPolicy())

    def test_timeline_uses_generic_title_and_plan_dates(self):
        report = self.reports.timeline(self.actor)

        self.assertEqual(report.blocks[0].splitlines()[0], "**Timeline**")
        self.assertEqual(
            [block.splitlines()[0] for block in report.blocks[1:-1]],
            ["**Milestones**", "**2036**", "**Autumn 2040**",
             "**winter 2040–2041 break**", "**Planning notes**"],
        )
        self.assertNotIn("Private milestone.", report.as_text())

    def test_wishlist_still_uses_its_own_section(self):
        report = self.reports.wishlist(self.actor)

        self.assertEqual(report.blocks[1:-1], ("**Purchase wishlist**\nReplacement notebook.",))

    def test_unauthorized_discord_actor_cannot_read_timeline(self):
        actor = ActorContext("guest", "Guest", ActorSource.DISCORD)

        with self.assertRaises(AuthorizationError):
            self.reports.timeline(actor)
