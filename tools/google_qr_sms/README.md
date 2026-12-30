# Google 账号验证、短链提取与短信处理模块 (`tools/google_qr_sms`)

高内聚、低耦合的单一收口模块（承接 **`https://gemini.easyeverything.cn/`**，与主站 `tools/google_login` :8088 物理隔离；已彻底移除无关的 iPhone 自动验证定时任务，仅保留必要职责）：

- **公网入口与端口**：`https://gemini.easyeverything.cn`（本机 `127.0.0.1:8089`，`tunnel/frpc.toml` 映射 `8089 -> 18089`）
- **仅本机管理台 & 自动化回写接口**：随 `web_server.py` 同进程自动启动于 **`http://127.0.0.1:8090`**（不配置 frpc 穿透，且中间件拒绝一切非本机来源与反代转发头，公网物理不可达）。统一使用 4 个规范状态码：`processing`（处理中）、`approved`（验证已通过）、`verified_disabled`（验证已通过 · 账号被封，内置按拍前规则不予退款默认话术）、`rejected`（无法办理）；既支持浏览器 `Ctrl+V` 传图更新，也支持后续自动化直接调用 `GET /api/admin/orders?status=processing` + `POST /api/admin/orders/update` 或进程内 `CheckinKeyStore.save_review_update(..., image_bytes=...)` / `image_path=...`
- **密钥台账与账号目录**：沿用 `logs/google_checkin_audit.db`（前缀 `GM-`）、证据截图目录 `logs/google_checkin_evidence/` 与 `W:\temp\google_checkin_accounts`，平滑承接全部历史订单与存量密钥

---

## 一、三模块正交分工（每个模块只管自己的输入与输出）

| 模块 | 包含文件 | 唯一职责（输入 → 输出） | 依赖边界 |
| :--- | :--- | :--- | :--- |
| **1. 客户接单、同会话反重力授权取 RT、本机审核台与自动过验定时任务** | [`web_server.py`](./web_server.py) + [`auto_worker.py`](./auto_worker.py) + [`static/index.html`](./static/index.html) + [`static/admin.html`](./static/admin.html) + [`key_store.py`](./key_store.py) | 客户前台登录登记并在登录成功后**同会话自动触发反重力 OAuth 授权**（遇 2FA/弹窗直接由用户当场完成），将长期凭证 `antigravity_rt` 原子绑定到对应卡密（1 卡密 = 1 账号 = 1 RT）；同进程 `127.0.0.1:8090` 仅本机审核后台；同进程 `AutoVerifyWorker` 每 60s 串行优先凭 RT 纯接口探测反重力待办单（无需验证/封禁 0 浏览器返回；确需扫码才开目录直达验证页跳过浏览器 OAuth，人脸双选项自动跳过、仅实锤通过才改前台为 `approved`） | 复用 `tools.google_login` 通用登录/交互引擎（零反向依赖）与 `tools.antigravity_verify_link` RT/OAuth 单一真源 |
| **2. 短链提取与解析** | [`parser.py`](./parser.py) + [`extractor.py`](./extractor.py) + [`profile_sms.py`](./profile_sms.py) + [`run.py`](./run.py) | 已登录目录（`profile_sms.py`）或手头短链（`run.py`） → 输出 `(收信号码, 短信正文, 是否美区可发)` | **零依赖接单网站与发短信** |
| **3. 美区发短信** | [`textverified_sender.py`](./textverified_sender.py) | 查余额与已买/可用号码清单；接收 `(目标号码, 短信正文)`，已有卡不设死白名单直接实测，支持排除被 Google 拉黑的卡；严格遵守**确定性买卡原则**（仅在确凿无卡或全卡确证失效/限额时才花 \$2.00 自动买新卡，任何不明报错或非美区目标号均暂停打印疑问等你介入） | 仅调 `parser.py` 清洗目标号格式；**零依赖浏览器与网站** |
| **4. 线上接码客户端（全量登录自动接码）** | [`online_sms_client.py`](./online_sms_client.py) | 管理本地 `HS-` 卡密池（`logs/online_sms_codes.txt`，消耗留痕 `logs/online_sms_codes_used.jsonl`）并对接线上 `https://sms.easyeverything.top/`（`/api/health`、`/api/sms/acquire`、`/api/sms/poll`）；`web_server.py` 当前开启 `AUTO_LOGIN_SMS_FALLBACK_ENABLED = True` + `AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS = True`（因开启同会话反重力授权，仅当接码通过且账号确认停用并拍到含邮箱图时自动结单为 `verified_disabled` 并挂客户图，普通登录成功不抢跑改态）：对全量订单在登录阶段触发 `/challenge/iap/qrcode`（可换手机号）或自由输手机号页时，客户留在本页等待约 1~2 分钟，后台最多尝试 5 次线上接码（拒号不等 2 分钟换新卡密，单次等码 60 秒，遇限额锁定或 `/challenge/ipp/` 锁原绑号立刻止损；客户中途离场则无缝转后台跑完并升级登录态）；接码通过先原地拍带客户邮箱截图存入证据相册再继续反重力授权与验证页预检，绝不污染 `AutoVerifyWorker` 的 `auto_status` 与 `auto_attempts` | **零依赖浏览器与接单页面**；登录模块仅通过可选注入接口调用，零反向依赖 |

### 验证终态入队规则与安全防刷边界
- **终态归类（业务边界收口于 `web_server.py` + `key_store.py`，零侵入 `login.py`）**：
  - **已受理入队（绿页）**：登录成功（`entry_mode=logged_in`，已有本地会话目录），或凭据有效并已抵达目标验证页（`entry_mode` 记为 `qr_verify` / `unsupported_challenge` / `phone_input_missing`，后台凭已存档账密接手过验证）。未填联系 QQ 时在结果页和查询页均高亮引导一键补填（`POST /api/contact_qq`）。
  - **未入队 / 不可办理（红页）**：账号密码错误、账号不存在、缺 2FA/辅助邮箱、人机未完、超时或取消，以及账号已停用/封禁（`account_disabled` 明确提示无法办理）。
- **单 IP 频率限制（HTTP 中间件统一防刷）**：
  - 写接口（`POST /api/tasks`、`POST /api/progress`、`POST /api/progress/image`、`POST /api/contact_qq`）默认每 IP 每分钟上限 `30` 次；常规静态/查询请求默认 `180` 次/分；内存表上限 `2000` 键并自动驱逐过期项，超限返回 `429` + `Retry-After`，且同一 IP 限流审计日志按 30 秒窗口自动折叠汇总（防单 IP 连点或刷量把日志刷屏）。前端「查询当前进度」同步内置防并发锁与 3 秒同凭据短冷却。
  - 如需在公网反代层进一步挡住 L3/L4 大流量洪泛，可在云服务器 Nginx `server` 前加两行 `limit_req_zone $binary_remote_addr zone=gverify:10m rate=10r/m;` 与 `limit_req zone=gverify burst=10 nodelay;` 即可，应用层代码无需改动。

---

## 二、日常运维与运行命令

```powershell
# 模块 1：启动前台网站 & 查看/处理待办队列
python tools/google_qr_sms/web_server.py
python tools/google_qr_sms/key_store.py --pending
python tools/google_qr_sms/key_store.py --key GM-XXXX-XXXX-XXXX
python tools/google_qr_sms/key_store.py --check-rt GM-XXXX-XXXX-XXXX
python tools/google_qr_sms/key_store.py --qq 123456789
python tools/google_qr_sms/key_store.py --approve GM-XXXX-XXXX-XXXX

# 串联运行（改 run.py 顶部二选一：填 PROFILE_DIR 走目录取链，或填 SHORT_URL 跳过目录直接发）
# 测试期默认 SHOW_BROWSER=True + KEEP_SUCCESS_WINDOW_OPEN=True（桌面跳到「身份验证成功」后尝试展开右上角并保留窗口，由你亲自检查/截图后手动关闭）+ DEBUG=True
# 每次运行无论成败均自动追加全变量结构化记录到 logs/google_qr_sms_runs.jsonl（发信/租卡流水另记 logs/textverified_sms.jsonl）
python tools/google_qr_sms/run.py

# 模块 2 单独纯解析（不发短信）：改 profile_sms.py 顶部目录后运行
python tools/google_qr_sms/profile_sms.py

# 模块 3 单独查余额/已买可用号码，或手动指定号码+正文发短信
python tools/google_qr_sms/textverified_sender.py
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
  - **桌面二维码原网页全程保活铁律（2026-12-28 实盘对比实证）**：手机短链侧发完短信看到 `devicephoneverification/success` **仅代表手机侧收到了短信**，并不会直接把账号标为已过验（哪怕号码已被 Google 限次拒收，手机侧依然会跳 `success`！）；真正的裁决只推送给**生成该二维码的桌面原网页**：
    - 通过：自动先跳 `/uplevelingstep/spinner`（约 11 秒）再落到 `developers.google.com/gemini-code-assist/auth/auth_success_gemini`，随后 Cloud Code 接口变为 `no_verification_needed`；
    - 账号已封：跳至 `/disabled` 或「访问权限已被锁定」；
    - **号码/设备验证次数过多（2026-12-28 实盘实证）**：跳至 `/v3/signin/challenge/iap/error`（中文「请尝试换部设备或换个电话号码进行验证 / 您在扫描二维码时使用的设备或电话号码用于验证的次数过多」；英文 `Try using another device or phone number to verify / has been used too many times for verification`）。[`tools/antigravity_verify_link.py`](../antigravity_verify_link.py) 现已 1 秒内即时捕获并返回 `phone_limit_exceeded` + 截证；[`run.py`](./run.py) 方式 1 会自动把被拒的已有卡写入 **6 小时冷却跳过清单**（`logs/google_rejected_cards.json`），零花费预检后优先切下一张已有活跃卡（\$0）或最多自动新租 **1 张**新卡重试（冷却满 6h 后允许再试一次老卡验证是否恢复）；若刚新租的新卡首单依然报次数过多则立即触发 `suspected_ip_or_env_limit` 硬熔断停止且不拉黑新卡，严防代理 IP/账号风控引发连环烧卡。
  - **人脸/自拍双选项一验自动识别与暂停（2026-12-28 省卡保护）**：当账号落到 `/uplevelingstep/selection` 且出现「使用您的手机自拍 / Take a selfie with your phone」等人脸视频选项（或 ≥ 2 个验证选项，兼顾冷门语种 Fail-Closed）时，[`run.py`](./run.py) 默认开启 **`STOP_ON_FACE_OPTION = True`**，会在点击扫码之前立刻暂停、保存现场截图（`*_face_verify_option_*.png`）、写入 `logs/google_qr_sms_runs.jsonl`（`final_status="face_verify_available"`）并打印醒目提示（**0 短信消耗、0 购卡风险**），方便先联系客户自行免费过人脸一验，过完后再跑二验扫码（单号成本从 ¥14.50 降回 ¥7.25）。若账号已处于纯扫码单选项则不受影响直接过；如需强行烧短信过一验，把 `run.py` 顶部 `STOP_ON_FACE_OPTION` 改为 `False` 即可。
  - **一验 → 二验连续验证实证（2026-12-28 实盘实证）**：当关闭 `STOP_ON_FACE_OPTION` 从 `/uplevelingstep/selection` 强走短信扫码时，第 1 条短信过后桌面虽会跳到 `auth_success_gemini`（仅代表一验通过），但 Cloud Code 接口紧接着会返回 `validation_required`（触发二验）。[`tools/antigravity_verify_link.py`](../antigravity_verify_link.py) 现已改为**先跑 Cloud Code 复核、确认彻底放行（`ok`）后才等待右上角头像渲染并保留窗口**；若复核仍为 `validation_required` 则不误留假完成窗口，由 [`run.py`](./run.py) 在 `AUTO_CONTINUE_SECOND_VERIFY=True` 下保留刚立功的活跃卡自动再跑 1 轮完成二验（硬上限 1 次，防死循环）。
  - **短链提取路由实证（2026-12-26）**：Google 打开 `validation_url` 后会先落到 `path='/signin/continue'` 且查询参数带 `continue=https://accounts.google.com/uplevelingstep/selection`，并在该路径上提前 3～4 秒把二维码和 `g.co/verify/...` 渲染出来，之后才 `replaceState` 为 `/v3/signin/challenge/iap/qrcode`。[`tools/antigravity_verify_link.py`](../antigravity_verify_link.py) 已修复为严格按 `urlparse(url).path` 判定路由、并在 `/signin/continue` 渲染出短链/二维码时直接提取，避免被 `continue=` 误判成 `no_qr_option`。

### 2. TextVerified 购买、充值与 API 契约核验
- **唯一正确套餐**：`Rentals` → `Purchase New Rental` → **`Google (Send)`**（带 `Enhanced` 标签）→ **`1 Day`（\$2.00）**；**绝不勾选 `Custom Area Code`（+\$2.00）**。
- **避坑**：`Verifications` 里的 `Google (Send)`（\$1.50）与普通 `Rentals → Google`（\$1.40）均**不能主动发短信**；`30/90/365 Day` 默认勾选自动续费。
- **充值推荐**：农行外币信用卡走 `Card (Stripe)` 首充 **\$2.50** 试水，跑通后单笔 **\$50～\$100**；备用走 **LTC（\$5 起）** 或 **USDT-TRC20（\$20 起，永不退款）**。
- **发信号码规则（已对照现网 FAQ + 官方 Python SDK + 现网 Swagger v2 核验）**：`sendTo` 仅接受纯数字（无 `+` 号），支持官方 FAQ 列出的美区 Google 短码（`244444` / `96831` / `7664400` / `22000`）与去 `+1` 后的美区 10 位长号，其余非美区号码由 `parser.classify_sms_target()` 提前拦截。

### 3. 正常谷歌登录扫码页 → 切手机号收码实号 DOM 实证（2026-12-29，实号 `lousteauweitzel@gmail.com` + `ttyrqy300187444@gmail.com`）
- **两类扫码页的本质区分（极其关键）**：
  - **`/v3/signin/challenge/iap/qrcode`（`lousteauweitzel@gmail.com` 实测，Any Phone 允许绑定任意新号）**：点击 `试试其他方式`（英文 `Try another way`）后经约 2.5～4 秒 SPA 过渡直达 `/v3/signin/challenge/iap?TL=...&cid=6`（无中间选方式菜单），可输入新手机号接码。**禁止**直接 `goto` 回 `/challenge/iap/qrcode`（实测返回 HTTP 500）。
  - **`/v3/signin/challenge/ipp/qrcode`（`ttyrqy300187444@gmail.com` 实测，Preregistered Phone 锁死原绑手机号尾号 `••• ••• •09`）**：扫码页正文明确限定「在号码为 `••• ••• •09` 的手机上扫描」，底部还可能出现圆形 `向下滚动 / Scroll down` 浮层遮挡 `试试其他方式`；点开后实测 `cid=7 → 8 → 9` 只会在 `/challenge/ipp/qrcode` 与 `/challenge/ipp/consent`（给原绑尾号 `•09` 发短信）之间死循环，**绝无新手机号输入框**。代码现已在入口秒级识别 `/challenge/ipp/` 或锁尾号文案，0 耗卡直接退出留给人工。
- **底部滚动遮罩处理**：在 `/challenge/iap/qrcode` 点击 `试试其他方式` 前，若检测到 `button[aria-label*="向下滚动"]` / `Scroll down` 浮层按钮则先点开再点切换，防止点击被淡出遮罩吞掉。
- **过验后两种成功终态统一自动留证**：短信验证提交通过后，若进入个人页并确认截图露出客户邮箱，自动更新前台为 `approved`（验证已通过）并附带截图；若 Google 明确跳转「账号已停用 / 账号已被锁定」（`/disabled` 或停用/锁定文案）且截图露出客户邮箱，同样视为验证完成，自动保存停用/锁定截图并更新前台为 `verified_disabled`（验证已通过 · 账号被封，内置不予退款标准话术）。
- **直接输入 `+区号+号码` 自动切国旗**：手机号输入框为语言无关的 `input#phoneNumberId`（`type="tel"`）。实测直接输入美国 `+1`、波兰 `+48`、英国 `+44`、希腊 `+30` 完整国际号，Google 均自动识别区号并切换左侧国旗，**无需任何国家下拉框匹配逻辑**。号码格式无效时停留在 `/challenge/iap` 并提示「抱歉，Google 未能识别出您输入的电话号码。请核对国家/地区及电话号码。」。
- **验证码输入框真实选择器（关键纠偏）**：提交有效号码进入 `/v3/signin/challenge/iap/verify?TL=...&cid=6` 后，页面 `G-` 为输入框外视觉前缀，真实输入框为语言无关的 **`input#idvAnyPhonePin`**（`name="pin"`, `type="tel"`, `autocomplete="off"`，非历史 `idvPin`）。填错验证码后停留在 `/verify` 提示「验证码错误，请重试。」。
- **退回改号与限额锁定铁律（关键纠偏）**：
  - **绝不可点击 `/challenge/iap/verify` 页的「试试其他方式」**：实测该按钮不会退回输号页，而是直接推进 `cid` 并跳入 `/v3/signin/challenge/iap/error` 触发账号/会话级限额锁定（`id="assistiveActionOutOfQuota"`，中文「尝试的失败次数过多 / 失败的尝试次数过多，暂时无法登录。请过几小时后重试。」；英文 `Too many failed attempts / Unavailable because of too many failed attempts. Try again in a few hours.`），且同步将输号页 `下一步 / Next` 按钮置灰禁用。
  - **正确退回路径**：首次进入 `/challenge/iap` 时保存原始带 `TL=` 的输号页 URL；60 秒未收到短信或验码未过时直接 `page.goto(phone_input_url)` 回到输号页换新卡密重试（最多统一 5 次）；若页面出现 `#assistiveActionOutOfQuota`、`/challenge/iap/error`、限额提示文案或提交按钮被置灰禁用，立刻止损停止不再消耗剩余卡密。
  - **旧报错防早判**：退回 `/challenge/iap` 或二次试号时，上一次失败的 `[role="alert"]` 仍短暂残留在 DOM 中直至本次 RPC 返回，`_wait_state_change` 对提交前已存在的旧报错强制顺延等待（≥ 3 秒且等进度条消失），防止抢跑误判新号码被拒。
  - **待下次未锁定新号补完的最后一步**：本次因先故意测试错码并点击 `/verify` 页的「试试其他方式」触发了该测试号数小时限额锁定，后续拿未锁定测试号时可直接走「正常收码 → 填入 `idvAnyPhonePin` → 验证登录后跳转与邮箱截图留证」闭环。

### 4. 美国登录 → 香港 7892 副端口降级低成本短链过验实证（2026-12-30，实号 `xavierdavid35@hotmail.com`）
- **单客户端双端口并发方案**：利用自由猫（FlClash/Mihomo 内核）自带的覆写脚本（`scripts/880001.js`）为同一客户端新增 `127.0.0.1:7892` 香港自动故障转移端口，与界面控制的 `127.0.0.1:7891`（美国）24 小时并发运行、互不干扰。
- **跨区零掉线 + 低成本过验实测通过**：使用美国 `7891` 登录并获取的反重力长期凭证（RT）与本地 Chrome 目录，直接切到香港 `7892` 刷新 RT、查 Cloud Code 并打开验证页——全程零掉线、零 2FA 拦截，约 10 秒生成香港短链（解析目标为非美区号 `+32`），交由 `qr.aipax.xyz` 11 秒回报 `VERIFIED`，桌面二维码页于 56 秒自动跳至 `auth_success_gemini`；且复核确认该测试号由一验双选项推进至二验。
- **前台预检 `/signin/continue` 扫脸误判纠偏**：实测发现 Google 在 `/signin/continue` 过渡路径即已渲染「扫描二维码 + 使用您的手机自拍」双选项，`inspect_antigravity_verify_page` 与 `login.py` 已收口为在 `/signin/continue` 同步判定人脸自拍选项，防止抢跑误标为 `qr_ready`。
- **正式后台双阶段策略与留痕**：`AutoVerifyWorker` 现按「**香港 7892 低成本 `aipax` 最多 3 次 → 美区 7891 `textverified` 租号发信最多 2 次**」自动级联，且不再依赖客户勾选的问题类型（凡已存 RT 且预检未处于扫脸/无需验证/封禁等终态的订单均自动纳入）；每次前台交互与后台尝试分别结构化留痕至 `logs/checkin_intake_audit.jsonl` 与 `logs/auto_verify_audit.jsonl`，方便直接查日志复盘。
- **香港低成本卡密列表池（热更新 + 用完自动作废）**：`aipax_qr_verify.py` 默认热读取 `logs/aipax_qr_cards.txt`（每行一张 `QR-` 卡密，随时追加保存即生效，无需重启）；每次过验从上往下扫描找到第一张可用卡，确认用完/失效（不含暂态冻结与暂停）即原子移出列表并向 `logs/aipax_qr_cards_retired.jsonl` 写入脱敏作废记录；列表耗尽后自动回落美区兜底。

---

## 四、运行测试

```powershell
$env:VIRTUAL_SHOP_LOG_DIR="-"
python -m pytest tools/google_qr_sms/test_google_qr_sms.py -v
```
