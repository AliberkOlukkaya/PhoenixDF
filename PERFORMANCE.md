# PhoenixDF performance operations

Performance timings are written to `data/logs/performance.log` by default. The directory
can be changed with `LOG_DIR`. Entries contain request IDs,
operation names, durations and counts; API keys, PDF bodies and complete messages are
never recorded.

Development profiling can be enabled with `ENABLE_PROFILING=true`. It is disabled by
default. For sampling without middleware use `py-spy top --pid <pid>`.

Production (Linux): `gunicorn -c gunicorn.conf.py app:app`

Windows: `waitress-serve --listen=0.0.0.0:5000 app:app`

The development background PDF executor is bounded. It is not a durable queue: use
RQ/Celery backed by Redis before running multiple production workers.
