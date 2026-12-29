#!/usr/bin/env bash
set -uo pipefail

# ==============================================================================
# Hero-SMS 自助接码服务一键部署 / 更新 / 自检脚本（首次上线与日常更新通用）
#
# 用法：
#   1. 首次部署或每次更新代码（一键拉代码 + 装最小依赖 + 同步 systemd/Nginx + 重启 + 全项体检）：
#      bash /root/virtual_shop/tools/hero_sms/deploy/deploy.sh
#   2. 可选参数：
#      --domain <host>  指定公网域名（默认沿用已有 Nginx 配置，首次默认 sms.easyeverything.top）
#      --skip-pull      跳过 git pull（本地手工修改调试时使用）
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${TOOL_DIR}/../.." && pwd)"
VENV_DIR="${TOOL_DIR}/venv"
VENV_PY="${VENV_DIR}/bin/python"
VENV_PIP="${VENV_DIR}/bin/pip"
REQ_FILE="${TOOL_DIR}/requirements.txt"
CONFIG_FILE="${TOOL_DIR}/config.local.json"
SERVICE_SRC="${SCRIPT_DIR}/hero-sms.service"
SERVICE_DST="/etc/systemd/system/hero-sms.service"
NGINX_SRC="${SCRIPT_DIR}/hero-sms.nginx.conf"
NGINX_AVAIL="/etc/nginx/sites-available/hero-sms"
NGINX_ENABLED="/etc/nginx/sites-enabled/hero-sms"

ORIG_ARGS=("$@")
SKIP_PULL=0
DOMAIN_OVERRIDE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-pull)
      SKIP_PULL=1
      shift
      ;;
    --domain)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "❌ --domain 需要提供域名，例如: --domain sms.easyeverything.top" >&2
        exit 2
      fi
      DOMAIN_OVERRIDE="$2"
      shift 2
      ;;
    -h|--help)
      sed -n '4,14p' "$0"
      exit 0
      ;;
    *)
      echo "❌ 未知参数: $1（运行 --help 查看用法）" >&2
      exit 2
      ;;
  esac
done

CRITICAL_ERRORS=0
ST_GIT="⏭️ 已跳过"
ST_PIP="❌ 未完成"
ST_SYSTEMD="❌ 未完成"
ST_NGINX="❌ 未完成"
ST_LOCAL_HEALTH="❌ 未通过"
ST_OPENAPI="❌ 未检测"
ST_PUBLIC_HTTPS="⚠️ 未检测"
ST_BALANCE="❌ 未检测"
ST_DB="❌ 未检测"
ST_BACKUP="⚠️ 未配置"
MEM_INFO="-"

log_step() {
  echo ""
  echo "============================================================"
  echo "▶ $1"
  echo "============================================================"
}

# 确定本次使用的公网域名（优先级：--domain 参数 > 已有 Nginx server_name > 默认 sms.easyeverything.top）
resolve_domain() {
  if [[ -n "${DOMAIN_OVERRIDE}" ]]; then
    echo "${DOMAIN_OVERRIDE}"
    return
  fi
  if [[ -f "${NGINX_AVAIL}" ]]; then
    local existing
    existing="$(awk '/^[[:space:]]*server_name[[:space:]]+/ {gsub(/;/, "", $2); print $2; exit}' "${NGINX_AVAIL}" 2>/dev/null || true)"
    if [[ -n "${existing}" ]]; then
      echo "${existing}"
      return
    fi
  fi
  echo "sms.easyeverything.top"
}

# ------------------------------------------------------------------------------
# 1. 拉取最新代码（若脚本自身更新，自动平滑切换新版执行）
# ------------------------------------------------------------------------------
if [[ "${SKIP_PULL}" -eq 0 ]]; then
  log_step "1. 拉取 GitHub 最新代码 (main)"
  cd "${REPO_ROOT}"
  SELF_PATH="${SCRIPT_DIR}/$(basename "${BASH_SOURCE[0]}")"
  BEFORE_SHA="$(sha256sum "${SELF_PATH}" 2>/dev/null | awk '{print $1}' || true)"

  PULL_OK=0
  if git pull origin main; then
    ST_GIT="✅ 已同步 ($(git rev-parse --short HEAD 2>/dev/null || echo 'unknown'))"
    PULL_OK=1
  else
    echo "⚠️ 直连 GitHub 失败，尝试镜像通道 ghfast.top..."
    if git pull https://ghfast.top/https://github.com/differentname123/virtual_shop.git main; then
      ST_GIT="✅ 镜像同步 ($(git rev-parse --short HEAD 2>/dev/null || echo 'unknown'))"
      PULL_OK=1
    else
      echo "❌ 拉取代码失败，请检查网络或 git status"
      ST_GIT="❌ 拉取失败"
      CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
    fi
  fi

  if [[ "${PULL_OK}" -eq 1 ]]; then
    AFTER_SHA="$(sha256sum "${SELF_PATH}" 2>/dev/null | awk '{print $1}' || true)"
    if [[ -n "${BEFORE_SHA}" && -n "${AFTER_SHA}" && "${BEFORE_SHA}" != "${AFTER_SHA}" ]]; then
      echo "ℹ️ 检测到 deploy.sh 自身已更新，正无缝切换为新版脚本继续执行..."
      exec bash "${SELF_PATH}" --skip-pull ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}
    fi
  fi
else
  cd "${REPO_ROOT}"
  ST_GIT="⏭️ 跳过拉取 ($(git rev-parse --short HEAD 2>/dev/null || echo 'unknown'))"
fi

# ------------------------------------------------------------------------------
# 2. 检查私有配置 config.local.json 与轻量虚拟环境
# ------------------------------------------------------------------------------
log_step "2. 检查私有配置与独立 Python 虚拟环境"
if [[ ! -f "${CONFIG_FILE}" ]]; then
  echo "❌ 缺少配置文件: ${CONFIG_FILE}"
  echo "   请先执行以下两行填入你的 Hero-SMS api_key 后再重跑本脚本："
  echo "   cp ${TOOL_DIR}/config.example.json ${CONFIG_FILE}"
  echo "   nano ${CONFIG_FILE}"
  exit 1
fi
chmod 600 "${CONFIG_FILE}" 2>/dev/null || true

if [[ ! -x "${VENV_PY}" ]]; then
  echo "ℹ️ 首次部署：正在创建 hero_sms 独立虚拟环境 (${VENV_DIR})..."
  if ! python3 -m venv "${VENV_DIR}"; then
    echo "❌ 创建虚拟环境失败，请先执行: apt-get update && apt-get install -y python3-venv"
    exit 1
  fi
fi

# 校验 config.local.json 合法性，并自动补齐缺失的私密作废页路径与口令（已有则原样保留，绝不回显 api_key）
CFG_CHECK="$("${VENV_PY}" - "${CONFIG_FILE}" << 'PYEOF'
import json, secrets, sys
path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
except Exception as exc:
    print(f"ERR:JSON语法错误: {exc}")
    sys.exit(0)
key = str(data.get("api_key") or "").strip()
if not key or key == "YOUR_HERO_SMS_API_KEY_HERE":
    print("ERR:api_key 未填写或仍为示例占位符，请先编辑 config.local.json")
    sys.exit(0)
changed = False
admin_path = str(data.get("admin_path") or "").strip().strip("/")
admin_token = str(data.get("admin_token") or "").strip()
if not admin_path:
    admin_path = "ops-" + secrets.token_hex(8)
    data["admin_path"] = admin_path
    changed = True
if len(admin_token) < 12:
    admin_token = secrets.token_urlsafe(24)
    data["admin_token"] = admin_token
    changed = True
if changed:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
port = int(data.get("port") or 8090)
new_tok = admin_token if changed else ""
print(f"OK|{port}|{admin_path}|{new_tok}")
PYEOF
)"

if [[ "${CFG_CHECK}" == ERR:* ]]; then
  echo "❌ ${CFG_CHECK#ERR:}"
  exit 1
fi
IFS='|' read -r _ APP_PORT ADMIN_PATH NEW_ADMIN_TOKEN <<< "${CFG_CHECK}"
chmod 600 "${CONFIG_FILE}" 2>/dev/null || true
DOMAIN="$(resolve_domain)"
echo "✅ 配置文件校验通过（权限 600，服务端口 ${APP_PORT}，公网域名 ${DOMAIN}）"

# ------------------------------------------------------------------------------
# 3. 安装 / 同步最小运行依赖（仅 ~17MB，绝不装主仓库重依赖）
# ------------------------------------------------------------------------------
log_step "3. 同步最小运行依赖 (tools/hero_sms/requirements.txt)"
if "${VENV_PIP}" install --no-cache-dir -i https://mirrors.cloud.tencent.com/pypi/simple -r "${REQ_FILE}" \
   || "${VENV_PIP}" install --no-cache-dir -r "${REQ_FILE}"; then
  ST_PIP="✅ 已同步 (4核心包/~17MB)"
else
  echo "❌ 依赖安装失败"
  ST_PIP="❌ 安装失败"
  CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
fi

# ------------------------------------------------------------------------------
# 4. 同步 systemd 系统服务与 Nginx 独立站点（Nginx 校验失败自动回滚）
# ------------------------------------------------------------------------------
log_step "4. 同步 systemd 服务与 Nginx 防护配置"
if sed "s|/root/virtual_shop|${REPO_ROOT}|g" "${SERVICE_SRC}" > "${SERVICE_DST}" \
   && systemctl daemon-reload && systemctl enable hero-sms.service >/dev/null 2>&1; then
  ST_SYSTEMD="✅ 已注册 (单进程/256M上限)"
else
  echo "❌ systemd 服务注册失败"
  ST_SYSTEMD="❌ 注册失败"
  CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
fi

NGINX_BAK=""
if [[ -f "${NGINX_AVAIL}" ]]; then
  NGINX_BAK="$(mktemp /tmp/hero-sms-nginx.bak.XXXXXX)"
  cp -f "${NGINX_AVAIL}" "${NGINX_BAK}"
fi

TMP_NGINX="$(mktemp /tmp/hero-sms-nginx.new.XXXXXX)"
sed -e "s/sms\.easyeverything\.top/${DOMAIN}/g" \
    -e "s/127\.0\.0\.1:8090/127.0.0.1:${APP_PORT}/g" \
    "${NGINX_SRC}" > "${TMP_NGINX}"

cp -f "${TMP_NGINX}" "${NGINX_AVAIL}"
rm -f "${TMP_NGINX}"
ln -sf "${NGINX_AVAIL}" "${NGINX_ENABLED}"

if nginx -t >/dev/null 2>&1; then
  systemctl reload nginx
  ST_NGINX="✅ 已重载 (${DOMAIN} -> 127.0.0.1:${APP_PORT})"
  [[ -n "${NGINX_BAK}" ]] && rm -f "${NGINX_BAK}"
else
  echo "❌ nginx -t 校验未通过，正在自动回滚旧配置以保护同机其他站点..."
  nginx -t || true
  if [[ -n "${NGINX_BAK}" && -f "${NGINX_BAK}" ]]; then
    mv -f "${NGINX_BAK}" "${NGINX_AVAIL}"
  else
    rm -f "${NGINX_ENABLED}" "${NGINX_AVAIL}"
  fi
  ST_NGINX="❌ 校验失败(已回滚)"
  CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
fi

# ------------------------------------------------------------------------------
# 5. 重启服务并等待就绪
# ------------------------------------------------------------------------------
log_step "5. 重启 hero-sms.service 并执行全项健康体检"
systemctl restart hero-sms.service

HEALTH_BODY=""
for _ in $(seq 1 12); do
  HEALTH_BODY="$(curl --noproxy '*' -sf --max-time 2 "http://127.0.0.1:${APP_PORT}/api/health" 2>/dev/null || true)"
  if [[ "${HEALTH_BODY}" == *'"ok":true'* || "${HEALTH_BODY}" == *'"ok": true'* ]]; then
    break
  fi
  sleep 1
done

if [[ "${HEALTH_BODY}" == *'"ok":true'* || "${HEALTH_BODY}" == *'"ok": true'* ]]; then
  MAIN_PID="$(systemctl show -p MainPID --value hero-sms.service 2>/dev/null || echo 0)"
  if [[ "${MAIN_PID}" -gt 0 ]] 2>/dev/null; then
    RSS_KB="$(ps -o rss= -p "${MAIN_PID}" 2>/dev/null | tr -d ' ' || echo 0)"
    MEM_INFO="$((RSS_KB / 1024)) MB (PID ${MAIN_PID})"
  fi
  ST_LOCAL_HEALTH="✅ 200 OK | 内存 ${MEM_INFO}"
else
  ST_LOCAL_HEALTH="❌ 本地健康检查失败"
  CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
  echo "--- hero-sms.service 最近 30 行日志 ---"
  journalctl -u hero-sms.service -n 30 --no-pager || true
fi

OPENAPI_CODE="$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${APP_PORT}/openapi.json" 2>/dev/null || echo 000)"
if [[ "${OPENAPI_CODE}" == "404" ]]; then
  ST_OPENAPI="✅ 已关闭 (404)"
else
  ST_OPENAPI="⚠️ 返回 ${OPENAPI_CODE}"
fi

# 经 Cloudflare 公网 HTTPS 端到端探测（允许刚配好 DNS 尚未传播时仅告警不阻断）
PUB_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "https://${DOMAIN}/api/health" 2>/dev/null || echo 000)"
if [[ "${PUB_CODE}" == "200" ]]; then
  ST_PUBLIC_HTTPS="✅ https://${DOMAIN}/ (200 OK)"
else
  ST_PUBLIC_HTTPS="⚠️ https://${DOMAIN}/api/health 返回 ${PUB_CODE}（若刚配完 DNS 请等 1 分钟再试）"
fi

cd "${REPO_ROOT}"
BAL_OUT="$("${VENV_PY}" -m tools.hero_sms.cli balance 2>&1)" && BAL_RC=0 || BAL_RC=$?
if [[ "${BAL_RC}" -eq 0 ]]; then
  ST_BALANCE="✅ ${BAL_OUT}"
else
  ST_BALANCE="❌ ${BAL_OUT}"
  CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
fi

LIST_RAW="$("${VENV_PY}" -m tools.hero_sms.cli list --limit 1 2>&1)" && LIST_RC=0 || LIST_RC=$?
if [[ "${LIST_RC}" -eq 0 ]]; then
  ST_DB="✅ ${LIST_RAW%%$'\n'*}"
else
  ST_DB="❌ 数据库异常"
  CRITICAL_ERRORS=$((CRITICAL_ERRORS + 1))
fi

# 自动收紧数据目录与数据库/日志文件权限，并确保每日凌晨 4 点自动无依赖热备（保留 14 天）
mkdir -p "${REPO_ROOT}/logs"
chmod 700 "${REPO_ROOT}/logs" 2>/dev/null || true
chmod 600 "${REPO_ROOT}/logs/hero_sms.db" "${REPO_ROOT}/logs/hero_sms.log" 2>/dev/null || true

BACKUP_CMD="cd ${REPO_ROOT} && ${VENV_PY} -m tools.hero_sms.cli backup --dir /root/backups/hero_sms --keep-days 14 >/dev/null 2>&1"
if "${VENV_PY}" -m tools.hero_sms.cli backup --dir /root/backups/hero_sms --keep-days 14 >/dev/null 2>&1; then
  if command -v crontab >/dev/null 2>&1; then
    (crontab -l 2>/dev/null | grep -v 'hero_sms_auto_backup'; echo "0 4 * * * ${BACKUP_CMD} # hero_sms_auto_backup") | crontab -
    ST_BACKUP="✅ 已执行今日热备 + 每日04:00自动热备(保留14天)"
  else
    ST_BACKUP="✅ 已执行今日热备 (系统未装 cron，可随时手动跑 cli backup)"
  fi
else
  ST_BACKUP="⚠️ 热备失败（不影响线上服务，可手动排查 cli backup）"
fi

# ------------------------------------------------------------------------------
# 6. 汇总状态报告
# ------------------------------------------------------------------------------
echo ""
echo "============================================================"
echo "📋 Hero-SMS 部署体检报告"
echo "============================================================"
echo "  1. 代码同步   : ${ST_GIT}"
echo "  2. 轻量依赖   : ${ST_PIP}"
echo "  3. 系统服务   : ${ST_SYSTEMD}"
echo "  4. Nginx 反代 : ${ST_NGINX}"
echo "  5. 本地体检   : ${ST_LOCAL_HEALTH}"
echo "  6. 文档屏蔽   : ${ST_OPENAPI}"
echo "  7. 公网 HTTPS : ${ST_PUBLIC_HTTPS}"
echo "  8. 上游余额   : ${ST_BALANCE}"
echo "  9. 卡密库状态 : ${ST_DB}"
echo " 10. 自动热备   : ${ST_BACKUP}"
echo "============================================================"

if [[ "${CRITICAL_ERRORS}" -gt 0 ]]; then
  echo "❌ 存在 ${CRITICAL_ERRORS} 项关键异常，请按上方提示排查。"
  exit 1
fi

echo "🎉 部署与全项检查全部通过！访问地址：https://${DOMAIN}/"
if [[ -n "${ADMIN_PATH:-}" ]]; then
  echo "🔒 私密作废页（建议存书签）：https://${DOMAIN}/${ADMIN_PATH}"
  if [[ -n "${NEW_ADMIN_TOKEN:-}" ]]; then
    echo "🔑 首次生成的管理口令（打开页面粘一次即记住）：${NEW_ADMIN_TOKEN}"
  fi
fi
echo "💡 生成可下载卡密文件：bash ${SCRIPT_DIR}/gen_codes.sh 20 \"批次备注\""
exit 0
