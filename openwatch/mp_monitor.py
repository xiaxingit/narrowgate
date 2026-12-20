#!/usr/bin/env python3
"""公众号新文章监控 - 读取 macOS 通知中心数据库，匹配指定公众号后推送"""

import argparse
import plistlib
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from config_manager import ConfigManager
from database import DatabaseManager
from notification import BarkChannel, MacOSChannel, PushPlusChannel

APPLE_EPOCH_OFFSET = 978307200
WECHAT_BUNDLE_ID = "com.tencent.xinwechat"
NC_DB = Path.home() / "Library/Group Containers/group.com.apple.usernoted/db2/db"
CONFIG_ACCOUNTS = "mp_accounts"
CONFIG_INTERVAL = "mp_check_interval"
DEFAULT_ACCOUNTS = ""
DEFAULT_INTERVAL = "10"


class MPMonitor:
    def __init__(self):
        self.db = DatabaseManager()
        self.config = ConfigManager(self.db)
        self.channels = self._build_channels()
        self._ensure_schema()

    def _log(self, message: str) -> None:
        line = f"{datetime.now().strftime('[%Y-%m-%d %H:%M:%S]')} {message}"
        print(line, flush=True)
        try:
            with open(self.config.get_log_path(), 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except Exception:
            pass

    def _build_channels(self) -> List[Any]:
        names = [n.strip().lower() for n in self.config.get_notification_channels().split(',') if n.strip()]
        channels = []
        for name in names:
            if name == "pushplus":
                channels.append(PushPlusChannel(self.config, self._log))
            elif name == "macos":
                channels.append(MacOSChannel(self.config, self._log))
            elif name == "bark":
                channels.append(BarkChannel(self.config, self._log))
        return channels

    def _ensure_schema(self) -> None:
        self.db.execute_update("""
            CREATE TABLE IF NOT EXISTS mp_articles (
                notif_id TEXT PRIMARY KEY,
                account TEXT NOT NULL,
                title TEXT,
                delivered_at REAL,
                sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

    @property
    def accounts(self) -> List[str]:
        raw = self.db.get_config(CONFIG_ACCOUNTS, DEFAULT_ACCOUNTS)
        return [a.strip() for a in raw.split(',') if a.strip()]

    @property
    def interval(self) -> int:
        return int(self.db.get_config(CONFIG_INTERVAL, DEFAULT_INTERVAL))

    def read_wechat_notifications(self, since: float = 0.0) -> List[Dict[str, Any]]:
        """快照通知中心数据库并解析微信通知，避免读到写入中的 WAL"""
        if not NC_DB.exists():
            self._log(f"❌ 通知数据库不存在: {NC_DB}")
            return []

        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "db"
            shutil.copy2(NC_DB, snapshot)
            for suffix in ("-wal", "-shm"):
                side = NC_DB.with_name(NC_DB.name + suffix)
                if side.exists():
                    shutil.copy2(side, snapshot.with_name(snapshot.name + suffix))

            conn = sqlite3.connect(str(snapshot))
            try:
                app = conn.execute("SELECT app_id FROM app WHERE identifier = ?", (WECHAT_BUNDLE_ID,)).fetchone()
                if not app:
                    return []
                rows = conn.execute(
                    "SELECT uuid, data, delivered_date, request_date FROM record "
                    "WHERE app_id = ? AND COALESCE(delivered_date, request_date) > ? "
                    "ORDER BY COALESCE(delivered_date, request_date)",
                    (app[0], since),
                ).fetchall()
            finally:
                conn.close()

        results = []
        for uuid_blob, data, delivered, requested in rows:
            payload = self._parse_record(data)
            if payload is None:
                continue
            payload['notif_id'] = uuid_blob.hex() if isinstance(uuid_blob, bytes) else str(uuid_blob)
            payload['delivered_at'] = delivered or requested or 0.0
            results.append(payload)
        return results

    @staticmethod
    def _parse_record(data: bytes) -> Optional[Dict[str, Any]]:
        try:
            req = plistlib.loads(data).get('req', {})
        except Exception:
            return None
        return {
            'sender': req.get('titl') or '',
            'subtitle': req.get('subt') or '',
            'body': req.get('body') or '',
        }

    def _already_sent(self, notif_id: str) -> bool:
        return bool(self.db.execute_query("SELECT 1 FROM mp_articles WHERE notif_id = ?", (notif_id,)))

    def _match(self, notif: Dict[str, Any]) -> Optional[str]:
        haystack = f"{notif['sender']} {notif['subtitle']}"
        for account in self.accounts:
            if account in haystack:
                return account
        return None

    def _push(self, account: str, notif: Dict[str, Any]) -> bool:
        title = f"📰 {account} 发新文章"
        stamp = datetime.fromtimestamp(notif['delivered_at'] + APPLE_EPOCH_OFFSET).strftime('%Y-%m-%d %H:%M:%S')
        content = f"{notif['body']}\n\n公众号: {account}\n时间: {stamp}"
        return any(channel.send(title, content) for channel in self.channels)

    def check_once(self, since: float = 0.0, dry_run: bool = False) -> int:
        hits = 0
        for notif in self.read_wechat_notifications(since):
            account = self._match(notif)
            if not account or self._already_sent(notif['notif_id']):
                continue
            hits += 1
            if dry_run:
                self._log(f"[dry-run] {account}: {notif['body'][:80]}")
                continue
            if self._push(account, notif):
                self.db.execute_update(
                    "INSERT OR REPLACE INTO mp_articles (notif_id, account, title, delivered_at) VALUES (?, ?, ?, ?)",
                    (notif['notif_id'], account, notif['body'][:500], notif['delivered_at']),
                )
                self._log(f"✅ 已推送 {account}: {notif['body'][:60]}")
        return hits

    def watch(self) -> None:
        since = time.time() - APPLE_EPOCH_OFFSET
        self._log(f"👀 开始监控公众号 {self.accounts}，间隔 {self.interval}s")
        while True:
            try:
                self.check_once(since)
                since = time.time() - APPLE_EPOCH_OFFSET
            except Exception as e:
                self._log(f"❌ 检测异常: {e}")
            time.sleep(self.interval)

    def dump(self, limit: int) -> None:
        """列出最近的微信通知，用于确认订阅号消息是否会落库"""
        notifs = self.read_wechat_notifications()[-limit:]
        self._log(f"最近 {len(notifs)} 条微信通知:")
        for n in notifs:
            stamp = datetime.fromtimestamp(n['delivered_at'] + APPLE_EPOCH_OFFSET).strftime('%m-%d %H:%M:%S')
            print(f"  {stamp} | {n['sender']} | {n['subtitle']} | {n['body'][:70]}")


def main():
    parser = argparse.ArgumentParser(description="公众号新文章监控")
    parser.add_argument('command', nargs='?', default='check',
                        choices=['check', 'watch', 'dump', 'accounts'],
                        help='check: 单次检测 | watch: 持续监控 | dump: 查看最近微信通知 | accounts: 查看/设置监控的公众号')
    parser.add_argument('--set', dest='set_accounts', help='设置监控公众号，逗号分隔')
    parser.add_argument('--limit', type=int, default=30, help='dump 显示条数')
    parser.add_argument('--dry-run', action='store_true', help='只打印命中结果，不推送')
    args = parser.parse_args()

    monitor = MPMonitor()

    if args.command == 'accounts':
        if args.set_accounts:
            monitor.db.set_config(CONFIG_ACCOUNTS, args.set_accounts)
        print("监控公众号:", ', '.join(monitor.accounts))
    elif args.command == 'dump':
        monitor.dump(args.limit)
    elif args.command == 'watch':
        monitor.watch()
    else:
        hits = monitor.check_once(dry_run=args.dry_run)
        print(f"命中 {hits} 条")


if __name__ == '__main__':
    main()
