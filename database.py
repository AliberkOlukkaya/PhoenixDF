import json
import sqlite3
import time
import uuid
from performance import log_timing
from runtimepaths import DATABASE_PATH

# Use an absolute path for the database file so it's consistent
# regardless of the current working directory.
DATABASE_NAME = str(DATABASE_PATH)


def get_connection():
    started = time.perf_counter()
    connection = sqlite3.connect(DATABASE_NAME, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("PRAGMA synchronous=NORMAL")
    log_timing("database_connect", started)
    return connection


CHAT_SESSION_TYPES = {"general", "document", "collection", "tutor", "agent"}
CHAT_ROLES = {"user", "assistant", "system"}
CHAT_MESSAGE_TYPES = {"text", "voice_transcript", "agent_result", "system_notice"}


def _migrate_chat_schema(cursor):
    """Migrate legacy chat tables in place while preserving their rows."""
    session_columns = {
        row["name"] for row in cursor.execute("PRAGMA table_info(chat_sessions)")
    }
    message_columns = {
        row["name"] for row in cursor.execute("PRAGMA table_info(chat_messages)")
    }
    required_sessions = {
        "id", "user_id", "title", "session_type", "document_id",
        "collection_id", "created_at", "updated_at", "archived",
    }
    required_messages = {
        "id", "session_id", "user_id", "role", "content",
        "message_type", "metadata_json", "created_at",
    }
    if required_sessions <= session_columns and required_messages <= message_columns:
        return

    cursor.execute("ALTER TABLE chat_messages RENAME TO chat_messages_legacy")
    cursor.execute("ALTER TABLE chat_sessions RENAME TO chat_sessions_legacy")
    cursor.execute("""
        CREATE TABLE chat_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT 'Yeni Sohbet',
            session_type TEXT NOT NULL DEFAULT 'general'
                CHECK (session_type IN ('general','document','collection','tutor','agent')),
            document_id INTEGER,
            collection_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            archived INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
            FOREIGN KEY (collection_id) REFERENCES document_collections(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
            content TEXT NOT NULL,
            message_type TEXT NOT NULL DEFAULT 'text'
                CHECK (message_type IN ('text','voice_transcript','agent_result','system_notice')),
            metadata_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    legacy_title = "COALESCE(session_title, 'Yeni Sohbet')" if "session_title" in session_columns else "'Yeni Sohbet'"
    legacy_document = "document_id" if "document_id" in session_columns else "NULL"
    cursor.execute(f"""
        INSERT INTO chat_sessions (
            id, user_id, title, session_type, document_id, created_at, updated_at
        )
        SELECT id, user_id, {legacy_title},
               CASE WHEN {legacy_document} IS NULL THEN 'general' ELSE 'document' END,
               {legacy_document}, created_at, created_at
        FROM chat_sessions_legacy
    """)
    legacy_content = "m.message" if "message" in message_columns else "m.content"
    cursor.execute(f"""
        INSERT INTO chat_messages (
            id, session_id, user_id, role, content, message_type, created_at
        )
        SELECT m.id, m.session_id, s.user_id, m.role, {legacy_content}, 'text', m.created_at
        FROM chat_messages_legacy m
        JOIN chat_sessions s ON s.id = m.session_id
    """)
    cursor.execute("DROP TABLE chat_messages_legacy")
    cursor.execute("DROP TABLE chat_sessions_legacy")


def create_table():
    connection = get_connection()
    cursor = connection.cursor()

    # Users Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Documents Table (her kullanıcının PDF'leri)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            file_name TEXT NOT NULL,
            analysis TEXT,
            pdf_text TEXT,
            study_material TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    # Preserve existing databases and add the new field in place.
    document_columns = {
        row["name"]
        for row in cursor.execute("PRAGMA table_info(documents)").fetchall()
    }
    if "study_material" not in document_columns:
        cursor.execute("ALTER TABLE documents ADD COLUMN study_material TEXT")
    if "status" not in document_columns:
        cursor.execute("ALTER TABLE documents ADD COLUMN status TEXT NOT NULL DEFAULT 'ready'")
    if "error_message" not in document_columns:
        cursor.execute("ALTER TABLE documents ADD COLUMN error_message TEXT")
    if "updated_at" not in document_columns:
        cursor.execute("ALTER TABLE documents ADD COLUMN updated_at TIMESTAMP")
    for material_column in ("summary_status", "analysis_status", "flashcards_status", "quiz_status"):
        if material_column not in document_columns:
            cursor.execute(f"ALTER TABLE documents ADD COLUMN {material_column} TEXT NOT NULL DEFAULT 'pending'")
    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS material_jobs (
            id TEXT PRIMARY KEY, document_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            material_type TEXT NOT NULL, status TEXT NOT NULL,
            error_code TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP, finished_at TIMESTAMP,
            FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_material_jobs_active
        ON material_jobs(document_id,user_id,material_type)
        WHERE status IN ('queued','processing');
    """)

    # Document Collections (PDF grupları)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS document_collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            collection_name TEXT NOT NULL,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    # Collection Documents (Many-to-Many)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS collection_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            collection_id INTEGER NOT NULL,
            document_id INTEGER NOT NULL,
            FOREIGN KEY (collection_id) REFERENCES document_collections(id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)

    # Chat Sessions
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT 'Yeni Sohbet',
            session_type TEXT NOT NULL DEFAULT 'general'
                CHECK (session_type IN ('general','document','collection','tutor','agent')),
            document_id INTEGER,
            collection_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            archived INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
            FOREIGN KEY (collection_id) REFERENCES document_collections(id) ON DELETE CASCADE
        )
    """)

    # Chat Messages (Her oturum için mesajlar)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
            content TEXT NOT NULL,
            message_type TEXT NOT NULL DEFAULT 'text'
                CHECK (message_type IN ('text','voice_transcript','agent_result','system_notice')),
            metadata_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    _migrate_chat_schema(cursor)
    chat_session_columns = {
        row["name"] for row in cursor.execute("PRAGMA table_info(chat_sessions)")
    }
    for column_name, column_type in (
        ("summary", "TEXT"),
        ("summary_updated_at", "TIMESTAMP"),
        ("summarized_until_message_id", "INTEGER"),
    ):
        if column_name not in chat_session_columns:
            cursor.execute(
                f"ALTER TABLE chat_sessions ADD COLUMN {column_name} {column_type}"
            )

    # Quiz Results
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS quiz_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            document_id INTEGER NOT NULL,
            questions_count INTEGER,
            correct_answers INTEGER,
            score REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)

    # Flashcard Progress (Kullanıcının flashcard ilerlemesi)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS flashcard_progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            document_id INTEGER NOT NULL,
            flashcard_id TEXT,
            mastered BOOLEAN DEFAULT 0,
            attempts INTEGER DEFAULT 0,
            last_reviewed TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            document_id INTEGER,
            user_request TEXT NOT NULL,
            plan_json TEXT NOT NULL,
            result_json TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)

    # Document Chunks (Eski yapıyla uyumlu, document_id eklenmiş)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS document_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL,
            chunk_text TEXT NOT NULL,
            embedding TEXT,
            page_number INTEGER,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)
    chunk_columns = {
        row["name"] for row in cursor.execute("PRAGMA table_info(document_chunks)")
    }
    if "page_number" not in chunk_columns:
        cursor.execute("ALTER TABLE document_chunks ADD COLUMN page_number INTEGER")
    for name, sql_type in {
        "embedding_model": "TEXT", "embedding_dimension": "INTEGER",
        "content_hash": "TEXT", "updated_at": "TIMESTAMP"
    }.items():
        if name not in chunk_columns:
            cursor.execute(f"ALTER TABLE document_chunks ADD COLUMN {name} {sql_type}")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS index_metadata (
            document_id INTEGER PRIMARY KEY,
            chunk_count INTEGER NOT NULL,
            embedding_model TEXT NOT NULL,
            index_version TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
        )
    """)
    index_columns={row["name"] for row in cursor.execute("PRAGMA table_info(index_metadata)")}
    if "content_hash" not in index_columns:
        cursor.execute("ALTER TABLE index_metadata ADD COLUMN content_hash TEXT")

    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS user_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            memory_type TEXT NOT NULL CHECK(memory_type IN ('preference','learning_goal','weakness','strength','long_term_context')),
            memory_key TEXT NOT NULL, memory_value TEXT NOT NULL,
            confidence REAL NOT NULL DEFAULT 1.0, source_type TEXT, source_id INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, memory_type, memory_key), FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS learning_profiles (
            user_id INTEGER PRIMARY KEY, preferred_language TEXT,
            explanation_style TEXT,
            preferred_difficulty TEXT,
            preferred_answer_length TEXT CHECK(preferred_answer_length IS NULL OR preferred_answer_length IN ('short','medium','long')),
            learning_goal TEXT, daily_study_minutes INTEGER, target_date DATE,
            learning_method TEXT, explain_terms INTEGER NOT NULL DEFAULT 0,
            include_review INTEGER NOT NULL DEFAULT 0, show_sources INTEGER NOT NULL DEFAULT 1,
            suggest_follow_ups INTEGER NOT NULL DEFAULT 1, quiz_me INTEGER NOT NULL DEFAULT 0,
            memory_enabled INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS study_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            event_type TEXT NOT NULL, document_id INTEGER, session_id INTEGER, topic TEXT,
            duration_seconds INTEGER DEFAULT 0, score REAL, metadata_json TEXT,
            idempotency_key TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, idempotency_key), FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS topic_progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, topic TEXT NOT NULL,
            mastery_score REAL NOT NULL DEFAULT 0, quiz_success_rate REAL,
            flashcard_success_rate REAL, total_attempts INTEGER NOT NULL DEFAULT 0,
            correct_attempts INTEGER NOT NULL DEFAULT 0, last_seen_at TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, topic), FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS study_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            title TEXT NOT NULL, goal TEXT NOT NULL, start_date DATE NOT NULL,
            target_date DATE NOT NULL, daily_minutes INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('draft','active','completed','paused','cancelled')),
            source_document_ids_json TEXT, last_regenerated_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS study_plan_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            task_date DATE NOT NULL, task_type TEXT NOT NULL CHECK(task_type IN ('read','review','quiz','flashcards','chat','summary','practice','revision')),
            title TEXT NOT NULL, description TEXT, document_id INTEGER, topic TEXT,
            estimated_minutes INTEGER NOT NULL, priority INTEGER NOT NULL DEFAULT 3,
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','in_progress','completed','skipped','rescheduled')),
            completion_score REAL, completed_at TIMESTAMP, metadata_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(plan_id) REFERENCES study_plans(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_memories_user_type ON user_memories(user_id, memory_type);
        CREATE INDEX IF NOT EXISTS idx_events_user_created ON study_events(user_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_topic_user_topic ON topic_progress(user_id, topic);
        CREATE INDEX IF NOT EXISTS idx_plans_user_status ON study_plans(user_id, status);
        CREATE INDEX IF NOT EXISTS idx_tasks_user_date_status ON study_plan_tasks(user_id, task_date, status);
        CREATE INDEX IF NOT EXISTS idx_documents_user_created ON documents(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_sessions_user_updated ON chat_sessions(user_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_sessions_user_archived_updated ON chat_sessions(user_id, archived, updated_at DESC, id DESC);
        CREATE INDEX IF NOT EXISTS idx_messages_session_created ON chat_messages(session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_topic_user_mastery ON topic_progress(user_id, mastery_score);
    """)
    profile_sql=(cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='learning_profiles'").fetchone() or {"sql":""})["sql"] or ""
    if "CHECK(explanation_style" in profile_sql:
        cursor.executescript("""
            ALTER TABLE learning_profiles RENAME TO learning_profiles_legacy;
            CREATE TABLE learning_profiles (
                user_id INTEGER PRIMARY KEY, preferred_language TEXT, explanation_style TEXT,
                preferred_difficulty TEXT, preferred_answer_length TEXT, learning_goal TEXT,
                daily_study_minutes INTEGER, target_date DATE, learning_method TEXT,
                explain_terms INTEGER NOT NULL DEFAULT 0, include_review INTEGER NOT NULL DEFAULT 0,
                show_sources INTEGER NOT NULL DEFAULT 1, suggest_follow_ups INTEGER NOT NULL DEFAULT 1,
                quiz_me INTEGER NOT NULL DEFAULT 0, memory_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            INSERT INTO learning_profiles
                (user_id,preferred_language,explanation_style,preferred_difficulty,preferred_answer_length,
                 learning_goal,daily_study_minutes,target_date,memory_enabled,created_at,updated_at)
            SELECT user_id,preferred_language,explanation_style,preferred_difficulty,preferred_answer_length,
                   learning_goal,daily_study_minutes,target_date,memory_enabled,created_at,updated_at
            FROM learning_profiles_legacy;
            DROP TABLE learning_profiles_legacy;
        """)
    profile_columns={row["name"] for row in cursor.execute("PRAGMA table_info(learning_profiles)")}
    for name, declaration in {
        "learning_method":"TEXT", "explain_terms":"INTEGER NOT NULL DEFAULT 0",
        "include_review":"INTEGER NOT NULL DEFAULT 0", "show_sources":"INTEGER NOT NULL DEFAULT 1",
        "suggest_follow_ups":"INTEGER NOT NULL DEFAULT 1", "quiz_me":"INTEGER NOT NULL DEFAULT 0",
    }.items():
        if name not in profile_columns:
            cursor.execute(f"ALTER TABLE learning_profiles ADD COLUMN {name} {declaration}")

    connection.commit()
    connection.execute("PRAGMA journal_mode=WAL")
    connection.close()


def save_analysis(file_name, analysis, pdf_text=None):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO analyses (file_name, analysis, pdf_text)
        VALUES (?, ?, ?)
        """,
        (file_name, analysis, pdf_text)
    )

    analysis_id = cursor.lastrowid

    connection.commit()
    connection.close()

    return analysis_id


def get_all_analyses():
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute("""
        SELECT id, file_name, analysis, created_at
        FROM analyses
        ORDER BY id DESC
    """)

    analyses = cursor.fetchall()
    connection.close()

    return analyses


def get_analysis_by_id(analysis_id):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT id, file_name, analysis, pdf_text, created_at
        FROM analyses
        WHERE id = ?
        """,
        (analysis_id,)
    )

    selected_analysis = cursor.fetchone()
    connection.close()

    return selected_analysis
def save_chunks(analysis_id, chunks):
    if not chunks:
        return []

    connection = get_connection()
    cursor = connection.cursor()

    chunk_ids = []

    try:
        for index, chunk in enumerate(chunks):
            cursor.execute(
                """
                INSERT INTO document_chunks (
                    analysis_id,
                    chunk_index,
                    chunk_text
                )
                VALUES (?, ?, ?)
                """,
                (analysis_id, index, chunk)
            )

            chunk_ids.append(cursor.lastrowid)

        connection.commit()
        return chunk_ids

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

def get_chunks_by_analysis_id(analysis_id):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT
            id,
            analysis_id,
            chunk_index,
            chunk_text,
            embedding
        FROM document_chunks
        WHERE analysis_id = ?
        ORDER BY chunk_index ASC
        """,
        (analysis_id,)
    )

    chunks = cursor.fetchall()
    connection.close()

    return chunks
def update_chunk_embedding(chunk_id, embedding_json):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        UPDATE document_chunks
        SET embedding = ?
        WHERE id = ?
        """,
        (embedding_json, chunk_id)
    )

    connection.commit()
    connection.close()


def save_legacy_analysis_chat_message(analysis_id, role, message):
    if role not in {"user", "assistant"}:
        raise ValueError("Geçersiz sohbet rolü.")

    if not message or not message.strip():
        return

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO chat_messages (
            analysis_id,
            role,
            message
        )
        VALUES (?, ?, ?)
        """,
        (
            analysis_id,
            role,
            message.strip()
        )
    )

    connection.commit()
    connection.close()


def get_legacy_analysis_chat_messages(analysis_id, limit=10):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT role, message, created_at
        FROM chat_messages
        WHERE analysis_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (analysis_id, limit)
    )

    messages = cursor.fetchall()
    connection.close()

    return list(reversed(messages))


# ==================== USER MANAGEMENT ====================

def create_user(username: str, email: str, password_hash: str) -> int:
    """Yeni kullanıcı oluştur"""
    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute(
            """
            INSERT INTO users (username, email, password_hash)
            VALUES (?, ?, ?)
            """,
            (username, email, password_hash)
        )
        user_id = cursor.lastrowid
        connection.commit()
        return user_id
    finally:
        connection.close()


def get_user_by_username(username: str):
    """Kullanıcıyı username ile getir"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT * FROM users WHERE username = ?",
        (username,)
    )
    user = cursor.fetchone()
    connection.close()

    return user


def get_user_by_id(user_id: int):
    """Kullanıcıyı ID ile getir"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT * FROM users WHERE id = ?",
        (user_id,)
    )
    user = cursor.fetchone()
    connection.close()

    return user


def user_exists(username: str, email: str) -> bool:
    """Kullanıcı veya email var mı kontrol et"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT 1 FROM users WHERE username = ? OR email = ?",
        (username, email)
    )
    exists = cursor.fetchone() is not None
    connection.close()

    return exists


# ==================== DOCUMENT MANAGEMENT ====================

def save_document(user_id: int, file_name: str, analysis: str, pdf_text: str,
                  study_material: dict = None, status: str = "ready") -> int:
    """Kullanıcının PDF'ini kaydet"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO documents (user_id, file_name, analysis, pdf_text, study_material, status)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, file_name, analysis, pdf_text,
         json.dumps(study_material, ensure_ascii=False)
         if study_material is not None else None, status)
    )
    document_id = cursor.lastrowid
    connection.commit()
    connection.close()

    return document_id


def get_user_documents(user_id: int):
    """Kullanıcının tüm PDF'lerini getir"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT id, file_name, analysis, status, error_message, created_at, updated_at
        FROM documents
        WHERE user_id = ?
        ORDER BY created_at DESC
        """,
        (user_id,)
    )
    documents = cursor.fetchall()
    connection.close()

    return documents


def get_document_by_id(document_id: int, user_id: int):
    """Belirli bir PDF'i getir (ownership check)"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT * FROM documents
        WHERE id = ? AND user_id = ?
        """,
        (document_id, user_id)
    )
    document = cursor.fetchone()
    connection.close()

    return document


def delete_document(document_id: int, user_id: int) -> bool:
    """Delete only a document owned by the user; dependent rows use DB cascades."""
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        "DELETE FROM documents WHERE id = ? AND user_id = ?",
        (document_id, user_id),
    )
    deleted = cursor.rowcount > 0
    connection.commit()
    connection.close()
    return deleted


def update_document_study_material(document_id: int, study_material: dict):
    """Persist generated quiz/flashcard material for the document."""
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        "UPDATE documents SET study_material = ? WHERE id = ?",
        (json.dumps(study_material, ensure_ascii=False), document_id)
    )
    connection.commit()
    connection.close()

def update_document_processing(document_id:int, *, status:str, analysis=None,
                               pdf_text=None, study_material=None,
                               error_message=None, **material_statuses):
    fields=["status=?","updated_at=CURRENT_TIMESTAMP","error_message=?"]
    values=[status,error_message]
    for name,value in (("analysis",analysis),("pdf_text",pdf_text),("study_material",study_material)):
        if value is not None:
            fields.append(f"{name}=?")
            values.append(json.dumps(value,ensure_ascii=False) if name=="study_material" else value)
    allowed_statuses={"summary_status","analysis_status","flashcards_status","quiz_status"}
    for name,value in material_statuses.items():
        if name not in allowed_statuses or value not in {"pending","generating","ready","failed"}:
            raise ValueError("Geçersiz materyal durumu.")
        fields.append(f"{name}=?");values.append(value)
    values.append(document_id)
    connection=get_connection();connection.execute(
        f"UPDATE documents SET {','.join(fields)} WHERE id=?",values)
    connection.commit();connection.close()


def get_document_chunks_for_user(document_id: int, user_id: int):
    """Kullanıcının PDF'inin chunk'larını getir"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT c.* FROM document_chunks c
        JOIN documents d ON c.document_id = d.id
        WHERE c.document_id = ? AND d.user_id = ?
        ORDER BY c.chunk_index ASC
        """,
        (document_id, user_id)
    )
    chunks = cursor.fetchall()
    connection.close()

    return chunks


def save_document_chunks(document_id: int, chunks: list) -> int:
    """PDF chunks'larını kaydet"""
    if not chunks:
        return 0

    connection = get_connection()
    cursor = connection.cursor()

    chunk_rows = [
        (document_id, index, chunk)
        for index, chunk in enumerate(chunks)
    ]

    cursor.executemany(
        """
        INSERT INTO document_chunks (document_id, chunk_index, chunk_text)
        VALUES (?, ?, ?)
        """,
        chunk_rows
    )

    connection.commit()
    count = len(chunk_rows)
    connection.close()

    return count


def update_document_chunk_embedding(chunk_id: int, embedding_json: str):
    """Chunk embedding'ini güncelle"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        UPDATE document_chunks
        SET embedding = ?
        WHERE id = ?
        """,
        (embedding_json, chunk_id)
    )

    connection.commit()
    connection.close()


# ==================== CHAT SESSION ====================

def create_legacy_chat_session(user_id: int, document_id: int, session_title: str = None) -> int:
    """Yeni sohbet oturumu oluştur"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO chat_sessions (user_id, document_id, session_title)
        VALUES (?, ?, ?)
        """,
        (user_id, document_id, session_title)
    )
    session_id = cursor.lastrowid
    connection.commit()
    connection.close()

    return session_id


def get_user_chat_sessions(user_id: int, document_id: int = None):
    """Kullanıcının sohbet oturumlarını getir"""
    connection = get_connection()
    cursor = connection.cursor()

    if document_id:
        cursor.execute(
            """
            SELECT * FROM chat_sessions
            WHERE user_id = ? AND document_id = ?
            ORDER BY created_at DESC
            """,
            (user_id, document_id)
        )
    else:
        cursor.execute(
            """
            SELECT * FROM chat_sessions
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,)
        )

    sessions = cursor.fetchall()
    connection.close()

    return sessions


def save_legacy_session_message(session_id: int, role: str, message: str):
    """Sohbet mesajını oturuma kaydet"""
    if role not in {"user", "assistant"}:
        raise ValueError("Geçersiz rol")

    if not message or not message.strip():
        return

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO chat_messages (session_id, role, message)
        VALUES (?, ?, ?)
        """,
        (session_id, role, message.strip())
    )

    connection.commit()
    connection.close()


def get_legacy_session_messages(session_id: int, limit: int = 20):
    """Oturum mesajlarını getir"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT * FROM chat_messages
        WHERE session_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (session_id, limit)
    )

    messages = cursor.fetchall()
    connection.close()

    return list(reversed(messages))


# ==================== QUIZ RESULTS ====================

def save_quiz_result(user_id: int, document_id: int, questions_count: int, correct_answers: int) -> int:
    """Quiz sonucunu kaydet"""
    score = (correct_answers / questions_count * 100) if questions_count > 0 else 0

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO quiz_results (user_id, document_id, questions_count, correct_answers, score)
        VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, document_id, questions_count, correct_answers, score)
    )

    result_id = cursor.lastrowid
    connection.commit()
    connection.close()

    return result_id


def get_user_quiz_results(user_id: int, document_id: int = None):
    """Kullanıcının quiz sonuçlarını getir"""
    connection = get_connection()
    cursor = connection.cursor()

    if document_id:
        cursor.execute(
            """
            SELECT * FROM quiz_results
            WHERE user_id = ? AND document_id = ?
            ORDER BY created_at DESC
            """,
            (user_id, document_id)
        )
    else:
        cursor.execute(
            """
            SELECT * FROM quiz_results
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,)
        )

    results = cursor.fetchall()
    connection.close()

    return results


# ==================== FLASHCARD PROGRESS ====================

def update_flashcard_progress(user_id: int, document_id: int, flashcard_id: str, mastered: bool = False, attempts: int = 1):
    """Flashcard ilerlemesini güncelle"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT * FROM flashcard_progress
        WHERE user_id = ? AND document_id = ? AND flashcard_id = ?
        """,
        (user_id, document_id, flashcard_id)
    )

    if cursor.fetchone():
        # Update
        cursor.execute(
            """
            UPDATE flashcard_progress
            SET mastered = ?, attempts = attempts + ?, last_reviewed = CURRENT_TIMESTAMP
            WHERE user_id = ? AND document_id = ? AND flashcard_id = ?
            """,
            (mastered, attempts, user_id, document_id, flashcard_id)
        )
    else:
        # Insert
        cursor.execute(
            """
            INSERT INTO flashcard_progress (user_id, document_id, flashcard_id, mastered, attempts)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, document_id, flashcard_id, mastered, attempts)
        )

    connection.commit()
    connection.close()


def get_flashcard_progress(user_id: int, document_id: int):
    """Kullanıcının flashcard ilerlemesini getir"""
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT * FROM flashcard_progress
        WHERE user_id = ? AND document_id = ?
        """,
        (user_id, document_id)
    )

    progress = cursor.fetchall()
    connection.close()

    return progress


# ==================== AGENT RUNS ====================

def save_agent_run(user_id: int, document_id: int, user_request: str,
                   plan: dict, status: str = "planned",
                   error_message: str = None) -> int:
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        """
        INSERT INTO agent_runs (
            user_id, document_id, user_request, plan_json, status, error_message
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, document_id, user_request,
         json.dumps(plan, ensure_ascii=False), status, error_message)
    )
    run_id = cursor.lastrowid
    connection.commit()
    connection.close()
    return run_id

def update_document_chunk_embeddings(rows:list[tuple]):
    """Batch update: (embedding_json, model, dimension, content_hash, chunk_id)."""
    if not rows:return 0
    connection=get_connection();connection.executemany(
        """UPDATE document_chunks SET embedding=?, embedding_model=?,
           embedding_dimension=?, content_hash=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",rows)
    connection.commit();connection.close();return len(rows)


def update_agent_run_result(run_id: int, user_id: int, result: dict,
                            status: str, error_message: str = None) -> bool:
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        """
        UPDATE agent_runs
        SET result_json = ?, status = ?, error_message = ?
        WHERE id = ? AND user_id = ?
        """,
        (json.dumps(result, ensure_ascii=False), status, error_message,
         run_id, user_id)
    )
    updated = cursor.rowcount == 1
    connection.commit()
    connection.close()
    return updated


def get_agent_runs_by_user(user_id: int, document_id: int = None):
    connection = get_connection()
    cursor = connection.cursor()
    if document_id is None:
        cursor.execute(
            "SELECT * FROM agent_runs WHERE user_id = ? ORDER BY id DESC",
            (user_id,)
        )
    else:
        cursor.execute(
            """SELECT * FROM agent_runs
               WHERE user_id = ? AND document_id = ? ORDER BY id DESC""",
            (user_id, document_id)
        )
    rows = cursor.fetchall()
    connection.close()
    return rows


def get_agent_run_by_id(run_id: int, user_id: int):
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        "SELECT * FROM agent_runs WHERE id = ? AND user_id = ?",
        (run_id, user_id)
    )
    row = cursor.fetchone()
    connection.close()
    return row


# ==================== MULTI-SESSION CHAT API ====================
# These definitions intentionally replace the legacy chat helpers above while
# leaving them in place for migration history and minimal code churn.

def create_chat_session(user_id: int, title: str = "Yeni Sohbet",
                        session_type: str = "general", document_id: int = None,
                        collection_id: int = None) -> int:
    if session_type not in CHAT_SESSION_TYPES:
        raise ValueError("Geçersiz sohbet türü.")
    title = title.strip() if isinstance(title, str) else ""
    if not title:
        title = "Yeni Sohbet"
    if len(title) > 120:
        raise ValueError("Sohbet başlığı en fazla 120 karakter olabilir.")
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        """INSERT INTO chat_sessions
           (user_id, title, session_type, document_id, collection_id)
           VALUES (?, ?, ?, ?, ?)""",
        (user_id, title, session_type, document_id, collection_id)
    )
    session_id = cursor.lastrowid
    connection.commit()
    connection.close()
    return session_id


def get_chat_sessions_by_user(user_id: int, include_archived: bool = False):
    connection = get_connection()
    query = "SELECT * FROM chat_sessions WHERE user_id = ?"
    if not include_archived:
        query += " AND archived = 0"
    query += " ORDER BY updated_at DESC, id DESC"
    rows = connection.execute(query, (user_id,)).fetchall()
    connection.close()
    return rows


def get_chat_session_by_id(session_id: int, user_id: int):
    connection = get_connection()
    row = connection.execute(
        "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ?",
        (session_id, user_id)
    ).fetchone()
    connection.close()
    return row


def update_chat_session_title(session_id: int, user_id: int, title: str) -> bool:
    title = title.strip() if isinstance(title, str) else ""
    if not title or len(title) > 120:
        raise ValueError("Sohbet başlığı 1-120 karakter arasında olmalıdır.")
    connection = get_connection()
    cursor = connection.execute(
        """UPDATE chat_sessions SET title = ?, updated_at = CURRENT_TIMESTAMP
           WHERE id = ? AND user_id = ?""",
        (title, session_id, user_id)
    )
    updated = cursor.rowcount == 1
    connection.commit()
    connection.close()
    return updated


def touch_chat_session(session_id: int, user_id: int) -> bool:
    connection = get_connection()
    cursor = connection.execute(
        """UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP
           WHERE id = ? AND user_id = ?""",
        (session_id, user_id)
    )
    updated = cursor.rowcount == 1
    connection.commit()
    connection.close()
    return updated


def archive_chat_session(session_id: int, user_id: int) -> bool:
    connection = get_connection()
    cursor = connection.execute(
        """UPDATE chat_sessions SET archived = 1, updated_at = CURRENT_TIMESTAMP
           WHERE id = ? AND user_id = ?""",
        (session_id, user_id)
    )
    updated = cursor.rowcount == 1
    connection.commit()
    connection.close()
    return updated


def delete_chat_session(session_id: int, user_id: int) -> bool:
    connection = get_connection()
    connection.execute(
        "DELETE FROM chat_messages WHERE session_id = ? AND user_id = ?",
        (session_id, user_id)
    )
    cursor = connection.execute(
        "DELETE FROM chat_sessions WHERE id = ? AND user_id = ?",
        (session_id, user_id)
    )
    deleted = cursor.rowcount == 1
    connection.commit()
    connection.close()
    return deleted


def save_chat_message(session_id: int, user_id: int, role: str, content: str,
                      message_type: str = "text", metadata: dict = None) -> int:
    if role not in CHAT_ROLES:
        raise ValueError("Geçersiz mesaj rolü.")
    if message_type not in CHAT_MESSAGE_TYPES:
        raise ValueError("Geçersiz mesaj türü.")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Mesaj boş olamaz.")
    connection = get_connection()
    if connection.execute(
        "SELECT 1 FROM chat_sessions WHERE id = ? AND user_id = ?",
        (session_id, user_id)
    ).fetchone() is None:
        connection.close()
        raise PermissionError("Sohbet oturumuna erişim izniniz yok.")
    cursor = connection.execute(
        """INSERT INTO chat_messages
           (session_id, user_id, role, content, message_type, metadata_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (session_id, user_id, role, content.strip(), message_type,
         json.dumps(metadata, ensure_ascii=False) if metadata is not None else None)
    )
    connection.execute(
        """UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP
           WHERE id = ? AND user_id = ?""",
        (session_id, user_id)
    )
    message_id = cursor.lastrowid
    connection.commit()
    connection.close()
    return message_id


def get_chat_messages(session_id: int, user_id: int, limit: int = 50,
                      before_id: int = None):
    connection = get_connection()
    before_clause = " AND m.id < ?" if before_id is not None else ""
    params = (session_id, user_id, user_id, before_id, limit) if before_id is not None else (session_id, user_id, user_id, limit)
    rows = connection.execute(
        f"""SELECT m.* FROM chat_messages m
           JOIN chat_sessions s ON s.id = m.session_id
           WHERE m.session_id = ? AND m.user_id = ? AND s.user_id = ?
           {before_clause} ORDER BY m.id DESC LIMIT ?""",
        params
    ).fetchall()
    connection.close()
    return list(reversed(rows))


def get_recent_chat_messages(session_id: int, user_id: int, limit: int = 20):
    return get_chat_messages(session_id, user_id, limit)


def get_legacy_user_chat_sessions(user_id: int, document_id: int = None):
    rows = get_chat_sessions_by_user(user_id)
    return rows if document_id is None else [
        row for row in rows if row["document_id"] == document_id
    ]


def save_session_message(session_id: int, role: str, message: str,
                         user_id: int):
    return save_chat_message(session_id, user_id, role, message)


def get_session_messages(session_id: int, user_id: int,
                         limit: int = 20):
    return get_recent_chat_messages(session_id, user_id, limit)


def get_collection_documents_for_user(collection_id: int, user_id: int):
    connection = get_connection()
    rows = connection.execute(
        """SELECT d.* FROM documents d
           JOIN collection_documents cd ON cd.document_id = d.id
           JOIN document_collections c ON c.id = cd.collection_id
           WHERE c.id = ? AND c.user_id = ? AND d.user_id = ?
           ORDER BY d.id""",
        (collection_id, user_id, user_id)
    ).fetchall()
    connection.close()
    return rows


def get_owned_chunks_for_documents(user_id: int, document_ids: list[int]):
    """Return chunks only when every requested document belongs to the user."""
    if not document_ids or any(
        isinstance(item, bool) or not isinstance(item, int) for item in document_ids
    ):
        raise ValueError("Geçerli document_id listesi gerekli.")
    unique_ids = list(dict.fromkeys(document_ids))
    placeholders = ",".join("?" for _ in unique_ids)
    connection = get_connection()
    owned_count = connection.execute(
        f"SELECT COUNT(*) FROM documents WHERE user_id = ? AND id IN ({placeholders})",
        (user_id, *unique_ids)
    ).fetchone()[0]
    if owned_count != len(unique_ids):
        connection.close()
        raise PermissionError("Belgelerden birine erişim izniniz yok.")
    rows = connection.execute(
        f"""SELECT c.id AS chunk_id, c.document_id, d.file_name AS document_name,
                   c.page_number, c.chunk_text, c.embedding
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE d.user_id = ? AND c.document_id IN ({placeholders})
            ORDER BY c.document_id, c.chunk_index""",
        (user_id, *unique_ids)
    ).fetchall()
    connection.close()
    return rows


def get_collection_document_ids_for_user(collection_id: int, user_id: int) -> list[int]:
    return [
        row["id"] for row in get_collection_documents_for_user(collection_id, user_id)
    ]


def get_index_metadata(document_id: int):
    connection = get_connection()
    row = connection.execute(
        "SELECT * FROM index_metadata WHERE document_id = ?", (document_id,)
    ).fetchone()
    connection.close()
    return row


def upsert_index_metadata(document_id: int, chunk_count: int,
                          embedding_model: str, index_version: str,
                          content_hash: str = None):
    connection = get_connection()
    connection.execute(
        """INSERT INTO index_metadata
           (document_id, chunk_count, embedding_model, index_version, content_hash)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(document_id) DO UPDATE SET
             chunk_count = excluded.chunk_count,
             embedding_model = excluded.embedding_model,
             index_version = excluded.index_version,
             content_hash = excluded.content_hash,
             created_at = CURRENT_TIMESTAMP""",
        (document_id, chunk_count, embedding_model, index_version, content_hash)
    )
    connection.commit()
    connection.close()

def create_or_get_material_job(document_id:int,user_id:int,material_type:str):
    if material_type not in {"summary","analysis","flashcards","quiz"}:raise ValueError("Geçersiz materyal türü.")
    connection=get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row=connection.execute("SELECT * FROM material_jobs WHERE document_id=? AND user_id=? AND material_type=? AND status IN ('queued','processing') ORDER BY created_at DESC LIMIT 1",(document_id,user_id,material_type)).fetchone()
        if row:connection.commit();return dict(row),False
        job_id=str(uuid.uuid4());connection.execute("INSERT INTO material_jobs(id,document_id,user_id,material_type,status) VALUES(?,?,?,?, 'queued')",(job_id,document_id,user_id,material_type));connection.commit()
        return dict(connection.execute("SELECT * FROM material_jobs WHERE id=?",(job_id,)).fetchone()),True
    except Exception:connection.rollback();raise
    finally:connection.close()

def update_material_job(job_id:str,status:str,error_code:str=None):
    if status not in {"queued","processing","ready","failed"}:raise ValueError("Geçersiz job durumu.")
    connection=get_connection();fields=["status=?","error_code=?"];values=[status,error_code]
    if status=="processing":fields.append("started_at=CURRENT_TIMESTAMP")
    if status in {"ready","failed"}:fields.append("finished_at=CURRENT_TIMESTAMP")
    values.append(job_id);connection.execute(f"UPDATE material_jobs SET {','.join(fields)} WHERE id=?",values);connection.commit();connection.close()

def get_material_job(job_id:str,user_id:int):
    connection=get_connection();row=connection.execute("SELECT * FROM material_jobs WHERE id=? AND user_id=?",(job_id,user_id)).fetchone();connection.close();return dict(row) if row else None
