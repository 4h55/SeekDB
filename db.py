"""数据库访问层。

SeekDB 单实例同时承载：
  * 关系表（通过 pylibseekdb 实例的 MySQL 协议端口 + PyMySQL 访问）
  * 向量集合（通过 pyseekdb.Client 的 Collection API 访问）

pyseekdb 1.4.0.post1 的 Client 只暴露 Collection 接口，没有 SQL 接口，
因此关系数据必须走 pylibseekdb + PyMySQL（参数化查询、事务、外键、CHECK 都支持）。
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pymysql
import pylibseekdb
from pymysql.cursors import DictCursor

import config

_instance = None


def instance():
    """打开（并复用）SeekDB 嵌入实例。"""
    global _instance
    if _instance is None:
        Path(config.DB_DIR).mkdir(parents=True, exist_ok=True)
        _instance = pylibseekdb.open(str(config.DB_DIR))
    return _instance


def bootstrap():
    """确保 database `library` 存在。"""
    inst = instance()
    conn = inst.connect(database="test", autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(
            f"CREATE DATABASE IF NOT EXISTS {config.DB_NAME} "
            f"DEFAULT CHARACTER SET utf8mb4"
        )
    finally:
        conn.close()


def connect():
    opts = instance().connection_options()
    return pymysql.connect(
        user=opts["user"],
        unix_socket=opts["unix_socket"],
        database=config.DB_NAME,
        charset="utf8mb4",
        autocommit=False,
        cursorclass=DictCursor,
    )


@contextmanager
def tx():
    """事务上下文：正常提交，异常回滚。"""
    conn = connect()
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query_all(sql: str, params=None):
    with tx() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def query_one(sql: str, params=None):
    with tx() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def execute(sql: str, params=None):
    with tx() as cur:
        cur.execute(sql, params or ())
        return cur.lastrowid


def apply_schema():
    """执行 schema.sql（逐条执行，避免多语句解析差异）。"""
    sql_text = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    sql_body = "\n".join(lines)
    statements = [s.strip() for s in sql_body.split(";") if s.strip()]
    with tx() as cur:
        for stmt in statements:
            try:
                cur.execute(stmt)
            except Exception as exc:  # 已存在的索引/表在重复初始化时忽略
                msg = str(exc)
                if "Duplicate" in msg or "already exists" in msg.lower() or "1061" in msg or "1050" in msg:
                    continue
                raise


def reset_schema():
    with tx() as cur:
        for table in ("vec_sync", "borrow_record", "book", "reader", "category"):
            cur.execute(f"DROP TABLE IF EXISTS {table}")
    apply_schema()
