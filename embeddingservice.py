import json
import logging
import threading
import time

import numpy as np
from config import EMBEDDING_MODEL, EMBEDDING_BATCH_SIZE
from performance import log_timing


MODEL_NAME = EMBEDDING_MODEL

logger=logging.getLogger(__name__)
_model=None
_model_lock=threading.Lock()

def get_embedding_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                started=time.perf_counter();logger.info("Embedding modeli yükleniyor model=%s",MODEL_NAME)
                from sentence_transformers import SentenceTransformer
                _model=SentenceTransformer(MODEL_NAME)
                log_timing("embedding_model_load",started,model=MODEL_NAME)
    return _model

def create_embeddings(texts:list[str],batch_size:int=EMBEDDING_BATCH_SIZE)->list[list[float]]:
    if not texts or any(not isinstance(x,str) or not x.strip() for x in texts):
        raise ValueError("Embedding metinleri boş olamaz.")
    started=time.perf_counter()
    vectors=get_embedding_model().encode(texts,batch_size=batch_size,show_progress_bar=False,normalize_embeddings=True)
    log_timing("embedding_batch",started,item_count=len(texts),batch_size=batch_size)
    return vectors.tolist()


def create_embedding(text: str) -> list[float]:
    if not text or not text.strip():
        raise ValueError("Embedding oluşturulacak metin boş olamaz.")

    return create_embeddings([text],batch_size=1)[0]


def embedding_to_json(embedding: list[float]) -> str:
    return json.dumps(embedding)


def embedding_from_json(embedding_json: str) -> np.ndarray:
    if not embedding_json:
        raise ValueError("Embedding verisi boş.")

    try: value=json.loads(embedding_json)
    except (json.JSONDecodeError,TypeError) as exc:raise ValueError("Embedding JSON geçersiz.") from exc
    result=np.array(value,dtype=np.float32)
    if result.ndim!=1 or result.size==0 or not np.isfinite(result).all():raise ValueError("Embedding verisi geçersiz.")
    return result
