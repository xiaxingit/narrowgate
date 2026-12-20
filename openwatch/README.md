# OpenWatch

OpenWatch 是窄门的本地采集与即时通知子系统：监控公开账号的新内容，去重后立刻推送原文，并保留发布时间与原文链接。

| 来源 | 子命令 | 采集方式 | 需要的登录态 |
| --- | --- | --- | --- |
| 同花顺 | `ths` | Chrome 扩展 `OpenWatch Collector`（本地桥 `127.0.0.1:18765`） | Chrome 已登录 `t.10jqka.com.cn` |
| 网易小蜜蜂 | `mifengs` | 公开 JSON 接口 | 无 |
| 微信公众号·直连 | `wechat` | `mp.weixin.qq.com` 只读接口 + 扩展同步公众号后台会话（`127.0.0.1:18766`） | 公众号后台会话 |
| 微信公众号·曼格云 | `mangeyun-wechat` | 曼格云已购订阅的 `events` 接口 | 曼格云 API Key 与已购订阅 |
| 小红书 | `xhs` | Chrome 扩展（`127.0.0.1:18767`） | Chrome 已登录 `xiaohongshu.com` |
| 微博 | `weibo` | Chrome 扩展（`127.0.0.1:18768`） | Chrome 已登录 `weibo.com` |
| 淘股吧 | `taoguba` | 公开页面 HTML 解析 | 无 |

采集规则：首次添加只写入基线、不补发历史；之后按平台去重，新内容立即按通知渠道发送原文。小红书只监控主页最新 2 条笔记及博主本人的一级评论，更早的笔记和评论不抓取、不补发，超过 24 小时的未提醒内容也视为历史、只记录不推送；淘股吧只监控新主帖与博主本人一级跟帖（不含引用回复）。推送不设置默认跳转链接，原文链接写在正文里。

## 环境要求

- macOS（后台常驻通过 LaunchAgent 管理；手动命令可在任意类 Unix 系统运行）
- Python 3.10+（在 3.14 上验证）
- Google Chrome（同花顺、小红书、微博、公众号直连依赖扩展；扩展只在 Chrome 运行时工作）
- Node.js（仅运行扩展脚本的 JS 测试需要）

## 安装

```bash
cd openwatch
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

首次运行任一命令会在 `openwatch/` 目录下自动创建本机 SQLite 数据库 `openwatch/ths_monitor.db`。数据库、日志、`browser_data/` 都已写入仓库根目录的 `.gitignore`，不要提交。

## 配置通知渠道

默认渠道是 `macos`（本机通知）；推荐改成 Bark：

```bash
python3 openwatch.py ths --set-config bark_device_key '<Bark 设备密钥>'
python3 openwatch.py ths --set-config notification_channels 'bark'

# 可选
python3 openwatch.py ths --set-config bark_group 'OpenWatch'
python3 openwatch.py ths --set-config bark_ttl 600
```

切换渠道（会重启当前已加载的来源使配置立即生效）：

```bash
python3 openwatch.py control channels bark
python3 openwatch.py control channels bark,macos
```

设备密钥只保存在本机 SQLite 配置中，不要发到聊天或提交到仓库。

## 安装 Chrome 扩展 OpenWatch Collector

1. 打开 `chrome://extensions/`，开启右上角“开发者模式”；
2. 点击“加载已解压的扩展程序”，选择本仓库的 `openwatch/chrome-extension` 目录；
3. 在 Chrome 中保持已登录要用到的平台：`t.10jqka.com.cn`、`xiaohongshu.com`、`weibo.com`；
4. 扩展会用 pinned 后台标签（`active: false`，不抢焦点）轮询本地桥接端口并提交不含会话信息的采集快照；
5. 仅在使用“公众号·直连”时，需要在扩展弹窗粘贴一次本机配对码，见下文。

扩展细节见 [chrome-extension/README.md](chrome-extension/README.md)。

## 各来源快速上手

### 同花顺（ths）

```bash
python3 openwatch.py ths --set-config collector_mode extension   # 由 Chrome 扩展采集
python3 openwatch.py ths add --user-code <用户代码> --user-name <昵称>
python3 openwatch.py ths list
python3 openwatch.py ths set-frequency --user-code <用户代码> --frequency high   # high=30 秒, low=1 分钟
python3 openwatch.py ths remove --user-code <用户代码>                            # 禁用，不删除数据
python3 openwatch.py ths enable --user-code <用户代码>
```

### 网易小蜜蜂（mifengs）

只接受纯数字用户 ID，不要粘贴带分享参数的链接：

```bash
python3 openwatch.py mifengs add --user-id <纯数字用户ID>
python3 openwatch.py mifengs list
```

### 小红书（xhs）

```bash
python3 openwatch.py xhs add --user-id <用户ID> --name <昵称> \
  --profile-url 'https://www.xiaohongshu.com/user/profile/<用户ID>' --interval 60
python3 openwatch.py xhs list
```

首次扩展快照自动建立基线。每轮采集只取主页上发布时间最新的 2 条笔记（含详情与博主本人一级评论），不会翻阅更早的历史笔记。离线期间漏掉的旧内容（超过 24 小时）只记为基线，不会补发提醒。采集使用 Chrome 当前的小红书登录态；扩展只会在已有的 `xiaohongshu.com` 会话中工作，若登录失效则拿不到快照，请在该 Chrome 中重新登录 `xiaohongshu.com` 后等待下一轮采集。

### 微博（weibo）

```bash
python3 openwatch.py weibo subscribe --uid <uid> --name <昵称> \
  --profile-url 'https://weibo.com/u/<uid>' --interval 30
python3 openwatch.py weibo list
```

带 `--name` 时直接录入账号，不打开浏览器；首次扩展快照自动建立基线。

### 淘股吧（taoguba）

```bash
python3 openwatch.py taoguba subscribe --blog-id <博客ID> \
  --profile-url 'https://m.tgb.cn/blog/<博客ID>' --interval 30
python3 openwatch.py taoguba list
```

### 微信公众号·曼格云（mangeyun-wechat）

```bash
python3 openwatch.py mangeyun-wechat auth            # 交互输入 API Key，不回显
python3 openwatch.py mangeyun-wechat add --subscription-id <订阅ID> --biz <biz> --name <公众号名>
python3 openwatch.py mangeyun-wechat list
```

只轮询已购订阅的 `events` 接口；监控窗口为 Asia/Shanghai 周一至周五 09:27:00–09:30:00。

### 微信公众号·直连（wechat，可选）

```bash
python3 openwatch.py wechat auth                     # 交互输入公众号后台 Cookie 与 token，不回显
python3 openwatch.py wechat discover --keyword '<公众号名>'
python3 openwatch.py wechat add --fakeid '<上一步返回的 fakeid>' --name '<公众号名>'
python3 openwatch.py wechat list
python3 openwatch.py wechat remove --fakeid '<fakeid>'    # 禁用，不删除数据
python3 openwatch.py wechat enable --fakeid '<fakeid>'
python3 openwatch.py wechat set-interval --fakeid '<fakeid>' --interval 300
```

Chrome 自动续期：在扩展弹窗中粘贴 `python3 openwatch.py wechat pair-code` 生成的配对码；之后每次打开并加载完 `mp.weixin.qq.com` 后台页面，扩展都会把新会话同步给本机服务（`127.0.0.1:18766`）。

## 后台常驻（macOS LaunchAgent）

```bash
./install_launchd.sh                                  # 渲染本机路径并安装全部 plist 模板到 ~/Library/LaunchAgents
./install_launchd.sh xhs weibo                        # 只安装指定来源

python3 openwatch.py control source enable xhs        # 注册并启动，同时设为登录后自启
python3 openwatch.py control source enable weibo
python3 openwatch.py control status                   # 查看来源与通知渠道状态
python3 openwatch.py control source disable taoguba   # 停止并取消自启
```

来源名：`ths`、`mifengs`、`wechat-direct`、`mangeyun-wechat`、`xhs`、`weibo`、`taoguba`。
日志写入 `logs/openwatch-<来源>.log` 与 `logs/openwatch-<来源>-error.log`（同花顺为 `logs/ths-monitor.log`）。

本地桥只绑定 `127.0.0.1`，端口：同花顺 `18765`、微信会话 `18766`、小红书 `18767`、微博 `18768`。

## 测试

```bash
python3 -m unittest discover -s tests -p "test_*.py"
node tests/test_extension_background.js
node tests/test_weibo_content.js
node tests/test_xhs_content.js
```

## 安全与隐私

- 所有密钥、Cookie、配对码只保存在本机 SQLite 配置或 Chrome 扩展本地存储中；不写日志，不提交仓库。
- 不保存平台账号密码，不绕过登录，不采集非公开内容。
- 本地桥只监听 `127.0.0.1`，只接受本机 Chrome 扩展的请求；公众号会话桥要求配对码。
- 推送只走你配置的渠道（Bark / macOS 通知 / PushPlus）。
