import json
import logging
import os
import sys
import structlog
import datetime
import atexit
import pymongo

client = pymongo.MongoClient(
    "mongodb://127.0.0.1:27017",
    serverSelectionTimeoutMS=2000,
    connectTimeoutMS=2000,
    appname="mikaziiki-deivce-python-logger",
)
logs_col = client["mikaziiki"]["device-python-logs"]
atexit.register(client.close)

TIME_FORMAT = "%Y-%m-%d %H:%M:%S.%f"
LOCAL_TZ = datetime.timezone(datetime.timedelta(hours=8))  # 东8区


try:
    logs_col.create_index([("time", -1)])
    logs_col.create_index([("module", 1), ("time", -1)])
    logs_col.create_index([("level", 1), ("time", -1)])
    logs_col.create_index([("event", 1), ("time", -1)])
except Exception as e:
    print(f"[mongo-log-init] {e}", file=sys.stderr)


class MongoWriter:
    """structlog 底层 logger，只需要 msg 方法。"""

    def __init__(self, col):
        self._col = col

    def msg(self, message: str, *args, **kwargs):
        try:
            doc: dict = json.loads(message)
            ts = doc.get("timestamp")
            if isinstance(ts, str):
                try:
                    doc["time"] = datetime.datetime.strptime(ts, TIME_FORMAT).replace(
                        tzinfo=LOCAL_TZ
                    )
                    doc.pop("timestamp")
                except ValueError:
                    pass
            self._col.insert_one(doc)
        except Exception as e:
            print(
                f"[mongo-log-error] {type(e).__name__}: {e} | {message}",
                file=sys.stderr,
            )

    log = debug = info = warn = warning = msg
    fatal = failure = err = error = critical = exception = msg


def mongo_logger_factory(*args, **kwargs):
    return MongoWriter(logs_col)


structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt=TIME_FORMAT, utc=False),
        structlog.processors.format_exc_info,
        structlog.processors.JSONRenderer(ensure_ascii=False),
    ],
    logger_factory=mongo_logger_factory,
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
)


def get_logger(module: str = "no_module"):
    return structlog.get_logger(module=module)


def bytes_to_str(b):
    return str(bytes(b), encoding="utf8", errors="backslashreplace")
