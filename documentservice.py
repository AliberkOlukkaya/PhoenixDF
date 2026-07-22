"""PDF processing boundary; replace the local executor with RQ/Celery in production."""
import hashlib,json,logging,os,time
from concurrent.futures import ThreadPoolExecutor
from config import BACKGROUND_JOB_WORKERS,EMBEDDING_MODEL,CHAT_MODEL
from aiservice import analyze_text
from database import (get_document_chunks_for_user,save_document_chunks,
 update_document_chunk_embeddings,update_document_processing,get_document_by_id,
 create_or_get_material_job,update_material_job)
from embeddingservice import create_embeddings,embedding_to_json
from LLMservice import StructuredOutputError,generate_material_section
from pdfreader import extract_text
from performance import log_timing,new_request_id
from ragservice import build_index_for_analysis,chunk_text,clear_retrieval_caches

logger=logging.getLogger(__name__)
_executor=ThreadPoolExecutor(max_workers=max(1,min(BACKGROUND_JOB_WORKERS,4)),thread_name_prefix="phoenixdf-pdf")
_running=set()
_material_running=set()
MATERIAL_SECTIONS=("summary","analysis","flashcards","quiz")

def _existing_material(document) -> dict:
    try:return json.loads(document["study_material"] or "{}")
    except (json.JSONDecodeError,TypeError):return {}

def _generate_sections(document_id:int,user_id:int,source:str,sections=MATERIAL_SECTIONS,summary_mode:str="detailed",language:str="tr"):
    document=get_document_by_id(document_id,user_id);material=_existing_material(document)
    failures=[]
    for section in sections:
        status_field=f"{section}_status"
        update_document_processing(document_id,status="generating_material",study_material=material,
                                   **{status_field:"generating"})
        section_started=time.perf_counter()
        try:
            generated=generate_material_section(source,section,summary_mode,language);material.update(generated)
            if section=="summary" and isinstance(material.get("summary"),dict):
                material["key_concepts"]=[item.get("term","") for item in material["summary"].get("key_concepts",[]) if isinstance(item,dict)]
            update_document_processing(document_id,status="generating_material",study_material=material,
                                       **{status_field:"ready"})
            log_timing(f"generate_{section}",section_started,document_id=document_id,success=True)
        except Exception as exc:
            failures.append(section)
            logger.exception("material_section_failed operation=generate_%s document_id=%s",section,document_id)
            update_document_processing(document_id,status="generating_material",study_material=material,
                                       **{status_field:"failed"})
            log_timing(f"generate_{section}",section_started,document_id=document_id,success=False,error_type=type(exc).__name__)
    update_document_processing(document_id,status="ready",study_material=material,
                               error_message=None)
    return failures

def process_document(document_id:int,user_id:int,path:str):
    new_request_id(f"document-{document_id}")
    if document_id in _running:return
    _running.add(document_id);started=time.perf_counter()
    try:
        stage=time.perf_counter();update_document_processing(document_id,status="parsing");text=extract_text(path);log_timing("text_extraction",stage,document_id=document_id,user_id=user_id,material_type="document")
        if not text.strip():raise ValueError("PDF dosyasından okunabilir metin çıkarılamadı.")
        stage=time.perf_counter();analysis=analyze_text(text);log_timing("document_analysis",stage,document_id=document_id,user_id=user_id,material_type="analysis");update_document_processing(document_id,status="embedding",analysis=str(analysis),pdf_text=text)
        chunk_started=time.perf_counter();chunks=chunk_text(text);save_document_chunks(document_id,chunks)
        log_timing("chunk_creation",chunk_started,chunk_count=len(chunks))
        rows=get_document_chunks_for_user(document_id,user_id);pending=[]
        for row in rows:
            digest=hashlib.sha256(row["chunk_text"].encode("utf-8")).hexdigest()
            if not row["embedding"] or row["embedding_model"]!=EMBEDDING_MODEL or row["content_hash"]!=digest:pending.append((row,digest))
        if pending:
            vectors=create_embeddings([row["chunk_text"] for row,_ in pending])
            update_document_chunk_embeddings([(embedding_to_json(vector),EMBEDDING_MODEL,len(vector),digest,row["id"])
                for (row,digest),vector in zip(pending,vectors)])
        update_document_processing(document_id,status="indexing");rows=get_document_chunks_for_user(document_id,user_id)
        build_index_for_analysis(rows,document_id);clear_retrieval_caches()
        update_document_processing(document_id,status="generating_material",
                                   summary_status="pending",analysis_status="pending",
                                   flashcards_status="pending",quiz_status="pending")
        _generate_sections(document_id,user_id,text)
        log_timing("document_processing_total",started,document_id=document_id,chunk_count=len(chunks))
    except Exception as exc:
        logger.exception("document_job_failed document_id=%s",document_id)
        update_document_processing(
            document_id,
            status="failed",
            error_message="Belge işlenirken beklenmeyen bir hata oluştu.",
        )
    finally:
        _running.discard(document_id)
        try:os.remove(path)
        except FileNotFoundError:pass

def submit_document_job(document_id:int,user_id:int,path:str):
    if document_id in _running:return False
    _executor.submit(process_document,document_id,user_id,path);return True

def regenerate_materials(document_id:int,user_id:int,section:str=None,job_id:str=None,summary_mode:str="detailed",language:str="tr"):
    key=(document_id,section or "all")
    if key in _material_running:return
    _material_running.add(key);new_request_id(f"materials-{document_id}-{section or 'all'}")
    try:
        if job_id:update_material_job(job_id,"processing")
        document=get_document_by_id(document_id,user_id)
        if not document:raise PermissionError("Belge bulunamadı.")
        source=str(document["pdf_text"] or document["analysis"] or "").strip()
        if not source:raise ValueError("Belge içeriği henüz hazır değil.")
        failures=_generate_sections(document_id,user_id,source,(section,) if section else MATERIAL_SECTIONS,summary_mode,language)
        if job_id:update_material_job(job_id,"failed" if failures else "ready",f"{(section or 'material').upper()}_GENERATION_FAILED" if failures else None)
    except Exception as exc:
        logger.exception("material_job_failed document_id=%s",document_id)
        if job_id:update_material_job(job_id,"failed",f"{(section or 'material').upper()}_GENERATION_FAILED")
        update_document_processing(document_id,status="ready",error_message=None,
                                   **({f"{section}_status":"failed"} if section else {}))
    finally:_material_running.discard(key)

def submit_material_job(document_id:int,user_id:int,section:str=None)->bool:
    if section is not None and section not in MATERIAL_SECTIONS:raise ValueError("Geçersiz materyal bölümü.")
    key=(document_id,section or "all")
    if key in _material_running:return False
    _executor.submit(regenerate_materials,document_id,user_id,section);return True

def enqueue_material_job(document_id:int,user_id:int,section:str,summary_mode:str="detailed",language:str="tr",force_regenerate:bool=False):
    document=get_document_by_id(document_id,user_id)
    if section=="summary" and document and not force_regenerate:
        current=_existing_material(document).get("summary")
        source=str(document["pdf_text"] or document["analysis"] or "")
        source_hash=hashlib.sha256(source.encode("utf-8")).hexdigest()
        if isinstance(current,dict) and current.get("mode")==summary_mode and current.get("language")==language and current.get("prompt_version")=="3" and current.get("content_hash")==source_hash and current.get("model_name")==CHAT_MODEL:
            return {"id":"cached","status":"ready","material_type":"summary"},False
    job,created=create_or_get_material_job(document_id,user_id,section)
    if created:_executor.submit(regenerate_materials,document_id,user_id,section,job["id"],summary_mode,language)
    return job,created
