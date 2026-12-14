"""命令行入口。

用法：
  python manage.py check     环境自检
  python manage.py init      建库建表
  python manage.py seed      重置并灌入演示数据（含向量）
  python manage.py rebuild   仅重建向量索引
  python manage.py search "查询语句"   命令行语义检索
  python manage.py run       启动 Web 服务（默认 0.0.0.0:8000）
"""
from __future__ import annotations

import sys

import config
import db


def cmd_check():
    import platform

    import pyseekdb
    from importlib.metadata import version

    print("操作系统：", platform.system())
    print("Python：", sys.version.split()[0], sys.executable)
    for name in ("pyseekdb", "flask", "pymysql", "sentence-transformers", "torch"):
        try:
            print(f"{name}: {version(name)}")
        except Exception:
            print(f"{name}: 未安装")
    print("BGE 模型目录存在：", config.MODEL_DIR.exists())
    print("数据库目录：", config.DB_DIR)
    db.bootstrap()
    db.apply_schema()
    row = db.query_one("SELECT COUNT(*) AS n FROM book")
    print("当前图书数量：", row["n"])


def cmd_init():
    db.bootstrap()
    db.apply_schema()
    print("建库建表完成：", config.DB_DIR)


def cmd_seed():
    import seed_data

    stats = seed_data.seed_all()
    print("演示数据灌入完成：", stats)


def cmd_rebuild():
    import services

    n = services.rebuild_vectors()
    print(f"向量重建完成，共 {n} 条")


def cmd_search(query: str):
    import services

    for row in services.semantic_search(query, top_k=5, is_admin=True):
        print(f"{row['distance']:.4f}  {row['title']}  ({row['category_name']})")


def cmd_run():
    from app import app

    app.run(host="0.0.0.0", port=8000, debug=False)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    table = {
        "check": cmd_check,
        "init": cmd_init,
        "seed": cmd_seed,
        "rebuild": cmd_rebuild,
        "run": cmd_run,
    }
    if cmd == "search":
        cmd_search(" ".join(sys.argv[2:]))
        return
    if cmd not in table:
        print(__doc__)
        raise SystemExit(1)
    table[cmd]()


if __name__ == "__main__":
    main()
