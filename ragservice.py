import json
import logging
import os
import re
import unicodedata
from difflib import SequenceMatcher

import numpy as np
import faiss
from rank_bm25 import BM25Okapi
import pickle
import hashlib
import threading
import time
from collections import OrderedDict

from embeddingservice import create_embedding
from config import (
    BM25_WEIGHT, DENSE_WEIGHT, EMBEDDING_MODEL, INDEX_VERSION,
    RAG_CONTEXT_MAX_CHARACTERS, RERANKING_ENABLED,
    RETRIEVAL_CANDIDATE_COUNT, RETRIEVAL_TOP_K, FAISS_MEMORY_CACHE_SIZE,
    BM25_MEMORY_CACHE_SIZE,
)
from database import (
    get_index_metadata, get_owned_chunks_for_documents,
    update_document_chunk_embedding, upsert_index_metadata,
)
from errors import AuthorizationError, ContextBuildError, RetrievalError
from performance import log_timing


# Index dosyalarının konumu
from runtimepaths import INDEX_DIR
INDEXES_DIR = str(INDEX_DIR)
os.makedirs(INDEXES_DIR, exist_ok=True)
logger = logging.getLogger(__name__)
_faiss_cache=OrderedDict();_bm25_cache=OrderedDict();_cache_lock=threading.RLock()

def _lru_get(cache,key):
    with _cache_lock:
        value=cache.get(key)
        if value is not None:cache.move_to_end(key)
        return value

def _lru_set(cache,key,value,limit):
    with _cache_lock:
        cache[key]=value;cache.move_to_end(key)
        while len(cache)>max(1,limit):cache.popitem(last=False)

def clear_retrieval_caches():
    with _cache_lock:_faiss_cache.clear();_bm25_cache.clear()


def get_faiss_index_path(analysis_id: int) -> str:
    """FAISS index dosyasının yolunu döndür"""
    return os.path.join(INDEXES_DIR, f"analysis_{analysis_id}.faiss")


def get_bm25_index_path(analysis_id: int) -> str:
    """BM25 index dosyasının yolunu döndür"""
    return os.path.join(INDEXES_DIR, f"analysis_{analysis_id}_bm25.pkl")


def chunk_text(
    text: str,
    chunk_size: int = 1200,
    overlap: int = 200
) -> list[str]:
    if not text or not text.strip():
        return []

    if chunk_size <= 0:
        raise ValueError(
            "chunk_size sıfırdan büyük olmalıdır."
        )

    if overlap < 0:
        raise ValueError(
            "overlap negatif olamaz."
        )

    if overlap >= chunk_size:
        raise ValueError(
            "overlap değeri chunk_size değerinden küçük olmalıdır."
        )

    clean_text = " ".join(text.split())

    chunks = []
    start = 0

    while start < len(clean_text):
        end = start + chunk_size
        chunk = clean_text[start:end].strip()

        if chunk:
            chunks.append(chunk)

        if end >= len(clean_text):
            break

        start = end - overlap

    return chunks


def cosine_similarity(
    first_embedding: np.ndarray,
    second_embedding: np.ndarray
) -> float:
    first_norm = np.linalg.norm(first_embedding)
    second_norm = np.linalg.norm(second_embedding)

    if first_norm == 0 or second_norm == 0:
        return 0.0

    return float(
        np.dot(first_embedding, second_embedding)
        / (first_norm * second_norm)
    )


def find_relevant_chunks_by_embedding(
    question: str,
    chunks,
    limit: int = 5
) -> list[str]:
    if not question or not question.strip():
        return []

    if not chunks:
        return []

    if limit <= 0:
        return []

    question_embedding = np.array(
        create_embedding(question),
        dtype=np.float32
    )

    scored_chunks = []

    for chunk in chunks:
        chunk_text = chunk["chunk_text"]
        embedding_json = chunk["embedding"]

        if not chunk_text or not embedding_json:
            continue

        try:
            chunk_embedding = np.array(
                json.loads(embedding_json),
                dtype=np.float32
            )
        except (json.JSONDecodeError, TypeError, ValueError):
            continue

        score = cosine_similarity(
            question_embedding,
            chunk_embedding
        )

        scored_chunks.append(
            (score, chunk_text)
        )

    scored_chunks.sort(
        key=lambda item: item[0],
        reverse=True
    )

    return [
        chunk_text
        for score, chunk_text
        in scored_chunks[:limit]
    ]


def create_faiss_index(embeddings: list) -> faiss.IndexFlatIP:
    """
    Embedding'lerden FAISS index oluştur.
    IndexFlatIP: Inner Product (cosine similarity için normalize edilmiş vektörler)
    """
    if not embeddings:
        raise ValueError("Embedding listesi boş olamaz.")

    # Embedding dimension kontrol et
    embedding_dim = len(embeddings[0])
    
    # FAISS index oluştur (Inner Product similarity)
    index = faiss.IndexFlatIP(embedding_dim)
    
    # Normalize et (cosine similarity için)
    embeddings_normalized = np.array(embeddings, dtype=np.float32)
    faiss.normalize_L2(embeddings_normalized)
    
    # Index'e ekle
    index.add(embeddings_normalized)
    
    return index


def save_faiss_index(index: faiss.IndexFlatIP, analysis_id: int) -> str:
    """FAISS index'i dosyaya kaydet"""
    index_path = get_faiss_index_path(analysis_id)
    faiss.write_index(index, index_path)
    return index_path


def load_faiss_index(analysis_id: int) -> faiss.IndexFlatIP:
    """FAISS index'i diskten yükle"""
    index_path = get_faiss_index_path(analysis_id)
    
    if not os.path.exists(index_path):
        raise FileNotFoundError(f"Index bulunamadı: {index_path}")
    
    key=(analysis_id,os.path.getmtime(index_path),INDEX_VERSION,EMBEDDING_MODEL)
    cached=_lru_get(_faiss_cache,key)
    if cached is not None:return cached
    started=time.perf_counter();index=faiss.read_index(index_path)
    _lru_set(_faiss_cache,key,index,FAISS_MEMORY_CACHE_SIZE)
    log_timing("faiss_index_load",started,document_id=analysis_id,cache_hit=False)
    return index


def search_with_faiss(
    question: str,
    chunks,
    analysis_id: int,
    limit: int = 5
) -> list[str]:
    """
    FAISS kullanarak hızlı embedding arama.
    Embedding'ler SQLite'dan alınıyor, sıralı şekilde chunk bilgileriyle eşleştirilip döndürülüyor.
    """
    if not question or not question.strip():
        return []

    if not chunks:
        return []

    if limit <= 0:
        return []

    try:
        # FAISS index yükle
        index = load_faiss_index(analysis_id)
    except FileNotFoundError:
        # Index yoksa eski yöntemi kullan
        return find_relevant_chunks_by_embedding(question, chunks, limit)

    # Soru embedding'i oluştur
    question_embedding = np.array(
        create_embedding(question),
        dtype=np.float32
    )
    
    # Normalize et
    question_embedding_normalized = question_embedding.reshape(1, -1)
    faiss.normalize_L2(question_embedding_normalized)

    try:
        # FAISS'te k-nearest neighbor arama (limit kadar döndür)
        distances, indices = index.search(
            question_embedding_normalized,
            min(limit, len(chunks))
        )

        # Sonuçları topla
        relevant_chunks = []
        for idx in indices[0]:
            if idx < len(chunks):
                chunk = chunks[idx]
                chunk_text = chunk["chunk_text"]
                if chunk_text:
                    relevant_chunks.append(chunk_text)

        return relevant_chunks

    except Exception as e:
        # Hata durumunda eski yöntemi kullan
        logger.exception("FAISS arama hatası")
        return find_relevant_chunks_by_embedding(question, chunks, limit)


def build_index_for_analysis(chunks, analysis_id: int) -> bool:
    """
    Bir analiz için FAISS ve BM25 index'lerini oluştur.
    Chunks zaten embedding bilgisine sahip olmalı.
    """
    if not chunks:
        return False

    content_hash=hashlib.sha256("|".join(str(chunk["chunk_text"]) for chunk in chunks).encode("utf-8")).hexdigest()
    metadata = get_index_metadata(analysis_id)
    if (
        metadata
        and metadata["chunk_count"] == len(chunks)
        and metadata["embedding_model"] == EMBEDDING_MODEL
        and metadata["index_version"] == INDEX_VERSION
        and ("content_hash" not in metadata.keys() or metadata["content_hash"] == content_hash)
        and os.path.exists(get_faiss_index_path(analysis_id))
        and os.path.exists(get_bm25_index_path(analysis_id))
    ):
        return True

    try:
        # FAISS Index oluştur
        embeddings = []
        for chunk in chunks:
            # sqlite3.Row supports key access, but unlike dict it has no get().
            embedding_json = chunk["embedding"]
            if metadata and metadata["embedding_model"] != EMBEDDING_MODEL:
                refreshed_embedding = create_embedding(chunk["chunk_text"])
                embedding_json = json.dumps(refreshed_embedding)
                if "id" in chunk.keys():
                    update_document_chunk_embedding(chunk["id"], embedding_json)
            if not embedding_json:
                continue

            try:
                embedding = json.loads(embedding_json)
                embeddings.append(embedding)
            except (json.JSONDecodeError, TypeError):
                continue

        if not embeddings:
            return False

        # FAISS index oluştur ve kaydet
        faiss_index = create_faiss_index(embeddings)
        save_faiss_index(faiss_index, analysis_id)

        # BM25 Index oluştur
        chunk_texts = [chunk["chunk_text"] for chunk in chunks if chunk["chunk_text"]]
        
        if chunk_texts:
            # BM25 için tokenize et
            tokenized_chunks = [
                text.lower().split()
                for text in chunk_texts
            ]
            
            bm25_index = BM25Okapi(tokenized_chunks)
            save_bm25_index(bm25_index, analysis_id)

        upsert_index_metadata(
            analysis_id, len(chunks), EMBEDDING_MODEL, INDEX_VERSION, content_hash
        )

        return True

    except Exception as e:
        logger.exception("Index oluşturma hatası")
        return False


def save_bm25_index(bm25_index: BM25Okapi, analysis_id: int) -> str:
    """BM25 index'i pickle dosyasına kaydet"""
    index_path = get_bm25_index_path(analysis_id)
    with open(index_path, "wb") as f:
        pickle.dump(bm25_index, f)
    return index_path


def load_bm25_index(analysis_id: int) -> BM25Okapi:
    """BM25 index'i diskten yükle"""
    index_path = get_bm25_index_path(analysis_id)
    
    if not os.path.exists(index_path):
        raise FileNotFoundError(f"BM25 index bulunamadı: {index_path}")
    
    key=(analysis_id,os.path.getmtime(index_path),INDEX_VERSION)
    cached=_lru_get(_bm25_cache,key)
    if cached is not None:return cached
    started=time.perf_counter()
    with open(index_path, "rb") as f:index=pickle.load(f)
    _lru_set(_bm25_cache,key,index,BM25_MEMORY_CACHE_SIZE)
    log_timing("bm25_index_load",started,document_id=analysis_id,cache_hit=False)
    return index


def search_with_bm25(
    question: str,
    chunks,
    analysis_id: int,
    limit: int = 5
) -> list[tuple[float, str]]:
    """
    BM25 (Keyword-based) arama.
    Returns: [(score, chunk_text), ...]
    """
    if not question or not question.strip():
        return []

    if not chunks:
        return []

    try:
        bm25_index = load_bm25_index(analysis_id)
        
        # Soruyu tokenize et
        question_tokens = question.lower().split()
        
        # BM25 skorları hesapla
        scores = bm25_index.get_scores(question_tokens)
        
        # Chunk'larla skorları eşleştir
        scored_chunks = []
        for idx, score in enumerate(scores):
            if idx < len(chunks):
                chunk = chunks[idx]
                chunk_text = chunk["chunk_text"]
                if chunk_text and score > 0:
                    scored_chunks.append((score, chunk_text))
        
        # Sırayla
        scored_chunks.sort(key=lambda x: x[0], reverse=True)
        
        return scored_chunks[:limit]
    
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.exception("BM25 arama hatası")
        return []


def hybrid_search(
    question: str,
    chunks,
    analysis_id: int,
    limit: int = 5,
    alpha: float = 0.6
) -> list[str]:
    """
    Hybrid Search: BM25 + FAISS'ı birleştir.
    
    alpha: FAISS'in ağırlığı (0-1)
           - 1.0: Tamamen semantic (FAISS)
           - 0.5: Eşit ağırlık
           - 0.0: Tamamen keyword (BM25)
           
    Varsayılan 0.6: Semantic search'e biraz daha öncelik
    """
    if not question or not question.strip():
        return []

    if not chunks:
        return []

    try:
        # 1. BM25 Sonuçları
        bm25_results = search_with_bm25(question, chunks, analysis_id, limit=limit*2)
        
        # 2. FAISS Sonuçları
        faiss_results = search_with_faiss(question, chunks, analysis_id, limit=limit*2)
        
        # 3. Score hesapla ve birleştir
        combined_scores = {}
        
        # BM25 skorlarını normalize et
        if bm25_results:
            max_bm25_score = bm25_results[0][0]
            for score, chunk_text in bm25_results:
                normalized_score = (score / max_bm25_score) * (1 - alpha)
                if chunk_text not in combined_scores:
                    combined_scores[chunk_text] = 0
                combined_scores[chunk_text] += normalized_score
        
        # FAISS skorlarını normalize et
        if faiss_results:
            # FAISS'den gelen chunk_text'leri score'la eşleştir
            for idx, chunk_text in enumerate(faiss_results):
                # FAISS'de ranking var, üsttekiler daha önemli
                faiss_score = (len(faiss_results) - idx) / len(faiss_results) * alpha
                if chunk_text not in combined_scores:
                    combined_scores[chunk_text] = 0
                combined_scores[chunk_text] += faiss_score
        
        # Score'a göre sırayla
        sorted_results = sorted(
            combined_scores.items(),
            key=lambda x: x[1],
            reverse=True
        )
        
        # Sonuçları chunk_text olarak döndür
        return [chunk_text for chunk_text, score in sorted_results[:limit]]
    
    except Exception as e:
        logger.exception("Hybrid search hatası")
        # Fallback: FAISS
        return search_with_faiss(question, chunks, analysis_id, limit)


# ==================== PRODUCTION RETRIEVAL PIPELINE ====================

def normalize_query(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise RetrievalError("Arama sorgusu boş olamaz.")
    normalized = unicodedata.normalize("NFKC", query).lower()
    return " ".join(re.findall(r"\w+", normalized, flags=re.UNICODE))


def expand_query(query: str) -> list[str]:
    """Local, zero-cost expansion that preserves the original user meaning."""
    normalized = normalize_query(query)
    tokens = normalized.split()
    variants = [normalized]
    if len(tokens) > 3:
        variants.append(" ".join(token for token in tokens if len(token) > 2))
    return list(dict.fromkeys(item for item in variants if item))


def normalize_scores(values: list[float]) -> list[float]:
    if not values:
        return []
    minimum, maximum = min(values), max(values)
    if maximum == minimum:
        return [1.0 if maximum > 0 else 0.0 for _ in values]
    return [(value - minimum) / (maximum - minimum) for value in values]


def dynamic_top_k(query: str) -> int:
    normalized = normalize_query(query)
    broad_terms = {"özet", "özetle", "tamamı", "genel", "kapsamlı", "detaylı"}
    comparison_terms = {"karşılaştır", "fark", "benzerlik", "versus", "vs"}
    tokens = set(normalized.split())
    if tokens & broad_terms:
        return min(12, max(10, RETRIEVAL_TOP_K))
    if tokens & comparison_terms:
        return min(10, max(8, RETRIEVAL_TOP_K))
    return min(6, max(4, RETRIEVAL_TOP_K))


def _deduplicate_chunks(chunks: list[dict], threshold: float = 0.92) -> list[dict]:
    kept, seen_ids, normalized_texts = [], set(), []
    for chunk in chunks:
        chunk_id = chunk["chunk_id"]
        text = normalize_query(chunk["chunk_text"])
        if chunk_id in seen_ids or text in normalized_texts:
            continue
        if any(SequenceMatcher(None, text, previous).ratio() >= threshold
               for previous in normalized_texts):
            continue
        seen_ids.add(chunk_id)
        normalized_texts.append(text)
        kept.append(chunk)
    return kept


def _rerank_chunks(query: str, chunks: list[dict]) -> list[dict]:
    if not RERANKING_ENABLED:
        return chunks
    query_tokens = set(normalize_query(query).split())
    for chunk in chunks:
        text_tokens = set(normalize_query(chunk["chunk_text"]).split())
        lexical = len(query_tokens & text_tokens) / max(1, len(query_tokens))
        chunk["rerank_score"] = min(
            1.0, 0.85 * chunk["hybrid_score"] + 0.15 * lexical
        )
    return sorted(chunks, key=lambda item: item["rerank_score"], reverse=True)


def retrieve_relevant_chunks(query: str, user_id: int,
                             document_ids: list[int],
                             top_k: int = None) -> list[dict]:
    retrieval_started = time.perf_counter()
    top_k = dynamic_top_k(query) if top_k is None else top_k
    if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= 12:
        raise RetrievalError("top_k 1 ile 12 arasında olmalıdır.")
    try:
        rows = get_owned_chunks_for_documents(user_id, document_ids)
    except PermissionError as exc:
        raise AuthorizationError("Belgelerden birine erişim izniniz yok.") from exc
    except ValueError as exc:
        raise RetrievalError(str(exc)) from exc
    if not rows:
        return []

    expanded = expand_query(query)
    search_text = " ".join(expanded)
    query_embedding = np.array(create_embedding(search_text), dtype=np.float32)
    signature = hashlib.sha256("|".join(
        f"{row['chunk_id']}:{row['embedding'] or ''}:{row['chunk_text']}" for row in rows
    ).encode("utf-8")).hexdigest()
    cache_key = (tuple(document_ids), signature, INDEX_VERSION, EMBEDDING_MODEL)
    bm25 = _lru_get(_bm25_cache, cache_key)
    if bm25 is None:
        tokenized_chunks = [normalize_query(row["chunk_text"]).split() for row in rows]
        bm25 = BM25Okapi(tokenized_chunks)
        _lru_set(_bm25_cache, cache_key, bm25, BM25_MEMORY_CACHE_SIZE)
    raw_bm25 = [float(score) for score in bm25.get_scores(normalize_query(query).split())]
    dense_bundle = _lru_get(_faiss_cache, cache_key)
    if dense_bundle is None:
        valid, positions = [], []
        for position, row in enumerate(rows):
            try:
                valid.append(json.loads(row["embedding"])); positions.append(position)
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        dense_bundle = (create_faiss_index(valid) if valid else None, positions)
        _lru_set(_faiss_cache, cache_key, dense_bundle, FAISS_MEMORY_CACHE_SIZE)
    index, positions = dense_bundle
    raw_dense = [0.0] * len(rows)
    if index is not None:
        query_vector = query_embedding.reshape(1, -1).astype(np.float32)
        faiss.normalize_L2(query_vector)
        distances, indices = index.search(query_vector, len(positions))
        for score, index_position in zip(distances[0], indices[0]):
            if index_position >= 0:
                raw_dense[positions[index_position]] = float(score)
    dense_scores = normalize_scores(raw_dense)
    bm25_scores = normalize_scores(raw_bm25)
    candidates = []
    for row, dense_score, bm25_score in zip(rows, dense_scores, bm25_scores):
        candidates.append({
            "chunk_id": row["chunk_id"],
            "document_id": row["document_id"],
            "document_name": row["document_name"],
            "page_number": row["page_number"],
            "chunk_text": row["chunk_text"],
            "dense_score": round(dense_score, 6),
            "bm25_score": round(bm25_score, 6),
            "hybrid_score": round(
                DENSE_WEIGHT * dense_score + BM25_WEIGHT * bm25_score, 6
            ),
            "confidence_score": round(
                DENSE_WEIGHT * max(0.0, min(1.0, raw_dense[len(candidates)]))
                + BM25_WEIGHT * bm25_score,
                6,
            ),
        })
    candidates.sort(key=lambda item: item["hybrid_score"], reverse=True)
    candidates = candidates[:RETRIEVAL_CANDIDATE_COUNT]
    rerank_started = time.perf_counter()
    result = _rerank_chunks(query, _deduplicate_chunks(candidates))[:top_k]
    log_timing("rag_rerank", rerank_started, candidate_count=len(candidates))
    log_timing("rag_retrieval", retrieval_started, chunk_count=len(rows),
               candidate_count=len(candidates), result_count=len(result))
    return result


def _truncate_at_sentence(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    fragment = text[:limit]
    boundary = max(fragment.rfind(". "), fragment.rfind("? "), fragment.rfind("! "))
    return (fragment[:boundary + 1] if boundary > limit // 2 else fragment.rstrip()) + "…"


def build_rag_context(chunks: list[dict],
                      max_characters: int = RAG_CONTEXT_MAX_CHARACTERS
                      ) -> tuple[str, list[dict]]:
    if not isinstance(max_characters, int) or max_characters < 200:
        raise ContextBuildError("Context karakter sınırı en az 200 olmalıdır.")
    started = time.perf_counter()
    blocks, sources, used = [], [], 0
    seen_sources = set()
    for index, chunk in enumerate(chunks, 1):
        header = (
            f"[SOURCE {index}]\nDocument: {chunk['document_name']}\n"
            f"Page: {chunk.get('page_number') or 'Bilinmiyor'}\nContent:\n"
        )
        remaining = max_characters - used - len(header)
        if remaining < 80:
            break
        content = _truncate_at_sentence(str(chunk["chunk_text"]), remaining)
        block = header + content
        blocks.append(block)
        used += len(block) + 2
        source_key = (chunk["document_id"], chunk.get("page_number"))
        if source_key not in seen_sources:
            sources.append({
                "document_id": chunk["document_id"],
                "document_name": chunk["document_name"],
                "page_number": chunk.get("page_number"),
                "chunk_id": chunk["chunk_id"],
                "score": round(chunk.get("rerank_score", chunk["hybrid_score"]), 4),
                "excerpt": _truncate_at_sentence(str(chunk["chunk_text"]), 220),
            })
            seen_sources.add(source_key)
    context = "\n\n".join(blocks)
    if len(context) > max_characters:
        raise ContextBuildError("Kaynak bağlam karakter sınırını aştı.")
    log_timing("rag_context_build", started, chunk_count=len(chunks),
               context_characters=len(context))
    return context, sources
