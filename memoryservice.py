"""Privacy-conscious learning memory and profile service."""

import logging
import re
from datetime import date

from config import (
    MEMORY_CONFIDENCE_THRESHOLD, MEMORY_CONTEXT_MAX_CHARACTERS,
    MEMORY_ENABLED_DEFAULT, MEMORY_MAX_ITEMS,
    PERSONALIZATION_CONTEXT_MAX_CHARACTERS,
)
from database import get_connection


logger = logging.getLogger(__name__)
MEMORY_TYPES = {"preference", "learning_goal", "weakness", "strength", "long_term_context"}
PROFILE_FIELDS = {
    "preferred_language", "explanation_style", "preferred_difficulty",
    "preferred_answer_length", "learning_goal", "daily_study_minutes",
    "target_date", "memory_enabled", "learning_method", "explain_terms",
    "include_review", "show_sources", "suggest_follow_ups", "quiz_me",
}
SENSITIVE_TERMS = {
    "adresim", "hastalığım", "sağlık", "dinim", "siyasi", "parti",
    "telefon", "tc kimlik", "özel hayat", "cinsel",
}


def get_user_memories(user_id: int, memory_types: list[str] = None,
                      limit: int = MEMORY_MAX_ITEMS) -> list[dict]:
    if memory_types and any(item not in MEMORY_TYPES for item in memory_types):
        raise ValueError("Geçersiz memory türü.")
    limit = max(1, min(int(limit), 100))
    connection = get_connection()
    query = "SELECT * FROM user_memories WHERE user_id = ? AND is_active = 1"
    params = [user_id]
    if memory_types:
        query += " AND memory_type IN ({})".format(",".join("?" for _ in memory_types))
        params.extend(memory_types)
    query += " ORDER BY confidence DESC, updated_at DESC LIMIT ?"
    params.append(limit)
    rows = [dict(row) for row in connection.execute(query, params).fetchall()]
    connection.close()
    return rows


def upsert_user_memory(user_id: int, memory_type: str, memory_key: str,
                       memory_value: str, confidence: float,
                       source_type: str = None, source_id: int = None) -> int:
    if memory_type not in MEMORY_TYPES:
        raise ValueError("Geçersiz memory türü.")
    key, value = memory_key.strip(), memory_value.strip()
    if not key or not value or len(key) > 100 or len(value) > 1000:
        raise ValueError("Memory anahtarı veya değeri geçersiz.")
    if not 0 <= confidence <= 1:
        raise ValueError("Confidence 0 ile 1 arasında olmalıdır.")
    if confidence < MEMORY_CONFIDENCE_THRESHOLD:
        return 0
    connection = get_connection()
    connection.execute(
        """INSERT INTO user_memories
           (user_id,memory_type,memory_key,memory_value,confidence,source_type,source_id)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(user_id,memory_type,memory_key) DO UPDATE SET
             memory_value=excluded.memory_value, confidence=excluded.confidence,
             source_type=excluded.source_type, source_id=excluded.source_id,
             is_active=1, updated_at=CURRENT_TIMESTAMP""",
        (user_id, memory_type, key, value, confidence, source_type, source_id)
    )
    row = connection.execute(
        "SELECT id FROM user_memories WHERE user_id=? AND memory_type=? AND memory_key=?",
        (user_id, memory_type, key)
    ).fetchone()
    connection.commit(); connection.close()
    return row["id"]


def deactivate_user_memory(user_id: int, memory_id: int) -> bool:
    connection = get_connection()
    cursor = connection.execute(
        "UPDATE user_memories SET is_active=0,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",
        (memory_id, user_id)
    )
    connection.commit(); connection.close()
    return cursor.rowcount == 1


def delete_user_memory(user_id: int, memory_id: int) -> bool:
    connection = get_connection()
    cursor = connection.execute(
        "DELETE FROM user_memories WHERE id=? AND user_id=?", (memory_id, user_id)
    )
    connection.commit(); connection.close()
    return cursor.rowcount == 1


def delete_all_user_memories(user_id: int) -> int:
    connection = get_connection()
    cursor = connection.execute("DELETE FROM user_memories WHERE user_id=?", (user_id,))
    connection.commit(); connection.close()
    return cursor.rowcount


def get_learning_profile(user_id: int) -> dict:
    connection = get_connection()
    row = connection.execute(
        "SELECT * FROM learning_profiles WHERE user_id=?", (user_id,)
    ).fetchone()
    connection.close()
    if row:
        return dict(row)
    return {"user_id": user_id, "memory_enabled": int(MEMORY_ENABLED_DEFAULT)}


def update_learning_profile(user_id: int, updates: dict) -> dict:
    unknown = set(updates) - PROFILE_FIELDS
    if unknown:
        raise ValueError("Geçersiz profil alanı.")
    for field, maximum in (("preferred_language",50),("learning_goal",500)):
        if field in updates and updates[field] and len(str(updates[field])) > maximum:
            raise ValueError(f"{field} en fazla {maximum} karakter olabilir.")
    allowed = {
        "preferred_language": {"tr","en","auto"},
        "explanation_style": {"concise","balanced","detailed","examples","step_by_step","socratic"},
        "preferred_difficulty": {"beginner","intermediate","advanced","adaptive"},
        "preferred_answer_length": {"short","medium","long"},
        "learning_method": {"summary","practice","flashcards","examples","mixed"},
    }
    for field, values in allowed.items():
        if field in updates and updates[field] not in values:
            raise ValueError(f"Geçersiz {field}.")
    if "daily_study_minutes" in updates:
        value = int(updates["daily_study_minutes"])
        if not 10 <= value <= 480: raise ValueError("Günlük süre 10-480 olmalıdır.")
        updates["daily_study_minutes"] = value
    for field in ("memory_enabled","explain_terms","include_review","show_sources","suggest_follow_ups","quiz_me"):
        if field in updates:
            if not isinstance(updates[field], (bool,int)) or updates[field] not in (True,False,0,1):
                raise ValueError(f"Geçersiz {field} değeri.")
            updates[field] = int(bool(updates[field]))
    if "target_date" in updates and updates["target_date"]:
        date.fromisoformat(str(updates["target_date"]))
    connection = get_connection()
    connection.execute(
        "INSERT INTO learning_profiles(user_id,memory_enabled) VALUES(?,?) ON CONFLICT(user_id) DO NOTHING",
        (user_id, int(MEMORY_ENABLED_DEFAULT))
    )
    if updates:
        assignments = ",".join(f"{field}=?" for field in updates)
        connection.execute(
            f"UPDATE learning_profiles SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
            (*updates.values(), user_id)
        )
    connection.commit(); connection.close()
    return get_learning_profile(user_id)


def build_memory_context(user_id: int,
                         max_characters: int = MEMORY_CONTEXT_MAX_CHARACTERS) -> str:
    profile = get_learning_profile(user_id)
    if not profile.get("memory_enabled", MEMORY_ENABLED_DEFAULT):
        return ""
    lines = ["Kullanıcının tercihleri:"]
    labels = {
        "preferred_language":"Dil", "explanation_style":"Açıklama biçimi",
        "preferred_difficulty":"Seviye", "preferred_answer_length":"Cevap uzunluğu",
        "learning_method":"Öğrenme yöntemi", "learning_goal":"Ana hedef",
    }
    for key, label in labels.items():
        if profile.get(key): lines.append(f"- {label}: {profile[key]}")
    preferences={"explain_terms":"Teknik terimleri açıkla","include_review":"Sonda kısa tekrar ver",
                 "show_sources":"Kaynak göster","suggest_follow_ups":"Takip soruları öner","quiz_me":"Quiz ile test et"}
    enabled=[label for key,label in preferences.items() if profile.get(key)]
    if enabled:lines.append("- Ek tercihler: " + ", ".join(enabled))
    memories = get_user_memories(user_id)
    if memories:
        lines.append("\n[RELEVANT LONG-TERM MEMORY]")
        lines.extend(f"- {item['memory_value']}" for item in memories)
    result = "\n".join(lines)
    return result[:max_characters]


def extract_memory_candidates(user_message: str,
                              assistant_response: str = None) -> list[dict]:
    del assistant_response
    text = " ".join(user_message.split())
    lowered = text.lower()
    if any(term in lowered for term in SENSITIVE_TERMS):
        return []
    candidates = []
    patterns = [
        (r"(?:kısa cevap|cevapları kısa)", "preference", "answer_length", "short"),
        (r"(?:detaylı anlat|ayrıntılı anlat)", "preference", "explanation_style", "detailed"),
        (r"(?:örneklerle anlat|önce örnek)", "preference", "explanation_style", "examples"),
        (r"(.{2,80}) konusunda zorlanıyorum", "weakness", "topic", None),
        (r"hedefim (.{3,150})", "learning_goal", "primary_goal", None),
        (r"bunu hatırla[: ]+(.{3,300})", "long_term_context", "explicit_note", None),
    ]
    for pattern, memory_type, key, fixed in patterns:
        match = re.search(pattern, lowered)
        if match:
            value = fixed or match.group(1).strip()
            candidates.append({"memory_type":memory_type,"memory_key":key,
                               "memory_value":value,"confidence":0.9})
    return candidates[:3]


def process_memory_candidates(user_id: int, user_message: str,
                              assistant_response: str = None) -> list[int]:
    if not get_learning_profile(user_id).get("memory_enabled", MEMORY_ENABLED_DEFAULT):
        return []
    ids = []
    try:
        for item in extract_memory_candidates(user_message, assistant_response):
            memory_id = upsert_user_memory(user_id, **item)
            if memory_id: ids.append(memory_id)
    except Exception:
        logger.exception("Memory extraction failed user_id=%s", user_id)
    return ids


def forget_matching_memories(user_id: int, text: str) -> int:
    target = " ".join(text.lower().replace("bunu unut", "").split())
    connection = get_connection()
    if target:
        cursor = connection.execute(
            "DELETE FROM user_memories WHERE user_id=? AND lower(memory_value) LIKE ?",
            (user_id, f"%{target}%")
        )
    else:
        cursor = connection.execute(
            "DELETE FROM user_memories WHERE id=(SELECT id FROM user_memories WHERE user_id=? ORDER BY updated_at DESC LIMIT 1) AND user_id=?",
            (user_id, user_id)
        )
    connection.commit(); connection.close(); return cursor.rowcount


def build_personalization_context(user_id: int, mode: str, user_message: str,
                                  max_characters: int = PERSONALIZATION_CONTEXT_MAX_CHARACTERS) -> str:
    memory = build_memory_context(user_id, max_characters)
    parts = [memory] if memory else []
    if mode == "tutor":
        from analyticsservice import get_strong_topics, get_weak_topics
        weak, strong = get_weak_topics(user_id, 3), get_strong_topics(user_id, 3)
        if weak: parts.append("[WEAK TOPICS]\n" + ", ".join(item["topic"] for item in weak))
        if strong: parts.append("[STRONG TOPICS]\n" + ", ".join(item["topic"] for item in strong))
        from studyplanservice import get_active_study_plan
        plan = get_active_study_plan(user_id)
        if plan: parts.append(f"[ACTIVE GOAL]\n{plan['goal']} — target {plan['target_date']}")
    elif mode == "agent" and any(term in user_message.lower() for term in ("plan","hedef","ilerleme","zayıf")):
        from analyticsservice import get_weak_topics
        weak = get_weak_topics(user_id, 3)
        if weak: parts.append("[RELEVANT WEAK TOPICS]\n" + ", ".join(item["topic"] for item in weak))
    return "\n\n".join(parts)[:max_characters]
