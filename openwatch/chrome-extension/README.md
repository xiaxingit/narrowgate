# OpenWatch Collector

OpenWatch 的本地 Chrome 扩展（Manifest V3）。它复用你在 Chrome 里已经登录的会话，在后台采集同花顺、小红书、微博，并把公众号后台会话推送给本机 OpenWatch 服务。

## 安装

1. 打开 `chrome://extensions/`，开启“开发者模式”；
2. 点击“加载已解压的扩展程序”，选择本目录（`openwatch/chrome-extension`）；
3. 在 Chrome 中保持已登录你要采集的平台。

## 工作方式

- 扩展通过 `chrome.alarms` 周期轮询本地桥（仅 `127.0.0.1`）：
  - 同花顺：`18765`；在 `https://t.10jqka.com.cn/` 的 pinned 后台标签中采集；
  - 小红书：`18767`；后台标签打开博主主页与笔记详情，`xhs_hook.js` 在主世界读取页面自身响应，`xhs_content.js` 提交快照；
  - 微博：`18768`；`weibo_content.js` 在 `m.weibo.cn` 页面中提交快照；
  - 微信公众号会话：`18766`；`mp.weixin.qq.com` 后台页面加载完成后自动把会话同步到本机服务。
- 采集标签使用 `active: false` 的 pinned 标签，不切换窗口、不抢焦点；
- 提交给本地桥的快照不包含 Cookie、令牌或任何会话信息；Cookie 只在本机内存中用于补齐请求。

## 弹窗

- 显示采集状态；
- “立即采集”：立刻触发一轮采集，不等待定时器；
- “打开同花顺”：打开采集页；
- “微信公众号会话”：粘贴本机配对码（`python3 openwatch.py wechat pair-code` 生成）并保存，可点“立即同步”。

## 权限说明

| 权限 | 用途 |
| --- | --- |
| `alarms` | 周期轮询本地桥 |
| `tabs`、`scripting` | 维护后台采集标签与注入内容脚本 |
| `storage` | 保存采集标签 ID、游标与公众号配对码 |
| `cookies` | 读取 `mp.weixin.qq.com` 标签页的公众号后台会话并同步到本机 |
| `host_permissions` | 仅列出的平台域名与本机桥端口 |

扩展不保存账号密码，不向本机以外的服务器发送任何数据。
