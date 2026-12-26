# Google 账号验证、短链提取与短信处理模块 (`tools/google_qr_sms`)

高内聚、低耦合的单一收口模块（承接 **`https://gemini.easyeverything.cn/`**，与主站 `tools/google_login` :8088 物理隔离；已彻底移除无关的 iPhone 自动验证定时任务，仅保留必要职责）：

- **公网入口与端口**：`https://gemini.easyeverything.cn`（本机 `127.0.0.1:8089`，`tunnel/frpc.toml` 映射 `8089 -> 18089`）
- **密钥台账与账号目录**：沿用 `logs/google_checkin_audit.db`（前缀 `GM-`）与 `W:\temp\google_checkin_accounts`，平滑承接全部历史订单与存量密钥

---

## 一、模块化职责分工（每个文件只管自己的一小块）

| 模块 | 唯一职责 | 依赖关系 |
| :--- | :--- | :--- |
| [`web_server.py`](./web_server.py) + [`static/index.html`](./static/index.html) | 客户前台双 Tab 服务：Tab 1 **提交验证**（含选填联系 QQ + 完整 `gv` 人机缩放交互 + 受理成功页补填/更新 QQ）；Tab 2 **查询进度**（本地自动预填最近密钥/邮箱 + 随时补填/更新联系 QQ）；内置**单 IP 滑动窗口防刷中间件**与**验证入队终态归类**；不暴露任何内部代理/发信术语 | 复用 `tools.google_login` 登录与 WS 底座 + `key_store.py` |
| [`key_store.py`](./key_store.py) | `GM-` 验证密钥、客户联系 QQ（`contact_qq`）、入队方式（`entry_mode`）、待处理队列、按 QQ 反查与进度查询台账（`CheckinKeyStore`） | 仅复用 `tools.google_login.key_store.KeyStore` |
| [`ops_stats.py`](./ops_stats.py) | 本地运营统计与待处理验证队列概览（含客户联系 QQ 与入队方式） | 复用 `tools.google_login.ops_stats` + `key_store.py` |
| [`parser.py`](./parser.py) | 短链白名单校验、`sms:`/`smsto:`/`intent:` 与 `MTflnb` XSSI 解析、美区目标号判定（`classify_sms_target`） | 纯标准库（零外部依赖） |
| [`extractor.py`](./extractor.py) | 无头移动端打开 `g.co/verify/...` 并三通道提取 `(recipient, body)` | 仅依赖 `parser.py` + Playwright |
| [`profile_sms.py`](./profile_sms.py) | 已登录目录 → 拉取验证短链 + 解析出收信号码与正文（不碰登录、不碰发信） | 复用 `tools/antigravity_verify_link.py` + `extractor.py` + `parser.py` |
| [`textverified_sender.py`](./textverified_sender.py) | TextVerified API v2 鉴权、复用/租用 `googlesend` 1 天实卡、`POST /api/pub/v2/sms/send` | 仅依赖 `parser.py` + `httpx` |
| [`run.py`](./run.py) | 直接改顶部 `URL` 即可单独测试已知短链解析/发信 | 调 `extractor` + `parser` (+ 可选 `textverified_sender`) |

### 验证终态入队规则与安全防刷边界
- **终态归类（业务边界收口于 `web_server.py` + `key_store.py`，零侵入 `login.py`）**：
  - **已受理入队（绿页）**：登录成功（`entry_mode=logged_in`，已有本地会话目录），或凭据有效并已抵达目标验证页（`entry_mode` 记为 `qr_verify` / `unsupported_challenge` / `phone_input_missing`，后台凭已存档账密接手过验证）。未填联系 QQ 时在结果页和查询页均高亮引导一键补填（`POST /api/contact_qq`）。
  - **未入队 / 不可办理（红页）**：账号密码错误、账号不存在、缺 2FA/辅助邮箱、人机未完、超时或取消，以及账号已停用/封禁（`account_disabled` 明确提示无法办理）。
- **单 IP 频率限制（HTTP 中间件统一防刷）**：
  - 写接口（`POST /api/tasks`、`POST /api/progress`、`POST /api/contact_qq`）默认每 IP 每分钟上限 `30` 次；常规静态/查询请求默认 `180` 次/分；内存表上限 `2000` 键并自动驱逐过期项，超限返回 `429` + `Retry-After`，且同一 IP 限流审计日志按 30 秒窗口自动折叠汇总（防单 IP 连点或刷量把日志刷屏）。前端「查询当前进度」同步内置防并发锁与 3 秒同凭据短冷却。
  - 如需在公网反代层进一步挡住 L3/L4 大流量洪泛，可在云服务器 Nginx `server` 前加两行 `limit_req_zone $binary_remote_addr zone=gverify:10m rate=10r/m;` 与 `limit_req zone=gverify burst=10 nodelay;` 即可，应用层代码无需改动。

---

## 二、日常运维与运行命令

```powershell
# 1) 启动前台客户提交验证与查进度服务（https://gemini.easyeverything.cn / http://127.0.0.1:8089）
python tools/google_qr_sms/web_server.py

# 2) 生成 GM- 验证密钥 / 查看待处理队列（含联系 QQ 与入队方式）/ 按 QQ 反查 / 更新办理结果
python tools/google_qr_sms/key_store.py --generate 20
python tools/google_qr_sms/key_store.py --pending
python tools/google_qr_sms/key_store.py --qq 123456789
python tools/google_qr_sms/key_store.py --approve GM-XXXX-XXXX-XXXX --msg "已处理完成"
python tools/google_qr_sms/key_store.py --reject GM-XXXX-XXXX-XXXX --msg "账号异常未通过"

# 3) 查看运营与待办队列统计
python tools/google_qr_sms/ops_stats.py

# 4) 后台从已登录目录拉取短链并解析收信号码与正文
python tools/google_qr_sms/profile_sms.py "W:\temp\google_checkin_accounts\xxx_gmail_com"

# 5) 或直接改 run.py 顶部 URL 测试已知短链解析 / TextVerified 发信（AUTO_RENT_NEW_CARD 默认 False）
python tools/google_qr_sms/run.py
```

### TextVerified 发信凭据配置（发短信时才需要）
复制 [`config.example.json`](./config.example.json) 为同目录下的 **`config.local.json`**（已被根目录 `.gitignore` 忽略），填入：
```json
{
  "textverified": {
    "api_key": "你的 X-API-KEY",
    "api_username": "你的 TextVerified 登录邮箱",
    "proxy": "http://127.0.0.1:7891"
  }
}
```
*(也可通过环境变量 `TEXTVERIFIED_API_KEY` / `TEXTVERIFIED_API_USERNAME` 传入。)*

---

## 三、实盘实证与纠偏记录（2026-12-25 ～ 12-26）

### 1. 稳定刷出美区短码（`244444` / `96831` / `22000` / `7664400` / `+1`）的真正条件
- **核心决定因素是干净的美国节点 IP（US IP）**，与登录页是中文还是英文**无关**。
  - **2026-12-26 实测纠偏（已证伪旧假设）**：此前 12-25 首次对比测试曾误以为必须用英文登录页（`?hl=en-US`）才能避免下发比利时 `+32460252xxx`；后续换用干净稳定的美区 IP 后实测证实，**中文登录与英文登录均可正常下发美区短码**，之前的比利时号系早期节点 IP 质量问题所致。已撤销对 `tools/google_login/login.py` 的英文 URL 改动，保持底层登录引擎零侵入。
- **操作防踩坑**：
  - 二维码原网页在发短信期间**切勿关闭或刷新**；同一条短链只解析一次。
  - 出现「人脸视频 + 扫码」双选项时直接免费人脸过一验，只剩扫码单选项时再发短信。
  - **短链提取路由实证（2026-12-26）**：Google 打开 `validation_url` 后会先落到 `path='/signin/continue'` 且查询参数带 `continue=https://accounts.google.com/uplevelingstep/selection`，并在该路径上提前 3～4 秒把二维码和 `g.co/verify/...` 渲染出来，之后才 `replaceState` 为 `/v3/signin/challenge/iap/qrcode`。[`tools/antigravity_verify_link.py`](../antigravity_verify_link.py) 已修复为严格按 `urlparse(url).path` 判定路由、并在 `/signin/continue` 渲染出短链/二维码时直接提取，避免被 `continue=` 误判成 `no_qr_option`。

### 2. TextVerified 购买、充值与 API 契约核验
- **唯一正确套餐**：`Rentals` → `Purchase New Rental` → **`Google (Send)`**（带 `Enhanced` 标签）→ **`1 Day`（\$2.00）**；**绝不勾选 `Custom Area Code`（+\$2.00）**。
- **避坑**：`Verifications` 里的 `Google (Send)`（\$1.50）与普通 `Rentals → Google`（\$1.40）均**不能主动发短信**；`30/90/365 Day` 默认勾选自动续费。
- **充值推荐**：农行外币信用卡走 `Card (Stripe)` 首充 **\$2.50** 试水，跑通后单笔 **\$50～\$100**；备用走 **LTC（\$5 起）** 或 **USDT-TRC20（\$20 起，永不退款）**。
- **发信号码规则（已对照现网 FAQ + 官方 Python SDK + 现网 Swagger v2 核验）**：`sendTo` 仅接受纯数字（无 `+` 号），支持官方 FAQ 列出的美区 Google 短码（`244444` / `96831` / `7664400` / `22000`）与去 `+1` 后的美区 10 位长号，其余非美区号码由 `parser.classify_sms_target()` 提前拦截。

---

## 四、运行测试

```powershell
$env:VIRTUAL_SHOP_LOG_DIR="-"
python -m pytest tools/google_qr_sms/test_google_qr_sms.py -v
```
