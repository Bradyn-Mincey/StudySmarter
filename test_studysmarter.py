import unittest
from unittest.mock import patch

import Main


class StudySmarterTests(unittest.TestCase):
    def setUp(self):
        Main.tasks = []
        Main.xp = 0
        Main.study_logs = []
        Main.study_plans = []
        Main.deleted_task = None
        Main.save_data = lambda: None

    def test_complete_task_awards_priority_xp_once(self):
        Main.tasks = [{
            "subject": "Math",
            "task": "Homework",
            "notes": "",
            "due_date": "2026-12-31",
            "priority": "High",
            "completed": False,
            "xp_awarded": False,
            "tags": [],
            "recurrence": "None"
        }]

        with patch("builtins.input", return_value="1"):
            Main.complete_task()

        self.assertTrue(Main.tasks[0]["completed"])
        self.assertTrue(Main.tasks[0]["xp_awarded"])
        self.assertEqual(Main.xp, 50)

    def test_weekly_recurrence_creates_next_task(self):
        Main.tasks = [{
            "subject": "Science",
            "task": "Review",
            "notes": "",
            "due_date": "2026-12-31",
            "priority": "Medium",
            "completed": False,
            "xp_awarded": False,
            "tags": [],
            "recurrence": "Weekly"
        }]

        with patch("builtins.input", return_value="1"):
            Main.complete_task()

        self.assertEqual(len(Main.tasks), 2)
        self.assertEqual(Main.tasks[1]["due_date"], "2027-01-07")
        self.assertFalse(Main.tasks[1]["completed"])

    def test_delete_and_undo_restores_task(self):
        Main.tasks = [{
            "subject": "",
            "task": "Reading",
            "notes": "",
            "due_date": "2026-12-31",
            "priority": "Low",
            "completed": False,
            "xp_awarded": False,
            "tags": [],
            "recurrence": "None"
        }]

        with patch("builtins.input", return_value="1"):
            Main.delete_task()
        self.assertEqual(Main.tasks, [])

        Main.undo_delete()
        self.assertEqual(len(Main.tasks), 1)
        self.assertEqual(Main.tasks[0]["task"], "Reading")

    def test_load_data_adds_subtasks_to_legacy_tasks(self):
        import os
        import tempfile

        original_file = Main.DATA_FILE
        with tempfile.TemporaryDirectory() as directory:
            Main.DATA_FILE = os.path.join(directory, "data.json")
            with open(Main.DATA_FILE, "w", encoding="utf-8") as file:
                import json
                json.dump({
                    "xp": 30,
                    "tasks": [{
                        "subject": "Math",
                        "task": "Homework",
                        "due_date": "2026-12-31",
                        "priority": "Medium",
                        "completed": False
                    }],
                    "study_logs": []
                }, file)

            Main.load_data()
            self.assertEqual(Main.tasks[0]["subtasks"], [])
            self.assertFalse(Main.tasks[0]["completed"])
            self.assertEqual(Main.xp, 30)

        Main.DATA_FILE = original_file

    def test_load_data_preserves_study_plan_metadata(self):
        import os
        import tempfile

        original_file = Main.DATA_FILE
        with tempfile.TemporaryDirectory() as directory:
            Main.DATA_FILE = os.path.join(directory, "data.json")
            with open(Main.DATA_FILE, "w", encoding="utf-8") as file:
                import json
                json.dump({
                    "xp": 0,
                    "tasks": [],
                    "study_logs": [],
                    "study_plans": [{
                        "id": "calculus-1",
                        "name": "Calculus Final",
                        "subject": "Calculus",
                        "exam_date": "2027-01-31",
                        "weekly_hours": 7,
                        "topics": ["Integrals"]
                    }]
                }, file)

            Main.load_data()
            self.assertEqual(len(Main.study_plans), 1)
            self.assertEqual(Main.study_plans[0]["subject"], "Calculus")

        Main.DATA_FILE = original_file


if __name__ == "__main__":
    unittest.main()
