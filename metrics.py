"""Журнал PEcf09. Без текста диалога и идентификаторов Telegram."""
import csv
import io
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

tokens = ContextVar('tokens', default=None)

@contextmanager
def database():
    db = sqlite3.connect(os.getenv('METRICS_DB', 'metrics.sqlite3'), timeout=1)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS interactions (
                request_id TEXT PRIMARY KEY, utc TEXT DEFAULT CURRENT_TIMESTAMP,
                version TEXT, status TEXT, elapsed_ms INTEGER, fragments INTEGER,
                query_chars INTEGER, answer_chars INTEGER, generation_tokens INTEGER,
                error_type TEXT)""")
            yield db
    finally:
        db.close()

def log_interaction(start, status, fragments, question_size, answer_size, error):
    version = os.getenv('PROMPT_VERSION','v1')
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}',version):
        version = 'unknown'
    elapsed = round((time.monotonic()-start)*1000)
    with database() as db:
        db.execute("""INSERT INTO interactions
          (request_id,version,status,elapsed_ms,fragments,query_chars,answer_chars,generation_tokens,error_type)
          VALUES (?,?,?,?,?,?,?,?,?)""",
          (uuid.uuid4().hex, version,status,elapsed,fragments,question_size,answer_size,tokens.get(),error))

def summary():
    with database() as db:
        n,ok,ms,t,k = db.execute("""SELECT count(*), count(CASE WHEN status='sent' THEN 1 END),
        round(avg(CASE WHEN status='sent' THEN elapsed_ms END)),sum(generation_tokens),
        count(generation_tokens) FROM interactions""").fetchone()
    return (f'Запросов: {n} · Отправлено: {ok} · Сбоев: {n-ok}\n'
            f'Среднее время до отправки: {int(ms) if ms is not None else "—"} мс\n'
            f'Токены генерации: {t if k else "—"} (данные по {k} из {n})')

def export_csv():
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';')
    with database() as db:
        rows = db.execute('SELECT * FROM interactions ORDER BY rowid')
        writer.writerow([c[0] for c in rows.description])
        writer.writerows(rows)
    return io.BytesIO(out.getvalue().encode('utf-8-sig'))
