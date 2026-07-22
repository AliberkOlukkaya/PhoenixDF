import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import database


class ChatDatabaseTests(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        self.db_patch = patch.object(database, "DATABASE_NAME", self.path)
        self.db_patch.start()
        database.create_table()
        connection = sqlite3.connect(self.path)
        connection.executemany(
            "INSERT INTO users (id, username, email, password_hash) VALUES (?, ?, ?, 'x')",
            [(1, "user1", "u1@test"), (2, "user2", "u2@test")],
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.db_patch.stop()
        os.remove(self.path)

    def test_user_can_create_and_switch_sessions(self):
        first = database.create_chat_session(1)
        second = database.create_chat_session(1, title="İkinci")
        self.assertEqual(database.get_chat_session_by_id(first, 1)["id"], first)
        self.assertEqual(database.get_chat_session_by_id(second, 1)["title"], "İkinci")
        self.assertEqual(len(database.get_chat_sessions_by_user(1)), 2)

    def test_messages_stay_in_their_session(self):
        first = database.create_chat_session(1)
        second = database.create_chat_session(1)
        database.save_chat_message(first, 1, "user", "first only")
        database.save_chat_message(second, 1, "user", "second only")
        self.assertEqual(database.get_chat_messages(first, 1)[0]["content"], "first only")
        self.assertEqual(database.get_chat_messages(second, 1)[0]["content"], "second only")

    def test_other_user_cannot_read_or_write(self):
        chat_id = database.create_chat_session(1)
        self.assertIsNone(database.get_chat_session_by_id(chat_id, 2))
        with self.assertRaises(PermissionError):
            database.save_chat_message(chat_id, 2, "user", "forbidden")
        self.assertEqual(database.get_chat_messages(chat_id, 2), [])

    def test_rename_archive_and_delete(self):
        chat_id = database.create_chat_session(1)
        self.assertTrue(database.update_chat_session_title(chat_id, 1, "Yeni Başlık"))
        self.assertEqual(database.get_chat_session_by_id(chat_id, 1)["title"], "Yeni Başlık")
        self.assertTrue(database.archive_chat_session(chat_id, 1))
        self.assertEqual(database.get_chat_sessions_by_user(1), [])
        self.assertEqual(len(database.get_chat_sessions_by_user(1, True)), 1)
        self.assertTrue(database.delete_chat_session(chat_id, 1))
        self.assertIsNone(database.get_chat_session_by_id(chat_id, 1))


class ChatRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app
        cls.webapp = app

    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        self.db_patch = patch.object(database, "DATABASE_NAME", self.path)
        self.db_patch.start()
        database.create_table()
        connection = sqlite3.connect(self.path)
        connection.executemany(
            "INSERT INTO users (id, username, email, password_hash) VALUES (?, ?, ?, 'x')",
            [(1, "user1", "u1@test"), (2, "user2", "u2@test")],
        )
        connection.execute(
            "INSERT INTO documents (id, user_id, file_name, pdf_text) VALUES (10, 1, 'doc.pdf', 'PDF SECRET SOURCE')"
        )
        connection.execute(
            "INSERT INTO document_chunks (document_id, chunk_index, chunk_text) VALUES (10, 0, 'chunk')"
        )
        connection.commit()
        connection.close()
        self.webapp.app.config.update(TESTING=True, SECRET_KEY="test")
        self.client = self.webapp.app.test_client()
        with self.client.session_transaction() as login:
            login["user_id"] = 1

    def tearDown(self):
        self.db_patch.stop()
        os.remove(self.path)

    def test_new_chat_and_switch_pages(self):
        response = self.client.post("/chat/new")
        self.assertEqual(response.status_code, 302)
        first = database.get_chat_sessions_by_user(1)[0]["id"]
        second = database.create_chat_session(1, title="Second")
        self.assertEqual(self.client.get(f"/chat/{first}").status_code, 200)
        body = self.client.get(f"/chat/{second}").get_data(as_text=True)
        self.assertIn("Second", body)

    def test_other_user_cannot_open_or_message(self):
        foreign = database.create_chat_session(2)
        self.assertEqual(self.client.get(f"/chat/{foreign}").status_code, 404)
        response = self.client.post(
            f"/chat/{foreign}/message", data={"message": "forbidden"}
        )
        self.assertEqual(response.status_code, 404)

    def test_rename_archive_and_delete_routes(self):
        chat_id = database.create_chat_session(1)
        response = self.client.post(
            f"/chat/{chat_id}/rename", data={"title": "Renamed"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(database.get_chat_session_by_id(chat_id, 1)["title"], "Renamed")
        self.assertEqual(self.client.post(f"/chat/{chat_id}/archive").status_code, 302)
        self.assertEqual(database.get_chat_sessions_by_user(1), [])
        self.assertEqual(self.client.post(f"/chat/{chat_id}/delete").status_code, 302)
        self.assertIsNone(database.get_chat_session_by_id(chat_id, 1))

    def test_first_message_creates_free_title(self):
        chat_id = database.create_chat_session(1)
        with patch.object(self.webapp, "generate_ai_response", return_value={
            "answer": "answer", "sources": [], "mode": "general",
            "confidence": "high", "used_context": False,
            "follow_up_questions": []
        }):
            response = self.client.post(
                f"/chat/{chat_id}/message",
                data={"message": "This is the first conversation title message that is intentionally long"},
            )
        self.assertEqual(response.status_code, 302)
        title = database.get_chat_session_by_id(chat_id, 1)["title"]
        self.assertTrue(title.endswith("..."))
        self.assertLessEqual(len(title), 53)

    def test_general_chat_does_not_use_pdf_context(self):
        chat_id = database.create_chat_session(1, session_type="general")
        with patch.object(self.webapp, "generate_ai_response", return_value={
            "answer": "answer", "sources": [], "mode": "general",
            "confidence": "high", "used_context": False,
            "follow_up_questions": []
        }) as generate:
            self.client.post(f"/chat/{chat_id}/message", data={"message": "hello"})
        self.assertEqual(generate.call_args.kwargs["mode"], "general")
        self.assertIsNone(generate.call_args.kwargs["document_id"])

    def test_document_chat_uses_rag_context(self):
        chat_id = database.create_chat_session(
            1, session_type="document", document_id=10
        )
        with patch.object(self.webapp, "generate_ai_response", return_value={
            "answer": "answer", "sources": [], "mode": "document",
            "confidence": "high", "used_context": True,
            "follow_up_questions": []
        }) as generate:
            self.client.post(f"/chat/{chat_id}/message", data={"message": "question"})
        self.assertEqual(generate.call_args.kwargs["mode"], "document")
        self.assertEqual(generate.call_args.kwargs["document_id"], 10)


if __name__ == "__main__":
    unittest.main()
