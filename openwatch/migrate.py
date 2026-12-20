"""
数据迁移脚本
将旧文件中的数据迁移到SQLite数据库
"""

import json
import os
from database import DatabaseManager


def migrate_state_file() -> bool:
    """
    从ths_monitor_state.json迁移用户状态数据

    迁移内容:
    - 用户列表及其状态
    - last_sent_post_id: 最后推送的帖子ID
    - last_seen_post_id: 最后看到的帖子ID
    """
    state_file = os.path.join(os.path.dirname(__file__), "ths_monitor_state.json")

    if not os.path.exists(state_file):
        print(f"⚠️  状态文件不存在: {state_file}")
        return False

    try:
        with open(state_file, 'r', encoding='utf-8') as f:
            state_data = json.load(f)

        db = DatabaseManager()
        users = state_data.get('users', {})

        migrated_count = 0
        for user_code, user_data in users.items():
            user_name = user_data.get('user_name', '')
            last_sent_id = user_data.get('last_sent_post_id')
            last_seen_id = user_data.get('last_seen_post_id')

            # 添加用户（如果不存在）
            if db.add_user(user_code, user_name, enabled=1):
                migrated_count += 1

            # 更新用户状态
            db.update_user_state(user_code, last_sent_id, last_seen_id)

        print(f"✅ 从状态文件迁移了 {migrated_count} 个用户")
        return True

    except json.JSONDecodeError as e:
        print(f"❌ 状态文件JSON解析错误: {e}")
        return False
    except Exception as e:
        print(f"❌ 迁移状态文件失败: {e}")
        return False


def migrate_user_names() -> bool:
    """
    从user_names.json迁移用户名更新

    迁移内容:
    - 用户代码到用户名的映射
    - 更新已存在用户的用户名
    """
    names_file = os.path.join(os.path.dirname(__file__), "user_names.json")

    if not os.path.exists(names_file):
        print(f"⚠️  用户名文件不存在: {names_file}")
        return False

    try:
        with open(names_file, 'r', encoding='utf-8') as f:
            names_data = json.load(f)

        db = DatabaseManager()

        updated_count = 0
        for user_code, user_name in names_data.items():
            if db.update_user_name(user_code, user_name):
                updated_count += 1

        print(f"✅ 从用户名文件更新了 {updated_count} 个用户")
        return True

    except json.JSONDecodeError as e:
        print(f"❌ 用户名文件JSON解析错误: {e}")
        return False
    except Exception as e:
        print(f"❌ 迁移用户名失败: {e}")
        return False


def migrate_cookies() -> bool:
    """
    设置当前cookies到数据库配置

    迁移内容:
    - 将旧脚本的cookie值保存到configs表
    - 用于后续监控请求
    """
    cookies = {
        'Hm_lvt_78c58f01938e4d85eaf619eae71b4ed1': '1774708139,1776329189',
        'v_c': 'z9rqoc26vif6jj9k5u60y3rpz1',
        'u_ukey': 'A10702B8689642C6BE607730E11E6E4A',
        'u_uver': '1.0.0',
        'u_dpass': 'n45WNaX8FS9etiOnXtZi521bAcVDg31TLXwm4MMn4M0QiIdg5k0FbHgnAuqraS%2BvHi80LrSsTFH9a%2B6rtRvqGg%3D%3D',
        'u_did': '1CBC01586055440A96E94C2F668069B4',
        'u_ttype': 'WEB',
        'v': 'BMuGFV9W4SB00OG4M4aRoEeaCq0ABwBqAMEAPABLAJ4AK6QQADP4Ef_JCicV'
    }

    try:
        db = DatabaseManager()

        migrated_count = 0
        for key, value in cookies.items():
            if db.set_config(key, value):
                migrated_count += 1

        print(f"✅ 迁移了 {migrated_count} 个cookie配置")
        return True

    except Exception as e:
        print(f"❌ 迁移cookies失败: {e}")
        return False


def migrate_all() -> bool:
    """
    执行所有数据迁移

    按顺序执行:
    1. 状态文件迁移（用户基础数据）
    2. 用户名更新
    3. Cookies配置迁移
    """
    print("=" * 50)
    print("开始数据迁移...")
    print("=" * 50)

    results = []

    # 1. 迁移状态文件
    print("\n[1/3] 迁移状态文件...")
    results.append(migrate_state_file())

    # 2. 迁移用户名
    print("\n[2/3] 迁移用户名...")
    results.append(migrate_user_names())

    # 3. 迁移cookies
    print("\n[3/3] 迁移cookies...")
    results.append(migrate_cookies())

    # 汇总结果
    print("\n" + "=" * 50)
    success_count = sum(results)
    total_count = len(results)

    if all(results):
        print(f"✅ 所有迁移完成！ ({success_count}/{total_count})")
        return True
    else:
        print(f"⚠️  部分迁移失败 ({success_count}/{total_count})")
        return False


if __name__ == "__main__":
    migrate_all()
