# 基于 SeekDB 的智能图书馆管理系统

数据库综合应用课程项目（题目一）。单实例 SeekDB 同时承载**关系表**（图书/读者/借阅/分类）
与**向量集合**（图书语义检索），实现“业务数据 + 智能检索”一体化。

## 1. 技术栈

| 组件 | 版本/说明 |
|---|---|
| 操作系统 | Ubuntu 24.04 LTS（WSL2） |
| Python | 3.12.3（venv 虚拟环境） |
| SeekDB | pyseekdb 1.4.0.post1（嵌入模式） |
| 关系数据访问 | pylibseekdb 实例 + PyMySQL（MySQL 5.7 协议，参数化 SQL / 事务 / 外键 / CHECK） |
| 向量模型 | BAAI/bge-small-zh-v1.5（512 维，CPU，本地离线） |
| Web 框架 | Flask + Jinja2 |

> 关键点：pyseekdb 1.4.0.post1 的 `Client` **只提供 Collection（向量）接口**，
> 没有 SQL 接口。因此关系表通过 `pylibseekdb` 打开同一实例、
> 用 `connection_options()` 拿到的 unix socket 交给 PyMySQL 访问；
> 向量仍由 `pyseekdb.Client` 管理。两者指向同一个数据库目录 `data/seekdb`、同一个 database `library`。

## 2. 目录结构

```
library/
├── app.py              # Flask 路由、权限、异常处理
├── manage.py           # 命令行：check/init/seed/rebuild/search/run
├── config.py           # 路径与借阅规则
├── db.py               # SeekDB 实例 / 连接 / 事务 / schema 初始化
├── vectors.py          # BGE 编码 + SeekDB Collection（upsert/query/rebuild）
├── services.py         # 业务逻辑：借还续借、统计、语义检索
├── auth.py             # 登录、会话、角色装饰器、BusinessError
├── seed_data.py        # 分类/图书/读者/借阅记录 + 向量初始化
├── schema.sql          # 建表 SQL（含约束与索引）
├── templates/          # Jinja2 页面
├── static/style.css
├── tests/              # 业务规则、约束、检索测试
└── data/seekdb/        # SeekDB 数据目录（运行时生成）
```

## 3. 获取代码与安装依赖

```bash
git clone https://github.com/4h55/SeekDB.git
cd SeekDB
python3 -m venv .venv
source .venv/bin/activate

# 本机无 GPU：先装 CPU 版 torch（约 200MB，避免拉取 CUDA 依赖）
pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1+cpu"
pip install -r requirements.txt
```

> 国内网络可在 pip 命令后加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。
> 模型 `bge-small-zh-v1.5` 需放在 `~/seekdb-labs/models/bge-small-zh-v1.5`（或修改 `config.py` 的 `MODEL_DIR`）。

## 4. 运行方法

```bash
cd SeekDB
source .venv/bin/activate

python manage.py check        # 环境与依赖自检
python manage.py seed         # 重置并灌入演示数据（含向量索引）
python manage.py run          # 启动：http://127.0.0.1:8000
```

从 Windows 浏览器访问：`http://localhost:8000`（WSL2 已做端口转发）。

演示账号：

| 角色 | 账号 | 密码 |
|---|---|---|
| 管理员 | `admin` | `admin123` |
| 读者 | `R001` ~ `R019` | `123456` |

## 5. 功能一览

**读者端**：图书字段检索、语义检索（自然语言找书）、图书详情与相似推荐、借书/还书/续借、我的借阅与逾期提示。

**管理员端**：图书增删改查（含报损）、读者冻结/解冻、全部借阅记录、统计报表（热门图书 / 逾期清单 / 分类藏书 / 待同步向量）、向量索引健康度与一键重建。

## 6. 数据库设计要点

- 4 张业务表：`category`、`book`、`reader`、`borrow_record`，外键成环闭合（book→category，borrow_record→book/reader）。
- 约束：`CHECK (available_copies BETWEEN 0 AND total_copies)`、`CHECK (max_borrow >= 0)`、`CHECK (status IN (...))`、`UNIQUE(isbn)`、`UNIQUE(card_no)`。
- 索引：`book(title)`、`book(author)`、`book(category_id)`、`borrow_record(reader_id,status)`、`borrow_record(book_id,status)`、`borrow_record(due_at)`。
- 事务：借书/还书/续借/报损均为单事务，关键行 `SELECT ... FOR UPDATE` 防并发超借。
- 向量：`book_vec`（dimension=512、distance=l2、embedding_function=None），id 取 `book.id`；
  `vec_sync` 表记录每本书的向量同步状态，支持失败排查与全量重建。

## 7. 测试

```bash
python -m unittest tests.test_business -v   # 业务规则 + 约束 + 检索
python tests/test_ddl.py                    # DDL/约束/事务冒烟
```

## 8. 常见问题

- **`Unknown database 'library'`**：先运行 `python manage.py init`（建库建表）。
- **找不到 BGE 模型**：确认 `~/seekdb-labs/models/bge-small-zh-v1.5` 存在。
- **数据库被占用**：嵌入模式同一时刻只允许一个进程打开 `data/seekdb`，先停掉其他 Python 进程。
- **向量与业务不一致**：进入“向量索引”页面查看 `vec_sync`，点“全量重建”。
