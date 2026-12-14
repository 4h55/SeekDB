"""向量检索层：BGE 编码 + SeekDB Collection。

职责边界：
  * BGE 只负责 “文本 -> 512 维归一化向量”
  * SeekDB 只负责 “向量 -> 存储 / 索引 / Top-K”
"""
from __future__ import annotations

import pyseekdb
from pyseekdb import HNSWConfiguration
from sentence_transformers import SentenceTransformer

import config

_model = None
_client = None
_col = None


def model() -> SentenceTransformer:
    global _model
    if _model is None:
        _model = SentenceTransformer(
            str(config.MODEL_DIR), device="cpu", local_files_only=True
        )
    return _model


def client():
    global _client
    if _client is None:
        _client = pyseekdb.Client(path=str(config.DB_DIR), database=config.DB_NAME)
    return _client


def collection():
    global _col
    if _col is None:
        _col = client().get_or_create_collection(
            name=config.VECTOR_COLLECTION,
            configuration=HNSWConfiguration(
                dimension=config.VECTOR_DIM, distance="l2"
            ),
            embedding_function=None,
        )
    return _col


def encode(texts):
    """文本 -> (n, 512) 归一化 float32 向量。"""
    if isinstance(texts, str):
        texts = [texts]
    arr = model().encode(
        texts,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return arr


def book_text(title: str, summary: str) -> str:
    """送进向量的语料：标题 + 简介，标题权重靠前。"""
    return f"{title}。{summary}"


def upsert_book(book_id: int, title: str, summary: str, metadata: dict | None = None):
    vec = encode(book_text(title, summary))[0].tolist()
    collection().upsert(
        ids=[str(book_id)],
        documents=[book_text(title, summary)],
        embeddings=[vec],
        metadatas=[metadata or {}],
    )
    collection().refresh_index()


def delete_book(book_id: int):
    collection().delete(ids=[str(book_id)])
    collection().refresh_index()


def search(query: str, top_k: int = 10):
    """返回 [(book_id:int, distance:float), ...]，按距离升序。"""
    vec = encode(query)[0].tolist()
    res = collection().query(
        query_embeddings=vec,
        n_results=max(top_k, 1),
        include=["distances"],
    )
    ids = res.get("ids") or [[]]
    dists = res.get("distances") or [[]]
    out = []
    for i, raw_id in enumerate(ids[0]):
        try:
            bid = int(raw_id)
        except (TypeError, ValueError):
            continue
        out.append((bid, float(dists[0][i])))
    return out


def rebuild(rows):
    """全量重建向量集合。rows: [(id, title, summary, metadata)]"""
    global _col
    try:
        client().delete_collection(config.VECTOR_COLLECTION)
    except Exception:
        pass
    _col = None
    col = collection()
    if not rows:
        return 0
    batch = 64
    for start in range(0, len(rows), batch):
        chunk = rows[start:start + batch]
        texts = [book_text(r[1], r[2]) for r in chunk]
        vecs = encode(texts).tolist()
        col.add(
            ids=[str(r[0]) for r in chunk],
            documents=texts,
            embeddings=vecs,
            metadatas=[r[3] for r in chunk],
        )
    col.refresh_index()
    return len(rows)


def count() -> int:
    return collection().count()
