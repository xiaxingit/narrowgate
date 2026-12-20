#!/usr/bin/env python3
"""Cookie 管理器 - Headless Chrome 获取 Cookie 并更新到数据库（不弹出窗口）"""

import subprocess
import requests
import sqlite3
import shutil
import tempfile
import os
import time
from typing import Optional, Dict

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.selenium_manager import SeleniumManager
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.backends import default_backend

from config_manager import ConfigManager


class CookieManager:
    """Cookie 管理器 - 使用 Headless Chrome 获取 Cookie，不弹出窗口"""

    # 2026-05-16: 同花顺已不再设置 u_ukey/u_dpass/u_did，只需 v 和 v_c 即可正常请求
    REQUIRED_COOKIES = ['v', 'v_c']
    THS_URL = "https://t.10jqka.com.cn/lgt/community/personal-homepage.html?user_code=yyktkkw6cx88m6b2056ca&client_userid=pxYeb&back_source=hyperlink&share_hxapp=isc&fontzoom=no"
    API_TIMEOUT = 10

    def __init__(self, config: ConfigManager = None):
        self.config = config or ConfigManager()

    def get_cookies(self) -> Dict[str, str]:
        """获取当前 Cookie"""
        return self.config.get_ths_cookies()

    def _headless_refresh_enabled(self) -> bool:
        value = self.config.get("headless_cookie_refresh", "false")
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    def _get_managed_chromedriver(self) -> str:
        """使用 Selenium Manager 获取与当前 Chrome 匹配的 ChromeDriver。

        PATH 里的旧 chromedriver 会优先被 Selenium 发现，导致 Chrome 自动升级后版本错配。
        这里临时从 PATH 移除包含 chromedriver 的目录，让 Selenium Manager 使用/下载匹配版本。
        """
        original_path = os.environ.get("PATH", "")
        path_parts = original_path.split(os.pathsep) if original_path else []
        filtered_parts = []

        for part in path_parts:
            if part and os.path.exists(os.path.join(part, "chromedriver")):
                continue
            filtered_parts.append(part)

        try:
            os.environ["PATH"] = os.pathsep.join(filtered_parts)
            paths = SeleniumManager().binary_paths(["--browser", "chrome"])
            return paths["driver_path"]
        finally:
            os.environ["PATH"] = original_path

    def get_chrome_key(self):
        """从 macOS Keychain 获取 Chrome 加密密钥"""
        result = subprocess.run(
            ['security', 'find-generic-password', '-s', 'Chrome Safe Storage', '-w'],
            capture_output=True, text=True
        )
        if result.returncode != 0:
            raise Exception(f"无法获取 Chrome 密钥: {result.stderr}")
        return result.stdout.strip()

    def derive_key(self, password):
        """从 Chrome Safe Storage 密码派生 AES 密钥"""
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA1(),
            length=16,
            salt=b'saltysalt',
            iterations=1003,
            backend=default_backend()
        )
        return kdf.derive(password.encode('utf-8'))

    def decrypt_chrome_cookie(self, encrypted_value, derived_key):
        """解密 Chrome cookie 值 (macOS)"""
        if not encrypted_value:
            return ""

        if encrypted_value[:3] == b'v10':
            encrypted_data = encrypted_value[3:]
            iv = b' ' * 16
            cipher = Cipher(algorithms.AES(derived_key), modes.CBC(iv), backend=default_backend())
            decryptor = cipher.decryptor()
            decrypted = decryptor.update(encrypted_data) + decryptor.finalize()

            padding_len = decrypted[-1]
            if isinstance(padding_len, int) and 1 <= padding_len <= 16:
                decrypted = decrypted[:-padding_len]

            if len(decrypted) > 32:
                return decrypted[32:].decode('utf-8', errors='replace')
            else:
                import re
                text = decrypted.decode('latin-1')
                match = re.search(r'[\x20-\x7e]+$', text)
                return match.group() if match else text

        if isinstance(encrypted_value, bytes):
            return encrypted_value.decode('utf-8', errors='replace')
        return str(encrypted_value)

    def read_chrome_cookies(self):
        """从 Chrome 本地数据库读取并解密 10jqka 的 cookie"""
        key = self.get_chrome_key()
        derived = self.derive_key(key)

        src = os.path.expanduser('~/Library/Application Support/Google/Chrome/Default/Cookies')
        if not os.path.exists(src):
            raise Exception(f"Chrome Cookie 数据库不存在: {src}")

        tmp_fd, tmp = tempfile.mkstemp(suffix='.db')
        os.close(tmp_fd)
        shutil.copy2(src, tmp)

        conn = sqlite3.connect(tmp)
        cur = conn.cursor()

        cur.execute("""
            SELECT name, value, encrypted_value, path, is_secure, is_httponly
            FROM cookies
            WHERE host_key LIKE '%10jqka%'
        """)

        cookies = {}
        for name, value, encrypted_value, path, is_secure, is_httponly in cur.fetchall():
            if value:
                decrypted = value
            else:
                decrypted = self.decrypt_chrome_cookie(encrypted_value, derived)
            cookies[name] = decrypted

        conn.close()
        os.unlink(tmp)

        return cookies

    def get_cookies_from_browser(self) -> Optional[Dict[str, str]]:
        """从 Chrome 浏览器获取 Cookie (Headless 模式，不弹出窗口)"""
        driver = None
        try:
            # Step 1: 从数据库读取已有 cookie
            chrome_cookies = self.read_chrome_cookies()

            # Step 2: 启动 headless Chrome
            chrome_options = Options()
            chrome_options.add_argument('--headless=new')
            chrome_options.add_argument('--no-sandbox')
            chrome_options.add_argument('--disable-dev-shm-usage')
            chrome_options.add_argument('--disable-blink-features=AutomationControlled')
            chrome_options.add_argument(f"--user-agent={self.config.get('ths_user_agent', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36')}")
            chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
            chrome_options.add_experimental_option('useAutomationExtension', False)

            driver_path = self._get_managed_chromedriver()
            driver = webdriver.Chrome(service=Service(driver_path), options=chrome_options)
            driver.set_page_load_timeout(20)
            driver.set_script_timeout(10)
            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

            # Step 3: 先访问域名
            driver.get("https://t.10jqka.com.cn")
            time.sleep(1)

            # 注入 cookie
            for name, value in chrome_cookies.items():
                try:
                    driver.add_cookie({'name': name, 'value': value, 'path': '/'})
                except Exception:
                    pass

            # Step 4: 访问目标页面刷新
            driver.get(self.THS_URL)
            time.sleep(5)

            # Step 5: 获取刷新后的 cookie
            selenium_cookies = driver.get_cookies()
            cookie_dict = {c['name']: c['value'] for c in selenium_cookies}

            return cookie_dict

        except Exception as e:
            print(f"❌ Headless Chrome 获取失败: {e}")
            return None
        finally:
            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass

    def validate_cookies(self, cookies: Dict[str, str]) -> bool:
        """验证 Cookie 是否有效"""
        if not cookies:
            return False

        missing = [c for c in self.REQUIRED_COOKIES if c not in cookies]
        if missing:
            print(f"❌ 缺少 Cookie: {missing}")
            return False

        # 检查是否有值
        for name in self.REQUIRED_COOKIES:
            if not cookies.get(name):
                print(f"❌ Cookie {name} 为空")
                return False

        try:
            headers = {
                'User-Agent': self.config.get('ths_user_agent', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36'),
                'Content-Type': 'application/json',
                'Origin': 'https://t.10jqka.com.cn',
                'Referer': 'https://t.10jqka.com.cn/lgt/user_page/?user_code=yyktkkw6cx88m6b2056ca',
                'hexin-v': cookies.get('v', '')
            }
            response = requests.post(
                "https://t.10jqka.com.cn/user_center/open/api/content/v2/get_by_uid",
                json={"user_code": "yyktkkw6cx88m6b2056ca"},
                cookies=cookies,
                headers=headers,
                timeout=self.API_TIMEOUT
            )
            if response.status_code != 200:
                print(f"❌ Cookie 验证失败: HTTP {response.status_code}")
                return False

            data = response.json()
            if data.get('status_code') != 0:
                print(f"❌ Cookie 验证失败: {data.get('status_msg', 'Unknown error')}")
                return False

            print("✅ Cookie 验证通过")
            return True
        except Exception as e:
            print(f"❌ Cookie 验证异常: {e}")
            return False

    def update_cookies(self, cookies: Dict[str, str]) -> bool:
        """更新 Cookie 到数据库（热更新）"""
        if not self.config.set_ths_cookies(cookies):
            return False

        # 同时更新 hexin-v header
        if 'v' in cookies:
            headers = self.config.get_ths_headers()
            headers['hexin-v'] = cookies['v']
            self.config.set_ths_headers(headers)

        return True

    def fetch_and_update_cookies(self) -> bool:
        """从浏览器获取 Cookie 并更新到数据库"""
        print("🌐 正在从 Chrome 本地数据库读取 Cookie...", flush=True)

        try:
            cookies = self.read_chrome_cookies()
        except Exception as e:
            print(f"❌ 读取 Chrome Cookie 失败: {e}", flush=True)
            cookies = None

        if cookies and self.validate_cookies(cookies):
            print(f"✅ 成功获取 {len(cookies)} 个 Cookie", flush=True)
            if self.update_cookies(cookies):
                print("✅ Cookie 已更新到数据库", flush=True)
                return True
            return False

        if not self._headless_refresh_enabled():
            print("❌ 本地 Cookie 验证失败，已跳过 Headless Chrome 兜底", flush=True)
            return False

        print("🌐 本地 Cookie 验证失败，尝试 Headless Chrome 刷新...", flush=True)

        try:
            cookies = self.get_cookies_from_browser()
        except Exception as e:
            print(f"❌ Headless Chrome 获取 Cookie 失败: {e}", flush=True)
            return False

        if not cookies:
            print("❌ 无法获取 Cookie", flush=True)
            return False

        if not self.validate_cookies(cookies):
            print("❌ Cookie 验证失败", flush=True)
            return False

        print(f"✅ 成功获取 {len(cookies)} 个 Cookie", flush=True)

        if self.update_cookies(cookies):
            print("✅ Cookie 已更新到数据库", flush=True)
            return True

        return False
