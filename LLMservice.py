import hashlib
import json
import logging
import os
import time
from contextvars import ContextVar

from dotenv import load_dotenv
from openai import OpenAI
from openai import APIConnectionError, APITimeoutError, RateLimitError

from config import CHAT_MAX_TOKENS, CHAT_MODEL, CHAT_TEMPERATURE, JSON_REPAIR_MODEL
from errors import LLMServiceError
from performance import log_timing, request_id_var
from responseutils import normalize_assistant_response,normalize_flashcards


load_dotenv()

api_key = os.getenv("OPENROUTER_API_KEY")

if not api_key:
    raise ValueError(
        "OPENROUTER_API_KEY .env dosyasında bulunamadı."
    )


client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=api_key
)
logger = logging.getLogger(__name__)
_llm_call_count=ContextVar("llm_call_count",default=0)
_last_finish_reason=ContextVar("last_finish_reason",default="unavailable")

def reset_llm_call_count():_llm_call_count.set(0)
def get_llm_call_count():return _llm_call_count.get()
def get_last_finish_reason():return _last_finish_reason.get()


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (APIConnectionError, APITimeoutError, RateLimitError)):
        return True
    status_code = getattr(exc, "status_code", None)
    return status_code == 429 or (isinstance(status_code, int) and status_code >= 500)


def call_llm(messages: list[dict], temperature: float = CHAT_TEMPERATURE,
             max_tokens: int = CHAT_MAX_TOKENS,
             response_format: dict = None, timeout: int = 60,
             model: str = CHAT_MODEL) -> str:
    """Call the configured provider with bounded transient retries."""
    _llm_call_count.set(_llm_call_count.get()+1)
    kwargs = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout,
    }
    if response_format is not None:
        kwargs["response_format"] = response_format
    for attempt in range(3):
        started = time.perf_counter()
        try:
            response = client.chat.completions.create(**kwargs)
            _last_finish_reason.set(str(getattr(response.choices[0],"finish_reason",None) or "unknown"))
            content = response.choices[0].message.content
            if not content:
                raise LLMServiceError("AI servisi boş yanıt döndürdü.")
            result = content.strip()
            log_timing("llm_api_call", started, model=model,
                       attempt=attempt + 1, max_tokens=max_tokens)
            return result
        except LLMServiceError:
            raise
        except Exception as exc:
            if attempt < 2 and _is_retryable(exc):
                delay = (0.5, 1.5)[attempt]
                logger.warning("Geçici LLM sağlayıcı hatası; istek yeniden deneniyor attempt=%s", attempt + 1)
                time.sleep(delay)
                continue
            logger.exception("LLM sağlayıcı çağrısı başarısız oldu")
            raise LLMServiceError(
                "AI servisine şu anda ulaşılamıyor. Lütfen tekrar deneyin."
            ) from exc


class StructuredOutputError(ValueError):
    """A structured operation failed without exposing provider output."""

    def __init__(self, operation_name: str, detail: str = ""):
        super().__init__("Çalışma materyali oluşturulurken bir sorun oluştu.")
        self.operation_name = operation_name
        self.detail = detail


def _extract_json(result: str) -> dict:
    if not result or not result.strip():
        raise ValueError("LLM boş cevap döndürdü.")

    cleaned_result = result.strip()
    if cleaned_result.startswith("```"):
        first_newline = cleaned_result.find("\n")
        if first_newline != -1:
            cleaned_result = cleaned_result[first_newline + 1:]
        if cleaned_result.rstrip().endswith("```"):
            cleaned_result = cleaned_result.rstrip()[:-3]

    first_brace = cleaned_result.find("{")
    last_brace = cleaned_result.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        cleaned_result = cleaned_result[first_brace:last_brace + 1]

    parsed = json.loads(cleaned_result)

    if not isinstance(parsed, dict):
        raise ValueError("JSON root must be an object")
    return parsed


def generate_structured_response(messages: list[dict], schema, operation_name: str,
                                 model: str = None, max_tokens: int = None) -> dict:
    """One strict parse, one repair, then a controlled operation error."""
    system = {"role": "system", "content": "Yalnızca geçerli bir JSON nesnesi döndür. Markdown veya açıklama ekleme."}
    raw = call_llm([system, *messages], temperature=0.2,
                   max_tokens=max_tokens or CHAT_MAX_TOKENS, model=model or CHAT_MODEL,
                   response_format={"type": "json_object"})
    for repair_attempt in range(2):
        try:
            parsed = _extract_json(raw)
            schema(parsed)
            return parsed
        except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            logger.warning(
                "structured_output_invalid operation=%s model=%s response_length=%s json_parse_failed=true repair_attempt=%s request_id=%s error=%s",
                operation_name, model or CHAT_MODEL, len(raw), repair_attempt,
                request_id_var.get(), type(exc).__name__,
            )
            if repair_attempt:
                raise StructuredOutputError(operation_name, str(exc)) from exc
            raw = call_llm([
                system,
                {"role": "user", "content": "Aşağıdaki bozuk JSON'u şemayı ve anlamı koruyarak düzelt. Yalnızca düzeltilmiş JSON döndür.\n" + raw},
            ], temperature=0, max_tokens=max_tokens or CHAT_MAX_TOKENS,
               model=JSON_REPAIR_MODEL, response_format={"type": "json_object"})
    raise StructuredOutputError(operation_name)


def _summary_schema(value: dict):
    if not isinstance(value.get("overview"), str) or not value["overview"].strip(): raise ValueError("overview required")
    if not isinstance(value.get("sections"), list): raise ValueError("sections must be list")
    for section in value["sections"]:
        if not isinstance(section, dict) or not all(isinstance(section.get(k), str) for k in ("title", "summary")): raise ValueError("invalid section")
        if not isinstance(section.get("key_points", []), list): raise ValueError("invalid key_points")
    for key in ("key_concepts", "important_facts", "conclusions", "study_points", "quick_review"):
        if not isinstance(value.get(key, []), list): raise ValueError(f"{key} must be list")


def _analysis_schema(value: dict):
    if not isinstance(value.get("study_advice"), str): raise ValueError("study_advice required")
    if not isinstance(value.get("learning_points"), list): raise ValueError("learning_points required")


def _flashcards_schema(value: dict):
    if not isinstance(value.get("flashcards",value.get("cards")),list):raise ValueError("flashcards required")


def _quiz_schema(value: dict):
    items = value.get("quiz")
    if not isinstance(items, list) or not items: raise ValueError("quiz required")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("question"), str) or not isinstance(item.get("options"), list) or len(item["options"]) < 2 or item.get("correct_answer") not in item["options"]: raise ValueError("invalid quiz item")


def generate_material_section(source: str, section: str, summary_mode:str="detailed", language:str="tr") -> dict:
    prompts = {
        "summary": "Belgeye sadık, ayrıntılı ama tekrar etmeyen Türkçe Markdown özet üret. Uygun olan şu başlıkları kullan: Genel Özet, Ana Konular, Önemli Kavramlar, Kritik Noktalar, Sonuç. Belgede olmayan bilgiyi ekleme.",
        "analysis": "Belgenin öğrenme açısından analizini üret. Şema: {study_advice:string, learning_points:[string], difficulty:string, estimated_minutes:number}.",
        "flashcards": "Belgeye dayalı 5-10 flashcard üret. Şema: {flashcards:[{question:string,answer:string}]}.",
        "quiz": "Belgeye dayalı 5 çoktan seçmeli soru üret. Her doğru cevap options içindeki metinle aynı olmalı. Şema: {quiz:[{question:string,options:[string,string,string,string],correct_answer:string}]}.",
    }
    schemas = {"summary": _summary_schema, "analysis": _analysis_schema,
               "flashcards": _flashcards_schema, "quiz": _quiz_schema}
    if section not in prompts: raise ValueError("Geçersiz materyal bölümü.")
    if section=="summary":return {"summary":generate_summary(source,summary_mode,language)}
    generated = generate_structured_response([
        {"role": "user", "content": prompts[section] + "\n\nBELGE ANALİZİ:\n" + source}
    ], schemas[section], f"generate_{section}", max_tokens=1800 if section == "summary" else 1200)
    if section=="flashcards":
        cards=normalize_flashcards(generated)
        if not cards:raise StructuredOutputError("generate_flashcards","No valid cards")
        return {"flashcards":cards}
    return generated

def _summary_call(text:str,operation:str,max_tokens:int=1800)->str:
    started=time.perf_counter();raw=call_llm([
        {"role":"system","content":"Belgeye sadık Türkçe öğrenme özetleri hazırlarsın. Temiz Markdown döndür."},
        {"role":"user","content":text},
    ],temperature=0.15,max_tokens=max_tokens)
    llm_ms=log_timing(operation,started,input_characters=len(text))
    parse_started=time.perf_counter()
    try:message=normalize_assistant_response(raw)["message"]
    except ValueError as exc:raise StructuredOutputError(operation,str(exc)) from exc
    if get_last_finish_reason() in {"length","max_tokens"}:raise StructuredOutputError(operation,"Provider output truncated")
    log_timing(f"{operation}_parse",parse_started,response_characters=len(message),llm_ms=llm_ms)
    return message

SUMMARY_MODES={"concise":{"ratio":.04,"min":250,"max":700,"tokens":1800},"detailed":{"ratio":.10,"min":700,"max":2500,"tokens":4200},"comprehensive":{"ratio":.18,"min":1500,"max":5000,"tokens":7000}}
SUMMARY_PROMPT_VERSION="3"
GROUNDING="Yalnızca verilen belgeye dayan. Bilgi uydurma; teknik terimleri, özel isimleri, sayıları, görüş/olgu ayrımını, çelişkileri ve belirtilen sınırlamaları koru. Her paragraf yeni bilgi taşısın."

def _headings(text:str)->list[str]:
    lines=[]
    for line in text.splitlines():
        clean=line.strip().lstrip("#").strip()
        if 3<=len(clean)<=120 and (line.lstrip().startswith("#") or clean.isupper()):lines.append(clean)
    return list(dict.fromkeys(lines))[:100]

def _quality_metrics(source:str,summary:str,batch_count:int,total_calls:int,mode:str):
    source_words=source.split();output_words=summary.split();paragraphs=[p.strip() for p in summary.split("\n\n") if len(p.split())>5]
    normalized=[" ".join(p.lower().split()) for p in paragraphs];duplicates=len(normalized)-len(set(normalized))
    headings=_headings(source);represented=sum(any(word.lower() in summary.lower() for word in heading.split() if len(word)>4) for heading in headings)
    heading_coverage=represented/len(headings) if headings else 1.0
    incomplete=bool(summary.rstrip()) and summary.rstrip()[-1] not in ".!?:)`]"
    return {"source_word_count":len(source_words),"document_character_count":len(source),"document_token_estimate":round(len(source)/4),"chunk_count":batch_count,"selected_chunk_count":batch_count,"map_batch_count":batch_count,"final_output_word_count":len(output_words),"final_output_token_count":round(len(summary)/4),"compression_ratio":round(len(output_words)/max(1,len(source_words)),4),"coverage_ratio":round(heading_coverage,4),"heading_coverage_ratio":round(heading_coverage,4),"repetition_ratio":round(duplicates/max(1,len(normalized)),4),"section_count":sum(1 for line in summary.splitlines() if line.startswith("##")),"truncation_detected":incomplete,"incomplete_sentence_detected":incomplete,"total_llm_calls":total_calls,"summary_mode":mode}

def generate_summary(source:str,mode:str="detailed",language:str="tr")->dict:
    """Full-document, ordered hierarchical summary with rule-based quality review."""
    if not isinstance(source,str) or not source.strip():raise ValueError("Özetlenecek belge boş.")
    if mode not in SUMMARY_MODES:raise ValueError("Geçersiz özet modu.")
    if language not in {"tr","en","auto"}:raise ValueError("Geçersiz özet dili.")
    started=time.perf_counter();cfg=SUMMARY_MODES[mode];word_count=len(source.split());target=max(cfg["min"],min(cfg["max"],round(word_count*cfg["ratio"]))) if word_count>cfg["min"] else max(120,round(word_count*.65))
    output_language={"tr":"Türkçe","en":"İngilizce","auto":"belgenin dili"}[language]
    batches=[source[i:i+16000] for i in range(0,len(source),16000)];calls=0
    map_prompt=f"{GROUNDING} Aşağıdaki sıralı belge parçasından reduce aşamasına ayrıntılı bölüm notları hazırla. Konu/bölüm adı, ana fikirler, önemli ayrıntılar, tanımlar, süreçler, teknik bilgiler, sayılar, örnekler, sonuçlar ve riskleri uygun alt başlıklarla koru. Aşırı sıkıştırma. Hedef 300-800 kelime. Çıktı dili: {output_language}.\n\n"
    if len(batches)==1 and word_count<1800:
        notes=[source]
    else:
        notes=[]
        for index,batch in enumerate(batches):notes.append(_summary_call(f"BATCH {index+1}/{len(batches)}\n"+map_prompt+batch,"generate_summary_map",1200));calls+=1
    section_notes=[]
    for index in range(0,len(notes),4):
        group=notes[index:index+4]
        if len(group)==1:section_notes.extend(group);continue
        section_notes.append(_summary_call(f"{GROUNDING} Aşağıdaki ardışık bölüm notlarını ayrıntıyı, teknik bilgiyi, sayıları ve örnekleri kaybetmeden bölüm bazlı birleştir. Tek paragrafa sıkıştırma. Çıktı dili: {output_language}.\n\n"+"\n\n---\n\n".join(group),"generate_summary_section_reduce",2200));calls+=1
    compose=f"{GROUNDING} Bu çıktı kısa bir özet değil, belgeye tekrar dönmeden ana içeriği kavramak için hazırlanmış {mode} düzeyinde ayrıntılı çalışma özeti olmalıdır. Yaklaşık {target} bilgi yoğun kelime hedefle; kısa kaynakta dolgu yapma. Belge türüne göre dinamik başlıklar seç. # Belge Özeti ile başla; genel bakış, ana konular, kavramlar, varsa süreç/teknik ayrıntı/bulgular/riskler, sonuç ve 8-20 hızlı tekrar notunu hiyerarşik Markdown olarak ver. Her ana bölümde açıklayıcı paragraflar oluştur. Çıktı dili: {output_language}.\n\nBÖLÜM NOTLARI:\n"
    full_markdown=_summary_call(compose+"\n\n---\n\n".join(section_notes),"generate_summary_compose",cfg["tokens"]);calls+=1
    metrics=_quality_metrics(source,full_markdown,len(batches),calls,mode)
    minimum=min(target,max(120,round(word_count*.5)))
    if metrics["final_output_word_count"]<minimum or metrics["truncation_detected"]:
        expand=f"{GROUNDING} Aşağıdaki özeti baştan yazma. Eksik veya yüzeysel bölümleri kaynak notlarına dayanarak hedefli genişlet, yarım cümleyi tamamla, tekrar ekleme. Hedef en az {minimum} bilgi yoğun kelime. Tam birleşik Markdown döndür.\n\nÖZET:\n{full_markdown}\n\nKAYNAK NOTLARI:\n"+"\n\n---\n\n".join(section_notes)
        full_markdown=_summary_call(expand,"generate_summary_targeted_expand",cfg["tokens"]);calls+=1;metrics=_quality_metrics(source,full_markdown,len(batches),calls,mode)
    metrics.update({"configured_max_tokens":cfg["tokens"],"provider_finish_reason":get_last_finish_reason(),"map_output_word_count":sum(len(n.split()) for n in notes),"reduce_input_word_count":sum(len(n.split()) for n in section_notes),"total_ms":round((time.perf_counter()-started)*1000,2)})
    return {"title":"Belge Özeti","overview":"","sections":[],"key_concepts":[],"critical_points":[],"conclusion":"","review_notes":[],"full_markdown":full_markdown,"mode":mode,"language":language,"word_count":metrics["final_output_word_count"],"source_word_count":word_count,"compression_ratio":metrics["compression_ratio"],"coverage_ratio":metrics["coverage_ratio"],"generation_metrics":metrics,"prompt_version":SUMMARY_PROMPT_VERSION,"content_hash":hashlib.sha256(source.encode("utf-8")).hexdigest(),"model_name":CHAT_MODEL,"created_at":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())}


def generate_study_material(analysis: str) -> dict:
    """Backward-compatible aggregate; sections remain independently recoverable."""
    result = {}
    for section in ("summary", "analysis", "flashcards", "quiz"):
        result.update(generate_material_section(analysis, section))
    summary = result.get("summary")
    if isinstance(summary, dict):
        result["key_concepts"] = [item.get("term", "") for item in summary.get("key_concepts", []) if isinstance(item, dict)]
    return result
