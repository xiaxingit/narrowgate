#!/bin/sh
# 把 launchd/*.plist 模板渲染成本机路径并安装到 ~/Library/LaunchAgents。
#
# 用法:
#   ./install_launchd.sh                    # 安装全部来源
#   ./install_launchd.sh xhs weibo          # 只安装指定来源
# 来源名: ths mifengs wechat-direct mangeyun-wechat xhs weibo douyin taoguba
#
# 安装后再用 `python3 openwatch.py control source enable <来源>` 启动并设为开机自启。
set -eu

DIR="$(cd "$(dirname "$0")" && pwd)"
TEMPLATE_DIR="$DIR/launchd"
AGENTS_DIR="$HOME/Library/LaunchAgents"
SEARCH_PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

PYTHON_BIN="$(command -v python3 || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "找不到 python3，请先安装并确保它在 PATH 中" >&2
  exit 1
fi
PYTHON_DIR="$(dirname "$PYTHON_BIN")"
case ":$SEARCH_PATH:" in
  *":$PYTHON_DIR:"*) PATH_VALUE="$SEARCH_PATH" ;;
  *) PATH_VALUE="$PYTHON_DIR:$SEARCH_PATH" ;;
esac

label_for_source() {
  case "$1" in
    ths) echo "com.user.ths-monitor" ;;
    mifengs) echo "com.user.openwatch-mifengs" ;;
    wechat-direct) echo "com.user.openwatch-wechat" ;;
    mangeyun-wechat) echo "com.user.openwatch-mangeyun-wechat" ;;
    xhs) echo "com.user.openwatch-xhs" ;;
    weibo) echo "com.user.openwatch-weibo" ;;
    douyin) echo "com.user.openwatch-douyin" ;;
    taoguba) echo "com.user.openwatch-taoguba" ;;
    *) echo "未知来源: $1" >&2; exit 1 ;;
  esac
}

install_label() {
  label="$1"
  template="$TEMPLATE_DIR/$label.plist"
  target="$AGENTS_DIR/$label.plist"
  if [ ! -f "$template" ]; then
    echo "缺少模板: $template" >&2
    exit 1
  fi
  sed -e "s|__OPENWATCH_DIR__|$DIR|g" -e "s|__PATH__|$PATH_VALUE|g" "$template" > "$target"
  plutil -lint "$target" >/dev/null
  echo "已安装 $target"
}

mkdir -p "$AGENTS_DIR" "$DIR/logs"

if [ "$#" -eq 0 ]; then
  for template in "$TEMPLATE_DIR"/*.plist; do
    install_label "$(basename "$template" .plist)"
  done
else
  for source in "$@"; do
    install_label "$(label_for_source "$source")"
  done
fi

echo
echo "下一步: python3 openwatch.py control source enable <来源>"
