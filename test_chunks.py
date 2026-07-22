import os
import tempfile
import unittest
from unittest.mock import patch

import database


class ChunkPersistenceTests(unittest.TestCase):
    def test_chunks_are_saved_in_order(self):
        handle, database_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            with patch.object(database, "DATABASE_NAME", database_path):
                database.create_table()
                connection = database.get_connection()
                try:
                    cursor = connection.execute(
                        "INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)",
                        ("chunk-user", "chunk@example.com", "test-hash"),
                    )
                    user_id = cursor.lastrowid
                    connection.commit()
                finally:
                    connection.close()

                document_id = database.save_document(
                    user_id,
                    "test.pdf",
                    "test analysis",
                    "This is a sample PDF text for chunking. " * 50,
                )
                expected = ["chunk1", "chunk2", "chunk3"]
                self.assertEqual(database.save_document_chunks(document_id, expected), 3)

                connection = database.get_connection()
                try:
                    rows = connection.execute(
                        """
                        SELECT chunk_index, chunk_text
                        FROM document_chunks
                        WHERE document_id = ?
                        ORDER BY chunk_index
                        """,
                        (document_id,),
                    ).fetchall()
                finally:
                    connection.close()

                self.assertEqual(
                    [(row["chunk_index"], row["chunk_text"]) for row in rows],
                    list(enumerate(expected)),
                )
        finally:
            os.unlink(database_path)


if __name__ == "__main__":
    unittest.main()
