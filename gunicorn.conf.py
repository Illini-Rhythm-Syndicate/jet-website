import os

bind = "0.0.0.0:" + os.environ.get("PORT", "8000")
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
accesslog = "-"
# Never log OAuth codes, state or other query parameters.
access_log_format = '%(h)s %(m)s %(U)s %(s)s %(L)s'
