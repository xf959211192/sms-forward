#!/bin/sh
# 在飞牛正式目录中执行完整的构建与运行验收。
set -eu

PROJECT_DIR=${PROJECT_DIR:-/vol1/1000/sms-forward}
cd "$PROJECT_DIR"

# Compose 会自动读取 .env；验收脚本也读取同一文件，避免检查写死的默认值。
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
: "${TARGET_MAC:=34:4b:50:00:00:00}"
: "${DEVICE_IP:=192.168.0.1}"
: "${NETNS_NAME:=sms-test}"
: "${NETNS_ADDRESS:=192.168.0.101/24}"
: "${WEB_PORT:=18083}"
TARGET_MAC=$(printf '%s' "$TARGET_MAC" | tr '[:upper:]-' '[:lower:]:')

echo "[1/8] 校验 Compose 配置"
docker compose config --quiet

echo "[2/8] 构建镜像"
docker compose build

echo "[3/8] 启动项目"
docker compose up -d
ALLOWED_ROUTE=$(docker compose exec -T sms-forward-app python -c "from app.config import ALLOWED_ROUTE; print(ALLOWED_ROUTE)")

echo "[4/8] 等待 Web UI"
attempt=0
until curl --fail --silent "http://127.0.0.1:${WEB_PORT}/api/status" >/dev/null; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 30 ]; then
    docker compose ps
    docker compose logs --tail=200
    echo "Web UI 在 60 秒内未就绪，请检查 WEB_PORT=${WEB_PORT}" >&2
    exit 1
  fi
  sleep 2
done

echo "[5/8] 检查容器状态"
docker compose ps
running=$(docker compose ps --status running --services | grep -c '^sms-forward-app$' || true)
if [ "$running" -ne 1 ]; then
  echo "必须且只能有一个 sms-forward-app 正在运行" >&2
  exit 1
fi

echo "[6/8] 检查网络命名空间"
docker compose exec -T sms-forward-app ip netns list | grep -q "^${NETNS_NAME}\\b"
mac_count=$(docker compose exec -T sms-forward-app ip netns exec "$NETNS_NAME" ip -o link | grep -ci "link/ether ${TARGET_MAC}" || true)
if [ "$mac_count" -ne 1 ]; then
  echo "${NETNS_NAME} 中未唯一识别目标 MAC ${TARGET_MAC}" >&2
  docker compose exec -T sms-forward-app ip netns exec "$NETNS_NAME" ip -o link
  exit 1
fi
addresses=$(docker compose exec -T sms-forward-app ip netns exec "$NETNS_NAME" ip -4 -o address show scope global | awk '{print $4}')
if [ "$addresses" != "$NETNS_ADDRESS" ]; then
  echo "${NETNS_NAME} 未配置唯一目标地址 ${NETNS_ADDRESS}" >&2
  docker compose exec -T sms-forward-app ip netns exec "$NETNS_NAME" ip -4 address
  exit 1
fi

routes=$(docker compose exec -T sms-forward-app ip netns exec "$NETNS_NAME" ip -4 route)
if printf '%s\n' "$routes" | grep -q '^default\b'; then
  echo "${NETNS_NAME} 中发现禁止的 default 路由" >&2
  printf '%s\n' "$routes"
  exit 1
fi
route_count=$(printf '%s\n' "$routes" | grep -cve '^$')
route_network=$(printf '%s\n' "$routes" | awk 'NF {print $1}')
if [ "$route_count" -ne 1 ] || [ "$route_network" != "$ALLOWED_ROUTE" ]; then
  echo "${NETNS_NAME} 路由不是唯一的 ${ALLOWED_ROUTE} 直连路由" >&2
  printf '%s\n' "$routes"
  exit 1
fi

echo "[7/8] 检查应用持久状态与首次基线"
attempt=0
until docker compose exec -T sms-forward-app python -c "import sqlite3; row=sqlite3.connect('/app/data/sms-forward.db').execute(\"SELECT value FROM runtime_state WHERE key='baseline_complete'\").fetchone(); raise SystemExit(0 if row and row[0]=='1' else 1)"; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 30 ]; then
    echo "首次短信基线在 60 秒内未完成" >&2
    docker compose logs --tail=200
    exit 1
  fi
  sleep 2
done
docker compose exec -T sms-forward-app python - <<'PY'
import json
import sqlite3
from pathlib import Path

path = Path('/app/data/sms-forward.db')
assert path.exists(), 'SQLite 数据库不存在'
with sqlite3.connect(path) as db:
    baseline = db.execute("SELECT value FROM runtime_state WHERE key='baseline_complete'").fetchone()
    assert baseline and baseline[0] == '1', '首次短信基线尚未完成'
    sms_api = db.execute("SELECT value FROM runtime_state WHERE key='sms_api_ok'").fetchone()
    assert sms_api and sms_api[0] == '1', '短信接口当前不是正常状态'
    historical = db.execute("SELECT count(*) FROM messages WHERE status='historical'").fetchone()[0]
    attempts = db.execute("SELECT count(*) FROM mail_attempts").fetchone()[0]
    settings = dict(db.execute("SELECT key,value FROM settings"))
    outbound_table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='outbound_messages'"
    ).fetchone()
    assert outbound_table, '缺少 outbound_messages 发送记录表'
    assert settings.get('enable_sms_send', '0') in {'0', '1'}, 'enable_sms_send 配置无效'
    if not settings.get('smtp_secret'):
        assert attempts == 0, 'SMTP 未配置时不应产生邮件发送尝试'
    print(json.dumps({'historical': historical, 'mail_attempts': attempts, 'sms_api_ok': True,
                      'outbound_table': True, 'sms_send_enabled': settings.get('enable_sms_send') == '1'},
                     ensure_ascii=False))
PY

echo "[8/8] 输出最近日志"
docker compose logs --tail=100
echo "验收通过：请使用 http://<NAS局域网IP>:${WEB_PORT} 打开 UI；设备后台 ${DEVICE_IP} 仅在 ${NETNS_NAME} 中访问"
