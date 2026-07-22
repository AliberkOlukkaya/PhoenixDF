"""PhoenixDF versioned REST API for the parallel Next.js frontend."""
import json,os,secrets
from functools import wraps
from flask import Blueprint,jsonify,request,session
from werkzeug.utils import secure_filename
from authservice import get_user,login_user,register_user
from database import (archive_chat_session,create_chat_session,delete_chat_session,delete_document,
 get_chat_messages,get_chat_session_by_id,get_chat_sessions_by_user,get_document_by_id,
 get_document_chunks_for_user,get_user_documents,save_chat_message,touch_chat_session,
 update_chat_session_title,get_flashcard_progress,save_document,save_document_chunks,
 update_document_chunk_embedding,update_document_study_material,
 get_collection_documents_for_user,save_quiz_result,update_flashcard_progress,get_material_job)
from analyticsservice import get_dashboard_analytics,record_study_event
from memoryservice import (delete_all_user_memories,delete_user_memory,get_learning_profile,
 get_user_memories,update_learning_profile)
from studyplanservice import (complete_study_task,create_dynamic_study_plan,get_study_plan,
 get_study_plans_by_user,get_today_study_tasks,pause_study_plan,regenerate_remaining_plan,
 reschedule_study_task,resume_study_plan,skip_study_task)
from chatservice import generate_ai_response
from dashboardservice import get_dashboard_data,invalidate_dashboard
from documentservice import submit_document_job,submit_material_job,enqueue_material_job
from aiservice import analyze_text
from pdfreader import extract_text
from LLMservice import generate_study_material
from ragservice import chunk_text,build_index_for_analysis
from embeddingservice import create_embedding,embedding_to_json
from runtimepaths import UPLOAD_DIR

api=Blueprint("api",__name__,url_prefix="/api/v1")

def ok(data=None,status=200):return jsonify({"success":True,"data":data}),status
def fail(code,message,status=400,retryable=False):return jsonify({"success":False,"error":{"code":code,"message":message,"retryable":retryable}}),status
def rowdict(row):return dict(row) if row else None

def api_login_required(view):
 @wraps(view)
 def wrapped(*args,**kwargs):
  if "user_id" not in session:return fail("UNAUTHORIZED","Oturum açmanız gerekiyor.",401)
  return view(*args,**kwargs)
 return wrapped

@api.before_request
def csrf_protect():
 if request.method in {"POST","PUT","PATCH","DELETE"}:
  token=request.headers.get("X-CSRF-Token")
  if not token or not secrets.compare_digest(token,session.get("csrf_token","")):
   return fail("CSRF_FAILED","Güvenlik doğrulaması başarısız.",403)

@api.get("/auth/csrf")
def csrf_token():
 session["csrf_token"]=secrets.token_urlsafe(32);return ok({"csrf_token":session["csrf_token"]})

@api.post("/auth/login")
def api_login():
 body=request.get_json(silent=True) or {};result=login_user(str(body.get("username","")).strip(),str(body.get("password","")))
 if not result["success"]:return fail("INVALID_CREDENTIALS",result["message"],401)
 session["user_id"]=result["user"]["id"];session["username"]=result["user"]["username"]
 return ok(result["user"])

@api.post("/auth/register")
def api_register():
 b=request.get_json(silent=True) or {};result=register_user(str(b.get("username","")).strip(),str(b.get("email","")).strip(),str(b.get("password","")))
 if not result["success"]:return fail("REGISTRATION_FAILED",result["message"],422)
 session["user_id"]=result["user_id"];return ok(get_user(result["user_id"]),201)

@api.get("/auth/me")
@api_login_required
def api_me():return ok(get_user(session["user_id"]))

@api.post("/auth/logout")
@api_login_required
def api_logout():session.clear();return ok(None)

@api.get("/dashboard")
@api_login_required
def api_dashboard():
 return ok(get_dashboard_data(session["user_id"]))

@api.post("/document-jobs")
@api_login_required
def api_create_document_job():
 pdf=request.files.get("pdf_file")
 if not pdf or not pdf.filename:return fail("VALIDATION_ERROR","Bir PDF dosyası seçin.",422)
 if not pdf.filename.lower().endswith(".pdf"):return fail("UNSUPPORTED_FILE","Yalnızca PDF desteklenir.",415)
 filename=secure_filename(pdf.filename);path=str(UPLOAD_DIR/f"{secrets.token_hex(8)}-{filename}")
 try:
  pdf.save(path);uid=session["user_id"];document_id=save_document(uid,filename,"","",status="uploaded")
  if not submit_document_job(document_id,uid,path):return fail("JOB_EXISTS","Belge zaten işleniyor.",409)
  invalidate_dashboard(uid);return ok({"id":document_id,"file_name":filename,"status":"uploaded"},202)
 except Exception:
  if os.path.exists(path):os.remove(path)
  return fail("UPLOAD_FAILED","Dosya yüklenemedi.",500)

@api.get("/documents")
@api_login_required
def api_documents():return ok([dict(x) for x in get_user_documents(session["user_id"])])

@api.post("/documents")
@api_login_required
def api_upload_document():
 pdf=request.files.get("pdf_file")
 if not pdf or not pdf.filename:return fail("VALIDATION_ERROR","Bir PDF dosyası seçin.",422)
 if not pdf.filename.lower().endswith(".pdf"):return fail("UNSUPPORTED_FILE","Yalnızca PDF dosyaları desteklenir.",415)
 filename=secure_filename(pdf.filename);path=str(UPLOAD_DIR/f"{secrets.token_hex(8)}-{filename}")
 try:
  pdf.save(path);text=extract_text(path)
  if not text.strip():return fail("EMPTY_DOCUMENT","PDF dosyasından okunabilir metin çıkarılamadı.",422)
  analysis=analyze_text(text);document_id=save_document(session["user_id"],filename,str(analysis),text)
  save_document_chunks(document_id,chunk_text(text))
  for row in get_document_chunks_for_user(document_id,session["user_id"]):
   if not row["embedding"]:update_document_chunk_embedding(row["id"],embedding_to_json(create_embedding(row["chunk_text"])))
  records=get_document_chunks_for_user(document_id,session["user_id"]);build_index_for_analysis(records,document_id)
  material=generate_study_material(str(analysis));update_document_study_material(document_id,material)
  record_study_event(session["user_id"],"document_analyzed",document_id=document_id,idempotency_key=f"document-analyzed:{document_id}")
  return api_document(document_id)[0],201
 except Exception:
  return fail("DOCUMENT_PROCESSING_FAILED","Belge işlenemedi. Lütfen dosyayı kontrol edip tekrar deneyin.",500)
 finally:
  if os.path.exists(path):os.remove(path)

@api.get("/documents/<int:document_id>")
@api_login_required
def api_document(document_id):
 doc=get_document_by_id(document_id,session["user_id"])
 if not doc:return fail("NOT_FOUND","Belge bulunamadı.",404)
 data=dict(doc);pdf_text=str(data.pop("pdf_text","") or "");chunks=get_document_chunks_for_user(document_id,session["user_id"])
 pages=[row["page_number"] for row in chunks if row["page_number"] is not None]
 data["statistics"]={"word_count":len(pdf_text.split()),"character_count":len(pdf_text),
                     "chunk_count":len(chunks),"page_count":max(pages) if pages else None}
 data["flashcard_progress"]={str(row["flashcard_id"]):bool(row["mastered"])
                             for row in get_flashcard_progress(session["user_id"],document_id)}
 try:data["study_material"]=json.loads(data.get("study_material") or "null")
 except json.JSONDecodeError:data["study_material"]=None
 return ok(data)

@api.post("/documents/<int:document_id>/materials")
@api_login_required
def api_regenerate_materials(document_id):
 uid=session["user_id"]
 if not get_document_by_id(document_id,uid):return fail("NOT_FOUND","Belge bulunamadı.",404)
 if not submit_material_job(document_id,uid):return fail("JOB_EXISTS","Materyaller zaten hazırlanıyor.",409)
 return ok({"status":"generating_material"},202)

@api.post("/documents/<int:document_id>/<section>/regenerate")
@api_login_required
def api_regenerate_material_section(document_id,section):
 uid=session["user_id"]
 if section not in {"summary","analysis","flashcards","quiz"}:return fail("NOT_FOUND","Materyal bölümü bulunamadı.",404)
 if not get_document_by_id(document_id,uid):return fail("NOT_FOUND","Belge bulunamadı.",404)
 body=request.get_json(silent=True) or {};summary_mode=body.get("summary_mode","detailed");language=body.get("language","tr");force=body.get("force_regenerate",False)
 if summary_mode not in {"concise","detailed","comprehensive"}:return fail("VALIDATION_ERROR","Geçersiz özet modu.",422)
 if language not in {"tr","en","auto"}:return fail("VALIDATION_ERROR","Geçersiz özet dili.",422)
 if not isinstance(force,bool):return fail("VALIDATION_ERROR","force_regenerate boolean olmalıdır.",422)
 job,created=enqueue_material_job(document_id,uid,section,summary_mode,language,force)
 return ok({"job_id":job["id"],"status":job["status"],"material_type":section,"created":created,"summary_mode":summary_mode,"language":language,"cached":job["id"]=="cached"},202 if job["status"]!="ready" else 200)

@api.get("/material-jobs/<job_id>")
@api_login_required
def api_material_job(job_id):
 job=get_material_job(job_id,session["user_id"])
 if not job:return fail("NOT_FOUND","İşlem bulunamadı.",404)
 return ok({"job_id":job["id"],"document_id":job["document_id"],"material_type":job["material_type"],"status":job["status"],"error_code":job["error_code"]})

@api.post("/documents/<int:document_id>/quiz-results")
@api_login_required
def api_quiz_result(document_id):
 uid=session["user_id"]
 if not get_document_by_id(document_id,uid):return fail("NOT_FOUND","Belge bulunamadı.",404)
 body=request.get_json(silent=True) or {};total=body.get("questions_count");correct=body.get("correct_answers")
 if any(isinstance(value,bool) or not isinstance(value,int) for value in (total,correct)) or total<=0 or not 0<=correct<=total:return fail("VALIDATION_ERROR","Geçersiz quiz sonucu.",422)
 result_id=save_quiz_result(uid,document_id,total,correct);record_study_event(uid,"quiz_completed",document_id=document_id,topic=f"document:{document_id}",score=correct/total*100,idempotency_key=f"quiz-result:{result_id}")
 return ok({"score":round(correct/total*100,1)},201)

@api.post("/documents/<int:document_id>/flashcards/<int:card_id>/progress")
@api_login_required
def api_flashcard_progress(document_id,card_id):
 uid=session["user_id"];document=get_document_by_id(document_id,uid)
 if not document:return fail("NOT_FOUND","Belge bulunamadı.",404)
 try:material=json.loads(document["study_material"] or "{}");card=material["flashcards"][card_id]
 except (json.JSONDecodeError,KeyError,IndexError,TypeError):return fail("VALIDATION_ERROR","Flashcard bulunamadı.",422)
 mastered=(request.get_json(silent=True) or {}).get("mastered")
 if not isinstance(mastered,bool):return fail("VALIDATION_ERROR","Geçersiz ilerleme değeri.",422)
 update_flashcard_progress(uid,document_id,str(card_id),mastered);record_study_event(uid,"flashcard_reviewed",document_id=document_id,topic=card.get("question",f"document:{document_id}"),score=100 if mastered else 0)
 return ok({"mastered":mastered})

@api.delete("/documents/<int:document_id>")
@api_login_required
def api_delete_document(document_id):
 return ("",204) if delete_document(document_id,session["user_id"]) else fail("NOT_FOUND","Belge bulunamadı.",404)

@api.get("/chats")
@api_login_required
def api_chats():return ok([dict(x) for x in get_chat_sessions_by_user(session["user_id"],request.args.get("archived")=="1")])

@api.post("/chats")
@api_login_required
def api_new_chat():
 b=request.get_json(silent=True) or {}
 uid=session["user_id"];document_id=b.get("document_id");collection_id=b.get("collection_id")
 if document_id is not None and not get_document_by_id(document_id,uid):return fail("FORBIDDEN","Belgeye erişim izniniz yok.",403)
 if collection_id is not None and not get_collection_documents_for_user(collection_id,uid):return fail("FORBIDDEN","Koleksiyona erişim izniniz yok.",403)
 try:sid=create_chat_session(session["user_id"],str(b.get("title","Yeni Sohbet")),str(b.get("session_type","general")),b.get("document_id"),b.get("collection_id"));return ok(rowdict(get_chat_session_by_id(sid,session["user_id"])),201)
 except ValueError as exc:return fail("VALIDATION_ERROR",str(exc),422)

@api.get("/chats/<int:sid>")
@api_login_required
def api_chat(sid):
 chat=get_chat_session_by_id(sid,session["user_id"])
 if not chat:return fail("NOT_FOUND","Sohbet bulunamadı.",404)
 messages=[];limit=max(1,min(request.args.get("limit",50,type=int),100));before_id=request.args.get("before_id",type=int)
 for row in get_chat_messages(sid,session["user_id"],limit,before_id):
  item=dict(row)
  try:item["metadata"]=json.loads(item.get("metadata_json") or "null")
  except json.JSONDecodeError:item["metadata"]=None
  messages.append(item)
 return ok({"session":dict(chat),"messages":messages,"has_more":len(messages)==limit,
            "next_before_id":messages[0]["id"] if messages else None})

@api.post("/chats/<int:sid>/messages")
@api_login_required
def api_chat_message(sid):
 uid=session["user_id"];chat=get_chat_session_by_id(sid,uid)
 if not chat:return fail("NOT_FOUND","Sohbet bulunamadı.",404)
 b=request.get_json(silent=True) or {};message=str(b.get("message","")).strip()
 if not message or len(message)>8000:return fail("VALIDATION_ERROR","Mesaj 1-8000 karakter olmalıdır.",422)
 recent=get_chat_messages(sid,uid,1);last=recent[-1] if recent else None
 if last and last["role"]=="user" and last["content"]==message:
  mid=last["id"]
 else:
  mid=save_chat_message(sid,uid,"user",message);record_study_event(uid,"chat_message",session_id=sid,document_id=chat["document_id"],idempotency_key=f"chat-message:{mid}")
 try:result=generate_ai_response(uid,sid,message,chat["document_id"],chat["collection_id"],chat["session_type"])
 except Exception:return fail("AI_SERVICE_ERROR","Yanıt oluşturulamadı. Lütfen tekrar deneyin.",500,True)
 clean_message=result.get("message") or result.get("answer")
 public_result={"message":clean_message,"sources":result.get("sources",[]),"follow_up_questions":result.get("follow_up_questions",[])}
 save_chat_message(sid,uid,"assistant",clean_message,"agent_result" if chat["session_type"]=="agent" else "text",public_result);touch_chat_session(sid,uid)
 return ok(public_result,201)

@api.patch("/chats/<int:sid>")
@api_login_required
def api_rename_chat(sid):
 try:updated=update_chat_session_title(sid,session["user_id"],str((request.get_json(silent=True) or {}).get("title","")))
 except ValueError as exc:return fail("VALIDATION_ERROR",str(exc),422)
 return ok(None) if updated else fail("NOT_FOUND","Sohbet bulunamadı.",404)

@api.post("/chats/<int:sid>/archive")
@api_login_required
def api_archive_chat(sid):return ok(None) if archive_chat_session(sid,session["user_id"]) else fail("NOT_FOUND","Sohbet bulunamadı.",404)

@api.delete("/chats/<int:sid>")
@api_login_required
def api_delete_chat(sid):return ("",204) if delete_chat_session(sid,session["user_id"]) else fail("NOT_FOUND","Sohbet bulunamadı.",404)

@api.get("/analytics")
@api_login_required
def api_analytics():return ok(get_dashboard_analytics(session["user_id"]))

@api.get("/profile")
@api_login_required
def api_profile():return ok(get_learning_profile(session["user_id"]))

@api.put("/profile")
@api_login_required
def api_update_profile():
 try:return ok(update_learning_profile(session["user_id"],request.get_json(silent=True) or {}))
 except (ValueError,TypeError) as exc:return fail("VALIDATION_ERROR",str(exc),422)

@api.get("/memory")
@api_login_required
def api_memory():return ok({"profile":get_learning_profile(session["user_id"]),"memories":get_user_memories(session["user_id"])})

@api.delete("/memory/<int:mid>")
@api_login_required
def api_delete_memory(mid):return ("",204) if delete_user_memory(session["user_id"],mid) else fail("NOT_FOUND","Memory bulunamadı.",404)

@api.delete("/memory")
@api_login_required
def api_delete_memories():delete_all_user_memories(session["user_id"]);return "",204

@api.get("/study-plans")
@api_login_required
def api_plans():return ok(get_study_plans_by_user(session["user_id"]))

@api.post("/study-plans")
@api_login_required
def api_create_plan():
 b=request.get_json(silent=True) or {}
 try:return ok(create_dynamic_study_plan(session["user_id"],b.get("goal",""),b.get("document_ids",[]),b.get("start_date"),b.get("target_date"),b.get("daily_minutes"),b.get("preferred_days")),201)
 except PermissionError:return fail("FORBIDDEN","Belgelerden birine erişim izniniz yok.",403)
 except (ValueError,TypeError) as exc:return fail("VALIDATION_ERROR",str(exc),422)

@api.get("/study-plans/<int:pid>")
@api_login_required
def api_plan(pid):
 plan=get_study_plan(session["user_id"],pid);return ok(plan) if plan else fail("NOT_FOUND","Plan bulunamadı.",404)

def task_action_api(action,tid,*args):
 try:return ok(action(session["user_id"],tid,*args))
 except PermissionError:return fail("NOT_FOUND","Görev bulunamadı.",404)
 except ValueError as exc:return fail("VALIDATION_ERROR",str(exc),422)

@api.post("/study-tasks/<int:tid>/complete")
@api_login_required
def api_complete_task(tid):return task_action_api(complete_study_task,tid,(request.get_json(silent=True) or {}).get("score"))
@api.post("/study-tasks/<int:tid>/skip")
@api_login_required
def api_skip_task(tid):return task_action_api(skip_study_task,tid)
@api.post("/study-tasks/<int:tid>/reschedule")
@api_login_required
def api_reschedule_task(tid):return task_action_api(reschedule_study_task,tid,(request.get_json(silent=True) or {}).get("new_date"))

@api.post("/study-plans/<int:pid>/<action>")
@api_login_required
def api_plan_action(pid,action):
 handlers={"pause":pause_study_plan,"resume":resume_study_plan,"regenerate":regenerate_remaining_plan}
 if action not in handlers:return fail("NOT_FOUND","İşlem bulunamadı.",404)
 try:return ok(handlers[action](session["user_id"],pid))
 except PermissionError:return fail("NOT_FOUND","Plan bulunamadı.",404)
 except ValueError as exc:return fail("VALIDATION_ERROR",str(exc),422)
