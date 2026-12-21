"""
数据库管理模块
负责SQLite数据库的连接、表创建和数据操作
"""

import sqlite3
import os
import json
from contextlib import contextmanager
from typing import List, Dict, Any, Tuple, Optional


# 数据库路径配置
DB_PATH = os.path.join(os.path.dirname(__file__), "ths_monitor.db")


# 表创建SQL语句
CREATE_CONFIGS_TABLE = """
CREATE TABLE IF NOT EXISTS configs (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_USERS_TABLE = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_code TEXT UNIQUE NOT NULL,
    user_name TEXT,
    enabled INTEGER DEFAULT 1,
    monitor_frequency TEXT DEFAULT 'low',
    last_sent_post_id TEXT,
    last_seen_post_id TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_POSTS_TABLE = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL,
    user_code TEXT NOT NULL,
    user_name TEXT,
    post_data TEXT,
    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(post_id, user_code)
)
"""

CREATE_MIFENGS_USERS_TABLE = """
CREATE TABLE IF NOT EXISTS mifengs_users (
    user_id TEXT PRIMARY KEY,
    user_name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 120,
    last_seen_docid TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_MIFENGS_POSTS_TABLE = """
CREATE TABLE IF NOT EXISTS mifengs_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    docid TEXT NOT NULL,
    user_id TEXT NOT NULL,
    user_name TEXT,
    post_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(docid, user_id)
)
"""

CREATE_WECHAT_ACCOUNTS_TABLE = """
CREATE TABLE IF NOT EXISTS wechat_accounts (
    fakeid TEXT PRIMARY KEY,
    account_name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 300,
    last_seen_aid TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_WECHAT_ARTICLES_TABLE = """
CREATE TABLE IF NOT EXISTS wechat_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    aid TEXT NOT NULL,
    fakeid TEXT NOT NULL,
    account_name TEXT,
    article_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(aid, fakeid)
)
"""

CREATE_MANGEYUN_WECHAT_ACCOUNTS_TABLE = """
CREATE TABLE IF NOT EXISTS mangeyun_wechat_accounts (
    subscription_id TEXT PRIMARY KEY,
    biz TEXT NOT NULL,
    account_name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 300,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_MANGEYUN_WECHAT_EVENTS_TABLE = """
CREATE TABLE IF NOT EXISTS mangeyun_wechat_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subscription_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'pending',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(subscription_id, event_id)
)
"""

CREATE_XHS_ACCOUNTS_TABLE = """
CREATE TABLE IF NOT EXISTS xhs_accounts (
    user_id TEXT PRIMARY KEY,
    red_id TEXT,
    account_name TEXT NOT NULL,
    profile_url TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 300,
    baseline_ready INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_XHS_NOTES_TABLE = """
CREATE TABLE IF NOT EXISTS xhs_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    note_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(note_id, user_id)
)
"""

CREATE_XHS_COMMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS xhs_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comment_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    note_id TEXT NOT NULL,
    comment_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(comment_id, user_id)
)
"""

CREATE_WEIBO_ACCOUNTS_TABLE = """
CREATE TABLE IF NOT EXISTS weibo_accounts (
    uid TEXT PRIMARY KEY,
    account_name TEXT NOT NULL,
    profile_url TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 300,
    baseline_ready INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_WEIBO_POSTS_TABLE = """
CREATE TABLE IF NOT EXISTS weibo_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    post_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(post_id, uid)
)
"""

CREATE_DOUYIN_ACCOUNTS_TABLE = """
CREATE TABLE IF NOT EXISTS douyin_accounts (
    sec_uid TEXT PRIMARY KEY,
    account_name TEXT NOT NULL,
    profile_url TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 300,
    baseline_ready INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_DOUYIN_VIDEOS_TABLE = """
CREATE TABLE IF NOT EXISTS douyin_videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    aweme_id TEXT NOT NULL,
    sec_uid TEXT NOT NULL,
    video_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    transcript TEXT,
    transcript_source TEXT,
    summary_data TEXT,
    analysis_state TEXT,
    analysis_error TEXT,
    analysis_updated_at TIMESTAMP,
    UNIQUE(aweme_id, sec_uid)
)
"""

CREATE_TAOGUBA_ACCOUNTS_TABLE = """
CREATE TABLE IF NOT EXISTS taoguba_accounts (
    blog_id TEXT PRIMARY KEY,
    account_name TEXT NOT NULL,
    profile_url TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    interval_seconds INTEGER DEFAULT 30,
    baseline_ready INTEGER DEFAULT 0,
    comments_baseline_ready INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

CREATE_TAOGUBA_POSTS_TABLE = """
CREATE TABLE IF NOT EXISTS taoguba_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL,
    blog_id TEXT NOT NULL,
    post_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(post_id, blog_id)
)
"""

CREATE_TAOGUBA_REPLIES_TABLE = """
CREATE TABLE IF NOT EXISTS taoguba_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reply_id TEXT NOT NULL,
    blog_id TEXT NOT NULL,
    post_id TEXT NOT NULL,
    reply_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(reply_id, blog_id)
)
"""

CREATE_TAOGUBA_COMMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS taoguba_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comment_id TEXT NOT NULL,
    blog_id TEXT NOT NULL,
    post_id TEXT NOT NULL,
    comment_data TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'sent',
    claimed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at TIMESTAMP,
    UNIQUE(comment_id, blog_id)
)
"""

CREATE_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_posts_user_code ON posts(user_code)",
    "CREATE INDEX IF NOT EXISTS idx_posts_sent_at ON posts(sent_at)",
    "CREATE INDEX IF NOT EXISTS idx_users_enabled ON users(enabled)",
    "CREATE INDEX IF NOT EXISTS idx_users_monitor_frequency ON users(monitor_frequency)",
    "CREATE INDEX IF NOT EXISTS idx_mifengs_users_enabled ON mifengs_users(enabled)",
    "CREATE INDEX IF NOT EXISTS idx_mifengs_posts_user_id ON mifengs_posts(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_wechat_accounts_enabled ON wechat_accounts(enabled)",
    "CREATE INDEX IF NOT EXISTS idx_wechat_articles_fakeid ON wechat_articles(fakeid)"
    ,"CREATE INDEX IF NOT EXISTS idx_mangeyun_wechat_accounts_enabled ON mangeyun_wechat_accounts(enabled)"
    ,"CREATE INDEX IF NOT EXISTS idx_mangeyun_wechat_events_subscription ON mangeyun_wechat_events(subscription_id)"
    ,"CREATE INDEX IF NOT EXISTS idx_xhs_accounts_enabled ON xhs_accounts(enabled)"
    ,"CREATE INDEX IF NOT EXISTS idx_xhs_notes_user_id ON xhs_notes(user_id)"
    ,"CREATE INDEX IF NOT EXISTS idx_xhs_comments_user_id ON xhs_comments(user_id)"
    ,"CREATE INDEX IF NOT EXISTS idx_weibo_accounts_enabled ON weibo_accounts(enabled)"
    ,"CREATE INDEX IF NOT EXISTS idx_weibo_posts_uid ON weibo_posts(uid)"
    ,"CREATE INDEX IF NOT EXISTS idx_douyin_accounts_enabled ON douyin_accounts(enabled)"
    ,"CREATE INDEX IF NOT EXISTS idx_douyin_videos_sec_uid ON douyin_videos(sec_uid)"
    ,"CREATE INDEX IF NOT EXISTS idx_douyin_videos_analysis_state ON douyin_videos(analysis_state)"
    ,"CREATE INDEX IF NOT EXISTS idx_taoguba_accounts_enabled ON taoguba_accounts(enabled)"
    ,"CREATE INDEX IF NOT EXISTS idx_taoguba_posts_blog_id ON taoguba_posts(blog_id)"
    ,"CREATE INDEX IF NOT EXISTS idx_taoguba_replies_blog_id ON taoguba_replies(blog_id)"
    ,"CREATE INDEX IF NOT EXISTS idx_taoguba_comments_blog_id ON taoguba_comments(blog_id)"
]


class DatabaseManager:
    """数据库管理器，负责数据库连接和基础操作"""

    def __init__(self, db_path: str = DB_PATH):
        """
        初始化数据库管理器

        Args:
            db_path: 数据库文件路径，默认使用DB_PATH
        """
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        """初始化数据库，创建所有表和索引"""
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                # 创建配置表
                cursor.execute(CREATE_CONFIGS_TABLE)
                # 创建用户表
                cursor.execute(CREATE_USERS_TABLE)
                # 创建帖子表
                cursor.execute(CREATE_POSTS_TABLE)
                cursor.execute(CREATE_MIFENGS_USERS_TABLE)
                cursor.execute(CREATE_MIFENGS_POSTS_TABLE)
                cursor.execute(CREATE_WECHAT_ACCOUNTS_TABLE)
                cursor.execute(CREATE_WECHAT_ARTICLES_TABLE)
                cursor.execute(CREATE_MANGEYUN_WECHAT_ACCOUNTS_TABLE)
                cursor.execute(CREATE_MANGEYUN_WECHAT_EVENTS_TABLE)
                cursor.execute(CREATE_XHS_ACCOUNTS_TABLE)
                cursor.execute(CREATE_XHS_NOTES_TABLE)
                cursor.execute(CREATE_XHS_COMMENTS_TABLE)
                cursor.execute(CREATE_WEIBO_ACCOUNTS_TABLE)
                cursor.execute(CREATE_WEIBO_POSTS_TABLE)
                cursor.execute(CREATE_DOUYIN_ACCOUNTS_TABLE)
                cursor.execute(CREATE_DOUYIN_VIDEOS_TABLE)
                cursor.execute(CREATE_TAOGUBA_ACCOUNTS_TABLE)
                cursor.execute(CREATE_TAOGUBA_POSTS_TABLE)
                cursor.execute(CREATE_TAOGUBA_REPLIES_TABLE)
                cursor.execute(CREATE_TAOGUBA_COMMENTS_TABLE)
                self._ensure_user_schema(cursor)
                self._ensure_mifengs_schema(cursor)
                self._ensure_mangeyun_wechat_schema(cursor)
                self._ensure_taoguba_schema(cursor)
                # 创建索引
                for index_sql in CREATE_INDEXES:
                    cursor.execute(index_sql)
                conn.commit()
        except sqlite3.Error as e:
            print(f"数据库初始化错误: {e}")
            raise

    def _ensure_user_schema(self, cursor) -> None:
        """补齐旧数据库缺失的用户表字段。"""
        cursor.execute("PRAGMA table_info(users)")
        columns = {row[1] for row in cursor.fetchall()}
        if "monitor_frequency" not in columns:
            cursor.execute("ALTER TABLE users ADD COLUMN monitor_frequency TEXT DEFAULT 'low'")

    def _ensure_mifengs_schema(self, cursor) -> None:
        cursor.execute("PRAGMA table_info(mifengs_posts)")
        columns = {row[1] for row in cursor.fetchall()}
        if "delivery_state" not in columns:
            cursor.execute("ALTER TABLE mifengs_posts ADD COLUMN delivery_state TEXT NOT NULL DEFAULT 'sent'")

    def _ensure_mangeyun_wechat_schema(self, cursor) -> None:
        cursor.execute("PRAGMA table_info(mangeyun_wechat_events)")
        columns = {row[1] for row in cursor.fetchall()}
        if "claimed_at" not in columns:
            cursor.execute("ALTER TABLE mangeyun_wechat_events ADD COLUMN claimed_at TIMESTAMP")
            cursor.execute("UPDATE mangeyun_wechat_events SET claimed_at = CURRENT_TIMESTAMP WHERE claimed_at IS NULL AND delivery_state = 'pending'")

    def _ensure_taoguba_schema(self, cursor) -> None:
        cursor.execute("PRAGMA table_info(taoguba_accounts)")
        columns = {row[1] for row in cursor.fetchall()}
        if "comments_baseline_ready" not in columns:
            cursor.execute("ALTER TABLE taoguba_accounts ADD COLUMN comments_baseline_ready INTEGER DEFAULT 0")

    @contextmanager
    def get_connection(self):
        """
        获取数据库连接的上下文管理器

        Yields:
            sqlite3.Connection: 数据库连接对象
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def execute_query(self, query: str, params: Tuple = ()) -> List[Dict[str, Any]]:
        """
        执行SELECT查询

        Args:
            query: SQL查询语句
            params: 查询参数

        Returns:
            查询结果列表，每个元素为一个字典
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    def execute_update(self, query: str, params: Tuple = ()) -> int:
        """
        执行INSERT/UPDATE/DELETE操作

        Args:
            query: SQL语句
            params: 查询参数

        Returns:
            影响的行数
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            conn.commit()
            return cursor.rowcount

    # ==================== 配置管理方法 ====================

    def get_config(self, key: str, default: str = "") -> str:
        """获取配置值"""
        if not key or not key.strip():
            return default
        rows = self.execute_query("SELECT value FROM configs WHERE key = ?", (key,))
        return rows[0]['value'] if rows else default

    def set_config(self, key: str, value: str) -> bool:
        """设置配置值"""
        if not key or not key.strip():
            print("❌ 配置键不能为空")
            return False
        try:
            self.execute_update(
                "INSERT OR REPLACE INTO configs (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
                (key, value)
            )
            return True
        except sqlite3.Error as e:
            print(f"❌ 设置配置失败: {e}")
            return False

    def get_all_configs(self) -> Dict[str, str]:
        """获取所有配置（用于缓存预热）"""
        rows = self.execute_query("SELECT key, value FROM configs")
        return {row['key']: row['value'] for row in rows}

    def delete_config(self, key: str) -> bool:
        """删除配置"""
        if not key or not key.strip():
            return False
        return self.execute_update("DELETE FROM configs WHERE key = ?", (key,)) > 0

    # ==================== 用户管理方法 ====================

    def add_user(self, user_code: str, user_name: str, enabled: int = 1, monitor_frequency: str = "low") -> bool:
        """添加用户"""
        if not user_code or not user_code.strip():
            print("❌ 用户代码不能为空")
            return False
        if not user_name or not user_name.strip():
            print("❌ 用户名不能为空")
            return False
        if monitor_frequency not in ("high", "low"):
            print("❌ 监控频率只能是 high 或 low")
            return False
        try:
            rowcount = self.execute_update(
                "INSERT OR IGNORE INTO users (user_code, user_name, enabled, monitor_frequency) VALUES (?, ?, ?, ?)",
                (user_code, user_name, enabled, monitor_frequency)
            )
            if rowcount == 0:
                print(f"⚠️  用户 {user_code} 已存在")
                return True  # Return True even if ignored (user exists)
            return True
        except sqlite3.Error as e:
            print(f"❌ 添加用户失败: {e}")
            return False

    def get_all_users(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        """获取所有用户"""
        if enabled_only:
            return self.execute_query("SELECT * FROM users WHERE enabled = 1 ORDER BY id")
        return self.execute_query("SELECT * FROM users ORDER BY id")

    def get_user(self, user_code: str) -> Optional[Dict[str, Any]]:
        """获取单个用户"""
        if not user_code or not user_code.strip():
            return None
        rows = self.execute_query("SELECT * FROM users WHERE user_code = ?", (user_code,))
        return rows[0] if rows else None

    def update_user_state(self, user_code: str, last_sent_id: str = None, last_seen_id: str = None) -> bool:
        """更新用户状态"""
        if not user_code or not user_code.strip():
            return False
        updates = []
        params = []

        if last_sent_id is not None:
            updates.append("last_sent_post_id = ?")
            params.append(last_sent_id)

        if last_seen_id is not None:
            updates.append("last_seen_post_id = ?")
            params.append(last_seen_id)

        if not updates:
            return False

        updates.append("updated_at = CURRENT_TIMESTAMP")
        params.append(user_code)

        try:
            query = f"UPDATE users SET {', '.join(updates)} WHERE user_code = ?"
            self.execute_update(query, tuple(params))
            return True
        except sqlite3.Error as e:
            print(f"❌ 更新用户状态失败: {e}")
            return False

    def set_user_enabled(self, user_code: str, enabled: int) -> bool:
        """启用/禁用用户"""
        if not user_code or not user_code.strip():
            return False
        return self.execute_update(
            "UPDATE users SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE user_code = ?",
            (enabled, user_code)
        ) > 0

    def update_user_name(self, user_code: str, user_name: str) -> bool:
        """更新用户名"""
        if not user_code or not user_code.strip():
            return False
        if not user_name or not user_name.strip():
            print("❌ 用户名不能为空")
            return False
        return self.execute_update(
            "UPDATE users SET user_name = ?, updated_at = CURRENT_TIMESTAMP WHERE user_code = ?",
            (user_name, user_code)
        ) > 0

    def set_user_frequency(self, user_code: str, monitor_frequency: str) -> bool:
        """设置用户监控频率。"""
        if not user_code or not user_code.strip():
            return False
        if monitor_frequency not in ("high", "low"):
            print("❌ 监控频率只能是 high 或 low")
            return False
        return self.execute_update(
            "UPDATE users SET monitor_frequency = ?, updated_at = CURRENT_TIMESTAMP WHERE user_code = ?",
            (monitor_frequency, user_code)
        ) > 0

    # ==================== 推送记录方法 ====================

    def record_sent_post(self, post_id: str, user_code: str, user_name: str, post_data: str = None) -> bool:
        """记录已推送的帖子"""
        if not post_id or not post_id.strip() or not user_code or not user_code.strip():
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO posts (post_id, user_code, user_name, post_data) VALUES (?, ?, ?, ?)",
                (post_id, user_code, user_name, post_data)
            )
            return True
        except sqlite3.Error as e:
            print(f"❌ 记录推送失败: {e}")
            return False

    def get_sent_post_ids(self, user_code: str, limit: int = 100) -> List[str]:
        """获取用户已推送的帖子ID列表"""
        if not user_code or not user_code.strip():
            return []
        rows = self.execute_query(
            "SELECT post_id FROM posts WHERE user_code = ? ORDER BY sent_at DESC LIMIT ?",
            (user_code, limit)
        )
        return [row['post_id'] for row in rows]

    def was_post_sent(self, post_id: str, user_code: str) -> bool:
        """检查帖子是否已推送"""
        if not post_id or not post_id.strip() or not user_code or not user_code.strip():
            return False
        rows = self.execute_query(
            "SELECT 1 FROM posts WHERE post_id = ? AND user_code = ? LIMIT 1",
            (post_id, user_code)
        )
        return len(rows) > 0

    def cleanup_old_posts(self, days: int = 30) -> int:
        """清理旧的推送记录"""
        try:
            return self.execute_update(
                "DELETE FROM posts WHERE sent_at < datetime('now', '-' || ? || ' days')",
                (days,)
            )
        except sqlite3.Error as e:
            print(f"❌ 清理旧记录失败: {e}")
            return 0

    # ==================== 网易小蜜蜂监控方法 ====================

    def add_mifengs_user(self, user_id: str, user_name: str, interval_seconds: int = 120) -> bool:
        if not user_id or not user_id.strip() or not user_name or not user_name.strip():
            return False
        if interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO mifengs_users (user_id, user_name, interval_seconds) VALUES (?, ?, ?)",
                (user_id, user_name, interval_seconds),
            )
            return True
        except sqlite3.Error as e:
            print(f"❌ 添加网易小蜜蜂用户失败: {e}")
            return False

    def get_mifengs_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        if not user_id or not user_id.strip():
            return None
        rows = self.execute_query("SELECT * FROM mifengs_users WHERE user_id = ?", (user_id,))
        return rows[0] if rows else None

    def get_mifengs_users(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        if enabled_only:
            return self.execute_query("SELECT * FROM mifengs_users WHERE enabled = 1 ORDER BY created_at")
        return self.execute_query("SELECT * FROM mifengs_users ORDER BY created_at")

    def set_mifengs_user_interval(self, user_id: str, interval_seconds: int) -> bool:
        if not user_id or not user_id.strip() or interval_seconds <= 0:
            return False
        return self.execute_update(
            "UPDATE mifengs_users SET interval_seconds = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (interval_seconds, user_id),
        ) > 0

    def update_mifengs_user_state(self, user_id: str, last_seen_docid: str) -> bool:
        if not user_id or not user_id.strip() or not last_seen_docid or not last_seen_docid.strip():
            return False
        return self.execute_update(
            "UPDATE mifengs_users SET last_seen_docid = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (last_seen_docid, user_id),
        ) > 0

    def record_mifengs_post(self, docid: str, user_id: str, user_name: str, post_data: str) -> bool:
        if not docid or not docid.strip() or not user_id or not user_id.strip():
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO mifengs_posts (docid, user_id, user_name, post_data, delivery_state) VALUES (?, ?, ?, ?, 'sent')",
                (docid, user_id, user_name, post_data),
            )
            return True
        except sqlite3.Error as e:
            print(f"❌ 记录网易小蜜蜂帖子失败: {e}")
            return False

    def claim_mifengs_post(self, docid: str, user_id: str, user_name: str, post_data: str) -> bool:
        if not docid or not docid.strip() or not user_id or not user_id.strip():
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO mifengs_posts (docid, user_id, user_name, post_data, delivery_state) VALUES (?, ?, ?, ?, 'pending')",
                (docid, user_id, user_name, post_data),
            ) == 1
        except sqlite3.Error as e:
            print(f"❌ 占用网易小蜜蜂帖子失败: {e}")
            return False

    def mark_mifengs_post_sent(self, docid: str, user_id: str) -> bool:
        if not docid or not docid.strip() or not user_id or not user_id.strip():
            return False
        return self.execute_update(
            "UPDATE mifengs_posts SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE docid = ? AND user_id = ? AND delivery_state = 'pending'",
            (docid, user_id),
        ) == 1

    def release_mifengs_post_claim(self, docid: str, user_id: str) -> bool:
        if not docid or not docid.strip() or not user_id or not user_id.strip():
            return False
        return self.execute_update(
            "DELETE FROM mifengs_posts WHERE docid = ? AND user_id = ? AND delivery_state = 'pending'",
            (docid, user_id),
        ) == 1

    def was_mifengs_post_sent(self, docid: str, user_id: str) -> bool:
        if not docid or not docid.strip() or not user_id or not user_id.strip():
            return False
        rows = self.execute_query(
            "SELECT 1 FROM mifengs_posts WHERE docid = ? AND user_id = ? AND delivery_state = 'sent' LIMIT 1",
            (docid, user_id),
        )
        return bool(rows)

    # ==================== 微信公众号监控方法 ====================

    def add_wechat_account(self, fakeid: str, account_name: str, interval_seconds: int = 300) -> bool:
        if not fakeid or not fakeid.strip() or not account_name or not account_name.strip() or interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO wechat_accounts (fakeid, account_name, interval_seconds) VALUES (?, ?, ?)",
                (fakeid, account_name, interval_seconds),
            )
            return True
        except sqlite3.Error as error:
            print(f"❌ 添加公众号失败: {error}")
            return False

    def get_wechat_account(self, fakeid: str) -> Optional[Dict[str, Any]]:
        if not fakeid or not fakeid.strip():
            return None
        rows = self.execute_query("SELECT * FROM wechat_accounts WHERE fakeid = ?", (fakeid,))
        return rows[0] if rows else None

    def get_wechat_accounts(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        query = "SELECT * FROM wechat_accounts"
        if enabled_only:
            query += " WHERE enabled = 1"
        return self.execute_query(f"{query} ORDER BY created_at")

    def set_wechat_account_enabled(self, fakeid: str, enabled: int) -> bool:
        if not fakeid or not fakeid.strip():
            return False
        return self.execute_update(
            "UPDATE wechat_accounts SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE fakeid = ?",
            (enabled, fakeid),
        ) == 1

    def set_wechat_account_interval(self, fakeid: str, interval_seconds: int) -> bool:
        if not fakeid or not fakeid.strip() or interval_seconds <= 0:
            return False
        return self.execute_update(
            "UPDATE wechat_accounts SET interval_seconds = ?, updated_at = CURRENT_TIMESTAMP WHERE fakeid = ?",
            (interval_seconds, fakeid),
        ) == 1

    def update_wechat_account_state(self, fakeid: str, last_seen_aid: str) -> bool:
        if not fakeid or not fakeid.strip() or not last_seen_aid or not last_seen_aid.strip():
            return False
        return self.execute_update(
            "UPDATE wechat_accounts SET last_seen_aid = ?, updated_at = CURRENT_TIMESTAMP WHERE fakeid = ?",
            (last_seen_aid, fakeid),
        ) == 1

    def record_wechat_article_baseline(self, fakeid: str, aid: str, account_name: str, article_data: str) -> bool:
        if not fakeid or not aid:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO wechat_articles (aid, fakeid, account_name, article_data, delivery_state) VALUES (?, ?, ?, ?, 'baseline')",
                (aid, fakeid, account_name, article_data),
            )
            return True
        except sqlite3.Error as error:
            print(f"❌ 记录公众号基线文章失败: {error}")
            return False

    def claim_wechat_article(self, fakeid: str, aid: str, account_name: str, article_data: str) -> bool:
        if not fakeid or not aid:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO wechat_articles (aid, fakeid, account_name, article_data, delivery_state) VALUES (?, ?, ?, ?, 'pending')",
                (aid, fakeid, account_name, article_data),
            ) == 1
        except sqlite3.Error as error:
            print(f"❌ 占用公众号文章失败: {error}")
            return False

    def mark_wechat_article_sent(self, fakeid: str, aid: str) -> bool:
        if not fakeid or not aid:
            return False
        return self.execute_update(
            "UPDATE wechat_articles SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE fakeid = ? AND aid = ? AND delivery_state = 'pending'",
            (fakeid, aid),
        ) == 1

    def release_wechat_article_claim(self, fakeid: str, aid: str) -> bool:
        if not fakeid or not aid:
            return False
        return self.execute_update(
            "DELETE FROM wechat_articles WHERE fakeid = ? AND aid = ? AND delivery_state = 'pending'",
            (fakeid, aid),
        ) == 1

    def was_wechat_article_recorded(self, fakeid: str, aid: str) -> bool:
        if not fakeid or not aid:
            return False
        return bool(self.execute_query(
            "SELECT 1 FROM wechat_articles WHERE fakeid = ? AND aid = ? LIMIT 1",
            (fakeid, aid),
        ))

    def was_wechat_article_sent(self, fakeid: str, aid: str) -> bool:
        if not fakeid or not aid:
            return False
        return bool(self.execute_query(
            "SELECT 1 FROM wechat_articles WHERE fakeid = ? AND aid = ? AND delivery_state = 'sent' LIMIT 1",
            (fakeid, aid),
        ))

    # ==================== 曼格云微信公众号订阅监控方法 ====================

    def add_mangeyun_wechat_account(self, subscription_id: str, biz: str, account_name: str, interval_seconds: int = 300) -> bool:
        subscription_id = (subscription_id or "").strip()
        biz = (biz or "").strip()
        account_name = (account_name or "").strip()
        if not subscription_id or not biz or not account_name or interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO mangeyun_wechat_accounts (subscription_id, biz, account_name, interval_seconds) VALUES (?, ?, ?, ?)",
                (subscription_id, biz, account_name, interval_seconds),
            )
            return True
        except sqlite3.Error:
            return False

    def get_mangeyun_wechat_account(self, subscription_id: str) -> Optional[Dict[str, Any]]:
        rows = self.execute_query("SELECT * FROM mangeyun_wechat_accounts WHERE subscription_id = ?", (subscription_id,))
        return rows[0] if rows else None

    def get_mangeyun_wechat_accounts(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        query = "SELECT * FROM mangeyun_wechat_accounts"
        if enabled_only:
            query += " WHERE enabled = 1"
        return self.execute_query(query + " ORDER BY created_at")

    def claim_mangeyun_wechat_event(self, subscription_id: str, event_id: str, event_data: str) -> bool:
        if not subscription_id or not event_id:
            return False
        if self.execute_update(
            "INSERT OR IGNORE INTO mangeyun_wechat_events (subscription_id, event_id, event_data, delivery_state, claimed_at) VALUES (?, ?, ?, 'pending', CURRENT_TIMESTAMP)",
            (subscription_id, event_id, event_data),
        ) == 1:
            return True
        return self.execute_update(
            "UPDATE mangeyun_wechat_events SET event_data = ?, claimed_at = CURRENT_TIMESTAMP WHERE subscription_id = ? AND event_id = ? AND delivery_state = 'pending' AND claimed_at < datetime('now', '-10 minutes')",
            (event_data, subscription_id, event_id),
        ) == 1

    def mark_mangeyun_wechat_event_sent(self, subscription_id: str, event_id: str) -> bool:
        return self.execute_update(
            "UPDATE mangeyun_wechat_events SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE subscription_id = ? AND event_id = ? AND delivery_state = 'pending'",
            (subscription_id, event_id),
        ) == 1

    def release_mangeyun_wechat_event(self, subscription_id: str, event_id: str) -> bool:
        return self.execute_update(
            "DELETE FROM mangeyun_wechat_events WHERE subscription_id = ? AND event_id = ? AND delivery_state = 'pending'",
            (subscription_id, event_id),
        ) == 1

    def was_mangeyun_wechat_event_recorded(self, subscription_id: str, event_id: str) -> bool:
        return bool(self.execute_query(
            "SELECT 1 FROM mangeyun_wechat_events WHERE subscription_id = ? AND event_id = ? LIMIT 1",
            (subscription_id, event_id),
        ))

    def was_mangeyun_wechat_event_sent(self, subscription_id: str, event_id: str) -> bool:
        return bool(self.execute_query(
            "SELECT 1 FROM mangeyun_wechat_events WHERE subscription_id = ? AND event_id = ? AND delivery_state = 'sent' LIMIT 1",
            (subscription_id, event_id),
        ))

    # ==================== 小红书 Chrome 采集监控方法 ====================

    def add_xhs_account(self, user_id: str, red_id: str, account_name: str, profile_url: str, interval_seconds: int = 300) -> bool:
        if not user_id or not account_name or not profile_url or interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO xhs_accounts (user_id, red_id, account_name, profile_url, interval_seconds) VALUES (?, ?, ?, ?, ?)",
                (user_id, red_id, account_name, profile_url, interval_seconds),
            )
            return True
        except sqlite3.Error:
            return False

    def get_xhs_account(self, user_id: str) -> Optional[Dict[str, Any]]:
        rows = self.execute_query("SELECT * FROM xhs_accounts WHERE user_id = ?", (user_id,))
        return rows[0] if rows else None

    def get_xhs_accounts(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        query = "SELECT * FROM xhs_accounts"
        if enabled_only:
            query += " WHERE enabled = 1"
        return self.execute_query(query + " ORDER BY created_at")

    def set_xhs_account_enabled(self, user_id: str, enabled: int) -> bool:
        return self.execute_update(
            "UPDATE xhs_accounts SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (enabled, user_id),
        ) == 1

    def set_xhs_account_interval(self, user_id: str, interval_seconds: int) -> bool:
        if interval_seconds <= 0:
            return False
        return self.execute_update(
            "UPDATE xhs_accounts SET interval_seconds = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (interval_seconds, user_id),
        ) == 1

    def mark_xhs_baseline_ready(self, user_id: str) -> bool:
        return self.execute_update(
            "UPDATE xhs_accounts SET baseline_ready = 1, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
            (user_id,),
        ) == 1

    def record_xhs_note_baseline(self, note_id: str, user_id: str, note_data: str) -> bool:
        return self._record_xhs_item("xhs_notes", "note_id", note_id, user_id, note_data, "baseline")

    def claim_xhs_note(self, note_id: str, user_id: str, note_data: str) -> bool:
        if self._record_xhs_item("xhs_notes", "note_id", note_id, user_id, note_data, "pending"):
            return True
        return self._claim_xhs_missing_timestamp_baseline(
            "xhs_notes", "note_id", "note_data", "published_at", note_id, user_id, note_data,
        )

    def mark_xhs_note_sent(self, note_id: str, user_id: str) -> bool:
        return self._mark_xhs_item_sent("xhs_notes", "note_id", note_id, user_id)

    def release_xhs_note_claim(self, note_id: str, user_id: str) -> bool:
        return self._release_xhs_item_claim("xhs_notes", "note_id", note_id, user_id)

    def was_xhs_note_recorded(self, note_id: str, user_id: str) -> bool:
        return self._was_xhs_item_recorded("xhs_notes", "note_id", note_id, user_id)

    def enrich_xhs_note_data(self, note_id: str, user_id: str, note_data: str) -> bool:
        """仅在详情补出了正文时，更新已记录的小红书笔记快照。"""
        try:
            incoming = json.loads(note_data or "{}")
        except (TypeError, ValueError):
            return False
        incoming_desc = str(incoming.get("desc") or "").strip()
        if not incoming_desc:
            return False
        rows = self.execute_query(
            "SELECT note_data FROM xhs_notes WHERE note_id = ? AND user_id = ?",
            (note_id, user_id),
        )
        if not rows:
            return False
        try:
            existing = json.loads(rows[0].get("note_data") or "{}")
        except (TypeError, ValueError):
            existing = {}
        if str(existing.get("desc") or "").strip():
            return False
        return self.execute_update(
            "UPDATE xhs_notes SET note_data = ? WHERE note_id = ? AND user_id = ?",
            (note_data, note_id, user_id),
        ) == 1

    def record_xhs_comment_baseline(self, comment_id: str, user_id: str, note_id: str, comment_data: str) -> bool:
        return self._record_xhs_comment(comment_id, user_id, note_id, comment_data, "baseline")

    def claim_xhs_comment(self, comment_id: str, user_id: str, note_id: str, comment_data: str) -> bool:
        if self._record_xhs_comment(comment_id, user_id, note_id, comment_data, "pending"):
            return True
        return self._claim_xhs_missing_timestamp_baseline(
            "xhs_comments", "comment_id", "comment_data", "created_at", comment_id, user_id, comment_data,
        )

    def mark_xhs_comment_sent(self, comment_id: str, user_id: str) -> bool:
        return self._mark_xhs_item_sent("xhs_comments", "comment_id", comment_id, user_id)

    def release_xhs_comment_claim(self, comment_id: str, user_id: str) -> bool:
        return self._release_xhs_item_claim("xhs_comments", "comment_id", comment_id, user_id)

    def was_xhs_comment_recorded(self, comment_id: str, user_id: str) -> bool:
        return self._was_xhs_item_recorded("xhs_comments", "comment_id", comment_id, user_id)

    def _record_xhs_item(self, table: str, id_column: str, item_id: str, user_id: str, payload: str, state: str) -> bool:
        if not item_id or not user_id:
            return False
        try:
            return self.execute_update(
                f"INSERT OR IGNORE INTO {table} ({id_column}, user_id, note_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (item_id, user_id, payload, state),
            ) == 1
        except sqlite3.Error:
            return False

    def _record_xhs_comment(self, comment_id: str, user_id: str, note_id: str, payload: str, state: str) -> bool:
        if not comment_id or not user_id or not note_id:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO xhs_comments (comment_id, user_id, note_id, comment_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (comment_id, user_id, note_id, payload, state),
            ) == 1
        except sqlite3.Error:
            return False

    def _mark_xhs_item_sent(self, table: str, id_column: str, item_id: str, user_id: str) -> bool:
        return self.execute_update(
            f"UPDATE {table} SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE {id_column} = ? AND user_id = ? AND delivery_state = 'pending'",
            (item_id, user_id),
        ) == 1

    def _release_xhs_item_claim(self, table: str, id_column: str, item_id: str, user_id: str) -> bool:
        return self.execute_update(
            f"DELETE FROM {table} WHERE {id_column} = ? AND user_id = ? AND delivery_state = 'pending'",
            (item_id, user_id),
        ) == 1

    def _was_xhs_item_recorded(self, table: str, id_column: str, item_id: str, user_id: str) -> bool:
        return bool(self.execute_query(
            f"SELECT 1 FROM {table} WHERE {id_column} = ? AND user_id = ? LIMIT 1",
            (item_id, user_id),
        ))

    @staticmethod
    def _xhs_payload_timestamp(payload: Any, key: str) -> float:
        try:
            value = json.loads(payload or "{}")
        except (TypeError, ValueError):
            return 0.0
        if not isinstance(value, dict):
            return 0.0
        try:
            return float(value.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    def _claim_xhs_missing_timestamp_baseline(
        self, table: str, id_column: str, data_column: str, timestamp_key: str, item_id: str, user_id: str, payload: str,
    ) -> bool:
        """无时间戳被静默记为 baseline 的条目，在拿到真实时间后允许重新评估一次。"""
        if not item_id or not user_id or self._xhs_payload_timestamp(payload, timestamp_key) <= 0:
            return False
        rows = self.execute_query(
            f"SELECT {data_column} FROM {table} WHERE {id_column} = ? AND user_id = ? AND delivery_state = 'baseline'",
            (item_id, user_id),
        )
        if not rows or self._xhs_payload_timestamp(rows[0].get(data_column), timestamp_key) > 0:
            return False
        return self.execute_update(
            f"UPDATE {table} SET {data_column} = ?, delivery_state = 'pending', claimed_at = CURRENT_TIMESTAMP, sent_at = NULL "
            f"WHERE {id_column} = ? AND user_id = ? AND delivery_state = 'baseline'",
            (payload, item_id, user_id),
        ) == 1

    # ==================== 微博监控方法 ====================

    def add_weibo_account(self, uid: str, account_name: str, profile_url: str, interval_seconds: int = 300) -> bool:
        if not uid or not account_name or not profile_url or interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO weibo_accounts (uid, account_name, profile_url, interval_seconds) VALUES (?, ?, ?, ?)",
                (uid, account_name, profile_url, interval_seconds),
            )
            return True
        except sqlite3.Error:
            return False

    def get_weibo_account(self, uid: str) -> Optional[Dict[str, Any]]:
        rows = self.execute_query("SELECT * FROM weibo_accounts WHERE uid = ?", (uid,))
        return rows[0] if rows else None

    def get_weibo_accounts(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        query = "SELECT * FROM weibo_accounts"
        if enabled_only:
            query += " WHERE enabled = 1"
        return self.execute_query(query + " ORDER BY created_at")

    def mark_weibo_baseline_ready(self, uid: str) -> bool:
        return self.execute_update(
            "UPDATE weibo_accounts SET baseline_ready = 1, updated_at = CURRENT_TIMESTAMP WHERE uid = ?",
            (uid,),
        ) == 1

    def record_weibo_post_baseline(self, post_id: str, uid: str, post_data: str) -> bool:
        return self._record_weibo_post(post_id, uid, post_data, "baseline")

    def claim_weibo_post(self, post_id: str, uid: str, post_data: str) -> bool:
        return self._record_weibo_post(post_id, uid, post_data, "pending")

    def mark_weibo_post_sent(self, post_id: str, uid: str) -> bool:
        return self.execute_update(
            "UPDATE weibo_posts SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE post_id = ? AND uid = ? AND delivery_state = 'pending'",
            (post_id, uid),
        ) == 1

    def release_weibo_post_claim(self, post_id: str, uid: str) -> bool:
        return self.execute_update(
            "DELETE FROM weibo_posts WHERE post_id = ? AND uid = ? AND delivery_state = 'pending'",
            (post_id, uid),
        ) == 1

    def was_weibo_post_recorded(self, post_id: str, uid: str) -> bool:
        return bool(self.execute_query(
            "SELECT 1 FROM weibo_posts WHERE post_id = ? AND uid = ? LIMIT 1",
            (post_id, uid),
        ))

    def _record_weibo_post(self, post_id: str, uid: str, post_data: str, state: str) -> bool:
        if not post_id or not uid:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO weibo_posts (post_id, uid, post_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (post_id, uid, post_data, state),
            ) == 1
        except sqlite3.Error:
            return False

    # ==================== 抖音监控方法 ====================

    def add_douyin_account(self, sec_uid: str, account_name: str, profile_url: str, interval_seconds: int = 300) -> bool:
        if not sec_uid or not account_name or not profile_url or interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO douyin_accounts (sec_uid, account_name, profile_url, interval_seconds) VALUES (?, ?, ?, ?)",
                (sec_uid, account_name, profile_url, interval_seconds),
            )
            return True
        except sqlite3.Error:
            return False

    def get_douyin_account(self, sec_uid: str) -> Optional[Dict[str, Any]]:
        if not sec_uid:
            return None
        rows = self.execute_query("SELECT * FROM douyin_accounts WHERE sec_uid = ?", (sec_uid,))
        return rows[0] if rows else None

    def get_douyin_accounts(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        query = "SELECT * FROM douyin_accounts"
        if enabled_only:
            query += " WHERE enabled = 1"
        return self.execute_query(query + " ORDER BY created_at")

    def set_douyin_account_enabled(self, sec_uid: str, enabled: int) -> bool:
        return self.execute_update(
            "UPDATE douyin_accounts SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE sec_uid = ?",
            (enabled, sec_uid),
        ) == 1

    def set_douyin_account_interval(self, sec_uid: str, interval_seconds: int) -> bool:
        if interval_seconds <= 0:
            return False
        return self.execute_update(
            "UPDATE douyin_accounts SET interval_seconds = ?, updated_at = CURRENT_TIMESTAMP WHERE sec_uid = ?",
            (interval_seconds, sec_uid),
        ) == 1

    def mark_douyin_baseline_ready(self, sec_uid: str) -> bool:
        return self.execute_update(
            "UPDATE douyin_accounts SET baseline_ready = 1, updated_at = CURRENT_TIMESTAMP WHERE sec_uid = ?",
            (sec_uid,),
        ) == 1

    def record_douyin_video_baseline(self, aweme_id: str, sec_uid: str, video_data: str) -> bool:
        return self._record_douyin_video(aweme_id, sec_uid, video_data, "baseline")

    def claim_douyin_video(self, aweme_id: str, sec_uid: str, video_data: str) -> bool:
        return self._record_douyin_video(aweme_id, sec_uid, video_data, "pending")

    def mark_douyin_video_sent(self, aweme_id: str, sec_uid: str) -> bool:
        return self.execute_update(
            "UPDATE douyin_videos SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE aweme_id = ? AND sec_uid = ? AND delivery_state = 'pending'",
            (aweme_id, sec_uid),
        ) == 1

    def release_douyin_video_claim(self, aweme_id: str, sec_uid: str) -> bool:
        return self.execute_update(
            "DELETE FROM douyin_videos WHERE aweme_id = ? AND sec_uid = ? AND delivery_state = 'pending'",
            (aweme_id, sec_uid),
        ) == 1

    def was_douyin_video_recorded(self, aweme_id: str, sec_uid: str) -> bool:
        return bool(self.execute_query(
            "SELECT 1 FROM douyin_videos WHERE aweme_id = ? AND sec_uid = ? LIMIT 1",
            (aweme_id, sec_uid),
        ))

    def get_douyin_video(self, aweme_id: str, sec_uid: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if not aweme_id:
            return None
        if sec_uid:
            rows = self.execute_query("SELECT * FROM douyin_videos WHERE aweme_id = ? AND sec_uid = ?", (aweme_id, sec_uid))
        else:
            rows = self.execute_query("SELECT * FROM douyin_videos WHERE aweme_id = ? ORDER BY id DESC LIMIT 1", (aweme_id,))
        return rows[0] if rows else None

    def enqueue_douyin_analysis(self, aweme_id: str, sec_uid: str) -> bool:
        return self.execute_update(
            "UPDATE douyin_videos SET analysis_state = 'pending', analysis_updated_at = CURRENT_TIMESTAMP WHERE aweme_id = ? AND sec_uid = ? AND analysis_state IS NULL",
            (aweme_id, sec_uid),
        ) == 1

    def refresh_douyin_video_data(self, aweme_id: str, sec_uid: str, video_data: str) -> bool:
        if not aweme_id or not sec_uid or not video_data:
            return False
        return self.execute_update(
            "UPDATE douyin_videos SET video_data = ? WHERE aweme_id = ? AND sec_uid = ? "
            "AND analysis_state IN ('pending', 'processing', 'transcript_only', 'failed')",
            (video_data, aweme_id, sec_uid),
        ) == 1

    def claim_pending_douyin_analysis(self) -> Optional[Dict[str, Any]]:
        rows = self.execute_query(
            "SELECT * FROM douyin_videos WHERE analysis_state = 'pending' ORDER BY id LIMIT 1",
        )
        if not rows:
            return None
        row = rows[0]
        changed = self.execute_update(
            "UPDATE douyin_videos SET analysis_state = 'processing', analysis_updated_at = CURRENT_TIMESTAMP WHERE aweme_id = ? AND sec_uid = ? AND analysis_state = 'pending'",
            (row["aweme_id"], row["sec_uid"]),
        )
        return row if changed == 1 else None

    def list_douyin_analysis_candidates(self) -> List[Dict[str, Any]]:
        return self.execute_query(
            "SELECT * FROM douyin_videos WHERE analysis_state IN ('pending', 'processing', 'transcript_only', 'failed') ORDER BY id",
        )

    def finish_douyin_analysis(
        self,
        aweme_id: str,
        sec_uid: str,
        state: str,
        transcript: str = "",
        transcript_source: str = "",
        summary_data: str = "",
        error: str = "",
    ) -> bool:
        return self.execute_update(
            "UPDATE douyin_videos SET analysis_state = ?, transcript = ?, transcript_source = ?, summary_data = ?, analysis_error = ?, analysis_updated_at = CURRENT_TIMESTAMP WHERE aweme_id = ? AND sec_uid = ?",
            (state, transcript, transcript_source, summary_data, error, aweme_id, sec_uid),
        ) == 1

    def _record_douyin_video(self, aweme_id: str, sec_uid: str, video_data: str, state: str) -> bool:
        if not aweme_id or not sec_uid:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO douyin_videos (aweme_id, sec_uid, video_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (aweme_id, sec_uid, video_data, state),
            ) == 1
        except sqlite3.Error:
            return False

    # ==================== 淘股吧监控方法 ====================

    def add_taoguba_account(self, blog_id: str, account_name: str, profile_url: str, interval_seconds: int = 30) -> bool:
        if not blog_id or not account_name or not profile_url or interval_seconds <= 0:
            return False
        try:
            self.execute_update(
                "INSERT OR IGNORE INTO taoguba_accounts (blog_id, account_name, profile_url, interval_seconds) VALUES (?, ?, ?, ?)",
                (blog_id, account_name, profile_url, interval_seconds),
            )
            return True
        except sqlite3.Error:
            return False

    def get_taoguba_account(self, blog_id: str) -> Optional[Dict[str, Any]]:
        rows = self.execute_query("SELECT * FROM taoguba_accounts WHERE blog_id = ?", (blog_id,))
        return rows[0] if rows else None

    def get_taoguba_accounts(self, enabled_only: bool = True) -> List[Dict[str, Any]]:
        query = "SELECT * FROM taoguba_accounts"
        if enabled_only:
            query += " WHERE enabled = 1"
        return self.execute_query(query + " ORDER BY created_at")

    def mark_taoguba_baseline_ready(self, blog_id: str) -> bool:
        return self.execute_update(
            "UPDATE taoguba_accounts SET baseline_ready = 1, updated_at = CURRENT_TIMESTAMP WHERE blog_id = ?", (blog_id,),
        ) == 1

    def mark_taoguba_comments_baseline_ready(self, blog_id: str) -> bool:
        return self.execute_update(
            "UPDATE taoguba_accounts SET comments_baseline_ready = 1, updated_at = CURRENT_TIMESTAMP WHERE blog_id = ?", (blog_id,),
        ) == 1

    def record_taoguba_post_baseline(self, post_id: str, blog_id: str, post_data: str) -> bool:
        return self._record_taoguba_post(post_id, blog_id, post_data, "baseline")

    def claim_taoguba_post(self, post_id: str, blog_id: str, post_data: str) -> bool:
        return self._record_taoguba_post(post_id, blog_id, post_data, "pending")

    def mark_taoguba_post_sent(self, post_id: str, blog_id: str) -> bool:
        return self._mark_taoguba_item_sent("taoguba_posts", "post_id", post_id, blog_id)

    def release_taoguba_post_claim(self, post_id: str, blog_id: str) -> bool:
        return self._release_taoguba_item_claim("taoguba_posts", "post_id", post_id, blog_id)

    def was_taoguba_post_recorded(self, post_id: str, blog_id: str) -> bool:
        return self._was_taoguba_item_recorded("taoguba_posts", "post_id", post_id, blog_id)

    def get_taoguba_post_data(self, post_id: str, blog_id: str) -> Optional[Dict[str, Any]]:
        rows = self.execute_query("SELECT post_data FROM taoguba_posts WHERE post_id = ? AND blog_id = ?", (post_id, blog_id))
        if not rows:
            return None
        try:
            return json.loads(rows[0].get("post_data") or "{}")
        except (TypeError, ValueError):
            return None

    def update_taoguba_post_data(self, post_id: str, blog_id: str, post_data: str) -> bool:
        return self.execute_update(
            "UPDATE taoguba_posts SET post_data = ? WHERE post_id = ? AND blog_id = ?", (post_data, post_id, blog_id),
        ) == 1

    def record_taoguba_reply_baseline(self, reply_id: str, blog_id: str, post_id: str, reply_data: str) -> bool:
        return self._record_taoguba_reply(reply_id, blog_id, post_id, reply_data, "baseline")

    def claim_taoguba_reply(self, reply_id: str, blog_id: str, post_id: str, reply_data: str) -> bool:
        return self._record_taoguba_reply(reply_id, blog_id, post_id, reply_data, "pending")

    def mark_taoguba_reply_sent(self, reply_id: str, blog_id: str) -> bool:
        return self._mark_taoguba_item_sent("taoguba_replies", "reply_id", reply_id, blog_id)

    def release_taoguba_reply_claim(self, reply_id: str, blog_id: str) -> bool:
        return self._release_taoguba_item_claim("taoguba_replies", "reply_id", reply_id, blog_id)

    def was_taoguba_reply_recorded(self, reply_id: str, blog_id: str) -> bool:
        return self._was_taoguba_item_recorded("taoguba_replies", "reply_id", reply_id, blog_id)

    def record_taoguba_comment_baseline(self, comment_id: str, blog_id: str, post_id: str, comment_data: str) -> bool:
        return self._record_taoguba_comment(comment_id, blog_id, post_id, comment_data, "baseline")

    def claim_taoguba_comment(self, comment_id: str, blog_id: str, post_id: str, comment_data: str) -> bool:
        return self._record_taoguba_comment(comment_id, blog_id, post_id, comment_data, "pending")

    def mark_taoguba_comment_sent(self, comment_id: str, blog_id: str) -> bool:
        return self._mark_taoguba_item_sent("taoguba_comments", "comment_id", comment_id, blog_id)

    def release_taoguba_comment_claim(self, comment_id: str, blog_id: str) -> bool:
        return self._release_taoguba_item_claim("taoguba_comments", "comment_id", comment_id, blog_id)

    def was_taoguba_comment_recorded(self, comment_id: str, blog_id: str) -> bool:
        return self._was_taoguba_item_recorded("taoguba_comments", "comment_id", comment_id, blog_id)

    def _record_taoguba_post(self, post_id: str, blog_id: str, post_data: str, state: str) -> bool:
        if not post_id or not blog_id:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO taoguba_posts (post_id, blog_id, post_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (post_id, blog_id, post_data, state),
            ) == 1
        except sqlite3.Error:
            return False

    def _record_taoguba_reply(self, reply_id: str, blog_id: str, post_id: str, reply_data: str, state: str) -> bool:
        if not reply_id or not blog_id or not post_id:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO taoguba_replies (reply_id, blog_id, post_id, reply_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (reply_id, blog_id, post_id, reply_data, state),
            ) == 1
        except sqlite3.Error:
            return False

    def _record_taoguba_comment(self, comment_id: str, blog_id: str, post_id: str, comment_data: str, state: str) -> bool:
        if not comment_id or not blog_id or not post_id:
            return False
        try:
            return self.execute_update(
                "INSERT OR IGNORE INTO taoguba_comments (comment_id, blog_id, post_id, comment_data, delivery_state, claimed_at) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (comment_id, blog_id, post_id, comment_data, state),
            ) == 1
        except sqlite3.Error:
            return False

    def _mark_taoguba_item_sent(self, table: str, id_column: str, item_id: str, blog_id: str) -> bool:
        return self.execute_update(
            f"UPDATE {table} SET delivery_state = 'sent', sent_at = CURRENT_TIMESTAMP WHERE {id_column} = ? AND blog_id = ? AND delivery_state = 'pending'",
            (item_id, blog_id),
        ) == 1

    def _release_taoguba_item_claim(self, table: str, id_column: str, item_id: str, blog_id: str) -> bool:
        return self.execute_update(
            f"DELETE FROM {table} WHERE {id_column} = ? AND blog_id = ? AND delivery_state = 'pending'", (item_id, blog_id),
        ) == 1

    def _was_taoguba_item_recorded(self, table: str, id_column: str, item_id: str, blog_id: str) -> bool:
        return bool(self.execute_query(
            f"SELECT 1 FROM {table} WHERE {id_column} = ? AND blog_id = ? LIMIT 1", (item_id, blog_id),
        ))


# 测试代码
if __name__ == "__main__":
    try:
        # 创建数据库管理器实例
        db = DatabaseManager()
        print("✅ 数据库连接成功")

        # 获取所有表名
        tables = db.execute_query(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        table_names = [t['name'] for t in tables]
        print(f"✅ 创建的表: {table_names}")

        # 测试配置CRUD操作
        def test_config_crud():
            db = DatabaseManager()

            # 测试设置和获取
            db.set_config("test_key", "test_value")
            assert db.get_config("test_key") == "test_value"
            print("✅ 配置读写成功")

            # 测试更新
            db.set_config("test_key", "new_value")
            assert db.get_config("test_key") == "new_value"
            print("✅ 配置更新成功")

            # 测试删除
            db.delete_config("test_key")
            assert db.get_config("test_key", "default") == "default"
            print("✅ 配置删除成功")

            # 清理测试数据
            db.execute_update("DELETE FROM configs WHERE key = 'test_key'")

        test_config_crud()

        # 测试用户CRUD操作
        def test_user_crud():
            db = DatabaseManager()

            # 测试添加用户
            db.add_user("test001", "测试用户")
            user = db.get_user("test001")
            assert user is not None
            assert user['user_name'] == "测试用户"
            print("✅ 添加用户成功")

            # 测试更新状态
            db.update_user_state("test001", last_sent_id="12345", last_seen_id="67890")
            user = db.get_user("test001")
            assert user['last_sent_post_id'] == "12345"
            assert user['last_seen_post_id'] == "67890"
            print("✅ 更新用户状态成功")

            # 测试禁用用户
            db.set_user_enabled("test001", 0)
            assert db.get_all_users(enabled_only=True) == []
            print("✅ 禁用用户成功")

            # 清理测试数据
            db.execute_update("DELETE FROM users WHERE user_code = ?", ("test001",))

        test_user_crud()

        # 测试推送记录操作
        def test_post_tracking():
            db = DatabaseManager()

            # 测试记录推送
            db.record_sent_post("test_post_001", "test_user", "测试用户")
            assert db.was_post_sent("test_post_001", "test_user")
            print("✅ 记录推送成功")

            # 测试获取已推送列表
            post_ids = db.get_sent_post_ids("test_user")
            assert "test_post_001" in post_ids
            print("✅ 获取推送列表成功")

            # 清理测试数据
            db.execute_update("DELETE FROM posts WHERE post_id = ?", ("test_post_001",))

        test_post_tracking()

    except sqlite3.Error as e:
        print(f"❌ 数据库错误: {e}")
    except Exception as e:
        print(f"❌ 错误: {e}")
