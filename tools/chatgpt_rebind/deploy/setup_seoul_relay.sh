#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# 首尔云服务器（43.131.225.155）中转转发一键配置脚本（frps + Nginx）
#
# 架构：客户浏览器 -> Cloudflare HTTPS (rebind.easyeverything.top)
#        -> 首尔 Nginx :80 -> 首尔 frps 127.0.0.1:18092 <-(TLS 7000)-> 你本机电脑 127.0.0.1:8092
#
# 特点：
#   - 极轻量：frps 仅约 15MB 内存（systemd 设 MemoryMax=128M），对同机其他服务零影响；
#   - 仅把 18092 绑定在 127.0.0.1，外部无法绕过 Cloudflare + Nginx 直连你的本机；
#   - 后续如果还要从你本机透传新工具到 .top 域名，共用同一个 frps，只需再加一段 Nginx 配置即可。
#
# 用法：
#   bash /root/virtual_shop/tools/chatgpt_rebind/deploy/setup_seoul_relay.sh --token "你的FRP令牌"
# ==============================================================================

FRP_VERSION="0.72.0"
DOMAIN="rebind.easyeverything.top"
FRPS_PORT="7000"
REMOTE_PORT="18092"
FRP_TOKEN=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --token)
      FRP_TOKEN="${2:-}"
      shift 2
      ;;
    --domain)
      DOMAIN="${2:-}"
      shift 2
      ;;
    --frps-port)
      FRPS_PORT="${2:-}"
      shift 2
      ;;
    --remote-port)
      REMOTE_PORT="${2:-}"
      shift 2
      ;;
    -h|--help)
      sed -n '4,18p' "$0"
      exit 0
      ;;
    *)
      echo "❌ 未知参数: $1" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NGINX_SRC="${SCRIPT_DIR}/chatgpt-rebind.nginx.conf"
NGINX_AVAIL="/etc/nginx/sites-available/chatgpt-rebind"
NGINX_ENABLED="/etc/nginx/sites-enabled/chatgpt-rebind"
FRPS_BIN="/usr/local/bin/frps"
FRPS_CONF="/etc/frp/frps.toml"
FRPS_SVC="/etc/systemd/system/frps.service"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "❌ 请使用 root 身份执行本脚本" >&2
  exit 1
fi

if [[ -z "${FRP_TOKEN}" ]]; then
  if [[ -f "${FRPS_CONF}" ]]; then
    FRP_TOKEN="$(awk -F'"' '/^[[:space:]]*auth\.token[[:space:]]*=/ {print $2; exit}' "${FRPS_CONF}" || true)"
  fi
fi

if [[ -z "${FRP_TOKEN}" ]]; then
  echo "❌ 缺少 --token 参数（请传入与本机 tools/chatgpt_rebind/tunnel/frpc.toml 中一致的 token）" >&2
  exit 1
fi

echo "============================================================"
echo "▶ 1. 安装 / 核对 frps (${FRP_VERSION})"
echo "============================================================"
ARCH_RAW="$(uname -m)"
case "${ARCH_RAW}" in
  x86_64|amd64) FRP_ARCH="amd64" ;;
  aarch64|arm64) FRP_ARCH="arm64" ;;
  *) echo "❌ 不支持的 CPU 架构: ${ARCH_RAW}" >&2; exit 1 ;;
esac

NEED_INSTALL=1
if [[ -x "${FRPS_BIN}" ]]; then
  CUR_VER="$("${FRPS_BIN}" --version 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
  if [[ "${CUR_VER}" == "${FRP_VERSION}" ]]; then
    echo "✅ frps ${CUR_VER} 已安装，跳过下载"
    NEED_INSTALL=0
  else
    echo "ℹ️ 检测到已有 frps (${CUR_VER:-unknown})，升级为 ${FRP_VERSION} 以与本机 frpc 对齐..."
  fi
fi

if [[ "${NEED_INSTALL}" -eq 1 ]]; then
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "${TMP_DIR}"' EXIT
  TAR_NAME="frp_${FRP_VERSION}_linux_${FRP_ARCH}.tar.gz"
  URL_DIRECT="https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${TAR_NAME}"
  URL_MIRROR="https://ghfast.top/${URL_DIRECT}"
  if ! curl -fsSL --connect-timeout 15 --max-time 90 "${URL_DIRECT}" -o "${TMP_DIR}/${TAR_NAME}"; then
    echo "⚠️ GitHub 直连下载失败，切换镜像源..."
    curl -fsSL --connect-timeout 15 --max-time 90 "${URL_MIRROR}" -o "${TMP_DIR}/${TAR_NAME}"
  fi
  tar -xzf "${TMP_DIR}/${TAR_NAME}" -C "${TMP_DIR}"
  install -m 755 "${TMP_DIR}/frp_${FRP_VERSION}_linux_${FRP_ARCH}/frps" "${FRPS_BIN}"
  echo "✅ frps ${FRP_VERSION} 已安装至 ${FRPS_BIN}"
fi

echo "============================================================"
echo "▶ 2. 写入 frps 配置与 systemd 守护服务"
echo "============================================================"
mkdir -p /etc/frp
cat > "${FRPS_CONF}" <<EOF
# 首尔服务器内网穿透中转端配置（仅映射本机 127.0.0.1，外部流量一律经 Cloudflare + Nginx 进入）
bindAddr = "0.0.0.0"
bindPort = ${FRPS_PORT}
proxyBindAddr = "127.0.0.1"

auth.method = "token"
auth.token = "${FRP_TOKEN}"

transport.tls.force = true

# 允许映射的本机回环端口段（18092 供 chatgpt_rebind 使用，预留 18000-18199 供后续本机工具扩展）
allowPorts = [
  { start = 18000, end = 18199 }
]
EOF
chmod 600 "${FRPS_CONF}"

cat > "${FRPS_SVC}" <<EOF
[Unit]
Description=FRP Server (Seoul Relay for Local Tools)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=${FRPS_BIN} -c ${FRPS_CONF}
Restart=always
RestartSec=3
MemoryMax=128M
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable frps.service >/dev/null 2>&1 || true
systemctl restart frps.service
sleep 1
systemctl is-active --quiet frps.service && echo "✅ frps.service 运行正常 (监听端口 ${FRPS_PORT})"

# 若服务器启用了 ufw，自动放行 frps 控制端口
if command -v ufw >/dev/null 2>&1 && ufw status | grep -qi "Status: active"; then
  ufw allow "${FRPS_PORT}/tcp" >/dev/null 2>&1 || true
  echo "✅ ufw 已放行 TCP ${FRPS_PORT}"
fi

echo "============================================================"
echo "▶ 3. 部署独立 Nginx 转发配置 (${DOMAIN} -> 127.0.0.1:${REMOTE_PORT})"
echo "============================================================"
if [[ ! -f "${NGINX_SRC}" ]]; then
  echo "❌ 找不到 Nginx 模板: ${NGINX_SRC}" >&2
  exit 1
fi

sed -e "s/rebind\.easyeverything\.top/${DOMAIN}/g" \
    -e "s/127\.0\.0\.1:18092/127.0.0.1:${REMOTE_PORT}/g" \
    "${NGINX_SRC}" > "${NGINX_AVAIL}"
ln -sfn "${NGINX_AVAIL}" "${NGINX_ENABLED}"

nginx -t
systemctl reload nginx
echo "✅ Nginx 配置校验通过并已平滑重载"

echo ""
echo "============================================================"
echo "🎉 首尔服务器中转转发已就绪！"
echo "  - 中转入口域名 : https://${DOMAIN}"
echo "  - 隧道控制端口 : TCP ${FRPS_PORT} (TLS + Token 鉴权)"
echo "  - 转发目标端口 : 127.0.0.1:${REMOTE_PORT} (仅本机回环可见)"
echo ""
echo "⚠️ 最后请务必确认一步（在腾讯云轻量服务器网页控制台）："
echo "   进入【防火墙】-> 添加规则：允许 TCP 端口 ${FRPS_PORT}（来源 0.0.0.0/0，备注 frps）"
echo "   放行后，你本机重启 tools/chatgpt_rebind/run.py，控制台出现「公网穿透已连通」即全线打通！"
echo "============================================================"
