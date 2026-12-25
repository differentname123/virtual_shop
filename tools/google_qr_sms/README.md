# Google 美区登录与短链发信工具 (`tools/google_qr_sms`)

高内聚、低耦合、完全物理隔离的两步式工具（与 `tools/google_login` :8088、`tools/google_checkin` :8089 并列运行，互不干扰）：

- **独立端口**：`127.0.0.1:8090`（`tunnel/frpc.example.toml` 映射 `8090 -> 18090`）
- **独立密钥台账与前缀**：`logs/google_qr_sms_audit.db`（前缀 **`GQ-`**）+ `logs/google_qr_sms_audit.log`
- **独立浏览器目录**：`W:\temp\google_qr_sms_accounts`
- **一键清理**：后续不需要时删除整个 `tools/google_qr_sms/` 目录即可彻底移除。

---

## 一、模块化职责分工（每个文件只管自己的一小块）

| 模块 | 唯一职责 | 依赖关系 |
| :--- | :--- | :--- |
| [`parser.py`](./parser.py) | 短链白名单校验、`sms:`/`smsto:`/`intent:` 与 `MTflnb` XSSI 解析、美区目标号判定（`classify_sms_target`） | 纯标准库（零外部依赖） |
| [`extractor.py`](./extractor.py) | 无头移动端打开 `g.co/verify/...` 并三通道提取 `(recipient, body)` | 仅依赖 `parser.py` + Playwright |
| [`profile_sms.py`](./profile_sms.py) | **已登录目录 → 取短链 + 解析出收信号码与正文**（既可独立直跑脚本，也可被 Web 端第二步调用） | 复用 `tools/antigravity_verify_link.py` + `extractor.py` + `parser.py` |
| [`textverified_sender.py`](./textverified_sender.py) | TextVerified API v2 鉴权、复用/租用 `googlesend` 1 天实卡、`POST /api/pub/v2/sms/send` | 仅依赖 `parser.py` + `httpx` |
| [`key_store.py`](./key_store.py) | 独立 `GQ-` 密钥台账与第二步发信配额/留痕（`QrSmsKeyStore`） | 仅复用 `google_login.key_store.KeyStore` |
| [`web_server.py`](./web_server.py) + [`static/index.html`](./static/index.html) | 双 Tab Web 服务：Tab 1 复用登录底座（仅换英文入口 `hl=en-US`）；Tab 2 支持手工贴短链或从已登录账号自动取短链并解析发信 | 仅做薄组装，不复制登录/WS/OAuth 源码 |
| [`run.py`](./run.py) | 直接改顶部的 `URL` 即可单独测试已知短链解析/发信 | 调 `extractor` + `parser` (+ 可选 `textverified_sender`) |

---

## 二、明天充完值后的 3 步快速启用清单

### 1. 生成独立访问密钥（`GQ-`）
```powershell
python tools/google_qr_sms/key_store.py --generate 10
```

### 2. 配置 TextVerified API 凭据（充完值并在 `/api/configure` 打开 `Enable API` 后）
复制 [`config.example.json`](./config.example.json) 为同目录下的 **`config.local.json`**（已被 `.gitignore` 忽略，不会入 git），填入：
```json
{
  "textverified": {
    "api_key": "你的 X-API-KEY",
    "api_username": "你的 TextVerified 登录邮箱",
    "proxy": "http://127.0.0.1:7891"
  }
}
```
*(也可直接通过环境变量 `TEXTVERIFIED_API_KEY` / `TEXTVERIFIED_API_USERNAME` 传入。)*

### 3. 启动独立 Web 服务（或直接跑 `run.py`）
```powershell
# 启动独立双 Tab Web 服务（默认 http://127.0.0.1:8090）
python tools/google_qr_sms/web_server.py

# 或直接拿第一步保存好的登录目录一键提取短链并解析出收信号码与正文（不发短信）
python tools/google_qr_sms/profile_sms.py "W:\temp\google_qr_sms_accounts\xxx_gmail_com"

# 或直接改 run.py 里的 URL 单独测试已知短链解析/发信
python tools/google_qr_sms/run.py
```

> **安全默认策略**：`web_server.py` 和 `run.py` 中 `AUTO_RENT_NEW_CARD` 默认为 **`False`**（只复用你在 TextVerified 已买好的活跃 1 天卡，绝不静默扣 \$2.00）；等你手动测通第一张卡并确认要全自动买卡时，再改为 `True`。

---

## 三、实盘验证铁律（2026-12-25 抓包与后台实测沉淀）

### 1. 稳定刷出美区目标号（`244444` / `+1`）的 2 个必要条件
1. **登录走美国节点（US IP）+ 独立全新浏览器会话**（避免残留非美区 Cookie）。
2. **登录入口必须使用英文 URL（`?hl=en-US`）**——`web_server.py` 第一步已固定使用 `https://accounts.google.com/ServiceLogin?hl=en-US&continue=...`。
   - *A/B 实测实证*：同一美国节点（即使未开全局代理、仅智能分流），中文登录页下 Google `yIUmVe` 会给会话打标 `"CN"` 并下发比利时 `+32460252xxx`；改用 `?hl=en-US` 英文登录页后，即使登录后账号偏好自动变回中文界面，二维码依然正常下发美区目标号。
3. **防踩坑**：
   - 二维码原网页在发短信期间**切勿关闭或刷新**。
   - **同一条短链只解析一次**（重复打开会刷新验证码）；Web 端「仅解析查看」后点「发送上面这条已解析短信」会直接发送已解析结果，不会二次打开短链。
   - 出现「人脸视频 + 扫码」双选项时直接免费人脸过一验，只剩扫码单选项时再发短信。
   - **短链提取路由实证（2026-12-26）**：Google 打开 `validation_url` 后会先落到 `path='/signin/continue'` 且查询参数带 `continue=https://accounts.google.com/uplevelingstep/selection`，并在该路径上提前 3～4 秒把二维码和 `g.co/verify/...` 渲染出来，之后才 `replaceState` 变为 `/v3/signin/challenge/iap/qrcode`。[`tools/antigravity_verify_link.py`](../antigravity_verify_link.py) 已修复为严格按 `urlparse(url).path` 判定路由、并在 `/signin/continue` 渲染出短链/二维码时直接提取，避免被 `continue=` 误判成 `no_qr_option`。

### 2. TextVerified 购买与充值防坑速查
- **唯一正确套餐**：`Rentals` → `Purchase New Rental` → **`Google (Send)`**（带 `Enhanced` 标签）→ **`1 Day`（\$2.00）**；**绝不勾选 `Custom Area Code`（+\$2.00）**。
- **千万别买错**：
  - ❌ `Verifications` 里的 `Google (Send)`（\$1.50）：一次性收码，**不支持发短信**。
  - ❌ `Rentals` 里普通 `Google` / `Gmail`（\$1.40/天）：无 `(Send)`，只能收不能发。
  - ❌ `Rentals` 里 `30/90/365 Day`：**默认勾选自动续费**，且单卡同样撞谷歌 2～4 号上限。
- **充值推荐**：有农行外币信用卡先用 `Card (Stripe)` 充 **\$2.50** 试水，跑通后单笔 **\$50～\$100**（勿高频小额连刷防风控）；备用走 **LTC（\$5 起）** 或 **USDT-TRC20（\$20/\$100+ 起，须外加提币费保证精确金额到账，永不退款）**。
- **发信号码格式**：API `sendTo` 仅收纯数字（短码 `244444`；美区 10 位长号去掉 `+1` 传 10 位数字），已由 `parser.classify_sms_target()` 统一校验并拦截非美区号码。

---

## 四、运行测试

```powershell
$env:VIRTUAL_SHOP_LOG_DIR="-"
python -m pytest tools/google_qr_sms/test_google_qr_sms.py -v
```
