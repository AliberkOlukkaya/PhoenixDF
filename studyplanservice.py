"""Deterministic, ownership-safe dynamic study planner."""

import json
from datetime import date, datetime, timedelta

from analyticsservice import get_strong_topics, get_weak_topics, record_study_event
from config import (STUDY_PLAN_MAX_DAYS, STUDY_PLAN_MAX_TASKS,
                    STUDY_PLAN_MIN_DAILY_MINUTES, STUDY_PLAN_MAX_DAILY_MINUTES,
                    STUDY_PLAN_REGENERATION_COOLDOWN_HOURS)
from database import get_connection, get_document_by_id
from memoryservice import get_learning_profile


def _date(value): return value if isinstance(value,date) else date.fromisoformat(str(value))


def _owned_documents(user_id, ids):
    if not ids or any(isinstance(i,bool) or not isinstance(i,int) for i in ids): raise ValueError("En az bir geçerli belge gerekli.")
    docs=[get_document_by_id(i,user_id) for i in dict.fromkeys(ids)]
    if any(doc is None for doc in docs): raise PermissionError("Belgelerden birine erişim izniniz yok.")
    return docs


def _eligible_days(start,target,preferred):
    days=[];current=start
    while current<=target:
        if not preferred or current.weekday() in preferred:days.append(current)
        current+=timedelta(days=1)
    return days


def create_dynamic_study_plan(user_id:int,goal:str,document_ids:list[int],start_date,target_date,daily_minutes:int,preferred_days:list[int]=None)->dict:
    goal=goal.strip() if isinstance(goal,str) else ""
    if not goal or len(goal)>500:raise ValueError("Hedef 1-500 karakter olmalıdır.")
    start,target=_date(start_date),_date(target_date)
    if start<date.today() or target<=start:raise ValueError("Plan tarihleri geçersiz.")
    if (target-start).days>STUDY_PLAN_MAX_DAYS:raise ValueError("Plan süresi çok uzun.")
    profile=get_learning_profile(user_id)
    daily_minutes=daily_minutes if daily_minutes is not None else profile.get("daily_study_minutes",30)
    if not STUDY_PLAN_MIN_DAILY_MINUTES<=int(daily_minutes)<=STUDY_PLAN_MAX_DAILY_MINUTES:raise ValueError("Günlük süre sınır dışında.")
    if preferred_days and any(isinstance(d,bool) or not isinstance(d,int) or d not in range(7) for d in preferred_days):raise ValueError("Tercih edilen günler geçersiz.")
    docs=_owned_documents(user_id,document_ids);days=_eligible_days(start,target,preferred_days)
    if not days:raise ValueError("Seçilen aralıkta çalışma günü yok.")
    weak=get_weak_topics(user_id,5)
    tasks=[];types=["read","flashcards","practice","review"]
    for index,day in enumerate(days):
        doc=docs[index%len(docs)];task_type=types[index%len(types)]
        if index==len(days)-1:task_type="quiz"
        elif index==len(days)-2:task_type="revision"
        topic=weak[index%len(weak)]["topic"] if weak else doc["file_name"]
        tasks.append({"task_date":day,"task_type":task_type,"title":f"{topic}: {task_type}",
          "description":f"{doc['file_name']} belgesiyle çalış. {str(doc['analysis'] or '')[:180]}","document_id":doc["id"],"topic":topic,
          "estimated_minutes":int(daily_minutes),"priority":1 if weak else 3})
        if len(tasks)>=STUDY_PLAN_MAX_TASKS:break
    connection=get_connection();cur=connection.execute("""INSERT INTO study_plans
      (user_id,title,goal,start_date,target_date,daily_minutes,status,source_document_ids_json)
      VALUES(?,?,?,?,?,?,'active',?)""",(user_id,goal[:100],goal,str(start),str(target),int(daily_minutes),json.dumps(document_ids)))
    plan_id=cur.lastrowid
    connection.executemany("""INSERT INTO study_plan_tasks
      (plan_id,user_id,task_date,task_type,title,description,document_id,topic,estimated_minutes,priority)
      VALUES(?,?,?,?,?,?,?,?,?,?)""",[(plan_id,user_id,str(t["task_date"]),t["task_type"],t["title"],t["description"],t["document_id"],t["topic"],t["estimated_minutes"],t["priority"]) for t in tasks])
    connection.commit();connection.close();return get_study_plan(user_id,plan_id)


def get_active_study_plan(user_id:int):
    c=get_connection();row=c.execute("SELECT * FROM study_plans WHERE user_id=? AND status='active' ORDER BY id DESC LIMIT 1",(user_id,)).fetchone();c.close();return dict(row) if row else None


def get_study_plans_by_user(user_id:int)->list[dict]:
    c=get_connection();rows=c.execute("SELECT * FROM study_plans WHERE user_id=? ORDER BY id DESC",(user_id,)).fetchall();c.close();return [dict(r) for r in rows]


def get_today_study_tasks(user_id:int)->list[dict]:
    c=get_connection();rows=c.execute("SELECT * FROM study_plan_tasks WHERE user_id=? AND task_date=date('now','localtime') AND status IN ('pending','in_progress','rescheduled') ORDER BY priority,id",(user_id,)).fetchall();c.close();return [dict(r) for r in rows]


def get_study_plan(user_id:int,plan_id:int):
    c=get_connection();row=c.execute("SELECT * FROM study_plans WHERE id=? AND user_id=?",(plan_id,user_id)).fetchone();c.close()
    if not row:return None
    result=dict(row);result["tasks"]=get_study_plan_tasks(user_id,plan_id);return result


def get_study_plan_tasks(user_id:int,plan_id:int)->list[dict]:
    c=get_connection();rows=c.execute("""SELECT t.* FROM study_plan_tasks t JOIN study_plans p ON p.id=t.plan_id
      WHERE t.plan_id=? AND t.user_id=? AND p.user_id=? ORDER BY task_date,id""",(plan_id,user_id,user_id)).fetchall();c.close();return [dict(r) for r in rows]


def _task(user_id,task_id):
    c=get_connection();row=c.execute("""SELECT t.* FROM study_plan_tasks t JOIN study_plans p ON p.id=t.plan_id
      WHERE t.id=? AND t.user_id=? AND p.user_id=?""",(task_id,user_id,user_id)).fetchone();c.close();return row


def complete_study_task(user_id:int,task_id:int,completion_score:float=None)->dict:
    row=_task(user_id,task_id)
    if not row:raise PermissionError("Göreve erişim izniniz yok.")
    if completion_score is not None and not 0<=float(completion_score)<=100:raise ValueError("Skor 0-100 olmalıdır.")
    c=get_connection();c.execute("UPDATE study_plan_tasks SET status='completed',completion_score=?,completed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",(completion_score,task_id,user_id));c.commit();c.close()
    record_study_event(user_id,"study_plan_task_completed",document_id=row["document_id"],topic=row["topic"],duration_seconds=row["estimated_minutes"]*60,score=completion_score,idempotency_key=f"task:{task_id}:completed")
    return dict(_task(user_id,task_id))


def skip_study_task(user_id:int,task_id:int)->dict:
    if not _task(user_id,task_id):raise PermissionError("Göreve erişim izniniz yok.")
    c=get_connection();c.execute("UPDATE study_plan_tasks SET status='skipped',updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",(task_id,user_id));c.commit();c.close();return dict(_task(user_id,task_id))


def reschedule_study_task(user_id:int,task_id:int,new_date)->dict:
    task=_task(user_id,task_id)
    if not task:raise PermissionError("Göreve erişim izniniz yok.")
    new=_date(new_date)
    if new<date.today():raise ValueError("Geçmiş tarihe ertelenemez.")
    plan=get_study_plan(user_id,task["plan_id"])
    if new>_date(plan["target_date"]):raise ValueError("Görev plan hedef tarihinden sonraya ertelenemez.")
    c=get_connection();c.execute("UPDATE study_plan_tasks SET status='rescheduled',task_date=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",(str(new),task_id,user_id));c.commit();c.close();return dict(_task(user_id,task_id))


def _plan_status(user_id,plan_id,status):
    c=get_connection();cur=c.execute("UPDATE study_plans SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",(status,plan_id,user_id));c.commit();c.close()
    if cur.rowcount!=1:raise PermissionError("Plana erişim izniniz yok.")
    return get_study_plan(user_id,plan_id)


def pause_study_plan(user_id:int,plan_id:int)->dict:return _plan_status(user_id,plan_id,"paused")
def resume_study_plan(user_id:int,plan_id:int)->dict:return _plan_status(user_id,plan_id,"active")


def regenerate_remaining_plan(user_id:int,plan_id:int)->dict:
    plan=get_study_plan(user_id,plan_id)
    if not plan:raise PermissionError("Plana erişim izniniz yok.")
    if plan["last_regenerated_at"]:
        last=datetime.fromisoformat(plan["last_regenerated_at"])
        if datetime.now()-last<timedelta(hours=STUDY_PLAN_REGENERATION_COOLDOWN_HOURS):raise ValueError("Plan yenileme bekleme süresi dolmadı.")
    pending=[t for t in plan["tasks"] if t["status"] in {"pending","rescheduled"}]
    weak=get_weak_topics(user_id,3)
    days=_eligible_days(max(date.today(),_date(plan["start_date"])),_date(plan["target_date"]),None)
    if not days:raise ValueError("Plan için kalan gün yok.")
    c=get_connection()
    for index,task in enumerate(pending):
        topic=weak[index%len(weak)]["topic"] if weak and index%3==0 else task["topic"]
        title=f"{topic}: review" if topic!=task["topic"] else task["title"]
        priority=1 if topic!=task["topic"] else task["priority"]
        c.execute("UPDATE study_plan_tasks SET task_date=?,status='rescheduled',topic=?,title=?,priority=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",(str(days[index%len(days)]),topic,title,priority,task["id"],user_id))
    c.execute("UPDATE study_plans SET last_regenerated_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",(plan_id,user_id));c.commit();c.close();return get_study_plan(user_id,plan_id)
