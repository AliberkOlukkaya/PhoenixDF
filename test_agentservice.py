import unittest
import os
import sqlite3
import tempfile
from unittest.mock import patch

import agentservice


class AgentPlanTests(unittest.TestCase):
    def test_disallowed_tool_is_rejected(self):
        with self.assertRaises(ValueError):
            agentservice.validate_agent_plan({
                "goal": "test", "steps": [{"tool": "run_python", "arguments": {}}]
            })

    def test_more_than_eight_steps_is_rejected(self):
        steps = [{"tool": "summarize_document", "arguments": {}}] * 9
        with self.assertRaises(ValueError):
            agentservice.validate_agent_plan({"goal": "test", "steps": steps})

    def test_arguments_must_be_dictionary(self):
        with self.assertRaises(ValueError):
            agentservice.validate_agent_plan({
                "goal": "test",
                "steps": [{"tool": "generate_quiz", "arguments": []}],
            })

    def test_quiz_count_boundaries(self):
        for count in (0, 31, True, "10"):
            with self.subTest(count=count), self.assertRaises(ValueError):
                agentservice.validate_agent_plan({
                    "goal": "test",
                    "steps": [{"tool": "generate_quiz",
                               "arguments": {"question_count": count}}],
                })
        plan = agentservice.validate_agent_plan({
            "goal": "test",
            "steps": [{"tool": "generate_quiz", "arguments": {}}],
        })
        self.assertEqual(plan["steps"][0]["arguments"]["question_count"], 10)

    def test_invalid_json_plan_is_rejected(self):
        with self.assertRaises(ValueError):
            agentservice._parse_plan('{"goal": broken}')

    def test_successful_plan_runs_in_order(self):
        calls = []

        def fake_llm(prompt):
            calls.append(prompt)
            return f"result-{len(calls)}"

        plan = {
            "goal": "Özet ve plan",
            "steps": [
                {"tool": "summarize_document", "arguments": {}},
                {"tool": "create_study_plan", "arguments": {"days": 7}},
            ],
        }
        result = agentservice.execute_agent_plan(
            plan, "context", services={"llm": fake_llm}
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            [step["tool"] for step in result["steps"]],
            ["summarize_document", "create_study_plan"],
        )
        self.assertEqual(len(calls), 2)

    def test_execution_stops_after_failure(self):
        calls = []

        def failing_llm(prompt):
            calls.append(prompt)
            raise RuntimeError("private stack detail")

        plan = {
            "goal": "test",
            "steps": [
                {"tool": "summarize_document", "arguments": {}},
                {"tool": "generate_quiz", "arguments": {}},
            ],
        }
        result = agentservice.execute_agent_plan(
            plan, "context", services={"llm": failing_llm}
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["steps"]), 1)
        self.assertNotIn("private stack detail", result["error_message"])


class AgentRouteTests(unittest.TestCase):
    def test_other_users_document_is_rejected(self):
        import app as webapp

        webapp.app.config.update(TESTING=True, SECRET_KEY="test")
        with webapp.app.test_client() as client:
            with client.session_transaction() as session:
                session["user_id"] = 99
            with patch.object(webapp, "get_document_by_id", return_value=None), \
                    patch.object(webapp, "create_agent_plan") as planner:
                response = client.post(
                    "/document/123/agent", data={"question": "Özetle"}
                )
                self.assertEqual(response.status_code, 404)
                planner.assert_not_called()


class AgentRunDatabaseTests(unittest.TestCase):
    def test_agent_run_queries_enforce_user_ownership(self):
        import database

        handle, path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            with patch.object(database, "DATABASE_NAME", path):
                database.create_table()
                connection = sqlite3.connect(path)
                connection.execute(
                    "INSERT INTO users (id, username, email, password_hash) VALUES (1, 'u1', 'u1@test', 'x')"
                )
                connection.execute(
                    "INSERT INTO users (id, username, email, password_hash) VALUES (2, 'u2', 'u2@test', 'x')"
                )
                connection.execute(
                    "INSERT INTO documents (id, user_id, file_name) VALUES (10, 1, 'test.pdf')"
                )
                connection.commit()
                connection.close()

                run_id = database.save_agent_run(
                    1, 10, "Özetle",
                    {"goal": "Özetle", "steps": [
                        {"tool": "summarize_document", "arguments": {}}
                    ]},
                )
                self.assertIsNotNone(database.get_agent_run_by_id(run_id, 1))
                self.assertIsNone(database.get_agent_run_by_id(run_id, 2))
                self.assertFalse(database.update_agent_run_result(
                    run_id, 2, {}, "completed"
                ))
                self.assertTrue(database.update_agent_run_result(
                    run_id, 1, {"status": "completed"}, "completed"
                ))
        finally:
            os.remove(path)


if __name__ == "__main__":
    unittest.main()
