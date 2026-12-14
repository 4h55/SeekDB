"""业务服务层：图书、借阅、统计、语义检索。

所有涉及多步状态变化的操作（借书 / 还书 / 续借 / 报损）都在单个数据库事务内完成，
并对关键行加 SELECT ... FOR UPDATE 行级锁，避免并发超借。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import config
import db
import vectors
from auth import BusinessError

BOOK_FIELDS = (
    "id, isbn, title, author, category_id, publisher, publish_year, summary, "
    "total_copies, available_copies, is_public, status"
)


# ---------------------------------------------------------------- 图书查询
def list_categories():
    return db.query_all("SELECT id, name FROM category ORDER BY id")


def search_books(keyword="", category_id=None, is_admin=False, limit=50, offset=0):
    where, params = [], []
    if not is_admin:
        where.append("b.is_public = 1")
    if keyword:
        where.append("(b.title LIKE %s OR b.author LIKE %s OR b.summary LIKE %s)")
        kw = f"%{keyword}%"
        params += [kw, kw, kw]
    if category_id:
        where.append("b.category_id = %s")
        params.append(category_id)
    sql = (
        "SELECT b." + ", b.".join(BOOK_FIELDS.split(", "))
        + ", c.name AS category_name FROM book b JOIN category c ON b.category_id = c.id"
    )
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY b.id LIMIT %s OFFSET %s"
    params += [limit, offset]
    return db.query_all(sql, tuple(params))


def get_book(book_id: int, is_admin=False):
    row = db.query_one(
        "SELECT b.*, c.name AS category_name FROM book b "
        "JOIN category c ON b.category_id = c.id WHERE b.id = %s",
        (book_id,),
    )
    if row is None:
        raise BusinessError("图书不存在", "BOOK_NOT_FOUND", 404)
    if not is_admin and not row["is_public"]:
        raise BusinessError("该图书未公开", "BOOK_NOT_PUBLIC", 403)
    return row


def _bump(book_id: int):
    """提交关系事务后同步向量索引；失败只记录，不影响业务事务。"""
    try:
        row = db.query_one(
            "SELECT id, title, summary, category_id, is_public FROM book WHERE id = %s",
            (book_id,),
        )
        if row is None:
            vectors.delete_book(book_id)
            return
        vectors.upsert_book(
            row["id"],
            row["title"],
            row["summary"],
            {"category_id": int(row["category_id"]), "is_public": int(row["is_public"])},
        )
        status, message = "ok", None
    except Exception as exc:  # noqa: BLE001
        status, message = "failed", str(exc)[:240]
    db.execute(
        "REPLACE INTO vec_sync (book_id, status, message, synced_at) VALUES (%s,%s,%s,%s)",
        (book_id, status, message, datetime.now()),
    )


# ---------------------------------------------------------------- 图书维护
def create_book(data: dict) -> int:
    with db.tx() as cur:
        cur.execute("SELECT id FROM category WHERE id = %s", (data["category_id"],))
        if cur.fetchone() is None:
            raise BusinessError("分类不存在", "CATEGORY_NOT_FOUND")
        total = int(data["total_copies"])
        if total < 0:
            raise BusinessError("馆藏数量不能为负", "INVALID_STOCK")
        cur.execute(
            "INSERT INTO book (isbn,title,author,category_id,publisher,publish_year,summary,"
            "total_copies,available_copies,is_public,status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'on_shelf')",
            (
                data["isbn"], data["title"], data["author"], data["category_id"],
                data.get("publisher") or None, data.get("publish_year") or None,
                data["summary"], total, total, int(data.get("is_public", 1)),
            ),
        )
        book_id = cur.lastrowid
    _bump(book_id)
    return book_id


def update_book(book_id: int, data: dict):
    with db.tx() as cur:
        cur.execute("SELECT id, total_copies, available_copies FROM book WHERE id = %s FOR UPDATE", (book_id,))
        row = cur.fetchone()
        if row is None:
            raise BusinessError("图书不存在", "BOOK_NOT_FOUND", 404)
        total = int(data["total_copies"])
        lent = row["total_copies"] - row["available_copies"]
        if total < lent:
            raise BusinessError(
                f"馆藏不能小于已借出数量（当前借出 {lent} 本）", "INVALID_STOCK"
            )
        cur.execute(
            "UPDATE book SET title=%s, author=%s, category_id=%s, publisher=%s, "
            "publish_year=%s, summary=%s, total_copies=%s, available_copies=%s, is_public=%s "
            "WHERE id=%s",
            (
                data["title"], data["author"], data["category_id"],
                data.get("publisher") or None, data.get("publish_year") or None,
                data["summary"], total, total - lent, int(data.get("is_public", 1)),
                book_id,
            ),
        )
    _bump(book_id)


def delete_book(book_id: int):
    with db.tx() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM borrow_record WHERE book_id=%s AND status='borrowed'", (book_id,))
        if cur.fetchone()["n"]:
            raise BusinessError("该图书仍有未归还记录，不能删除", "BOOK_IN_USE")
        cur.execute("DELETE FROM vec_sync WHERE book_id = %s", (book_id,))
        cur.execute("DELETE FROM borrow_record WHERE book_id = %s", (book_id,))
        cur.execute("DELETE FROM book WHERE id = %s", (book_id,))
        if cur.rowcount != 1:
            raise BusinessError("图书不存在", "BOOK_NOT_FOUND", 404)
    try:
        vectors.delete_book(book_id)
    except Exception:
        pass


# ---------------------------------------------------------------- 借阅业务
def _active_count(cur, reader_id: int) -> int:
    cur.execute(
        "SELECT COUNT(*) AS n FROM borrow_record WHERE reader_id=%s AND status='borrowed'",
        (reader_id,),
    )
    return cur.fetchone()["n"]


def borrow(reader_id: int, book_id: int):
    now = datetime.now()
    with db.tx() as cur:
        cur.execute("SELECT id, status, max_borrow FROM reader WHERE id=%s FOR UPDATE", (reader_id,))
        reader = cur.fetchone()
        if reader is None:
            raise BusinessError("读者不存在", "READER_NOT_FOUND", 404)
        if reader["status"] != "active":
            raise BusinessError("账号已冻结，无法借阅", "ACCOUNT_FROZEN", 403)

        cur.execute("SELECT COUNT(*) AS n FROM borrow_record WHERE reader_id=%s "
                    "AND status='borrowed' AND due_at < %s", (reader_id, now))
        if cur.fetchone()["n"]:
            raise BusinessError("存在逾期未还图书，请先归还", "HAS_OVERDUE", 409)

        if _active_count(cur, reader_id) >= reader["max_borrow"]:
            raise BusinessError(
                f"已达到可借上限（{reader['max_borrow']} 本）", "BORROW_LIMIT", 409
            )

        cur.execute(
            "SELECT id, title, status, available_copies, is_public FROM book WHERE id=%s FOR UPDATE",
            (book_id,),
        )
        book = cur.fetchone()
        if book is None:
            raise BusinessError("图书不存在", "BOOK_NOT_FOUND", 404)
        if not book["is_public"]:
            raise BusinessError("该图书未公开，不可借阅", "BOOK_NOT_PUBLIC", 403)
        if book["status"] != "on_shelf":
            raise BusinessError("该图书当前不可借（遗失或损坏）", "BOOK_UNAVAILABLE", 409)
        if book["available_copies"] <= 0:
            raise BusinessError("该图书已全部借出", "NO_STOCK", 409)

        cur.execute(
            "SELECT id FROM borrow_record WHERE reader_id=%s AND book_id=%s AND status='borrowed'",
            (reader_id, book_id),
        )
        if cur.fetchone():
            raise BusinessError("你已借阅该书且尚未归还，不能重复借阅", "DUPLICATE_BORROW", 409)

        due = now + timedelta(days=config.LOAN_DAYS)
        cur.execute(
            "INSERT INTO borrow_record (book_id, reader_id, borrow_at, due_at, status) "
            "VALUES (%s,%s,%s,%s,'borrowed')",
            (book_id, reader_id, now, due),
        )
        cur.execute(
            "UPDATE book SET available_copies = available_copies - 1 "
            "WHERE id=%s AND available_copies > 0",
            (book_id,),
        )
        if cur.rowcount != 1:
            raise BusinessError("库存扣减失败，请重试", "STOCK_CONFLICT", 409)
        return cur.lastrowid


def _get_open_record(cur, reader_id: int, book_id: int):
    cur.execute(
        "SELECT * FROM borrow_record WHERE reader_id=%s AND book_id=%s AND status='borrowed' FOR UPDATE",
        (reader_id, book_id),
    )
    return cur.fetchone()


def return_book(reader_id: int, book_id: int):
    now = datetime.now()
    with db.tx() as cur:
        rec = _get_open_record(cur, reader_id, book_id)
        if rec is None:
            raise BusinessError("没有找到可归还的借阅记录（可能已归还）", "NO_OPEN_RECORD", 409)
        cur.execute(
            "UPDATE borrow_record SET status='returned', return_at=%s WHERE id=%s",
            (now, rec["id"]),
        )
        cur.execute(
            "UPDATE book SET available_copies = LEAST(available_copies + 1, total_copies) WHERE id=%s",
            (book_id,),
        )
        return rec["due_at"]


def renew(reader_id: int, book_id: int):
    now = datetime.now()
    with db.tx() as cur:
        rec = _get_open_record(cur, reader_id, book_id)
        if rec is None:
            raise BusinessError("没有可续借的借阅记录", "NO_OPEN_RECORD", 409)
        if rec["renew_count"] >= config.MAX_RENEW:
            raise BusinessError(f"每本图书最多续借 {config.MAX_RENEW} 次", "RENEW_LIMIT", 409)
        if rec["due_at"] < now:
            raise BusinessError("图书已逾期，不能续借", "OVERDUE", 409)
        new_due = rec["due_at"] + timedelta(days=config.RENEW_DAYS)
        cur.execute(
            "UPDATE borrow_record SET due_at=%s, renew_count=renew_count+1 WHERE id=%s",
            (new_due, rec["id"]),
        )
        return new_due


def report_lost(book_id: int):
    """管理员登记图书遗失：记录置 lost，馆藏总数减 1。"""
    with db.tx() as cur:
        cur.execute(
            "SELECT id FROM borrow_record WHERE book_id=%s AND status='borrowed' FOR UPDATE",
            (book_id,),
        )
        rec = cur.fetchone()
        if rec is None:
            raise BusinessError("该书没有在借记录，请改用其他处置方式", "NO_OPEN_RECORD", 409)
        cur.execute(
            "UPDATE borrow_record SET status='lost', return_at=%s WHERE id=%s",
            (datetime.now(), rec["id"]),
        )
        cur.execute(
            "UPDATE book SET total_copies = GREATEST(total_copies - 1, 0) WHERE id=%s",
            (book_id,),
        )
        cur.execute(
            "UPDATE book SET available_copies = LEAST(available_copies, total_copies) WHERE id=%s",
            (book_id,),
        )


# ---------------------------------------------------------------- 查询与统计
def my_borrows(reader_id: int):
    return db.query_all(
        "SELECT r.id, r.book_id, r.borrow_at, r.due_at, r.return_at, r.renew_count, r.status, "
        "b.title, b.author, "
        "CASE WHEN r.status='borrowed' AND r.due_at < %s THEN 1 ELSE 0 END AS overdue "
        "FROM borrow_record r JOIN book b ON b.id = r.book_id "
        "WHERE r.reader_id = %s ORDER BY r.status='returned', r.borrow_at DESC",
        (datetime.now(), reader_id),
    )


def all_records(limit=100):
    return db.query_all(
        "SELECT r.id, r.borrow_at, r.due_at, r.return_at, r.status, r.renew_count, "
        "b.title, rd.name AS reader_name, rd.card_no "
        "FROM borrow_record r JOIN book b ON b.id=r.book_id JOIN reader rd ON rd.id=r.reader_id "
        "ORDER BY r.id DESC LIMIT %s",
        (limit,),
    )


def stats_overview():
    hot = db.query_all(
        "SELECT b.title, b.author, COUNT(*) AS times FROM borrow_record r "
        "JOIN book b ON b.id=r.book_id GROUP BY b.id, b.title, b.author "
        "ORDER BY times DESC, b.id LIMIT 10"
    )
    overdue = db.query_all(
        "SELECT b.title, rd.name AS reader_name, rd.card_no, r.due_at, "
        "DATEDIFF(%s, r.due_at) AS days_overdue FROM borrow_record r "
        "JOIN book b ON b.id=r.book_id JOIN reader rd ON rd.id=r.reader_id "
        "WHERE r.status='borrowed' AND r.due_at < %s ORDER BY r.due_at",
        (datetime.now(), datetime.now()),
    )
    by_category = db.query_all(
        "SELECT c.name, COUNT(b.id) AS titles, COALESCE(SUM(b.total_copies),0) AS copies "
        "FROM category c LEFT JOIN book b ON b.category_id=c.id GROUP BY c.id, c.name ORDER BY c.id"
    )
    totals = db.query_one(
        "SELECT (SELECT COUNT(*) FROM book) AS books, (SELECT COUNT(*) FROM reader) AS readers, "
        "(SELECT COUNT(*) FROM borrow_record WHERE status='borrowed') AS borrowing, "
        "(SELECT COUNT(*) FROM vec_sync WHERE status <> 'ok') AS vec_pending"
    )
    return {"hot": hot, "overdue": overdue, "by_category": by_category, "totals": totals}


def vector_health():
    return db.query_all(
        "SELECT v.book_id, v.status, v.message, v.synced_at, b.title FROM vec_sync v "
        "LEFT JOIN book b ON b.id=v.book_id ORDER BY v.status DESC, v.book_id LIMIT 50"
    )


# ---------------------------------------------------------------- 智能检索
def semantic_search(query: str, top_k=10, is_admin=False):
    """自然语言 -> BGE 向量 -> SeekDB Top-K -> 回表补业务字段（含权限过滤）。"""
    query = (query or "").strip()
    if not query:
        raise BusinessError("请输入检索内容", "EMPTY_QUERY")
    hits = vectors.search(query, top_k=max(top_k * 3, 12))
    if not hits:
        return []
    order = {bid: dist for bid, dist in hits}
    ids = list(order.keys())
    placeholders = ",".join(["%s"] * len(ids))
    sql = (
        "SELECT b.id, b.title, b.author, b.summary, b.available_copies, b.total_copies, "
        "b.status, c.name AS category_name FROM book b JOIN category c ON b.category_id=c.id "
        f"WHERE b.id IN ({placeholders})"
    )
    params = list(ids)
    if not is_admin:
        sql += " AND b.is_public = 1"
    rows = db.query_all(sql, tuple(params))
    rows.sort(key=lambda r: order.get(r["id"], 9e9))
    for r in rows:
        r["distance"] = order.get(r["id"])
    return rows[:top_k]


def similar_books(book_id: int, top_k=5, is_admin=False):
    book = get_book(book_id, is_admin=True)
    text = vectors.book_text(book["title"], book["summary"])
    hits = vectors.search(text, top_k=top_k + 3)
    out = []
    for bid, dist in hits:
        if bid == book_id:
            continue
        row = db.query_one(
            "SELECT b.id, b.title, b.author, b.available_copies, c.name AS category_name "
            "FROM book b JOIN category c ON b.category_id=c.id WHERE b.id=%s"
            + ("" if is_admin else " AND b.is_public=1"),
            (bid,),
        )
        if row:
            row["distance"] = dist
            out.append(row)
        if len(out) >= top_k:
            break
    return out


def rebuild_vectors():
    rows = db.query_all(
        "SELECT id, title, summary, category_id, is_public FROM book ORDER BY id"
    )
    payload = [
        (r["id"], r["title"], r["summary"],
         {"category_id": int(r["category_id"]), "is_public": int(r["is_public"])})
        for r in rows
    ]
    n = vectors.rebuild(payload)
    with db.tx() as cur:
        cur.execute("DELETE FROM vec_sync")
        for r in rows:
            cur.execute(
                "INSERT INTO vec_sync (book_id, status, synced_at) VALUES (%s,'ok',%s)",
                (r["id"], datetime.now()),
            )
    return n
