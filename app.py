import json
import logging
import os
import time
from datetime import date
from functools import wraps

from flask import Flask, render_template, request, session, redirect, url_for, g
from performance import new_request_id,log_timing
from config import ENABLE_PROFILING
from api import api
from werkzeug.utils import secure_filename
from chatservice import ask_pdf, generate_ai_response
from aiservice import analyze_text
from pdfreader import extract_text
from database import (
    create_table, get_connection, save_analysis, get_all_analyses,
    get_analysis_by_id, save_chunks, get_chunks_by_analysis_id,
    update_chunk_embedding, save_chat_message, get_chat_messages,
    # New user functions
    get_user_documents, save_document, get_document_by_id,
    get_document_chunks_for_user, save_document_chunks,
    update_document_chunk_embedding, create_chat_session,
    get_user_chat_sessions, save_session_message, get_session_messages,
    update_document_study_material, save_quiz_result,
    update_flashcard_progress, get_flashcard_progress,
    save_agent_run, update_agent_run_result, get_agent_run_by_id
    ,get_chat_sessions_by_user, get_chat_session_by_id,
    update_chat_session_title, archive_chat_session, delete_chat_session,
    get_recent_chat_messages, touch_chat_session,
    get_collection_documents_for_user
)
from authservice import register_user, login_user, get_user
from LLMservice import generate_study_material
from ragservice import chunk_text, find_relevant_chunks_by_embedding, build_index_for_analysis, search_with_faiss, hybrid_search
from agentservice import (
    run_agent_workflow, create_agent_plan, execute_agent_plan,
    MAX_CONTEXT_LENGTH
)
from analyticsservice import get_dashboard_analytics, record_study_event
from memoryservice import (
    delete_all_user_memories, delete_user_memory, get_learning_profile,
    get_user_memories, update_learning_profile,
)
from studyplanservice import (
    complete_study_task, create_dynamic_study_plan, get_study_plan,
    get_study_plans_by_user, get_today_study_tasks, pause_study_plan,
    regenerate_remaining_plan, reschedule_study_task, resume_study_plan,
    skip_study_task,
)
from embeddingservice import(
    create_embedding,
    embedding_to_json,
)


app = Flask(__name__)
if ENABLE_PROFILING:
    from werkzeug.middleware.profiler import ProfilerMiddleware
    app.wsgi_app=ProfilerMiddleware(app.wsgi_app,restrictions=[10],profile_dir="profiles")
logger = logging.getLogger(__name__)
MAX_AGENT_REQUEST_LENGTH = 2_000
MAX_CHAT_MESSAGE_LENGTH = 8_000

# Session config
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-production")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
app.config["SESSION_COOKIE_PATH"] = "/"
app.register_blueprint(api)

@app.before_request
def start_request_timing():
    g.request_started=time.perf_counter()
    g.request_id=new_request_id(request.headers.get("X-Request-ID"))

@app.after_request
def apply_api_cors(response):
    if hasattr(g,"request_started"):
        log_timing("http_request",g.request_started,method=request.method,
                   path=request.path,status=response.status_code)
        response.headers["X-Request-ID"]=g.request_id
    origin=request.headers.get("Origin")
    allowed={item.strip() for item in os.environ.get(
        "FRONTEND_ORIGIN","http://localhost:3000,http://127.0.0.1:3000"
    ).split(",") if item.strip()}
    if request.path.startswith("/api/v1/") and origin in allowed:
        response.headers["Access-Control-Allow-Origin"]=origin
        response.headers["Access-Control-Allow-Credentials"]="true"
        response.headers["Vary"]="Origin"
        response.headers["Access-Control-Allow-Headers"]="Content-Type, X-CSRF-Token"
        response.headers["Access-Control-Allow-Methods"]="GET, POST, PUT, PATCH, DELETE, OPTIONS"
    return response

from runtimepaths import UPLOAD_DIR
UPLOAD_FOLDER = str(UPLOAD_DIR)
ALLOWED_EXTENSIONS = {"pdf"}

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped_view


def allowed_file(filename: str) -> bool:
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


# ==================== AUTHENTICATION ====================

@app.route("/", methods=["GET"])
def index():
    """Ana sayfa - Giriş/Kayıt"""
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    """Kullanıcı kaydı"""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        result = register_user(username, email, password)

        if result["success"]:
            # Otomatik giriş yap
            session["user_id"] = result["user_id"]
            return redirect(url_for("dashboard"))
        else:
            return render_template(
                "register.html",
                error=result["message"]
            )

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    """Kullanıcı girişi"""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        result = login_user(username, password)

        if result["success"]:
            session["user_id"] = result["user"]["id"]
            session["username"] = result["user"]["username"]
            return redirect(url_for("dashboard"))
        else:
            return render_template(
                "login.html",
                error=result["message"]
            )

    return render_template("login.html")


@app.route("/logout")
def logout():
    """Çıkış yap"""
    session.clear()
    return redirect(url_for("index"))


@app.route("/profile")
def profile():
    """Profil sayfası"""
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = get_user(session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    return render_template("profile.html", user=user)


# ==================== DASHBOARD ====================

@app.route("/dashboard", methods=["GET"])
def dashboard():
    """Kullanıcı dashboard'u"""
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]
    documents = get_user_documents(user_id)
    recent_sessions = get_user_chat_sessions(user_id)
    dashboard_analytics = get_dashboard_analytics(user_id)
    today_tasks = get_today_study_tasks(user_id)

    return render_template(
        "dashboard.html",
        documents=documents,
        recent_sessions=recent_sessions[:5],
        dashboard_analytics=dashboard_analytics,
        today_tasks=today_tasks
    )


# ==================== DOCUMENT MANAGEMENT ====================

@app.route("/upload", methods=["GET", "POST"])
def upload_document():
    """PDF yükleme ve analiz"""
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]
    analysis = None
    study_material = None
    error = None
    uploaded_filename = None

    if request.method == "POST":
        pdf_file = request.files.get("pdf_file")

        if not pdf_file or pdf_file.filename == "":
            error = "Lütfen bir PDF dosyası seç."

        elif not allowed_file(pdf_file.filename):
            error = "Yalnızca PDF dosyaları yükleyebilirsin."

        else:
            uploaded_filename = secure_filename(pdf_file.filename)
            file_path = os.path.join(
                app.config["UPLOAD_FOLDER"],
                uploaded_filename
            )

            try:
                pdf_file.save(file_path)
                pdf_text = extract_text(file_path)

                if not pdf_text.strip():
                    raise ValueError(
                        "PDF dosyasından okunabilir metin çıkarılamadı."
                    )

                # Analiz yap
                analysis = analyze_text(pdf_text)

                # Veritabanına kaydet
                document_id = save_document(
                    user_id,
                    uploaded_filename,
                    str(analysis),
                    pdf_text
                )

                # Chunk'la
                chunks = chunk_text(pdf_text)
                chunk_data = save_document_chunks(document_id, chunks)

                # Her chunk için embedding oluştur
                chunk_records = get_document_chunks_for_user(document_id, user_id)
                for chunk_record in chunk_records:
                    if chunk_record["embedding"]:
                        continue
                    embedding = create_embedding(chunk_record["chunk_text"])
                    embedding_json = embedding_to_json(embedding)
                    update_document_chunk_embedding(
                        chunk_record["id"],
                        embedding_json
                    )

                # FAISS ve BM25 index oluştur
                chunks_with_embeddings = get_document_chunks_for_user(document_id, user_id)
                build_index_for_analysis(chunks_with_embeddings, document_id)

                # Study material oluştur
                study_material = generate_study_material(str(analysis))
                update_document_study_material(document_id, study_material)
                record_study_event(
                    user_id, "document_analyzed", document_id=document_id,
                    idempotency_key=f"document-analyzed:{document_id}"
                )

                # Başarı mesajı
                return redirect(url_for("document_detail", document_id=document_id))

            except Exception:
                logger.exception("Belge analizi tamamlanamadı")
                error = "Belge analiz edilemedi. Lütfen dosyayı kontrol edip yeniden deneyin."

            finally:
                if os.path.exists(file_path):
                    os.remove(file_path)

    return render_template(
        "upload.html",
        analysis=analysis,
        study_material=study_material,
        error=error,
        uploaded_filename=uploaded_filename
    )


@app.route("/document/<int:document_id>", methods=["GET", "POST"])
def document_detail(document_id):
    """PDF analizi ve sohbet"""
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]
    document = get_document_by_id(document_id, user_id)

    if not document:
        return "Belge bulunamadı.", 404

    chat_answer = None
    chat_error = None
    question = None
    agent_plan = None
    agent_steps = None
    session_id = None
    study_material = None
    flashcard_progress = {}
    agent_execution = None
    agent_planned_steps = None

    if document["study_material"]:
        try:
            study_material = json.loads(document["study_material"])
        except (json.JSONDecodeError, TypeError):
            study_material = None

    for progress in get_flashcard_progress(user_id, document_id):
        flashcard_progress[str(progress["flashcard_id"])] = bool(
            progress["mastered"]
        )

    selected_run_id = request.args.get("agent_run", type=int)
    if selected_run_id:
        selected_run = get_agent_run_by_id(selected_run_id, user_id)
        if selected_run and selected_run["document_id"] == document_id:
            try:
                stored_plan = json.loads(selected_run["plan_json"])
                agent_plan = stored_plan.get("goal")
                agent_planned_steps = stored_plan.get("steps", [])
                agent_execution = json.loads(selected_run["result_json"] or "null")
                if agent_execution:
                    agent_steps = agent_execution.get("steps")
                chat_error = selected_run["error_message"]
            except json.JSONDecodeError:
                logger.exception("Agent run sonucu okunamadı: %s", selected_run_id)

    if request.method == "POST":
        question = request.form.get("question", "").strip()

        if not question:
            chat_error = "Lütfen bir soru yaz."
        elif not document["pdf_text"]:
            chat_error = (
                "Bu PDF'nin metni bulunmuyor. "
                "Lütfen PDF'yi yeniden yükle."
            )
        else:
            try:
                # Sohbet oturumu oluştur
                session_id = create_chat_session(
                    user_id, session_type="document", document_id=document_id
                )

                # Chunk'ları çek
                chunks = get_document_chunks_for_user(document_id, user_id)

                # Chat history'yi çek
                chat_messages = get_session_messages(
                    session_id, user_id=user_id, limit=10
                )

                # Agent Mode - multi-step workflow (Hybrid Search ile)
                agent_result = run_agent_workflow(
                    question,
                    document["pdf_text"],
                    chunks,
                    document_id,
                    chat_messages
                )

                # Sonuçları kaydet
                save_session_message(
                    session_id, "user", question, user_id=user_id
                )
                save_session_message(
                    session_id,
                    "assistant",
                    agent_result["final_answer"],
                    user_id=user_id
                )

                chat_answer = agent_result["final_answer"]
                agent_plan = agent_result["plan"]
                agent_steps = agent_result["results"]

            except Exception:
                logger.exception("Belge sohbeti yanıtı oluşturulamadı")
                chat_error = "Yanıt oluşturulamadı. Lütfen yeniden deneyin."

    return render_template(
        "document_detail.html",
        document=document,
        question=question,
        chat_answer=chat_answer,
        chat_error=chat_error,
        agent_plan=agent_plan,
        agent_steps=agent_steps,
        study_material=study_material,
        flashcard_progress=flashcard_progress,
        agent_execution=agent_execution,
        agent_planned_steps=agent_planned_steps
    )


@app.route("/document/<int:document_id>/agent", methods=["POST"])
@login_required
def run_document_agent(document_id):
    user_id = session["user_id"]
    document = get_document_by_id(document_id, user_id)
    if not document:
        return "Belge bulunamadı.", 404
    if request.method == "GET":
        record_study_event(
            user_id, "document_opened", document_id=document_id,
            idempotency_key=f"document-opened:{user_id}:{document_id}:{date.today()}"
        )

    user_request = request.form.get("question", "").strip()
    if not user_request:
        return redirect(url_for("document_detail", document_id=document_id))
    if len(user_request) > MAX_AGENT_REQUEST_LENGTH:
        return "Agent isteği en fazla 2000 karakter olabilir.", 400

    context = str(document["pdf_text"] or "")[:MAX_CONTEXT_LENGTH]
    if not context.strip():
        return "Belge bağlamı bulunamadı.", 400

    def owned_document_loader(requested_document_id: int):
        return get_document_by_id(requested_document_id, user_id)

    run_id = None
    try:
        plan = create_agent_plan(user_request, context)
        run_id = save_agent_run(
            user_id, document_id, user_request, plan, status="running"
        )
        result = execute_agent_plan(
            plan,
            context,
            services={"document_loader": owned_document_loader},
        )
        update_agent_run_result(
            run_id, user_id, result, result["status"],
            result.get("error_message")
        )
    except ValueError as exc:
        logger.warning("Agent isteği reddedildi: %s", exc)
        fallback_plan = {"goal": user_request, "steps": []}
        if run_id is None:
            run_id = save_agent_run(
                user_id, document_id, user_request, fallback_plan,
                status="failed", error_message=str(exc)
            )
        else:
            update_agent_run_result(
                run_id, user_id,
                {"goal": user_request, "status": "failed", "steps": [],
                 "error_message": str(exc)},
                "failed", str(exc)
            )
    except Exception:
        logger.exception("Agent Mode beklenmeyen hata")
        message = "Agent çalıştırılırken beklenmeyen bir hata oluştu."
        if run_id is None:
            run_id = save_agent_run(
                user_id, document_id, user_request,
                {"goal": user_request, "steps": []},
                status="failed", error_message=message
            )
        else:
            update_agent_run_result(
                run_id, user_id, {"goal": user_request, "status": "failed",
                                  "steps": [], "error_message": message},
                "failed", message
            )

    return redirect(url_for(
        "document_detail", document_id=document_id, agent_run=run_id
    ))


@app.route("/document/<int:document_id>/quiz-result", methods=["POST"])
def quiz_result(document_id):
    """Save a completed quiz result after verifying document ownership."""
    if "user_id" not in session:
        return {"success": False, "error": "Oturum gerekli."}, 401

    user_id = session["user_id"]
    if not get_document_by_id(document_id, user_id):
        return {"success": False, "error": "Belge bulunamadı."}, 404

    payload = request.get_json(silent=True) or {}
    questions_count = payload.get("questions_count")
    correct_answers = payload.get("correct_answers")
    if (
        not isinstance(questions_count, int)
        or isinstance(questions_count, bool)
        or not isinstance(correct_answers, int)
        or isinstance(correct_answers, bool)
        or questions_count <= 0
        or correct_answers < 0
        or correct_answers > questions_count
    ):
        return {"success": False, "error": "Geçersiz quiz sonucu."}, 400

    result_id = save_quiz_result(user_id, document_id, questions_count, correct_answers)
    record_study_event(
        user_id, "quiz_completed", document_id=document_id,
        topic=f"document:{document_id}", score=correct_answers/questions_count*100,
        idempotency_key=f"quiz-result:{result_id}"
    )
    return {"success": True}


@app.route("/document/<int:document_id>/flashcard-progress", methods=["POST"])
def flashcard_progress_result(document_id):
    """Save flashcard progress after verifying ownership and card identity."""
    if "user_id" not in session:
        return {"success": False, "error": "Oturum gerekli."}, 401

    user_id = session["user_id"]
    document = get_document_by_id(document_id, user_id)
    if not document:
        return {"success": False, "error": "Belge bulunamadı."}, 404

    payload = request.get_json(silent=True) or {}
    flashcard_id = payload.get("flashcard_id")
    mastered = payload.get("mastered")
    try:
        material = json.loads(document["study_material"] or "{}")
        card_count = len(material.get("flashcards", []))
        card_index = int(flashcard_id)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {"success": False, "error": "Geçersiz flashcard."}, 400

    if (
        isinstance(flashcard_id, bool)
        or str(card_index) != str(flashcard_id)
        or card_index < 0
        or card_index >= card_count
        or not isinstance(mastered, bool)
    ):
        return {"success": False, "error": "Geçersiz flashcard sonucu."}, 400

    update_flashcard_progress(
        user_id, document_id, str(card_index), mastered=mastered
    )
    record_study_event(
        user_id, "flashcard_reviewed", document_id=document_id,
        topic=material["flashcards"][card_index].get("question", f"document:{document_id}"),
        score=100 if mastered else 0,
        idempotency_key=request.headers.get("Idempotency-Key")
    )
    return {"success": True}


def _automatic_chat_title(message: str) -> str:
    clean = " ".join(message.split())
    return clean if len(clean) <= 50 else clean[:50].rstrip() + "..."


@app.route("/chat", methods=["GET"])
@login_required
def chat_home():
    user_id = session["user_id"]
    sessions = get_chat_sessions_by_user(user_id)
    if sessions:
        return redirect(url_for("chat_session_view", session_id=sessions[0]["id"]))
    session_id = create_chat_session(user_id)
    return redirect(url_for("chat_session_view", session_id=session_id))


@app.route("/chat/new", methods=["POST"])
@login_required
def new_chat_session():
    user_id = session["user_id"]
    session_type = request.form.get("session_type", "general")
    document_id = request.form.get("document_id", type=int)
    collection_id = request.form.get("collection_id", type=int)
    if session_type == "document" and not get_document_by_id(document_id, user_id):
        return "Belge bulunamadı.", 404
    if session_type == "collection" and not get_collection_documents_for_user(collection_id, user_id):
        return "Koleksiyon bulunamadı.", 404
    try:
        session_id = create_chat_session(
            user_id, session_type=session_type, document_id=document_id,
            collection_id=collection_id
        )
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("chat_session_view", session_id=session_id))


@app.route("/chat/<int:session_id>", methods=["GET"])
@login_required
def chat_session_view(session_id):
    user_id = session["user_id"]
    active_session = get_chat_session_by_id(session_id, user_id)
    if not active_session:
        return "Sohbet bulunamadı.", 404
    messages = []
    for row in get_chat_messages(session_id, user_id, limit=500):
        item = dict(row)
        try:
            item["metadata"] = json.loads(item["metadata_json"] or "null")
        except json.JSONDecodeError:
            item["metadata"] = None
        messages.append(item)
    return render_template(
        "chat.html", active_session=active_session,
        chat_sessions=get_chat_sessions_by_user(user_id), messages=messages,
        chat_error=session.pop("chat_error", None)
    )


@app.route("/chat/<int:session_id>/message", methods=["POST"])
@login_required
def send_chat_message(session_id):
    user_id = session["user_id"]
    active_session = get_chat_session_by_id(session_id, user_id)
    if not active_session:
        return "Sohbet bulunamadı.", 404
    message = request.form.get("message", "").strip()
    if not message:
        return "Mesaj boş olamaz.", 400
    if len(message) > MAX_CHAT_MESSAGE_LENGTH:
        return "Mesaj en fazla 8000 karakter olabilir.", 400

    message_id = save_chat_message(session_id, user_id, "user", message)
    record_study_event(
        user_id, "chat_message", session_id=session_id,
        document_id=active_session["document_id"],
        idempotency_key=f"chat-message:{message_id}"
    )
    if active_session["title"] == "Yeni Sohbet":
        update_chat_session_title(
            session_id, user_id, _automatic_chat_title(message)
        )

    try:
        session_type = active_session["session_type"]
        ai_result = generate_ai_response(
            user_id=user_id, session_id=session_id, user_message=message,
            document_id=active_session["document_id"],
            collection_id=active_session["collection_id"], mode=session_type
        )
        save_chat_message(
            session_id, user_id, "assistant", ai_result["answer"],
            message_type="agent_result" if session_type == "agent" else "text",
            metadata=ai_result
        )
        touch_chat_session(session_id, user_id)
    except Exception:
        logger.exception("Sohbet yanıtı üretilemedi: session=%s", session_id)
        session["chat_error"] = "Yanıt oluşturulamadı. Lütfen tekrar deneyin."
    return redirect(url_for("chat_session_view", session_id=session_id))


@app.route("/chat/<int:session_id>/rename", methods=["POST"])
@login_required
def rename_chat_session(session_id):
    try:
        if not update_chat_session_title(
            session_id, session["user_id"], request.form.get("title", "")
        ):
            return "Sohbet bulunamadı.", 404
    except ValueError as exc:
        return str(exc), 400
    return redirect(url_for("chat_session_view", session_id=session_id))


@app.route("/chat/<int:session_id>/archive", methods=["POST"])
@login_required
def archive_chat_session_route(session_id):
    if not archive_chat_session(session_id, session["user_id"]):
        return "Sohbet bulunamadı.", 404
    return redirect(url_for("chat_home"))


@app.route("/chat/<int:session_id>/delete", methods=["POST"])
@login_required
def delete_chat_session_route(session_id):
    if not delete_chat_session(session_id, session["user_id"]):
        return "Sohbet bulunamadı.", 404
    return redirect(url_for("chat_home"))


@app.route("/settings/learning-profile", methods=["GET", "POST"])
@login_required
def learning_profile_settings():
    user_id=session["user_id"];error=None
    if request.method=="POST":
        updates={key:value for key,value in {
            "preferred_language":request.form.get("preferred_language"," ").strip() or None,
            "explanation_style":request.form.get("explanation_style"),
            "preferred_difficulty":request.form.get("preferred_difficulty"),
            "preferred_answer_length":request.form.get("preferred_answer_length"),
            "learning_goal":request.form.get("learning_goal"," ").strip() or None,
            "daily_study_minutes":request.form.get("daily_study_minutes",type=int),
            "target_date":request.form.get("target_date") or None,
            "memory_enabled":request.form.get("memory_enabled")=="on",
        }.items() if value is not None}
        try:update_learning_profile(user_id,updates);return redirect(url_for("learning_profile_settings"))
        except (ValueError,TypeError) as exc:error=str(exc)
    return render_template("learning_profile.html",profile=get_learning_profile(user_id),error=error)


@app.route("/settings/memory", methods=["GET"])
@login_required
def memory_settings():
    return render_template("memory.html",memories=get_user_memories(session["user_id"]),profile=get_learning_profile(session["user_id"]))


@app.route("/settings/memory/<int:memory_id>/delete", methods=["POST"])
@login_required
def delete_memory_route(memory_id):
    if not delete_user_memory(session["user_id"],memory_id):return "Memory bulunamadı.",404
    return redirect(url_for("memory_settings"))


@app.route("/settings/memory/delete-all", methods=["POST"])
@login_required
def delete_all_memories_route():
    delete_all_user_memories(session["user_id"]);return redirect(url_for("memory_settings"))


@app.route("/settings/memory/toggle", methods=["POST"])
@login_required
def toggle_memory_route():
    update_learning_profile(session["user_id"],{"memory_enabled":request.form.get("enabled")=="1"});return redirect(url_for("memory_settings"))


@app.route("/analytics", methods=["GET"])
@login_required
def analytics_dashboard():
    return render_template("analytics.html",analytics=get_dashboard_analytics(session["user_id"]))


@app.route("/study-plans", methods=["GET"])
@login_required
def study_plans_page():
    return render_template("study_plans.html",plans=get_study_plans_by_user(session["user_id"]),documents=get_user_documents(session["user_id"]))


@app.route("/study-plans/new", methods=["GET"])
@login_required
def new_study_plan_page():
    return render_template("study_plan_new.html",documents=get_user_documents(session["user_id"]),error=None)


@app.route("/study-plans", methods=["POST"])
@login_required
def create_study_plan_route():
    try:
        plan=create_dynamic_study_plan(session["user_id"],request.form.get("goal",""),[int(i) for i in request.form.getlist("document_ids")],request.form.get("start_date"),request.form.get("target_date"),request.form.get("daily_minutes",type=int),[int(i) for i in request.form.getlist("preferred_days")] or None)
        return redirect(url_for("study_plan_detail",plan_id=plan["id"]))
    except (ValueError,PermissionError,TypeError) as exc:
        return render_template("study_plan_new.html",documents=get_user_documents(session["user_id"]),error=str(exc)),400


@app.route("/study-plans/<int:plan_id>", methods=["GET"])
@login_required
def study_plan_detail(plan_id):
    plan=get_study_plan(session["user_id"],plan_id)
    if not plan:return "Plan bulunamadı.",404
    return render_template("study_plan_detail.html",plan=plan)


def _task_action(action,task_id):
    try:action(session["user_id"],task_id);return redirect(url_for("study_plans_page"))
    except PermissionError:return "Görev bulunamadı.",404


@app.route("/study-tasks/<int:task_id>/complete",methods=["POST"])
@login_required
def complete_study_task_route(task_id):return _task_action(lambda u,t:complete_study_task(u,t,request.form.get("score",type=float)),task_id)

@app.route("/study-tasks/<int:task_id>/skip",methods=["POST"])
@login_required
def skip_study_task_route(task_id):return _task_action(skip_study_task,task_id)

@app.route("/study-tasks/<int:task_id>/reschedule",methods=["POST"])
@login_required
def reschedule_study_task_route(task_id):return _task_action(lambda u,t:reschedule_study_task(u,t,request.form.get("new_date")),task_id)


def _plan_action(action,plan_id):
    try:action(session["user_id"],plan_id);return redirect(url_for("study_plan_detail",plan_id=plan_id))
    except PermissionError:return "Plan bulunamadı.",404
    except ValueError as exc:return str(exc),400


@app.route("/study-plans/<int:plan_id>/pause",methods=["POST"])
@login_required
def pause_study_plan_route(plan_id):return _plan_action(pause_study_plan,plan_id)
@app.route("/study-plans/<int:plan_id>/resume",methods=["POST"])
@login_required
def resume_study_plan_route(plan_id):return _plan_action(resume_study_plan,plan_id)
@app.route("/study-plans/<int:plan_id>/regenerate",methods=["POST"])
@login_required
def regenerate_study_plan_route(plan_id):return _plan_action(regenerate_remaining_plan,plan_id)


@app.errorhandler(413)
def file_too_large(error):
    return render_template(
        "upload.html",
        error="Dosya çok büyük. En fazla 16 MB yükleyebilirsin."
    ), 413


# ==================== LEGACY ROUTES (Compatibility) ====================

@app.route("/history")
def history():
    """Eski uyumluluk - dashboard'a yönlendir"""
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/history/<int:analysis_id>", methods=["GET", "POST"])
def history_detail(analysis_id):
    """Eski uyumluluk"""
    return "Bu sayfa taşındı. Lütfen /dashboard kullanın.", 404
create_table()
if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG","false").lower()=="true")
