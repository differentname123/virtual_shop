#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Hero-SMS 售后溯源一键查证脚本（买家扯皮时直接输出完整时间线，可直接粘贴给 AI 分析）
#
# 用法：
#   1. 按卡密查：   bash /root/virtual_shop/tools/hero_sms/deploy/trace_code.sh HS-XXXX-XXXX-XXXX
#   2. 按手机号查： bash /root/virtual_shop/tools/hero_sms/deploy/trace_code.sh 2108200932
#   3. 输出 JSON：  bash /root/virtual_shop/tools/hero_sms/deploy/trace_code.sh HS-XXXX-XXXX-XXXX --json
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${TOOL_DIR}/../.." && pwd)"
VENV_PY="${TOOL_DIR}/venv/bin/python"
LOG_FILE="${REPO_ROOT}/logs/hero_sms.log"

if [[ $# -lt 1 || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  sed -n '4,11p' "$0"
  exit 0
fi

QUERY="$1"
shift

if [[ ! -x "${VENV_PY}" ]]; then
  echo "❌ 未找到虚拟环境 ${VENV_PY}，请先运行 deploy.sh 完成初始化。" >&2
  exit 1
fi

cd "${REPO_ROOT}"
"${VENV_PY}" -m tools.hero_sms.cli trace "${QUERY}" "$@"

# 非 JSON 模式下顺手附带该卡密前缀在滚动运行日志中的关联记录（如有）
IS_JSON=0
for arg in "$@"; do
  [[ "${arg}" == "--json" ]] && IS_JSON=1
done

if [[ "${IS_JSON}" -eq 0 && -f "${LOG_FILE}" ]]; then
  PREFIX="$(printf '%s' "${QUERY}" | tr '[:lower:]' '[:upper:]' | cut -c1-8)"
  if [[ "${#PREFIX}" -ge 6 ]]; then
    MATCHES="$(grep -F "${PREFIX}" "${LOG_FILE}" 2>/dev/null | tail -n 20 || true)"
    if [[ -n "${MATCHES}" ]]; then
      echo ""
      echo "---------------- 关联运行日志 (hero_sms.log) ----------------"
      printf '%s\n' "${MATCHES}"
    fi
  fi
fi
