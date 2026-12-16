"""Home Journal shares deployment ordering, recovery and exact installer policy."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "import"))
from project_profiles import HOME_JOURNAL, PROJECTS, FINANCE
from project_deployment import Coordinator, Deployments, Installer, unpack
from test_jdg_deployment import FakeBackend, archive

try:
    from project_ui import register
    from flask import Flask
except ImportError:
    Flask = None


class JournalDeployment(unittest.TestCase):
    def test_review_approval_recovery_and_project_lock(self):
        for project in (HOME_JOURNAL, FINANCE):
            with self.subTest(project=project.id):
                self.exercise_project(project)

    def exercise_project(self, project):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = []
            backend = FakeBackend()
            backend.target["version"] = "0.2.0"
            backend.integration = lambda release, version: archive(
                version, project=project
            )
            ha = lambda action, job: events.append(action)
            dashboard = type(
                "Dashboard",
                (),
                {
                    "snapshot": lambda *args: {},
                    "apply": lambda *args: events.append("dashboard"),
                    "finish": lambda *args: None,
                },
            )()
            coordinator = Coordinator(root / "state")
            manager = Deployments(
                root / "state",
                Installer(root, project),
                backend,
                ha,
                dashboard,
                project,
                coordinator,
                sleep=lambda _: None,
            )
            manager._launch = lambda: None
            job = manager._review(
                {
                    "schema_version": 2,
                    "project": project.id,
                    "backend_version": "0.2.0",
                    "integration_version": "0.2.0",
                },
                "c" * 40,
                {},
            )
            self.assertEqual(events, ["current_version", "check"])
            self.assertFalse(any(path == "/jobs" for path, _ in backend.calls))
            manager.approve(job["id"], job["review_hash"])
            with self.assertRaises(ValueError):
                coordinator.claim("jdg", "d" * 32)
            recovered = Deployments(
                root / "state",
                manager.installer,
                backend,
                ha,
                dashboard,
                project,
                coordinator,
                sleep=lambda _: None,
            )
            recovered._run()
            self.assertEqual(recovered.read()["status"], "success")
            self.assertEqual(
                events,
                [
                    "current_version",
                    "check",
                    "check",
                    "takeover",
                    "restart",
                    "verify",
                    "dashboard",
                    "verify",
                ],
            )
            self.assertIsNone(coordinator.owner())
            self.assertEqual(
                {p.relative_to(manager.installer.target).as_posix() for p in manager.installer.target.rglob("*") if p.is_file()}, project.files
            )
            self.assertFalse((root / "custom_components/jdg_ksiegowy").exists())

    def test_finance_package_is_scoped(self):
        for extra in ("translations/README.md", "foreign.py", "../other.json"):
            data, checksum = archive("0.2.0", extra, FINANCE)
            with self.assertRaises(ValueError):
                unpack(data, checksum, "0.2.0", FINANCE)

    def test_rejects_another_project_package(self):
        data, checksum = archive()
        with self.assertRaises(ValueError):
            unpack(data, checksum, "0.2.0", HOME_JOURNAL)

    @unittest.skipIf(Flask is None, "Flask unavailable")
    def test_application_visible_before_bootstrap_and_live_version_after(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = Flask(__name__)
            backend = FakeBackend()
            legacy = {"missing_version": False}

            def ws(*args, **kwargs):
                if args[0] == "home_journal/version" and legacy["missing_version"]:
                    raise ValueError("Unknown legacy WS command")
                return {"version": "0.1.0", "loaded": True}

            manager = register(
                app,
                object(),
                ws,
                root,
                Coordinator(root / "state"),
                config_directory=root,
                directory=root / "state",
                backend_factory=lambda _: backend,
            )
            overview = app.extensions["project_overview"]
            targets = {
                "home_journal": {
                    "backend_version": "0.2.0",
                    "integration_version": "0.2.0",
                }
            }
            self.assertIn("Finanse", app.test_client().get("/projects/finance/").text)
            self.assertEqual(set(PROJECTS), {"jdg", "home_journal", "finance"})
            row = next(r for r in overview(targets) if r["id"] == "home_journal")
            self.assertEqual(row["state"], "unconfigured")
            self.assertIn(
                "Dziennik domu", app.test_client().get("/projects/home_journal/").text
            )
            (root / "home_journal.json").write_text("{}")
            row = next(r for r in overview(targets) if r["id"] == "home_journal")
            self.assertEqual(row["state"], "update")
            self.assertEqual(row["components"][0]["current"], "0.1.0")
            self.assertIsNone(manager("home_journal").read())
            legacy["missing_version"] = True
            row = next(r for r in overview(targets) if r["id"] == "home_journal")
            self.assertEqual(row["state"], "update")
            self.assertIsNone(row["components"][1]["current"])

            self.assertNotIn(
                "HACS", app.test_client().get("/projects/home_journal/").text
            )
