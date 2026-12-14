"""Database connection helpers. Connection strings come from .env and are never logged."""

import os

import psycopg
from dotenv import load_dotenv

load_dotenv()


def database_url(test: bool = False, eval_db: bool = False) -> str:
    name = "EVAL_DATABASE_URL" if eval_db else "TEST_DATABASE_URL" if test else "DATABASE_URL"
    url = os.environ.get(name)
    if not url:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return url


def connect(test: bool = False, eval_db: bool = False) -> psycopg.Connection:
    return psycopg.connect(database_url(test, eval_db))
