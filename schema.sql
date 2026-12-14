-- ============================================================
-- 智能图书馆管理系统 —— 关系模式 DDL
-- 引擎：SeekDB Embedded（MySQL 5.7 协议兼容）
-- 说明：单实例内同时存放关系表与向量集合 book_vec
-- ============================================================

CREATE TABLE IF NOT EXISTS category (
    id          INT PRIMARY KEY AUTO_INCREMENT,
    name        VARCHAR(64)  NOT NULL UNIQUE,
    description VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS reader (
    id            INT PRIMARY KEY AUTO_INCREMENT,
    card_no       VARCHAR(32)  NOT NULL UNIQUE,
    name          VARCHAR(64)  NOT NULL,
    role          VARCHAR(16)  NOT NULL DEFAULT 'reader',
    password_hash VARCHAR(255) NOT NULL,
    max_borrow    INT          NOT NULL DEFAULT 5,
    status        VARCHAR(16)  NOT NULL DEFAULT 'active',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (max_borrow >= 0),
    CHECK (role IN ('reader', 'admin')),
    CHECK (status IN ('active', 'frozen'))
);

CREATE TABLE IF NOT EXISTS book (
    id               INT PRIMARY KEY AUTO_INCREMENT,
    isbn             VARCHAR(32)  NOT NULL UNIQUE,
    title            VARCHAR(255) NOT NULL,
    author           VARCHAR(128) NOT NULL,
    category_id      INT          NOT NULL,
    publisher        VARCHAR(128),
    publish_year     INT,
    summary          TEXT         NOT NULL,
    total_copies     INT          NOT NULL DEFAULT 1,
    available_copies INT          NOT NULL DEFAULT 1,
    is_public        TINYINT      NOT NULL DEFAULT 1,
    status           VARCHAR(16)  NOT NULL DEFAULT 'on_shelf',
    created_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_book_category FOREIGN KEY (category_id) REFERENCES category (id),
    CONSTRAINT chk_book_total CHECK (total_copies >= 0),
    CONSTRAINT chk_book_avail CHECK (available_copies >= 0),
    CONSTRAINT chk_book_stock CHECK (available_copies <= total_copies),
    CONSTRAINT chk_book_status CHECK (status IN ('on_shelf', 'lost', 'damaged'))
);

CREATE INDEX idx_book_title ON book (title);
CREATE INDEX idx_book_author ON book (author);
CREATE INDEX idx_book_category ON book (category_id);

CREATE TABLE IF NOT EXISTS borrow_record (
    id          INT PRIMARY KEY AUTO_INCREMENT,
    book_id     INT      NOT NULL,
    reader_id   INT      NOT NULL,
    borrow_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    due_at      DATETIME NOT NULL,
    return_at   DATETIME NULL,
    renew_count INT      NOT NULL DEFAULT 0,
    status      VARCHAR(16) NOT NULL DEFAULT 'borrowed',
    CONSTRAINT fk_borrow_book FOREIGN KEY (book_id) REFERENCES book (id),
    CONSTRAINT fk_borrow_reader FOREIGN KEY (reader_id) REFERENCES reader (id),
    CONSTRAINT chk_borrow_renew CHECK (renew_count >= 0),
    CONSTRAINT chk_borrow_status CHECK (status IN ('borrowed', 'returned', 'lost'))
);

CREATE INDEX idx_borrow_reader ON borrow_record (reader_id, status);
CREATE INDEX idx_borrow_book ON borrow_record (book_id, status);
CREATE INDEX idx_borrow_due ON borrow_record (due_at);

-- 向量同步状态表：记录每本书的检索数据是否已与业务表一致
CREATE TABLE IF NOT EXISTS vec_sync (
    book_id   INT PRIMARY KEY,
    status    VARCHAR(16) NOT NULL DEFAULT 'pending',
    message   VARCHAR(255),
    synced_at DATETIME NULL,
    CONSTRAINT fk_vecsync_book FOREIGN KEY (book_id) REFERENCES book (id) ON DELETE CASCADE,
    CONSTRAINT chk_vecsync_status CHECK (status IN ('ok', 'pending', 'failed'))
);
