"""Espera MongoDB e Redis aceitarem conexões (usado no CI).

Lê MONGO_URI e REDIS_URL_TEST; sai com código 1 se não responderem a tempo.
"""
import os
import sys
import time

from pymongo import MongoClient
from redis import Redis

TIMEOUT_S = int(os.environ.get("WAIT_TIMEOUT_S", "120"))


def wait(name: str, check) -> bool:
    deadline = time.monotonic() + TIMEOUT_S
    last_error = None
    while time.monotonic() < deadline:
        try:
            check()
            print(f"{name}: pronto")
            return True
        except Exception as exc:  # noqa: BLE001 - qualquer falha = ainda não está pronto
            last_error = exc
            time.sleep(1)
    print(f"{name}: não respondeu em {TIMEOUT_S}s ({last_error})", file=sys.stderr)
    return False


def check_mongo():
    client = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    finally:
        client.close()


def check_redis():
    client = Redis.from_url(os.environ.get("REDIS_URL_TEST", "redis://localhost:6379/0"), socket_timeout=2)
    try:
        client.ping()
    finally:
        client.close()


if __name__ == "__main__":
    ok = wait("MongoDB", check_mongo) & wait("Redis", check_redis)
    sys.exit(0 if ok else 1)
