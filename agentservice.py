"""Secure, whitelist-based Agent Mode planning and execution."""

import json
import logging
from typing import Any, Callable, Optional

from config import PLANNING_MODEL
from LLMservice import call_llm
logger = logging.getLogger(__name__)

ALLOWED_TOOLS = {
    "summarize_document",
    "generate_quiz",
    "generate_flashcards",
    "explain_topic",
    "compare_documents",
    "create_study_plan",
}
MAX_PLAN_STEPS = 8
MAX_CONTEXT_LENGTH = 20_000
MAX_HISTORY_LENGTH = 4_000


def _bounded_integer(arguments: dict, name: str, default: int,
                     minimum: int, maximum: int) -> int:
    value = arguments.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} tam sayı olmalıdır.")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} {minimum} ile {maximum} arasında olmalıdır.")
    return value


def _validate_arguments(tool: str, arguments: dict) -> dict:
    if not isinstance(arguments, dict):
        raise ValueError("Her adımın arguments alanı bir nesne olmalıdır.")
    clean = dict(arguments)
    if tool == "generate_quiz":
        clean["question_count"] = _bounded_integer(
            clean, "question_count", 10, 1, 30
        )
    elif tool == "generate_flashcards":
        clean["card_count"] = _bounded_integer(clean, "card_count", 10, 1, 50)
    elif tool == "create_study_plan":
        clean["days"] = _bounded_integer(clean, "days", 7, 1, 90)
    elif tool == "explain_topic":
        topic = clean.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("explain_topic için topic zorunludur.")
        if len(topic.strip()) > 300:
            raise ValueError("topic en fazla 300 karakter olabilir.")
        clean["topic"] = topic.strip()
    elif tool == "compare_documents":
        document_ids = clean.get("document_ids")
        if (
            not isinstance(document_ids, list)
            or len(document_ids) < 2
            or any(isinstance(item, bool) or not isinstance(item, int)
                   for item in document_ids)
        ):
            raise ValueError("compare_documents en az iki integer document_id ister.")
        clean["document_ids"] = document_ids
    return clean


def validate_agent_plan(plan: Any) -> dict:
    if not isinstance(plan, dict):
        raise ValueError("Agent planı bir JSON nesnesi olmalıdır.")
    goal = plan.get("goal")
    steps = plan.get("steps")
    if not isinstance(goal, str) or not goal.strip():
        raise ValueError("Agent planında geçerli bir goal bulunmalıdır.")
    if not isinstance(steps, list) or not steps:
        raise ValueError("Agent planı en az bir adım içermelidir.")
    if len(steps) > MAX_PLAN_STEPS:
        raise ValueError("Agent planı en fazla 8 adım içerebilir.")

    validated_steps = []
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("Her agent adımı bir JSON nesnesi olmalıdır.")
        tool = step.get("tool")
        if tool not in ALLOWED_TOOLS:
            raise ValueError(f"İzin verilmeyen agent aracı: {tool}")
        validated_steps.append({
            "tool": tool,
            "arguments": _validate_arguments(tool, step.get("arguments")),
        })
    return {"goal": goal.strip(), "steps": validated_steps}


def _parse_plan(response_text: str) -> dict:
    if not response_text or not response_text.strip():
        raise ValueError("Agent planlayıcısı boş cevap döndürdü.")
    if "```" in response_text:
        raise ValueError("Agent planı Markdown kod bloğu içeremez.")
    try:
        raw_plan = json.loads(response_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Agent planı geçerli JSON değil: {exc}") from exc
    return validate_agent_plan(raw_plan)


def create_agent_plan(user_request: str, document_context: str,
                      chat_history: Optional[list] = None) -> dict:
    if not isinstance(user_request, str) or not user_request.strip():
        raise ValueError("Kullanıcı isteği boş olamaz.")
    context = (document_context or "")[:MAX_CONTEXT_LENGTH]
    history_lines = []
    for message in (chat_history or [])[-6:]:
        try:
            history_lines.append(
                f"{message['role']}: {str(message['content'] if 'content' in message else message['message'])[:500]}"
            )
        except (KeyError, TypeError):
            continue
    history = "\n".join(history_lines)[:MAX_HISTORY_LENGTH]
    allowed = ", ".join(sorted(ALLOWED_TOOLS))
    prompt = f"""Kullanıcı isteğini güvenli araç adımlarına böl.
Yalnızca geçerli JSON döndür; Markdown kullanma.
Şema: {{"goal":"ana istek","steps":[{{"tool":"tool_adı","arguments":{{}}}}]}}
En fazla {MAX_PLAN_STEPS} adım kullan.
İzin verilen araçlar: {allowed}

Belge bağlamı:
{context}

Sohbet geçmişi:
{history}

Kullanıcı isteği:
{user_request.strip()}"""
    try:
        response_text = call_llm(
            messages=[
                {"role": "system", "content": "Yalnızca doğrulanabilir JSON plan üret."},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            model=PLANNING_MODEL,
        )
        return _parse_plan(response_text)
    except ValueError:
        raise
    except Exception as exc:
        logger.exception("Agent planı oluşturulamadı")
        raise ValueError("Agent planı şu anda oluşturulamıyor.") from exc


def _default_llm(prompt: str) -> str:
    content = call_llm(
        messages=[
            {"role": "system", "content": "Türkçe yanıt veren bir eğitim uzmanısın."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.4,
    )
    return content


def _call_llm(context: str, instruction: str, services: Optional[dict]) -> dict:
    llm: Callable[[str], str] = (services or {}).get("llm", _default_llm)
    return {"content": llm(f"{instruction}\n\nBelge bağlamı:\n{context[:MAX_CONTEXT_LENGTH]}")}


def handle_summarize_document(context: str, arguments: dict,
                              services: Optional[dict] = None) -> dict:
    return _call_llm(context, "Belgeyi açık ve maddeli biçimde özetle.", services)


def handle_generate_quiz(context: str, arguments: dict,
                         services: Optional[dict] = None) -> dict:
    count = _validate_arguments("generate_quiz", arguments)["question_count"]
    return _call_llm(context, f"{count} adet dört seçenekli quiz sorusu ve cevap anahtarı üret.", services)


def handle_generate_flashcards(context: str, arguments: dict,
                               services: Optional[dict] = None) -> dict:
    count = _validate_arguments("generate_flashcards", arguments)["card_count"]
    return _call_llm(context, f"{count} adet soru-cevap flashcard üret.", services)


def handle_explain_topic(context: str, arguments: dict,
                         services: Optional[dict] = None) -> dict:
    topic = _validate_arguments("explain_topic", arguments)["topic"]
    return _call_llm(context, f"Şu konuyu belgeye dayanarak açıkla: {topic}", services)


def handle_compare_documents(context: str, arguments: dict,
                             services: Optional[dict] = None) -> dict:
    document_ids = _validate_arguments("compare_documents", arguments)["document_ids"]
    loader = (services or {}).get("document_loader")
    if not callable(loader):
        raise ValueError("Belge karşılaştırma servisi kullanılamıyor.")
    documents = []
    for document_id in document_ids:
        document = loader(document_id)
        if not document:
            raise ValueError("Karşılaştırma belgelerinden birine erişim izniniz yok.")
        documents.append(
            f"Belge {document_id}:\n{str(document['pdf_text'])[:MAX_CONTEXT_LENGTH // len(document_ids)]}"
        )
    return _call_llm("\n\n".join(documents), "Belgeleri benzerlik ve farklarıyla karşılaştır.", services)


def handle_create_study_plan(context: str, arguments: dict,
                             services: Optional[dict] = None) -> dict:
    days = _validate_arguments("create_study_plan", arguments)["days"]
    return _call_llm(context, f"Belge için uygulanabilir {days} günlük çalışma planı oluştur.", services)


TOOL_HANDLERS = {
    "summarize_document": handle_summarize_document,
    "generate_quiz": handle_generate_quiz,
    "generate_flashcards": handle_generate_flashcards,
    "explain_topic": handle_explain_topic,
    "compare_documents": handle_compare_documents,
    "create_study_plan": handle_create_study_plan,
}


def execute_agent_plan(plan: dict, context: str,
                       services: Optional[dict] = None) -> dict:
    validated_plan = validate_agent_plan(plan)
    result = {"goal": validated_plan["goal"], "status": "completed", "steps": []}
    for step in validated_plan["steps"]:
        tool = step["tool"]
        try:
            output = TOOL_HANDLERS[tool](context[:MAX_CONTEXT_LENGTH], step["arguments"], services)
            result["steps"].append({"tool": tool, "status": "completed", "result": output})
        except Exception as exc:
            logger.exception("Agent aracı başarısız oldu: %s", tool)
            result["status"] = "failed"
            result["error_message"] = f"{tool} adımı tamamlanamadı. Lütfen tekrar deneyin."
            result["steps"].append({
                "tool": tool, "status": "failed",
                "error": result["error_message"],
            })
            break
    return result


def run_agent_workflow(user_message: str, pdf_text: str, context_chunks: list,
                       analysis_id: int, chat_history: Optional[list] = None,
                       services: Optional[dict] = None) -> dict:
    """Backward-compatible adapter for the original application entry point."""
    del analysis_id
    context = "\n\n".join(
        str(chunk["chunk_text"]) for chunk in context_chunks[:8]
        if chunk["chunk_text"]
    ) or pdf_text[:MAX_CONTEXT_LENGTH]
    plan = create_agent_plan(user_message, context, chat_history)
    execution = execute_agent_plan(plan, context, services)
    parts = []
    for step in execution["steps"]:
        if step["status"] == "completed":
            parts.append(str(step["result"].get("content", step["result"])))
        else:
            parts.append(step["error"])
    return {
        "plan": execution["goal"],
        "results": [
            {"step": index, "task": step["tool"], "status": step["status"],
             "result": step.get("result", {}).get("content", step.get("error", ""))}
            for index, step in enumerate(execution["steps"], 1)
        ],
        "final_answer": "\n\n".join(parts),
        "execution": execution,
        "raw_plan": plan,
    }
