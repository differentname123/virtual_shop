# 高价值虚拟商品“零信任”动手自验实战手册 (`supply/SELF_VERIFICATION_LABS.md`)

> **核验基准日期**：`2026-12-11`  
> **核心理念**：**不看卖家发的任何截图，也不碰 1~2 分钱无商业价值的杂货**。只挑 `virtual_shop` 全库实测**高 GMV（高单价，或低单价 × 超高销量）**的 8 大核心赛道，每一项都给齐**可直接跑的开源项目、官方 CLI、DevTools 真实字段、Python 自检脚本与 Pass/Fail 硬红线**。  
> **配套知识库**：[`AGENTS.md`](../AGENTS.md) · [`BLUEPRINT.md`](../BLUEPRINT.md) · [`GREENLIGHT_PROXY_CATALOG.md`](./GREENLIGHT_PROXY_CATALOG.md) · [`FRAGILE_SERVICES_LIVENESS_MAP.md`](./FRAGILE_SERVICES_LIVENESS_MAP.md)

> [!IMPORTANT]
> **零信任质检四步法（所有实验室通用）**：
> 1. **买最小 1 份样本**：只用测试号/最小单次单位试错，绝不批量下单或开代理后再测；
> 2. **跑客观技术探针**：用开源检测脚本、官方客户端或浏览器的 F12 Network 原始 JSON 响应说话，**无视卖家 PDF/订单截图**；
> 3. **时间留存复查**：在 `T+24h` / `T+72h` / `T+7d` 做二次回测，专杀“首登正常、3 天拒付掉单”的黑卡与一次性消耗号；
> 4. **过线才开代理**：全部 Pass 才上架/对接，并写清售后边界。

---

## 一、8 大高价值赛道实操速查矩阵（`LAB-01` ~ `LAB-08`）

| 实验编号 | 实测高价值品类 | 库内真实商业价值（MongoDB 实测） | 试单成本 | 验证耗时 | 核心开源工具 / 官方 CLI / 技术探针 |
| :---: | :--- | :--- | :---: | :---: | :--- |
| **`LAB-01`** | **ChatGPT Plus / Go / Pro (5x·20x) & Codex 官方额度** | Plus 代充 `88,936` 单（`estGMV ≈ ¥969万`）· Pro 5x `¥695万` · Pro 20x `¥319万` · Go `401` 店 | `¥27 ~ ¥110` | `15 分钟` + `7天复核` | 浏览器 F12 `/backend-api/` JSON + 官方 `openai/codex` CLI (`137,875★`) |
| **`LAB-02`** | **Claude Pro / Max 5x·20x 正规 iOS 官方直充** | 单价 `¥135 ~ ¥1,669` · 实销 `6,363+` 单 · `ldxp+16688` `87` 条现货（失活 `0%~5.4%`） | `¥135` | `15 分钟` + `7天复核` | 浏览器 F12 `/api/organizations` + 官方 `anthropics/claude-code` CLI (`158,849★`) |
| **`LAB-03`** | **住宅代理 IP / 原生静态家宽（美/日运营商 IP）** | 单价 `¥10 ~ ¥15+/月` · 全 AI 业务刚需复购 · `ldxp+16688` 100% 有货 | `¥10 ~ ¥15` | `3 分钟` | `xykt/IPQuality` (`11,688★`) + `lmc999/RegionRestrictionCheck` + `jason5ng32/MyIP` |
| **`LAB-04`** | **LLM API 中转站 / Claude Code & Codex 算力额度** | 单品实销 `2,121` 单×`¥999`（`>¥210万`）、Codex API `8,356` 单×`¥227` | `¥10 ~ ¥50` | `10 分钟` + `24h挂机` | `canarybyte/veridrop` + `meow-llm-detector` + `check-cx` + `prehisle/relay-pulse` + `claude-detector` |
| **`LAB-05`** | **Grok 美区正充 & AI 视频/音乐正充（即梦/可灵/Suno/Midjourney）** | Midjourney `63,045` 单×`¥260` · Grok `¥52~¥1,438` · 即梦/可灵失活 `8.9%~20.5%` | `¥39 ~ ¥70` | `15 分钟` + `7天复核` | `geopriced` 底价核对 + 官网积分账单实测 + 付费通道任务真实扣点 |
| **`LAB-06`** | **Outlook OAuth2 令牌邮箱 & 高权重老 Gmail（低价×超高销）** | Outlook OAuth2 `141,160+` 单 · 老 Gmail `Med ¥8~¥20`（`30,920+` 单，数十万 GMV） | `¥1 ~ ¥20` | `10 分钟` + `72h复测` | `simonrob/email-oauth2-proxy` + **自建 Python `XOAUTH2` 验活脚本** + `pyauth/pyotp` + `gmailcheck.com` |
| **`LAB-07`** | **美国实体卡长效接码 & 实时率接码 API** | `¥4 ~ ¥15` × 高复购（`order_sold` `4,734`）· 明确国别长效卡失活 `6.1%~10.3%` | `¥4 ~ ¥15` | `5 分钟` + `72h重收` | `GET https://5sim.net/v1/guest/prices` 实时接码率接口 + 号码类型检验 + 72h 二次收码 |
| **`LAB-08`** | **全球正规礼品卡 / SSL / eSIM API & 头部大盘 CPS** | 银河 Plus `41万` 单×`¥29` · Netflix `20.6万` 单×`¥99` · Spotify `2.2万` 单 · Xbox `0%` 失活 | `¥10 ~ ¥40` | `20 分钟` | `Bitrefill v2 Personal API` 最小面额实兑 + `openssl` 证书验链 + 无痕窗口 CPS 归因闭环 |

---

## 二、8 套实验室逐项手把手操作步骤

### `LAB-01` · ChatGPT Plus / Go / Pro (5x·20x) & Codex 官方额度代充

> **防哪些假货**：用 `$0` 促销/Team 席位冒充独享 Plus、7 天试用冒充 30 天月卡、盗刷黑卡充完 3 天被 Stripe 撤单封号、或充完发现 Codex CLI 根本不可用。

#### 实操步骤
1. **第 1 步：用自己全新的小号试充 1 次最小档**（先测 `ChatGPT Go` ¥27.5 档或 `Plus` ¥105 档）。
2. **第 2 步：不看卖家截图，直接抓自己浏览器 F12 Network 原始 JSON**：
   - 登录你的 ChatGPT 网页端，按 `F12` 打开 **Network** 面板（过滤 `Fetch/XHR`），刷新页面；
   - 查看 `/backend-api/accounts/check/v4-...` 与 `/backend-api/subscriptions` 的真实返回 JSON：
     - 核对 **`plan_type` / `subscription_plan`** 是否确认为 `plus` / `go` / `pro`（如果出现 `team` 或 `workspace_id`，说明卖家给你拉进了一个随时炸车的 Team 拼车空间，直接判假！）；
     - 核对 **`active_until`** 是否足额 28~31 天，以及 `will_renew` / 账单渠道是正规卡片还是 iOS 内购。
3. **第 3 步：亲自从自己的账号点进官方账单门户核对扣款记录**：
   - 点击左下角头像 → `Settings` → `Account` → `Manage`（会真实跳转到官方 `billing.stripe.com` 或 App Store 订阅记录）。
   - **硬判据**：必须看到真实实付记录（如非 `$0.00` 试用优惠单或异常优惠），且没有多张陌生卡来回失败重试的记录。
4. **第 4 步：安装官方 `openai/codex` CLI 实跑 1 次任务**（针对 Pro 5x/20x 与 Codex 额度包）：
   - 官方开源仓库：[`openai/codex`](https://github.com/openai/codex)（`137,875★`，`pushed=2026-12-10`）
   - **Windows PowerShell 官方安装**：
     ```powershell
     powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"
     ```
   - **macOS / Linux 官方安装**：
     ```bash
     curl -fsSL https://chatgpt.com/codex/install.sh | sh
     ```
   - 安装后执行 `codex` 并使用该测试号登录，运行一次真实代码读取/修改对话，验证没有 `401`/`insufficient_quota` 或降智限制；如果是加购 `Codex 250/500点额度`，在网页端 Codex 用量面板确认点数精确增加 `250/500`。
5. **第 5 步：时间留存复核（T+7 天）**：测试号静置正常使用 7 天后再次检查 `/backend-api/subscriptions`，确认未因信用卡拒付（Chargeback）被撤销会员。

- **Pass / Fail 红线**：`plan_type` 必须为独享个人档（非 `team`）、到期日 ≥ 28 天、官网账单门户可见真实付款、7 天不掉订阅 $\rightarrow$ **Pass**；任一项不符立即拉黑该上游。

---

### `LAB-02` · Claude Pro / Max 5x·20x 正规 iOS 官方直充

> **防哪些假货**：拿“过 KYC 共享车”冒充独享 iOS 官方直充、拿普通 Pro 冒充 Max 5x/20x。

#### 实操步骤
1. **第 1 步：用你自己在纯净节点下养好的正常 Claude 账号试充 1 次 Pro iOS 月卡**（¥135 档；**严禁让卖家拿不熟悉的黑号替你代充或买代过 KYC 号**）。
2. **第 2 步：F12 Network 验明正身**：
   - 刷新 `claude.ai`，在 Network 中检查 `/api/organizations` 接口返回的真实字段：
     - 确认 `capabilities` 与 `rate_limit_tier` 已变为对应的 `pro` / `max_5x` / `max_20x`；
     - 确认账号仍属于个人组织而非被拉入陌生 Team 空间。
3. **第 3 步：安装官方 `anthropics/claude-code` CLI 实操验额**：
   - 官方开源仓库：[`anthropics/claude-code`](https://github.com/anthropics/claude-code)（`158,849★`，`pushed=2026-12-10`；官方 README 明确提示 `npm` 全局安装方式已弃用）
   - **Windows PowerShell 官方安装**：
     ```powershell
     irm https://claude.ai/install.ps1 | iex
     # 或 winget install Anthropic.ClaudeCode
     ```
   - **macOS / Linux 官方安装**：
     ```bash
     curl -fsSL https://claude.ai/install.sh | bash
     ```
   - 在任意项目目录运行 `claude`，完成 OAuth 授权登录后执行 `/status` 核对当前账号与订阅等级，并连续跑 5~10 轮中等复杂度的多文件读改任务，确认额度曲线与官方 Pro/Max 一致。
4. **第 4 步：T+7 天留存复核**：固定使用同一条干净节点（参考 `LAB-03`），7 天后确认订阅仍在、未被 Apple 退款撤回。

- **Pass / Fail 红线**：仅限给客户**自有正常号代充**，确认组织归属个人、Claude Code `/status` 正常、7 天无退款撤单 $\rightarrow$ **Pass**。

---

### `LAB-03` · 住宅代理 IP / 原生静态家宽（100% 开源秒出体检报告）

> **防哪些假货**：拿机房 VPS IP（Hosting/DataCenter）改个伪装备注当“美国 Verizon/AT&T 原生住宅静态 IP”高价卖。**这一项最爽，花 ¥10 买 1 条，3 分钟开源脚本直接让假货现原形。**

#### 实操步骤
1. **第 1 步：花 ¥10~¥15 买 1 条卖家号称的“原生运营商静态住宅 IP”**（拿到 `IP:端口:账号:密码`）。
2. **第 2 步：运行权威开源脚本 [`xykt/IPQuality`](https://github.com/xykt/IPQuality)（`11,688★`，`pushed=2026-12-09`，`open_issues=0`）直接透传该代理做全身 CT**：
   - **Linux / macOS / Windows WSL（推荐，直接把代理地址塞给 `-x` 参数）**：
     ```bash
     bash <(curl -Ls https://IP.Check.Place) -x socks5://username:password@proxy_ip:port
     # 如果是 HTTP 代理则改为 -x http://username:password@proxy_ip:port
     ```
   - **Windows (CMD) 通过 Docker 运行**：
     ```cmd
     docker run --rm --net=host -it xykt/ipquality -x socks5://username:password@proxy_ip:port & docker rmi xykt/ipquality > NUL 2>&1
     ```
3. **第 3 步：交叉对照另外两个开源/公开检测工具**：
   - 流媒体与 AI 区域解锁体检：[`lmc999/RegionRestrictionCheck`](https://github.com/lmc999/RegionRestrictionCheck)（`5,180★`）；
   - Web 端全维检测箱：[`jason5ng32/MyIP`](https://github.com/jason5ng32/MyIP)（`12,522★`），以及浏览器挂上该代理直访 `ping0.cc` 和 `ippure.com`。

#### 硬性 Pass / Fail 判据
- 看 `IPQuality` 输出的 **IP 类型（Usage Type / ASN Type）**：在 Maxmind / IPinfo / IPregistry / IP2Location 多库交叉中，**必须显示为 `ISP` 或 `Residential`（住宅/家宽）**；一旦多个库同时显示 **`Hosting` / `DataCenter` / `Business`**，100% 是机房 IP 冒充家宽，直接判假淘汰！
- 看 **风险评分（Scamalytics / AbuseIPDB）**：风控分须为绿色低风险，且 **400+ 黑名单数据库** 无集中命中。
- 看 **AI 与流媒体解锁模块**：`ChatGPT`（Web + App）、`Claude`、`Gemini`、`TikTok`、`Netflix` 须显示为**原生解锁（Native）**且国家归属与卖家承诺一致。

---

### `LAB-04` · LLM API 中转站 / Claude Code & Codex 算力额度

> **防哪些假货**：用廉价开源模型或旧版模型套壳冒充 Claude Opus / GPT 旗舰模型（“假模型”）、把 Opus 悄悄降级为 Sonnet/Haiku（“掺水降级”）、截断上下文或剥离 Thinking/Tool Use（“阉割能力”）、或者 HTTP 200 返回空包/罐头文本（“假活”）。
> **切记**：千万不要直接问模型“你是谁”或看返回的 `model` 字段——中转站网关在 System Prompt 和回显 JSON 里都可以随意伪造！

#### 实操步骤（部署并使用 GitHub 开源“照妖镜”全家桶）
1. **第 1 步：协议与能力级“照妖镜”排查（防假模型与能力阉割）**：
   - 使用 **[`canarybyte/veridrop`](https://github.com/canarybyte/veridrop)**（`820★`，`pushed=2026-11-24`）：填入待测中转站的 `base_url`、`api_key` 与宣称模型名，自动与官方基线做协议级字段对比，重点检查 **Claude 思维签名（Thinking Signature）** 是否被剥离/伪造、以及 **PDF 解析、Tool Use / Function Calling、长上下文** 是否真实完整可用。
   - 如担心把刚买的 Key 填进第三方公网测试站有泄露风险，直接本地克隆运行 **[`chen-006/meow-llm-detector`](https://github.com/chen-006/meow-llm-detector)**（`1,550★`，`pushed=2026-10-03`），所有探测在本地内存完成，不出网泄露 Key。
2. **第 2 步：专门查 Claude 是否掺水降级**：
   - 使用 **[`7836246/claude-detector`](https://github.com/7836246/claude-detector)**（`57★`，`pushed=2026-04-16`），用内置的 **19 个黑盒探针**（Schema 校验、Token 计费核验、`stop_sequences`、工具调用与思维指纹）专门抓出“拿低配模型冒充高配 Claude”的掺假站点。
3. **第 3 步：防“罐头文本”与 24 小时真实并发压测**：
   - 使用 **[`BingZi-233/check-cx`](https://github.com/BingZi-233/check-cx)**（`637★`，`pushed=2026-09-17`）发起**动态随机语言挑战**（防止中转站缓存固定回答敷衍健康检查），并记录真实首字延迟（TTFT）与流式吐字；
   - 使用 **[`prehisle/relay-pulse`](https://github.com/prehisle/relay-pulse)**（`1,109★`，`pushed=2026-11-29`）挂机跑 **24 小时**定时真实对话监控，看 24h 热力图、可用率（SLA）与延迟分位数——很多逆向白嫖池白天能通、晚上高峰期大面积 `429/502/吐空`，挂 24 小时一眼照穿！
4. **对照组参考**：若你想把稳健官方算力接成自己的分发网关，使用 [`QuantumNous/new-api`](https://github.com/QuantumNous/new-api)（`53,306★`，`pushed=2026-12-10`）。

- **Pass / Fail 红线**：思维签名与 Tool Use 100% 通过、无掺水降级、24 小时可用率 `≥ 98%` 且有真实官方渠道兜底 $\rightarrow$ **Pass**；否则绝对不代销其高客单包月或大额卡密。

---

### `LAB-05` · Grok 美区正充 & AI 视频 / 音乐正充（即梦 / 可灵 / Runway / Suno / Midjourney）

> **防哪些假货**：黑卡盗刷充完几天撤单、拿“普通免费积分”冒充“3 万积分高级会员”、或国内外版本错发。

#### 实操步骤
1. **第 1 步：先算官方底线价（防黑卡）**：
   - 核对目标产品在官方最低区的真实订阅成本（可通过仓内 `geopriced` 或官网各区定价页查核）。凡报价显著低于“最低官方合法区汇率折算价 × 0.7”的“永久/年卡/超高配额”，基本必为盗刷黑卡或漏洞，直接排除。
2. **第 2 步：试充 1 个月单后，自己登录官网账户中心查 3 项硬数据**：
   - **真实到账积分**：例如即梦国际版高级会员是否精确显示 `30,000` / `6,160` 积分、可灵 Premier 是否精确显示 `8,800` 积分、Suno 是否为对应 Premier 积分池；
   - **会员到期时间戳**：精确到年月日，确认是整月周期（28~31 天）而非只剩几天的尾单；
   - **账单/发票状态**：在官网 Subscription / Billing 页面确认当前订阅状态为 `Active`，无挂起的付款失败告警。
3. **第 3 步：实跑 1 次高消耗付费功能 + 7 天留存复查**：
   - 如即梦/可灵/Runway 实际提交 1 次去水印/高画质/快速通道视频生成任务，确认积分真实扣减且加速队列生效；7 天后回查积分与会员未回退。

---

### `LAB-06` · Outlook OAuth2 令牌邮箱 & 高权重老 Gmail（低单价 × 超高销量）

> **为什么值得亲自脚本验**：Outlook OAuth2 在库内单品销量高达 `14 万+`，高权重老 Gmail（`¥8~¥20`）销量 `3 万+`、几十万级 GMV。这类走量品最怕“死 Token / 同一个 Client ID 全网撞车封号 / 拿新号改日期冒充 2015 年老号”，**用下面这个 Python 脚本 10 秒钟测出一批货的真实存活率！**

#### A. Outlook / Hotmail OAuth2 令牌邮箱——可直接本地运行的 Python 验活脚本
先买 `10` 个最小批量样本（常见交付格式：`邮箱----密码----client_id----refresh_token`），将下面脚本保存为本地临时自检脚本运行（或直接参考开源项目 [`simonrob/email-oauth2-proxy`](https://github.com/simonrob/email-oauth2-proxy) `1,521★` 挂载客户端）：

```python
# Outlook/Hotmail OAuth2 (XOAUTH2) 零信任实测验活脚本（仅依赖 Python 标准库）
import base64
import imaplib
import json
import urllib.parse
import urllib.request

def verify_outlook_oauth2(email: str, client_id: str, refresh_token: str) -> dict:
    # 1. 用 refresh_token 向微软官方端点换取真实 access_token
    token_url = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
    body = urllib.parse.urlencode({
        "client_id": client_id.strip(),
        "refresh_token": refresh_token.strip(),
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"email": email, "ok": False, "stage": "token_refresh", "error": e.read().decode("utf-8", "replace")}
    except Exception as e:
        return {"email": email, "ok": False, "stage": "token_refresh", "error": str(e)}

    access_token = tok_data.get("access_token")
    if not access_token:
        return {"email": email, "ok": False, "stage": "token_refresh", "error": "missing access_token"}

    # 2. 用 XOAUTH2 实连 outlook.office365.com:993 读取真实 INBOX 邮件数
    auth_bytes = f"user={email.strip()}\x01auth=Bearer {access_token}\x01\x01".encode("utf-8")
    try:
        with imaplib.IMAP4_SSL("outlook.office365.com", 993, timeout=15) as imap:
            imap.authenticate("XOAUTH2", lambda _: auth_bytes)
            status, data = imap.select("INBOX", readonly=True)
            msg_count = int(data[0]) if status == "OK" and data and data[0] else -1
            return {
                "email": email,
                "ok": status == "OK",
                "stage": "imap_xoauth2",
                "inbox_messages": msg_count,
                "rotated_refresh_token": bool(tok_data.get("refresh_token")),
            }
    except Exception as e:
        return {"email": email, "ok": False, "stage": "imap_xoauth2", "error": str(e)}

if __name__ == "__main__":
    # 替换为自己买到的 1 个实测样本（格式: 邮箱, client_id, refresh_token）
    print(verify_outlook_oauth2("example@outlook.com", "YOUR_CLIENT_ID", "YOUR_REFRESH_TOKEN"))
```

- **3 个必查暗坑判据**：
  1. 10 个样本必须 `10/10` 换取到 `access_token` 且 `XOAUTH2` 成功读出 `INBOX`；
  2. 看 `10` 个号里的 **`client_id` 是否全挤在同一个被滥用的公开 ID 上**（若是独立/轮换高信誉应用 ID 更稳）；
  3. **72 小时后拿着新/旧 `refresh_token` 再跑一遍脚本**：确认没有在 3 天内被微软静默风控锁死（`Account Locked`）。

#### B. 高权重老 Gmail（¥8~¥20 档）实操自验
1. **本地离线校验 2FA 密钥格式**：用开源库 [`pyauth/pyotp`](https://github.com/pyauth/pyotp)（`3,360★`）或仓内 [`tools/google_login/totp.py`](../tools/google_login/totp.py) 生成 6 位 TOTP 验证码，确保交付的 2FA 密钥真实可用而非乱码。
2. **验活状态初筛**：通过 `https://www.gmailcheck.com/` 检测账号是否处于被停用/须验证状态。
3. **实登看“出生证明”**：在干净代理下登录 1 个样本，打开 Gmail 搜索框输入 **`older_than:1y`** 或翻到收件箱最后一页看 **Google 团队发出的第一封欢迎邮件日期**——直接拆穿“拿 2026 年新号冒充 2015 年老号”的假老号！
4. **改密换绑测试**：实测修改辅助邮箱或密码时，是否被弹窗要求“原注册手机号收短信才能改”（俗称“卡原始号”）。不卡原始号、首封邮件年份属实且 7 天存活 $\rightarrow$ **Pass**。

---

### `LAB-07` · 美国实体卡长效接码 & 公开实时成功率接码 API

> **防哪些假货**：拿便宜 VoIP 虚拟号（Google/OpenAI 秒拒收）冒充美国 AT&T/T-Mobile 实体卡；或拿只能收 1 次的一次性号冒充“30~60 天长效可重收号码”。

#### 实操步骤
1. **第 1 步：直查 `5sim` 免密公开实时接码率接口**（不看任何人宣传，看实时成交统计）：
   ```powershell
   python -c "import urllib.request,ssl,certifi,json; d=json.loads(urllib.request.urlopen('https://5sim.net/v1/guest/prices?product=google', context=ssl.create_default_context(cafile=certifi.where())).read()); [print(c, op, v) for c in ('england','vietnam','usa','canada') for op,v in (d.get('google',{}).get(c,{})).items() if v.get('count',0)>0]"
   ```
   - **硬判据**：只选 `rate`（历史接码成功率）**`≥ 55%`** 且 `count` 充足的运营商，排除 `<20%` 的垃圾号段。
2. **第 2 步：买 1 个“美国实体卡长效接码（30~60天）”样本测号码属性**：
   - 拿到分配的 `+1` 手机号后，通过公开号码归属查询（Carrier Lookup，如 Twilio Lookup / NumVerify / 运营商归属数据库）核实 **`Line Type` 必须为 `Wireless / Mobile`（移动实体运营商如 AT&T / T-Mobile / Verizon）**，一旦查出 `VoIP`（如 Bandwidth / Google Voice / TextNow / Sinch 虚拟段）直接判假。
3. **第 3 步：T+72 小时重收复测**：
   - 当天成功接收 1 次测试验证码后，**72 小时（3 天）后**再次用同一个网页台/卡密对该号码触发第 2 次收码——必须能真正常规收到第 2 条短信，确认“长效保号”不是一次性黑盒骗局。

---

### `LAB-08` · 全球正规礼品卡 / SSL / eSIM API & 头部大盘 CPS

> **特点**：这是全库**唯一几乎没有“官方封漏洞”风险、可长期复利**的赛道（单品历史销量达 `1 万 ~ 41 万` 单）。这里不验证“能不能用”，重点验证**“采购 API 能不能秒发 + 归因推广链接能不能真实记佣并提现”**（遵守 [`BLUEPRINT.md`](../BLUEPRINT.md) 第二节“严禁白送流量”定律）。

#### 实操步骤
1. **`Bitrefill` Personal API 实测（礼品卡/eSIM 秒发闭环）**：
   - 在 Bitrefill Account → Developers 生成个人 Bearer Key（无需企业 KYB），先充入小额测试余额（如 $10 USDT）；
   - 调 `POST https://api.bitrefill.com/v2/invoices`（`payment_method: "balance"`, `auto_pay: true`）实际购买 1 张最小面额测试卡（如 $1~$5）；
   - 调 `GET /v2/orders/{orderId}` 验证程序秒级拿到真实兑换码，并在对应官方区（如美区账号）亲自完成兑换核销。
2. **`GoGetSSL` API 证书验链实测**：
   - 下单 1 张最小年付测试 DV 证书签发到自己测试域名，在本地用标准 `openssl` 命令实地验链：
     ```powershell
     openssl s_client -connect your-test-domain.com:443 -servername your-test-domain.com
     ```
   - 确认证书链完整、签发机构与有效期精确无误。
3. **CPS 归因链路“零白送流量”实测**（适用于银河录像局 `nf.video`、环球巴士 `cn.goingbus.com`、GamsGo、数码荔枝 `lizhi.shop`、BandwagonHost、RackNerd 等）：
   - 复制后台生成的专属带参推广链接，在浏览器**无痕隐私模式（关闭广告拦截插件）**下打开；
   - F12 检查跳转后 `Request URL` 与本地 `Cookies` / `localStorage` 是否正确保留你的 `aff`/`cid`/`invite` 归因参数；
   - 实测自己联盟后台的 **Click（点击数）是否实时 +1**；通过正常朋友/小额合规真实首单验证佣金订单入账、冻结周期及**实际提现到支付宝/PingPong 到账**，全部走通后再大流量放大。

---

## 三、一周实测排期与预算控制建议（总试错成本可控在 `¥200 ~ ¥400`）

不要一次性把 8 个实验室全买一遍，按**验证效率最高 + 商业价值最大**的顺序推进：

| 排期 | 先测哪个实验 | 预计花多少钱 | 为什么排在最前面 |
| :--- | :--- | :---: | :--- |
| **Day 1（今晚）** | **`LAB-03` 住宅静态 IP** + **`LAB-04` API 中转站** | `¥20 ~ ¥60` | 3 分钟开源脚本（`IPQuality` + `veridrop`/`meow-llm-detector`）直接出客观体检报告，最容易建立零信任手感 |
| **Day 2** | **`LAB-01` ChatGPT Go / Plus 官方代充** | `¥27 ~ ¥110` | 全库 GMV 第一现金牛，F12 直接看 `/backend-api/subscriptions` 真实账单与 `openai/codex` CLI 实跑 |
| **Day 3** | **`LAB-06` Outlook OAuth2 + 老 Gmail** + **`LAB-07` 长效实体接码** | `¥15 ~ ¥40` | 本地跑通 Python `XOAUTH2` 验活脚本与 `5sim` 查率，测通就是高复购走量耗材 |
| **Day 4** | **`LAB-02` Claude iOS 直充** + **`LAB-05` 即梦/可灵/Grok** | `¥135 ~ ¥200` | 验完即可补齐高客单高利润主力品 |
| **Day 5~7（复核日）** | 对 Day 1~4 所有测试样本做 **`T+72h` / `T+7d` 留存复检** + 跑通 **`LAB-08` CPS 归因提现** | `¥0 ~ ¥30` | 淘汰所有 7 天内掉单、掉 Token 的伪装货，**只把 100% 活过 7 天的源头接入上架** |
