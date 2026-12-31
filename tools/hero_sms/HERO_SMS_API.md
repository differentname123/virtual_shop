# Hero-SMS 官方 API 实证协议速查

> 本文档整理自 `https://hero-sms.com/api` 官方 OpenAPI 3.2.0 规范（`api-en.json`）与 2026-12 实盘接口核验结果，供本模块维护与二次扩展查阅。

## 一、两套官方协议与鉴权方式

| 协议体系 | Base URL | 鉴权方式 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **SMS-Activate 兼容协议** | `https://hero-sms.com/stubs/handler_api.php` | Query 参数 `api_key={KEY}` | 查余额、买号（`getNumberV2`）、查码（`getStatusV2`）、改状态（`setStatus`）、查国家列表 |
| **Hero-SMS REST API v1** | `https://hero-sms.com/api/v1` | Header `Authorization: ApiKey {KEY}` | 实时送达率排行（`deliverability`）、实时分档报价与库存（`offers`）——旧版 `getPrices` 等统计接口已被官方标记为弃用 |

- **默认计价货币**：ISO `840`（**USD 美元**）；`156` = CNY，`978` = EUR。
- **官方双域名与容灾实证（2026-12-23 / 2026-12-31 两次实盘记录）**：
  - 官方主域名 `https://hero-sms.com` 曾因注册商（NiceNIC）加挂 `client hold` 导致全球 DNS 暂停解析（每次约半天~一天），期间官方 Telegram 频道（英文 `@herosms_tg` / 俄文 `@herosms_ru`）均明确通告切往同套 Cloudflare 与后台的官方备用域名 **`https://hero-sms.io`**（账户余额、API Key、接口协议完全一致）。
  - 本模块 `HeroSmsClient` 现已内置官方双域名（`https://hero-sms.com` ↔ `https://hero-sms.io`）自动切换与粘性锁定：**建连/DNS 失败时读写请求均可安全秒切备用域名；付费买号（`getNumberV2`）若发生已发包后的读超时（`ReadTimeout`）绝不重试，严防重复扣费**。也可通过环境变量 `HERO_SMS_FALLBACK_BASE_URLS` 或 `config.local.json` 的 `fallback_base_urls` 显式覆盖备用域名列表。

---

## 二、核心下单与接码流程（SMS-Activate 兼容协议）

### 1. 查询余额
```http
GET /stubs/handler_api.php?action=getBalance&api_key={KEY}
```
- 成功返回纯文本：`ACCESS_BALANCE:1.982`

### 2. 申请号码（优先使用 `getNumberV2`）
```http
GET /stubs/handler_api.php?action=getNumberV2&api_key={KEY}&service=go&country=15&maxPrice=0.30
```
- 可选参数：
  - `operator`：指定运营商，多个用英文逗号分隔且不加空格（如 `play,orange`）；不传表示不限。
  - `maxPrice`：最高可接受单价（USD，最低 `0.0067`）。**注意：Hero-SMS 无 `freePrice` 参数，防爆价必须使用 `maxPrice`（可选配 `fixedPrice=true`）。**
  - `phoneException`：排除指定号段前缀。
- 成功返回 JSON（关键字段已含 `countryPhoneCode`，可直接准确拆分国别区号与本地号）：
  ```json
  {
    "activationId": "635468024",
    "serviceCode": "go",
    "phoneNumber": "48799389809",
    "activationCost": 0.2581,
    "currency": 840,
    "countryCode": 15,
    "countryPhoneCode": 48,
    "canGetAnotherSms": true,
    "activationTime": "2026-02-18T16:11:33+00:00",
    "activationEndTime": "2026-02-18T18:11:23+00:00",
    "activationOperator": "play",
    "verificationType": "sms",
    "status": 4
  }
  ```
- 无号返回纯文本 `NO_NUMBERS`。
- **注意**：Hero-SMS 下单即进入等待收码状态（`status=4`），无需像部分老平台那样先发 `setStatus&status=1`。

### 3. 轮询验证码（`getStatusV2`）
```http
GET /stubs/handler_api.php?action=getStatusV2&api_key={KEY}&id={activationId}
```
- 已来码返回 JSON：
  ```json
  {
    "verificationType": "sms",
    "data": {
      "id": 12345,
      "phoneFrom": "Google",
      "code": "123456",
      "text": "G-123456 is your Google verification code.",
      "service": "go",
      "date": "2026-02-18T16:13:02+00:00",
      "type": "sms"
    }
  }
  ```
- 等待中返回 `STATUS_WAIT_CODE` 或 JSON 中 `data: null`；已关闭返回 `STATUS_CANCEL`。

### 4. 变更状态 / 取消退款（`setStatus`）
```http
GET /stubs/handler_api.php?action=setStatus&api_key={KEY}&id={activationId}&status={3|6|8}
```
- `status=3`：同一号码请求再收一条短信 → `200 ACCESS_RETRY_GET`
- `status=6`：确认激活完成 → `200 ACCESS_ACTIVATION`
- `status=8`：取消激活并退回余额 → `200 ACCESS_CANCEL`

#### 关键计费与防坑边界（HTTP 409）
1. **2 分钟强制冷却（`EARLY_CANCEL_DENIED`）**：买号后前 **120 秒**内调用 `status=8` 会被拒绝（`info.minActivationTime = 120`）。
2. **压哨来码抢救（`OTP_RECEIVED` / `NEW_OTP_RECEIVED`）**：点击取消瞬间若上游刚收到短信，会返回 `409` 且在 `info.data` 中携带已收到的验证码——**严禁直接丢弃，必须提取并展示给买家**。
3. **20 分钟超时窗口**：未收到短信的号码到期后自动关闭并退回余额；**只要没收到任何短信，手动取消（满 2 分钟）或到期取消均全额退款，只对真正收到短信的激活单扣费**。
4. **瞬态故障区分**：`429 RATE_LIMIT`、`5xx SERVER_ERROR`、网络超时属于瞬态故障，严禁误判为“已取消退款”或直接重复下单。

---

## 三、REST API v1 实时选品与报价端点

- **实时送达率统计**（对应前台看到的国家/运营商成功率）：
  ```http
  GET /api/v1/stats/deliverability?services[]=go&interval=12&successCount=medium&size=25&withOperators=false
  Authorization: ApiKey {KEY}
  ```
  - `interval`：仅支持 `12`（近 12 小时）或 `24`（近 24 小时）。
  - `successCount` 官方枚举：`low`（`<50` 次成功）、`medium`（`>=50` 次成功）、`high`（`>=500` 次成功）、`very_high`（`>=1000` 次成功）。
  - `size`：单次返回数量 `1~25`，已按 `successRate` 从高到低排好序。
- **实时分档报价与库存**：
  ```http
  GET /api/v1/activations/offers/sms?services=go&countries=15,117,39,36
  Authorization: ApiKey {KEY}
  ```
  - **2026-12-31 实盘防坑**：`prices.min` 只是目录理论起步价，可能对应 0 库存（`counts.defaultPrice=0`）；例如丹麦曾出现 `prices.min=0.1625` 但实际有货阶梯 `map` 最低价为 `0.3059`。判断预算上限是否可买**必须优先取 `map` 中 `count > 0` 的最小价格**。
- **单国家分运营商报价**：
  ```http
  GET /api/v1/activations/offers/sms/services/go/countries/15/operators
  Authorization: ApiKey {KEY}
  ```

---

## 四、Webhooks（可选进阶能力）

Hero-SMS 支持配置最多 3 个 HTTPS Webhook URL（`otp-incoming` 事件，3 秒超时，失败后 20–30 秒重试，来源 IP `84.32.223.53`、`185.138.88.87`）。
当前 MVP 刻意采用**按需轮询**架构，无需暴露公网 HTTPS 回调端点、无需维护回调密钥与去重队列，在 `frpc` 穿透或本机直连下零额外运维成本即可稳定工作。

---

## 五、实测核验的常用国家 ID（`action=getCountries`）

| 国家 ID | 国家/地区 | 国际区号 | 备注 |
| :--- | :--- | :--- | :--- |
| `15` | 波兰 Poland | `+48` | Google 实盘高送达率主力 |
| `117` | 葡萄牙 Portugal | `+351` | Google 性价比均衡主力 |
| `39` | 阿根廷 Argentina | `+54` | 备选高性价比 |
| `36` | 加拿大 Canada | `+1` | 超低价档（填号务必拆掉前导 `1`） |
| `172` | 丹麦 Denmark | `+45` | 欧洲高送达率备选 |
| `34` | 爱沙尼亚 Estonia | `+372` | 欧洲备选 |
| `86` | 意大利 Italy | `+39` | 欧洲备选 |
| `187` | 美国物理 USA | `+1` | 美国实体卡池 |
| `16` | 英国 United Kingdom | `+44` | 英国池 |
| `14` | 中国香港 Hong Kong | `+852` | 香港池 |
| `41` | 喀麦隆 Cameroon | `+237` | 低价非洲池 |
| `7` | 马来西亚 Malaysia | `+60` | 东南亚池 |
| `52` | 泰国 Thailand | `+66` | 东南亚池 |
