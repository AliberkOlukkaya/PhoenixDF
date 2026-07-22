"""Bounded, user-scoped in-memory TTL cache with a future Redis-compatible API."""
import threading
import time
from collections import OrderedDict

class TTLCache:
    def __init__(self, max_size: int = 256):
        self.max_size=max(1,max_size);self._values=OrderedDict();self._lock=threading.RLock()
    def get(self,key):
        with self._lock:
            item=self._values.get(key)
            if not item:return None
            expires,value=item
            if expires<=time.monotonic():self._values.pop(key,None);return None
            self._values.move_to_end(key);return value
    def set(self,key,value,ttl:int=30):
        with self._lock:
            self._values[key]=(time.monotonic()+ttl,value);self._values.move_to_end(key)
            while len(self._values)>self.max_size:self._values.popitem(last=False)
    def delete_prefix(self,prefix:str):
        with self._lock:
            for key in [k for k in self._values if str(k).startswith(prefix)]:self._values.pop(key,None)
    def clear(self):
        with self._lock:self._values.clear()

app_cache=TTLCache()
