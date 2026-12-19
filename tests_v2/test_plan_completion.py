from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from app.application.personal_plan import PersonalPlan
from app.web import DashboardAuthConfig, create_dashboard_app
from app.web.sample import create_sample_dashboard_runtime


PLAN = (
    "# Personal plan\n\n"
    "## Timeline\n\n"
    "The schedule can change.\n\n"
    "- Repeat this\n"
    "  Keep this detail.\n"
    "**Later**\n"
    "1. Repeat this\n\n\n"
    "## Purchase wishlist\n"
    "<!-- private -->\n\n"
    "  + A notebook\n"
    "* [X] A pen\n"
)


class PlanCompletionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "plan.md"
        self.path.write_text(PLAN, encoding="utf-8")
        self.plan = PersonalPlan(self.path)

    def test_completion_targets_exact_row_and_preserves_markdown(self):
        _, revision = self.plan.read()
        self.plan.set_item_completed(0, 5, True, revision)
        self.assertEqual(self.path.read_text(encoding="utf-8"), PLAN.replace("1. Repeat", "1. [x] Repeat"))
        self.assertEqual(self.path.with_suffix(".md.bak").read_text(encoding="utf-8"), PLAN)

        _, revision = self.plan.read()
        self.plan.set_item_completed(0, 5, False, revision)
        self.assertEqual(self.path.read_text(encoding="utf-8"), PLAN.replace("1. Repeat", "1. [ ] Repeat"))

    def test_stale_revision_and_paragraph_do_not_write(self):
        _, revision = self.plan.read()
        with self.assertRaisesRegex(ValueError, "list item"):
            self.plan.set_item_completed(0, 0, True, revision)
        self.plan.set_item_completed(1, 0, True, revision)
        updated = PLAN.replace("  + A notebook", "  + [x] A notebook")
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.plan.set_item_completed(1, 1, False, revision)
        self.assertEqual(self.path.read_text(encoding="utf-8"), updated)
        self.assertTrue(self.plan.sections(updated)[1].private)

    def test_dashboard_completes_and_reopens_items(self):
        runtime = create_sample_dashboard_runtime()
        self.addCleanup(runtime.close)
        app = create_dashboard_app(runtime, DashboardAuthConfig.sample())
        app.state.personal_plan = self.plan
        with TestClient(app, follow_redirects=False) as client:
            login = client.get("/login")
            token = re.search(r'name="csrf_token" value="([^"]+)"', login.text)[1]
            response = client.post("/login", data={
                "csrf_token": token, "password": "sample-only-password", "next": "/goals",
            })
            self.assertEqual(response.status_code, 303)
            initial = client.get("/goals")
            self.assertIn('aria-label="Mark done · Repeat this"', initial.text)
            self.assertIn('aria-label="Undo completion · A pen"', initial.text)

            _, revision = self.plan.read()
            form = {"revision": revision, "section_index": "1", "line_index": "0", "completed": "1"}
            self.assertEqual(client.post("/goals/item", data=form).status_code, 403)
            form["csrf_token"] = re.search(r'name="csrf_token" value="([^"]+)"', initial.text)[1]
            saved = client.post("/goals/item", data=form)
            self.assertEqual(saved.status_code, 303)
            self.assertTrue(saved.headers["location"].endswith("#plan-section-1"))
            page = client.get(saved.headers["location"])
            self.assertIn('class="plan-item-completed"', page.text)
            self.assertIn('aria-label="Undo completion · A notebook"', page.text)

            _, form["revision"] = self.plan.read()
            form["completed"] = "0"
            self.assertEqual(client.post("/goals/item", data=form).status_code, 303)
            self.assertIn('aria-label="Mark done · A notebook"', client.get("/goals").text)
            self.assertIn("  + [ ] A notebook", self.path.read_text(encoding="utf-8"))
