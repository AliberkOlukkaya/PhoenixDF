"""Small, dependency-free performance instrumentation helpers."""
import json
import logging
import time
import uuid
from logging.handlers import RotatingFileHandler
from contextlib import contextmanager
from contextvars import ContextVar
from runtimepaths import LOG_DIR

performance_logger = logging.getLogger("phoenixdf.performance")
if not performance_logger.handlers:
    handler=RotatingFileHandler(LOG_DIR/"performance.log",maxBytes=2_000_000,backupCount=3,encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    performance_logger.addHandler(handler);performance_logger.setLevel(logging.INFO)
    performance_logger.propagate=False
request_id_var = ContextVar("request_id", default="-")

def new_request_id(value: str | None = None) -> str:
    request_id = value or str(uuid.uuid4())
    request_id_var.set(request_id)
    return request_id

def log_timing(operation: str, started: float, **fields) -> float:
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    safe = {"request_id": request_id_var.get(), "operation": operation,
            "duration_ms": duration_ms, **fields}
    performance_logger.info("performance %s", json.dumps(safe, ensure_ascii=False))
    return duration_ms

@contextmanager
def timed(operation: str, **fields):
    started = time.perf_counter()
    try:
        yield
    finally:
        log_timing(operation, started, **fields)
