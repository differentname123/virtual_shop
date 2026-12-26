#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Hero-SMS 云端一键生成卡密并导出可下载 .txt 文件
#
# 用法：
#   1. 生成 20 张纯卡密（每行 1 张，直接上传 16688 / 链动小铺自动发卡）：
#      bash /root/virtual_shop/tools/hero_sms/deploy/gen_codes.sh 20 "16688第一批"
#   2. 生成 10 张并附带直达网址（适合闲鱼 / 微信私发）：
#      bash /root/virtual_shop/tools/hero_sms/deploy/gen_codes.sh 10 "微信散客" --url
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${TOOL_DIR}/../.." && pwd)"
VENV_PY="${TOOL_DIR}/venv/bin/python"
NGINX_AVAIL="/etc/nginx/sites-available/hero-sms"

if [[ $# -lt 1 || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  sed -n '4,12p' "$0"
  exit 0
fi

COUNT="$1"
if ! [[ "${COUNT}" =~ ^[1-9][0-9]*$ ]]; then
  echo "❌ 第 1 个参数必须是正整数张数，例如: bash $0 20 \"批次1\"" >&2
  exit 2
fi
shift

NOTE=""
WITH_URL=0
PLAN="google"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url)
      WITH_URL=1
      shift
      ;;
    --plan)
      if [[ $# -lt 2 || -z "${2:-}" ]]; then
        echo "❌ --plan 需要指定套餐名，例如: --plan google" >&2
        exit 2
      fi
      PLAN="$2"
      shift 2
      ;;
    *)
      if [[ -z "${NOTE}" ]]; then
        NOTE="$1"
      else
        NOTE="${NOTE} $1"
      fi
      shift
      ;;
  esac
done

if [[ ! -x "${VENV_PY}" ]]; then
  echo "❌ 未找到虚拟环境 ${VENV_PY}，请先运行 deploy.sh 完成初始化。" >&2
  exit 1
fi

DOMAIN="sms.easyeverything.top"
if [[ -f "${NGINX_AVAIL}" ]]; then
  DETECTED="$(awk '/^[[:space:]]*server_name[[:space:]]+/ {gsub(/;/, "", $2); print $2; exit}' "${NGINX_AVAIL}" 2>/dev/null || true)"
  [[ -n "${DETECTED}" ]] && DOMAIN="${DETECTED}"
fi

CMD=("${VENV_PY}" -m tools.hero_sms.cli gen --plan "${PLAN}" --count "${COUNT}" --out auto)
[[ -n "${NOTE}" ]] && CMD+=(--note "${NOTE}")
[[ "${WITH_URL}" -eq 1 ]] && CMD+=(--with-url "https://${DOMAIN}")

cd "${REPO_ROOT}"
OUTPUT="$("${CMD[@]}")"
echo "${OUTPUT}"

EXPORT_FILE="$(printf '%s\n' "${OUTPUT}" | awk -F': ' '/^# 已导出卡密文件: / {f=$2} END {print f}')"
if [[ -n "${EXPORT_FILE}" ]]; then
  echo ""
  echo "============================================================"
  echo "📥 下载卡密文件到你的 Windows 电脑（任选其一）："
  echo "  方式 1（PowerShell 一键下载到当前目录）："
  echo "    scp root@43.131.225.155:${EXPORT_FILE} ."
  echo "  方式 2（FinalShell / Xshell / Termius 左侧文件栏直接右键下载）："
  echo "    ${EXPORT_FILE}"
  echo "============================================================"
fi
