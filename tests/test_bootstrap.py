import ast
from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


class BootstrapLayoutTests(unittest.TestCase):
    def test_compose_runs_three_services_and_two_distribution_replicas(self):
        compose_file = ROOT / "docker-compose.yml"
        self.assertTrue(compose_file.is_file(), "Compose manifest is missing")
        compose = yaml.safe_load(compose_file.read_text(encoding="utf-8"))
        services = compose["services"]
        for name in ("registry", "distribution-a", "distribution-b", "report"):
            service = services[name]
            self.assertTrue((ROOT / service["build"]["dockerfile"]).is_file())
            self.assertEqual(
                service["depends_on"]["bootstrap"]["condition"],
                "service_completed_successfully",
            )
            self.assertNotIn("rabbitmq", service["depends_on"])
        self.assertEqual(services["distribution-a"]["build"], services["distribution-b"]["build"])
        self.assertIn("pg-data:/var/lib/postgresql/data", services["postgres"]["volumes"])
        self.assertIn("rabbit-data:/var/lib/rabbitmq", services["rabbitmq"]["volumes"])

    def test_workers_are_independent_from_http_services(self):
        compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        services = compose["services"]
        for name, module in (
            ("outbox-relay", "distribution.relay"),
            ("report-worker", "report.consumer"),
        ):
            self.assertIn(name, services)
            self.assertEqual(services[name]["command"], ["python", "-m", module])
            self.assertIn("AMQP_URL", services[name]["environment"])
        self.assertNotIn("report-worker", services["report"]["depends_on"])

    def test_startup_python_and_migration_are_present(self):
        for filename in (
            "registry/main.py",
            "distribution/main.py",
            "report/main.py",
            "common/database.py",
            "common/service.py",
            "scripts/seed.py",
        ):
            path = ROOT / filename
            self.assertTrue(path.is_file(), f"{filename} is missing")
            ast.parse(path.read_text(encoding="utf-8"), filename=filename)
        migrations = sorted((ROOT / "db" / "migrations").glob("*.sql"))
        self.assertTrue(migrations, "No initial SQL migration")


if __name__ == "__main__":
    unittest.main()
