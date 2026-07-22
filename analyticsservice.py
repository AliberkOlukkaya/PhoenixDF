"""Learning event collection and explainable analytics."""

import json
from datetime import date, datetime, timedelta

from config import ANALYTICS_DASHBOARD_DAYS
from database import get_connection


EVENT_TYPES = {"document_opened","document_analyzed","chat_message","quiz_started",
               "quiz_completed","flashcard_reviewed","study_plan_task_completed",
               "study_session_completed"}


def _topic(value: str) -> str:
    if not isinstance(value, str) or not value.strip(): raise ValueError("Topic boş olamaz.")
    normalized = " ".join(value.strip().lower().split())
    if len(normalized) > 200: raise ValueError("Topic en fazla 200 karakter olabilir.")
    return normalized


def _update_topic_progress(user_id: int, event_type: str, topic: str, score: float):
    topic = _topic(topic); score = max(0.0, min(100.0, float(score)))
    field = "quiz_success_rate" if event_type == "quiz_completed" else "flashcard_success_rate"
    connection = get_connection()
    row = connection.execute("SELECT * FROM topic_progress WHERE user_id=? AND topic=?",(user_id,topic)).fetchone()
    old_rate = row[field] if row else None; attempts = row["total_attempts"] if row else 0
    new_rate = score if old_rate is None else (old_rate * attempts + score) / (attempts + 1)
    quiz = new_rate if field == "quiz_success_rate" else (row["quiz_success_rate"] if row else None)
    flash = new_rate if field == "flashcard_success_rate" else (row["flashcard_success_rate"] if row else None)
    components=[]
    if quiz is not None: components.append((quiz,.60))
    if flash is not None: components.append((flash,.25))
    components.append((100.0,.15))
    mastery=sum(v*w for v,w in components)/sum(w for _,w in components)
    connection.execute(f"""INSERT INTO topic_progress
      (user_id,topic,mastery_score,{field},total_attempts,correct_attempts,last_seen_at)
      VALUES(?,?,?,?,1,?,CURRENT_TIMESTAMP)
      ON CONFLICT(user_id,topic) DO UPDATE SET
       mastery_score=excluded.mastery_score,{field}=excluded.{field},
       total_attempts=topic_progress.total_attempts+1,
       correct_attempts=topic_progress.correct_attempts+excluded.correct_attempts,
       last_seen_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP""",
      (user_id,topic,mastery,score,1 if score>=60 else 0))
    connection.commit();connection.close()


def record_study_event(user_id: int, event_type: str, document_id: int = None,
                       session_id: int = None, topic: str = None,
                       duration_seconds: int = 0, score: float = None,
                       metadata: dict = None, idempotency_key: str = None) -> int:
    if event_type not in EVENT_TYPES: raise ValueError("Geçersiz study event türü.")
    if duration_seconds < 0: raise ValueError("Süre negatif olamaz.")
    normalized_topic = _topic(topic) if topic else None
    connection=get_connection()
    cursor=connection.execute("""INSERT OR IGNORE INTO study_events
      (user_id,event_type,document_id,session_id,topic,duration_seconds,score,metadata_json,idempotency_key)
      VALUES(?,?,?,?,?,?,?,?,?)""",
      (user_id,event_type,document_id,session_id,normalized_topic,duration_seconds,score,
       json.dumps(metadata,ensure_ascii=False) if metadata is not None else None,idempotency_key))
    event_id=cursor.lastrowid
    if not event_id and idempotency_key:
        row=connection.execute("SELECT id FROM study_events WHERE user_id=? AND idempotency_key=?",(user_id,idempotency_key)).fetchone();event_id=row["id"]
    connection.commit();connection.close()
    if cursor.rowcount and normalized_topic and score is not None and event_type in {"quiz_completed","flashcard_reviewed"}:
        _update_topic_progress(user_id,event_type,normalized_topic,score)
    return event_id


def get_activity_summary(user_id: int, start_date, end_date) -> dict:
    connection=get_connection(); row=connection.execute("""SELECT
      COALESCE(SUM(duration_seconds),0) seconds,
      COUNT(DISTINCT CASE WHEN event_type='document_analyzed' THEN document_id END) documents,
      SUM(event_type='chat_message') chats,SUM(event_type='quiz_completed') quizzes,
      AVG(CASE WHEN event_type='quiz_completed' THEN score END) avg_quiz,
      SUM(event_type='flashcard_reviewed') flashcards
      FROM study_events WHERE user_id=? AND date(created_at) BETWEEN date(?) AND date(?)""",
      (user_id,str(start_date),str(end_date))).fetchone();connection.close()
    return {"total_study_minutes":round(row["seconds"]/60,1),"documents_analyzed":row["documents"],
            "chat_messages":row["chats"] or 0,"quizzes_completed":row["quizzes"] or 0,
            "average_quiz_score":round(row["avg_quiz"],1) if row["avg_quiz"] is not None else None,
            "flashcards_reviewed":row["flashcards"] or 0}


def get_daily_activity(user_id: int, days: int = 30) -> list[dict]:
    days=max(1,min(int(days),365)); connection=get_connection()
    rows=connection.execute("""SELECT date(created_at) day,COUNT(*) events,
      ROUND(SUM(duration_seconds)/60.0,1) minutes FROM study_events
      WHERE user_id=? AND date(created_at)>=date('now',?) GROUP BY date(created_at) ORDER BY day""",
      (user_id,f"-{days-1} days")).fetchall();connection.close();return [dict(r) for r in rows]


def get_topic_performance(user_id: int, limit: int = 20) -> list[dict]:
    c=get_connection();rows=c.execute("SELECT * FROM topic_progress WHERE user_id=? ORDER BY mastery_score ASC LIMIT ?",(user_id,limit)).fetchall();c.close();return [dict(r) for r in rows]


def get_weak_topics(user_id: int, limit: int = 5) -> list[dict]: return get_topic_performance(user_id,limit)


def get_strong_topics(user_id: int, limit: int = 5) -> list[dict]:
    c=get_connection();rows=c.execute("SELECT * FROM topic_progress WHERE user_id=? ORDER BY mastery_score DESC LIMIT ?",(user_id,limit)).fetchall();c.close();return [dict(r) for r in rows]


def get_study_streak(user_id: int) -> dict:
    c=get_connection();rows=c.execute("SELECT DISTINCT date(created_at) day FROM study_events WHERE user_id=? ORDER BY day",(user_id,)).fetchall();c.close()
    dates=[date.fromisoformat(r["day"]) for r in rows]
    if not dates:return {"current_streak":0,"longest_streak":0,"studied_days":0}
    longest=current_run=1
    for previous,current in zip(dates,dates[1:]):
        current_run=current_run+1 if current-previous==timedelta(days=1) else 1;longest=max(longest,current_run)
    today=date.today();current=0; expected=today if dates[-1]==today else today-timedelta(days=1)
    for item in reversed(dates):
        if item==expected:current+=1;expected-=timedelta(days=1)
        elif item<expected:break
    return {"current_streak":current,"longest_streak":longest,"studied_days":len(dates)}


def get_dashboard_analytics(user_id: int) -> dict:
    end=date.today();summary=get_activity_summary(user_id,end-timedelta(days=ANALYTICS_DASHBOARD_DAYS-1),end);streak=get_study_streak(user_id)
    c=get_connection();row=c.execute("""SELECT COUNT(*) total,SUM(status='completed') completed FROM study_plan_tasks WHERE user_id=?""",(user_id,)).fetchone();c.close()
    summary.update(streak);summary.update({"weak_topics":get_weak_topics(user_id),"strong_topics":get_strong_topics(user_id),"daily_activity":get_daily_activity(user_id,ANALYTICS_DASHBOARD_DAYS),"plan_completion_rate":round((row["completed"] or 0)/row["total"]*100,1) if row["total"] else 0})
    return summary
