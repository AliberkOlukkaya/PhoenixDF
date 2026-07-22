"""Optimized, short-lived dashboard aggregation."""
import time
from analyticsservice import get_dashboard_analytics
from authservice import get_user
from cache import app_cache
from config import DASHBOARD_CACHE_TTL
from database import get_chat_sessions_by_user,get_user_documents
from performance import log_timing
from studyplanservice import get_today_study_tasks

def get_dashboard_data(user_id:int)->dict:
    key=f"dashboard:{user_id}";cached=app_cache.get(key)
    if cached is not None:return cached
    started=time.perf_counter()
    value={"user":get_user(user_id),"analytics":get_dashboard_analytics(user_id),
           "today_tasks":get_today_study_tasks(user_id),
           "documents":[dict(x) for x in get_user_documents(user_id)],
           "recent_chats":[dict(x) for x in get_chat_sessions_by_user(user_id)[:5]]}
    app_cache.set(key,value,DASHBOARD_CACHE_TTL)
    log_timing("dashboard_data",started,user_id=user_id,cache_hit=False)
    return value

def invalidate_dashboard(user_id:int):app_cache.delete_prefix(f"dashboard:{user_id}")
