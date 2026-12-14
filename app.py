"""Flask 应用：路由 + 权限 + 异常处理。"""
from __future__ import annotations

import math

from flask import (
    Flask, flash, g, redirect, render_template, request, session, url_for,
)

import config
import db
import services
from auth import (
    BusinessError, admin_required, authenticate, load_current_user, login_required,
)

PAGE_SIZE = 12


def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = config.SECRET_KEY
    app.config["JSON_AS_ASCII"] = False

    db.bootstrap()
    db.apply_schema()

    app.before_request(load_current_user)

    @app.context_processor
    def inject_globals():
        return {
            "current_user": g.get("user"),
            "categories": services.list_categories(),
        }

    # ------------------------------------------------------------ 认证
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            try:
                user = authenticate(
                    request.form.get("card_no", "").strip(),
                    request.form.get("password", ""),
                )
                session.clear()
                session["uid"] = user["id"]
                flash(f"欢迎回来，{user['name']}", "success")
                nxt = request.args.get("next") or url_for("books")
                return redirect(nxt)
            except BusinessError as exc:
                flash(exc.message, "error")
        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        flash("已退出登录", "success")
        return redirect(url_for("login"))

    # ------------------------------------------------------------ 图书
    @app.route("/")
    @login_required
    def index():
        return redirect(url_for("books"))

    @app.route("/books")
    @login_required
    def books():
        keyword = request.args.get("q", "").strip()
        category_id = request.args.get("category", type=int)
        page = max(request.args.get("page", 1, type=int), 1)
        is_admin = g.user["role"] == "admin"
        rows = services.search_books(
            keyword=keyword, category_id=category_id, is_admin=is_admin,
            limit=PAGE_SIZE + 1, offset=(page - 1) * PAGE_SIZE,
        )
        has_next = len(rows) > PAGE_SIZE
        return render_template(
            "books.html", books=rows[:PAGE_SIZE], keyword=keyword,
            category_id=category_id, page=page, has_next=has_next,
        )

    @app.route("/books/<int:book_id>")
    @login_required
    def book_detail(book_id):
        is_admin = g.user["role"] == "admin"
        book = services.get_book(book_id, is_admin=is_admin)
        similar = services.similar_books(book_id, top_k=5, is_admin=is_admin)
        mine = db.query_one(
            "SELECT id, due_at, renew_count FROM borrow_record "
            "WHERE reader_id=%s AND book_id=%s AND status='borrowed'",
            (g.user["id"], book_id),
        )
        return render_template("book_detail.html", book=book, similar=similar, my_record=mine)

    @app.route("/borrow/<int:book_id>", methods=["POST"])
    @login_required
    def borrow(book_id):
        services.borrow(g.user["id"], book_id)
        flash("借阅成功，请在到期日前归还", "success")
        return redirect(request.form.get("next") or url_for("book_detail", book_id=book_id))

    @app.route("/return/<int:book_id>", methods=["POST"])
    @login_required
    def return_book(book_id):
        services.return_book(g.user["id"], book_id)
        flash("归还成功，库存已恢复", "success")
        return redirect(request.form.get("next") or url_for("my_borrows"))

    @app.route("/renew/<int:book_id>", methods=["POST"])
    @login_required
    def renew(book_id):
        new_due = services.renew(g.user["id"], book_id)
        flash(f"续借成功，新的到期时间：{new_due:%Y-%m-%d}", "success")
        return redirect(request.form.get("next") or url_for("my_borrows"))

    @app.route("/my/borrows")
    @login_required
    def my_borrows():
        return render_template("my_borrows.html", records=services.my_borrows(g.user["id"]))

    # ------------------------------------------------------------ 智能检索
    @app.route("/search")
    @login_required
    def semantic_search():
        query = request.args.get("q", "").strip()
        k = min(max(request.args.get("k", 8, type=int), 1), 20)
        results, error = [], None
        if query:
            try:
                results = services.semantic_search(
                    query, top_k=k, is_admin=g.user["role"] == "admin"
                )
            except BusinessError as exc:
                error = exc.message
        return render_template(
            "search.html", query=query, k=k, results=results, error=error
        )

    # ------------------------------------------------------------ 管理端
    @app.route("/admin/books")
    @admin_required
    def admin_books():
        keyword = request.args.get("q", "").strip()
        rows = services.search_books(keyword=keyword, is_admin=True, limit=200)
        return render_template("admin_books.html", books=rows, keyword=keyword)

    def _book_form_data():
        form = request.form
        return {
            "isbn": form.get("isbn", "").strip(),
            "title": form.get("title", "").strip(),
            "author": form.get("author", "").strip(),
            "category_id": form.get("category_id", type=int),
            "publisher": form.get("publisher", "").strip(),
            "publish_year": form.get("publish_year", type=int),
            "summary": form.get("summary", "").strip(),
            "total_copies": form.get("total_copies", type=int) or 0,
            "is_public": 1 if form.get("is_public") else 0,
        }

    @app.route("/admin/books/new", methods=["GET", "POST"])
    @admin_required
    def admin_book_new():
        if request.method == "POST":
            data = _book_form_data()
            if not data["title"] or not data["author"] or not data["summary"] or not data["category_id"]:
                raise BusinessError("书名、作者、分类、简介为必填项", "INVALID_INPUT")
            bid = services.create_book(data)
            flash("新增图书成功，向量索引已同步", "success")
            return redirect(url_for("admin_books"))
        return render_template("admin_book_form.html", book=None, action="new")

    @app.route("/admin/books/<int:book_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_book_edit(book_id):
        if request.method == "POST":
            data = _book_form_data()
            services.update_book(book_id, data)
            flash("修改成功，向量索引已同步", "success")
            return redirect(url_for("admin_books"))
        book = services.get_book(book_id, is_admin=True)
        return render_template("admin_book_form.html", book=book, action="edit")

    @app.route("/admin/books/<int:book_id>/delete", methods=["POST"])
    @admin_required
    def admin_book_delete(book_id):
        services.delete_book(book_id)
        flash("图书已删除，向量索引已移除", "success")
        return redirect(url_for("admin_books"))

    @app.route("/admin/books/<int:book_id>/lost", methods=["POST"])
    @admin_required
    def admin_book_lost(book_id):
        services.report_lost(book_id)
        flash("已登记遗失，馆藏数量已更新", "success")
        return redirect(url_for("admin_books"))

    @app.route("/admin/readers")
    @admin_required
    def admin_readers():
        rows = db.query_all(
            "SELECT r.id, r.card_no, r.name, r.role, r.max_borrow, r.status, "
            "(SELECT COUNT(*) FROM borrow_record b WHERE b.reader_id=r.id AND b.status='borrowed') AS borrowing "
            "FROM reader r ORDER BY r.id"
        )
        return render_template("admin_readers.html", readers=rows)

    @app.route("/admin/readers/<int:reader_id>/toggle", methods=["POST"])
    @admin_required
    def admin_reader_toggle(reader_id):
        with db.tx() as cur:
            cur.execute("SELECT status, role FROM reader WHERE id=%s FOR UPDATE", (reader_id,))
            row = cur.fetchone()
            if row is None:
                raise BusinessError("读者不存在", "READER_NOT_FOUND", 404)
            if row["role"] == "admin":
                raise BusinessError("不能冻结管理员账号", "FORBIDDEN", 403)
            new_status = "frozen" if row["status"] == "active" else "active"
            cur.execute("UPDATE reader SET status=%s WHERE id=%s", (new_status, reader_id))
        flash(f"账号状态已切换为 {new_status}", "success")
        return redirect(url_for("admin_readers"))

    @app.route("/admin/records")
    @admin_required
    def admin_records():
        return render_template("admin_records.html", records=services.all_records())

    @app.route("/admin/stats")
    @admin_required
    def admin_stats():
        return render_template("stats.html", stats=services.stats_overview())

    @app.route("/admin/vectors")
    @admin_required
    def admin_vectors():
        return render_template(
            "admin_vectors.html", rows=services.vector_health(), count=services.vectors.count()
        )

    @app.route("/admin/vectors/rebuild", methods=["POST"])
    @admin_required
    def admin_vectors_rebuild():
        n = services.rebuild_vectors()
        flash(f"向量索引重建完成，共 {n} 条", "success")
        return redirect(url_for("admin_vectors"))

    # ------------------------------------------------------------ 异常处理
    @app.errorhandler(BusinessError)
    def handle_business_error(exc: BusinessError):
        if request.path.startswith("/api") or request.accept_mimetypes.best == "application/json":
            return {"ok": False, "code": exc.code, "message": exc.message}, exc.http_status
        flash(exc.message, "error")
        referrer = request.referrer
        return render_template("error.html", error=exc), exc.http_status

    @app.errorhandler(404)
    def handle_404(_exc):
        return render_template("error.html", error=BusinessError("页面不存在", "NOT_FOUND", 404)), 404

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        from werkzeug.exceptions import HTTPException

        if isinstance(exc, HTTPException):
            return exc
        app.logger.exception("unexpected error")
        err = BusinessError(f"系统异常：{exc}", "INTERNAL", 500)
        return render_template("error.html", error=err), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
