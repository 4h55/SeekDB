"""全局配置。"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_DIR = DATA_DIR / "seekdb"
DB_NAME = "library"

MODEL_DIR = Path.home() / "seekdb-labs/models/bge-small-zh-v1.5"
VECTOR_COLLECTION = "book_vec"
VECTOR_DIM = 512

# 借阅规则
MAX_BORROW_DEFAULT = 5
LOAN_DAYS = 30
RENEW_DAYS = 15
MAX_RENEW = 1

SECRET_KEY = "seekdb-library-demo-secret-key-2026"
