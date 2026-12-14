"""DDL 冒烟测试：建表、约束、索引、事务（使用独立临时数据库，不影响演示数据）。"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

TMP = Path(tempfile.mkdtemp(prefix="lib-ddl-"))
config.DB_DIR = TMP / "seekdb"

import db  # noqa: E402

db._instance = None

db.bootstrap()
db.reset_schema()

with db.tx() as cur:
    cur.execute("SHOW TABLES")
    print("TABLES:", cur.fetchall())
    cur.execute("SHOW INDEX FROM book")
    idx = {(r["Key_name"], r["Column_name"]) for r in cur.fetchall()}
    print("BOOK INDEXES:", sorted(idx))

with db.tx() as cur:
    cur.execute("INSERT INTO category (name) VALUES ('科幻小说')")
    cid = cur.lastrowid
    cur.execute(
        "INSERT INTO book (isbn,title,author,category_id,summary,total_copies,available_copies)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s)",
        ("9787000000001", "银河帝国：基地", "阿西莫夫", cid, "银河帝国系列开篇，讲述心理史学与基地的建立。", 3, 3),
    )
    bid = cur.lastrowid
    cur.execute(
        "INSERT INTO reader (card_no,name,role,password_hash) VALUES ('R001','张三','reader','x')"
    )
    rid = cur.lastrowid
    cur.execute(
        "INSERT INTO borrow_record (book_id,reader_id,due_at) VALUES (%s,%s,%s)",
        (bid, rid, "2027-01-01 00:00:00"),
    )
print("INSERT OK book", bid, "reader", rid)

try:
    db.execute("INSERT INTO borrow_record (book_id,reader_id,due_at) VALUES (99999,1,'2027-01-01')")
    print("FK: NOT ENFORCED")
except Exception as e:
    print("FK: ENFORCED", type(e).__name__)

try:
    db.execute("UPDATE book SET available_copies = -1 WHERE id=%s", (bid,))
    print("CHECK: NOT ENFORCED")
except Exception as e:
    print("CHECK: ENFORCED", type(e).__name__)

try:
    with db.tx() as cur:
        cur.execute("UPDATE book SET available_copies = available_copies - 1 WHERE id=%s", (bid,))
        cur.execute("SELECT available_copies AS a FROM book WHERE id=%s", (bid,))
        print("in txn:", cur.fetchone())
        raise RuntimeError("rollback please")
except RuntimeError:
    pass
print("after rollback:", db.query_one("SELECT available_copies AS a FROM book WHERE id=%s", (bid,)))

print("AGG:", db.query_all(
    "SELECT c.name, COUNT(*) n FROM book b JOIN category c ON b.category_id=c.id GROUP BY c.name"
))
shutil.rmtree(TMP, ignore_errors=True)
print("DDL_TEST_OK")
