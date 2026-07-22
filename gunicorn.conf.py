workers = 2
worker_class = "gthread"
threads = 4
bind = "0.0.0.0:5000"
timeout = 120
accesslog = "-"
errorlog = "-"
# ML models are lazy-loaded once per worker. Measure RAM before raising workers.
