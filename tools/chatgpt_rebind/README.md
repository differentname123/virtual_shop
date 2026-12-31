# ChatGPT 邮箱自助换绑模块 (`tools/chatgpt_rebind`)

独立隔离的本地/公网自助换绑模块，遵循低耦合、高内聚、最小职责拆分：

## 目录分工（每文件只管一件事）

| 文件 | 单一职责 |
| :--- | :--- |
| `models.py` | 数据契约、任务状态与错误码（零外部依赖） |
| `config.py` | 读取 `config.local.json` 与默认值（端口/代理/是否显示浏览器/单段 CF 上限） |
| `store.py` | SQLite 单表台账（`redeem_keys` 一卡一行完整留档账密/2FA/QQ/目录，仅成功核销）与运行统计 |
| `browser_flow.py` | 独立持久化 Chrome 自动登录 + 2FA + 官方资格体检 + 换绑发码（支持 `execute_login` / `execute_rebind`） |
| `service.py` | 严格校验表单（2FA 只认固定密钥硬拒 6 位临时码）、同账号防重、防猜码限流、卡密结算与实时 2FA 补填落库 |
| `web_server.py` | 轻量 HTTP 接口、单 IP 滑动窗口防刷限流、本机专享 `/api/health` 统计与单页前端托管 |
| `static/index.html` | 6 栏独立输入前端页（卡密 / 原邮箱 / 原密码 / 2FA 固定密钥 / 目标新邮箱 / 选填联系 QQ）+ 验卡后展示售后 QQ + 跨标签页恢复 |
| `run.py` | 无命令行参数一键启动本地服务（默认 `http://127.0.0.1:8092`） |
| `open_profile.py` | 输入账号目录/邮箱直接打开可见 Chrome 窗口手动查看与调试（目录默认存 `W:\temp\chatgpt_accounts\<账号>`） |
| `keys.py` | 无命令行参数批量生成卡密、按卡密/邮箱/QQ 检索完整本机留档（含实时 2FA 算码）与查看通过率汇总 |

## 本地快速启动

1. 如需自定义代理或浏览器是否无头，复制 `config.example.json` 为 `config.local.json` 修改即可（`config.local.json` 已被 `.gitignore` 忽略）。
2. 直接运行 `tools/chatgpt_rebind/run.py`，控制台会打印访问地址与自动生成的本地测试卡密。
3. 浏览器打开 `http://127.0.0.1:8092`，依次填入 5 栏内容点击 **开始自动换绑** 即可体验。

## 登录段人机验证与稳定性策略（2026-12-31 真实环境实证）

- **删除“遇 CF 立即停止”**：原 `_run_auth_round` 登录循环、`settings_cloudflare` 设置页检查与发码后 `reauth_cloudflare` 分支中的“检测到 Cloudflare 立即返回 `ERR_CLOUDFLARE_BLOCKED`”已全部移除。现在统一收敛到 `_tick_human_verification` / `_wait_for_human_verification` 持续观察处理。
- **实测人机验证的 3 种形态与应对**（在 `auth.openai.com/email-verification` 真实触发 Turnstile 抓取验证）：
  1. **自动安全核验转圈**（标题 `Just a moment...` 或正文“正在进行安全验证”，尚无勾选框）：无需点击，**纯等待自动跳转**。
  2. **“☐ 请验证您是真人”勾选框**（`challenges.cloudflare.com` iframe 内的 `input[type="checkbox"]`）：**纯等 40 秒不会自动通过**；观察满 `HUMAN_VERIFY_FIRST_CLICK_DELAY_SEC`（8s）后直接点击该可见 `input[type="checkbox"]`（实测首次点击即生效，无需坐标盲点兜底）。
  3. **点击后的“正在验证您是否是真人。这可能需要几秒钟时间。”转圈**（或已生成 `cf-turnstile-response` token）：**严格只等不点**，实测转圈核验可持续 20~30 秒后自动跳回 OAuth 流程；转圈期重复点击会干扰核验，因此代码识别到该文案时强制纯等待。
  - 若页面出现白名单确认按钮（精确匹配 `确认 / 确定 / 继续 / 验证 / Confirm / Continue / Verify` 等，排除第三方登录、删除账户、退出登录等），按冷却点击确认。
  - **不做的事**：不破解图形点选验证码；遇到持续不放行的人机验证，单段连续观察上限为 `cloudflare_timeout_sec`（默认 120s），超时或用户取消即体面退出释放并发槽，返回 `ERR_CLOUDFLARE_BLOCKED` / `ERR_CANCELLED`，**不消耗卡密且不扣减客户 5 次重试额度**。
- **2026-12-31 二期核心加固（实证修复）**：
  - **2FA 第一性原理强约束与完整留档**：第一屏与中途补填弹窗统一硬拒 6 位临时动态码，只接受完整 Base32 固定密钥（兼容自动从 `otpauth://` 导出串抽取）；客户信息（含选填联系 QQ 及中途补填的 2FA 固定密钥）实时落库到 `redeem_keys` 单表同行记录供售后无缝接管，对外接口依然严格脱敏不回传。
  - **2FA 错后再对防误杀**：提交 2FA 后设 10s 错误静默缓冲窗（并检测按钮/输入框提交禁用态），防止上次失败留下的红字在官方跳转期触发二次误弹窗；用户补填 2FA 的耗时同步顺延外层总任务时限，且补填通过的密钥自动回填到前端表单框。
  - **401 二次重验真机竞态修复**：真机实测留存目录提交新邮箱返回 `401 (reauth_required)` 后，页面约需 4.8s 才离开编辑邮箱弹窗跳去 `auth.openai.com`；重验循环改为必须先观察到离开设置页进入认证流程、完成后再回到已登录态才算重验成功，杜绝提前返回并强行拉回设置页打断重验。
  - **官方换绑资格接口体检**：登录后只读查询 `GET /backend-api/accounts/change_email/eligibility`，并修正 `is_deactivated` 仅检查个人主账号（避免历史过期 Team 工作区误杀健康个人号）。
  - **公网防刷与资源边界**：新增单 IP 滑动窗口限流（写 30/min、读 180/min）、单 IP 输错卡密 10 次冷却 5 分钟、公网 `/api/health` 隐藏内部统计、同原账号并发互斥防 300s 文件锁死等、已取消排队任务跳过启动 Chrome，以及 SQLite 连接 `finally` 确定性关闭。
- **配套修复（避免去掉 CF 即停后出现次生卡死/误判）**：
  - 登录按钮选择器改为精确文本 `button:text-is("登录")` 等，杜绝 `button:has-text("登录")` 命中已登录页“退出登录”导致把账号登出。
  - 邮箱 / 密码 / 密码链接 / 2FA 提交改为**时间戳 + 冷却重试**，替代一次性布尔开关：CF 放行后回跳密码页或 `/email-verification` 邮箱码页时可自动重输密码或重新点“使用密码继续”，不再因“之前输过密码”直接误判 `OLD_EMAIL_LOCKED`（连续 6 次点密码链接仍被弹回才判锁死）；无密码入口的锁定页需连续观察满 20s 才判锁。
  - `_inspect_page_state` 读取前后核对 `page.url`，避免跨导航拼接出“首页 URL + 2FA 正文”撕裂状态；`/mfa-challenge` 路径优先归类为 `auth_2fa`；`<title>` 读取用 `text_content(timeout=1000)` 替代无超时的 `page.title()`。
  - 表单提交按钮用 `no_wait_after=True` + 有界超时，提交阶段导航慢导致的异常只记录不中断；循环退出 `deadline` 后做最后一次已登录状态复核，避免“截图已是首页却报 login_timeout”的边界误杀。
  - 登录成功后用 `context.request.get("/api/auth/session")` 核对 `user.email` 确为原账号邮箱（未登录时该接口也返回 200 但无 user）；若目录残留其他账号 Cookie 会自动清理本地 Cookie 重登一次。登录编排收敛在唯一内部函数 `_ensure_logged_in` 中，`execute_login` 与 `execute_rebind` 均直接调用它（前者只管开关浏览器与目录锁，后者在它返回成功后继续做设置页换绑，互不掺杂）。`cloudflare_hit` 语义调整为“本次过程中是否遇到过 CF”（统计风控触发率，成功任务也可能为 True）。
  - **无头 UA 防风控**：`--user-agent` 命令行开关会让 Chromium 清空高熵 Client Hints（实测 `fullVersionList=[]`、`platformVersion=''`），改用 Playwright `user_agent` 参数传入本机桌面 Chrome UA，既无 `HeadlessChrome` 字样又保留完整 `sec-ch-ua-full-version-list`。

### 仅测试登录（不改邮箱、不消耗卡密）

```python
from tools.chatgpt_rebind.browser_flow import execute_login
from tools.chatgpt_rebind.models import RebindPayload

res = execute_login(
    RebindPayload(access_key="", old_email="...", password="...", totp_secret="...", new_email=""),
    proxy="http://127.0.0.1:7890",   # 与 load_config().resolve_proxy() 一致
    headless=True,
    profile_base_dir=r"W:\temp\login_test_profiles",
)
# res.success=True 且 res.stage == "logged_in" 即已登录并通过会话邮箱核验；
# 关闭浏览器后删除 res.profile_dir 目录，即可做下一轮全新冷启动登录测试。
```

- **生产入口压测实证（2026-12-31，`execute_login` + 当前代理出口）**：
  - 无头 6 轮 + 有头 6 轮（每轮登录成功后关闭浏览器并删除账号目录再冷启动重登）：**登录成功 12/12，目录删除成功 12/12**（删除耗时 0.33~1.16s）。
  - 其中 **4 轮真实触发 Cloudflare“请验证您是真人”勾选框**（无头 R1；有头 R1/R3/R4），全部由代码自动点击勾选框并在“正在验证您是否是真人”转圈期纯等放行，随后自动走“使用密码继续 → 密码 → 2FA → `/api/auth/session` 邮箱核验”登录成功，含 CF 耗时 96.8~106.8s；其余 8 轮无 CF 耗时 34.6~64.2s。
  - 2 轮无头登录在首页第一次提交邮箱后 15s 未跳转，冷却重试自动补交后成功；1 轮有头在 CF 放行后 `/email-verification` 的“使用密码继续”链接延迟约 7s 才挂载，旧逻辑 1.5s 即误判 `OLD_EMAIL_LOCKED`，新逻辑继续观察后自动点击成功。

## 后续扩展设计

- **改登录/换绑流程**：只改 `browser_flow.py`，无需动卡密、前端或服务编排；
- **接入第三方上游兜底**：实现与 `execute_rebind` 同签名的执行函数，在 `service.py` 注入或失败切换即可；
- **挂 `.top` 公网域名（首尔服务器中转转发架构）**：
  - 链路：`客户浏览器 -> Cloudflare HTTPS (rebind.easyeverything.top) -> 首尔 Nginx :80 -> 首尔 frps 127.0.0.1:18092 <-(TLS 7000)-> 本机 frpc -> 本机 127.0.0.1:8092`；
  - 本机已通过 `tools/chatgpt_rebind/tunnel/frpc.toml`（已忽略不入 git）与 `run.py` 内置隧道守护器自动拉起并复用 `tools/google_login/tunnel/frpc.exe`；
  - 首尔服务器首次中转配置直接执行 `bash /root/virtual_shop/tools/chatgpt_rebind/deploy/setup_seoul_relay.sh --token "<与本机frpc.toml一致的token>"` 并在腾讯云控制台放行 TCP `7000` 即可。

## 2026-12-31 真实上线实证复盘与暂停归档结论

> 本节沉淀 2026-12-31 真实公网跑盘与跨节点/开源源码对照后的硬实证结论，供日后若重启本业务时直接复用，避免重复踩坑：

1. **第三方快捷登录（Google / Apple / Microsoft SSO）拦截**：生产首日即遇到 Gmail 快捷登录账号直接跳离 `auth.openai.com` 至 `accounts.google.com`。已在 `browser_flow.py` 增加 `auth_third_party_sso` 状态秒级拦截并留证，归类 `ERR_EMAIL_EDIT_UNAVAILABLE` 且不扣次。
2. **OpenAI 服务端原邮箱强风控边界（`email_verification_mode: "login_challenge"`）**：
   - 当账号被 OpenAI 服务端判定高风险时，即使密码甚至 2FA 均校验通过，仍会强制返回无“使用密码继续”入口的原邮箱 6 位验证码页；
   - 核查同期活跃开源项目（`gpt-bindflow`、`chatgpt-2fa-rebind-manager` v1.6.0、`chatgpt-account-console`）及 16688 头部同行说明，**全行业均无法在无原邮箱收码权限的情况下绕开服务端 `login_challenge`**（无论浏览器还是纯协议直连）。
3. **出口 IP 纯净度决定临界号通过率（重要重启前置条件）**：
   - 本仓库默认 `7890`（首尔腾讯云机房，公开标记 `hosting=true`）及阿里云/Komi 数据中心 IP 均极易推高 OpenAI 风控分或触发 Cloudflare 拦截；仅把浏览器从无头切为有头模式无法解决机房 IP 风控问题。
   - **若日后重启对外服务，必须先满足两个前提**：① 接入按流量计费的干净海外动态住宅代理池并支持异常换 IP 重试；② 登录后在同会话内直接调用官方 `change_email/eligibility` → `begin` → `verify` 接口，避免跳转设置页触发二次重新验证。

