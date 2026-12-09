#!/bin/sh
# 以指定 UID/GID 运行容器进程，避免挂载目录出现权限问题。
set -e

PUID="${PUID:-0}"
PGID="${PGID:-0}"

# 仅当指定了非 root 的 UID/GID 时调整内置用户
if [ "$PUID" != "0" ] || [ "$PGID" != "0" ]; then
  # 若组内已存在该 GID 则复用，否则修改 abc 组的 GID
  if ! getent group "$PGID" >/dev/null 2>&1; then
    groupmod -o -g "$PGID" abc >/dev/null 2>&1 || true
  fi
  if ! getent passwd "$PUID" >/dev/null 2>&1; then
    usermod -o -u "$PUID" abc >/dev/null 2>&1 || true
  fi

  # 修正需要写入的目录归属（配置缓存目录）；音乐目录不改动，只读访问
  for d in /config; do
    if [ -d "$d" ]; then
      chown -R "$PUID:$PGID" "$d" 2>/dev/null || true
    fi
  done

  echo "以 UID=$PUID GID=$PGID 运行 (gosu)"
  exec gosu "$PUID:$PGID" "$@"
fi

exec "$@"
