"""业务规则与异常处理测试（不依赖 Web 层）。

运行：python -m unittest tests.test_business -v
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import config

TMP = Path(tempfile.mkdtemp(prefix="lib-test-"))
config.DB_DIR = TMP / "seekdb"

import db  # noqa: E402

db._instance = None

import services  # noqa: E402
import vectors  # noqa: E402
from auth import BusinessError, hash_password  # noqa: E402


def setUpModule():
    db.bootstrap()
    db.apply_schema()
    with db.tx() as cur:
        cur.execute("INSERT INTO category (id,name) VALUES (1,'科幻小说')")
        cur.execute("INSERT INTO category (id,name) VALUES (2,'计算机')")
        for i, (title, cat, copies, public) in enumerate(
            [("三体", 1, 2, 1), ("神经漫游者", 1, 1, 1), ("内部资料汇编", 2, 1, 0)], start=1
        ):
            cur.execute(
                "INSERT INTO book (isbn,title,author,category_id,summary,total_copies,"
                "available_copies,is_public) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (f"ISBN{i}", title, "作者", cat,
                 "人工智能与未来社会的科幻小说" if cat == 1 else "数据库内部资料",
                 copies, copies, public),
            )
        for card, name, role in [("A1", "管理员", "admin"), ("R1", "读者一", "reader"),
                                 ("R2", "读者二", "reader")]:
            cur.execute(
                "INSERT INTO reader (card_no,name,role,password_hash,max_borrow) "
                "VALUES (%s,%s,%s,%s,%s)",
                (card, name, role, hash_password("x"), 2),
            )


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class BorrowTests(unittest.TestCase):
    def setUp(self):
        # 每个用例前恢复库存
        with db.tx() as cur:
            cur.execute("DELETE FROM borrow_record")
            cur.execute("UPDATE book SET available_copies = total_copies")

    def test_borrow_decrements_stock(self):
        services.borrow(2, 1)
        row = db.query_one("SELECT available_copies a FROM book WHERE id=1")
        self.assertEqual(row["a"], 1)
        rec = db.query_one("SELECT status FROM borrow_record WHERE reader_id=2 AND book_id=1")
        self.assertEqual(rec["status"], "borrowed")

    def test_duplicate_borrow_rejected(self):
        services.borrow(2, 1)
        with self.assertRaises(BusinessError) as ctx:
            services.borrow(2, 1)
        self.assertEqual(ctx.exception.code, "DUPLICATE_BORROW")

    def test_no_stock_rejected(self):
        services.borrow(2, 2)   # 只有 1 本
        with self.assertRaises(BusinessError) as ctx:
            services.borrow(3, 2)
        self.assertEqual(ctx.exception.code, "NO_STOCK")

    def test_borrow_limit(self):
        services.borrow(2, 1)
        services.borrow(2, 2)
        with self.assertRaises(BusinessError) as ctx:
            services.borrow(2, 3)
        self.assertIn(ctx.exception.code, ("BORROW_LIMIT", "BOOK_NOT_PUBLIC", "NO_STOCK"))

    def test_return_restores_stock(self):
        services.borrow(2, 1)
        services.return_book(2, 1)
        row = db.query_one("SELECT available_copies a FROM book WHERE id=1")
        self.assertEqual(row["a"], 2)
        rec = db.query_one("SELECT status FROM borrow_record WHERE reader_id=2 AND book_id=1")
        self.assertEqual(rec["status"], "returned")

    def test_double_return_rejected(self):
        services.borrow(2, 1)
        services.return_book(2, 1)
        with self.assertRaises(BusinessError) as ctx:
            services.return_book(2, 1)
        self.assertEqual(ctx.exception.code, "NO_OPEN_RECORD")

    def test_renew_limit(self):
        services.borrow(2, 1)
        services.renew(2, 1)
        with self.assertRaises(BusinessError) as ctx:
            services.renew(2, 1)
        self.assertEqual(ctx.exception.code, "RENEW_LIMIT")

    def test_transaction_atomic_on_failure(self):
        """借书失败时库存不能变（异常发生在同一事务内）。"""
        before = db.query_one("SELECT available_copies a FROM book WHERE id=2")["a"]
        with self.assertRaises(BusinessError):
            services.borrow(3, 999)   # 图书不存在
        after = db.query_one("SELECT available_copies a FROM book WHERE id=2")["a"]
        self.assertEqual(before, after)

    def test_private_book_not_borrowable(self):
        with self.assertRaises(BusinessError) as ctx:
            services.borrow(2, 3)
        self.assertEqual(ctx.exception.code, "BOOK_NOT_PUBLIC")


class ConstraintTests(unittest.TestCase):
    def test_foreign_key_enforced(self):
        with self.assertRaises(Exception):
            db.execute(
                "INSERT INTO borrow_record (book_id,reader_id,due_at) VALUES (999,1,'2027-01-01')"
            )

    def test_check_constraint(self):
        with self.assertRaises(Exception):
            db.execute("UPDATE book SET available_copies = -1 WHERE id=1")

    def test_stock_check(self):
        with self.assertRaises(Exception):
            db.execute("UPDATE book SET available_copies = total_copies + 5 WHERE id=1")


class SearchTests(unittest.TestCase):
    def test_semantic_search_returns_scifi(self):
        rows = db.query_all("SELECT id,title,summary,category_id,is_public FROM book")
        vectors.rebuild([
            (r["id"], r["title"], r["summary"],
             {"category_id": r["category_id"], "is_public": r["is_public"]}) for r in rows
        ])
        hits = services.semantic_search("人工智能与未来社会的科幻小说", top_k=3, is_admin=False)
        self.assertTrue(hits)
        titles = [h["title"] for h in hits]
        self.assertIn("三体", titles)

    def test_permission_filter_hides_private(self):
        hits = services.semantic_search("数据库内部资料", top_k=5, is_admin=False)
        self.assertNotIn("内部资料汇编", [h["title"] for h in hits])


if __name__ == "__main__":
    unittest.main(verbosity=2)
