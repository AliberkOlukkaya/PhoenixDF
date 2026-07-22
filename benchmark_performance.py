"""Repeatable local benchmark; does not call the external LLM provider."""
import json,time
from analyticsservice import get_dashboard_analytics
from authservice import get_user
from cache import app_cache
from dashboardservice import get_dashboard_data
from database import get_chat_messages,get_chat_sessions_by_user,get_user_documents
from ragservice import clear_retrieval_caches,retrieve_relevant_chunks
from studyplanservice import get_today_study_tasks

USER_ID=1;DOCUMENT_ID=4
def measure(fn):
    started=time.perf_counter();value=fn();return round((time.perf_counter()-started)*1000,2),value
def old_dashboard():
    return {"user":get_user(USER_ID),"analytics":get_dashboard_analytics(USER_ID),
      "today_tasks":get_today_study_tasks(USER_ID),"documents":list(get_user_documents(USER_ID)),
      "recent_chats":list(get_chat_sessions_by_user(USER_ID))[:5]}
def main():
    results={};results["dashboard_uncached_ms"]=measure(old_dashboard)[0]
    app_cache.clear();results["dashboard_cold_ms"]=measure(lambda:get_dashboard_data(USER_ID))[0]
    results["dashboard_warm_ms"]=measure(lambda:get_dashboard_data(USER_ID))[0]
    results["analytics_ms"]=measure(lambda:get_dashboard_analytics(USER_ID))[0]
    results["chat_sessions_ms"]=measure(lambda:get_chat_sessions_by_user(USER_ID))[0]
    clear_retrieval_caches();results["rag_cold_ms"]=measure(lambda:retrieve_relevant_chunks("ana kavramlar nelerdir",USER_ID,[DOCUMENT_ID]))[0]
    results["rag_warm_ms"]=measure(lambda:retrieve_relevant_chunks("ana kavramlar nelerdir",USER_ID,[DOCUMENT_ID]))[0]
    sessions=get_chat_sessions_by_user(USER_ID)
    if sessions:results["chat_messages_page_ms"]=measure(lambda:get_chat_messages(sessions[0]["id"],USER_ID,100))[0]
    print(json.dumps(results,indent=2,ensure_ascii=False))
if __name__=="__main__":main()
