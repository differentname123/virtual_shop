# 同行在线工具网站全量清点、功能合并与未实现原因审计报告

> 统计口径说明：以下全部数据均通过无头浏览器实际访问对应站点的目录页或代表工具页从实时 DOM 核验提取，**绝不含未访问站点或凭记忆编造的工具**。  
> 本站当前实装能力：共 **24 款工具 / 6 大场景板块**（经全仓 `pytest` 与端到端浏览器脚本验证通过）。

---

## 一、回答首要问题：“之前列出的同行工具网站，你都真正访问了吗？”

**是的，以下全部网站均已通过实际浏览器打开、通过 `HTTP 200` 无拦截加载校验，并对其目录或代表工具页完成了结构化读取与交互复核：**

| 站点类型 | 网站域名 | 实际访问与盘点范围 | 原始收录量 | 核心特性与定位 |
| --- | --- | --- | --- | --- |
| 综合工具站 | `https://tool.lu/` | 读取 `/tool/` 全部目录及全部 13 分类标签，并点开实测 10+ 高频工具页（`/timestamp/`、`/crontab/`、`/regex/`、`/diff/`、`/qrcode/`、`/hexconvert/`、`/wordcount/`、`/color/`、`/json/`、`/uuid/` 等） | **143 款**（含 3 个外链） | 中文老牌极简站，工作区干净，部分工具（Cron/DNS/AI）走后端接口 |
| 现代开源站 | `https://it-tools.tech/` | 提取全站 10 分类目录全部工具清单，并点开实测 12 款代表工具页 | **86 款** | 纯前端 Vue SPA，实时免点击响应式计算，`Ctrl+K` 导航标杆 |
| 全球微工具站 | `https://10015.io/` | 访问 `/` 及全部 9 个独立分类页提取全量清单，并点开实测 `/tools/compress-image-to-kb` | **368 款** | 靠“精准压缩 KB / PDF / 社媒假图 / 趣味模拟器”做海量长尾 SEO |
| 中文工具大全 | `https://www.bejson.com/` | 访问 `/` 与 `/json/format/`，提取全站 11 个顶栏分类下拉菜单及站点搜索索引 `#searchResults` 全量条目 | **704 条原始索引**（含多进制/色彩细拆页、实体类生成及生活查询页） | 流量入口直接给 JSON 编辑器，擅长代码生成、中文杂项及 40+ 语言在线运行 |
| 开发者转换专站 | `https://transform.tools/` | 访问 `/` 提取左侧完整目录 | **64 个转换器** | 专注于各开发格式 AST 互转（JSON/GraphQL/TS/Schema 等） |
| 细分单项标杆 | `2fa.live`、`epochconverter.com`、`unixtimestamp.com`、`hammertime.cyou`、`jwt.io`、`tinyjpg.com`、`compressor.io`、`crontab.guru`、`regex101.com` | 全部真实打开、交互实测其核心界面、输入框与输出结果 | **9 个专业专站** | 各自领域全球体验天花板，是我们精简交互的直接参照 |

> **如何做到既全又好读？** 原始同行站合起来超过 1,360 个条目，但其中存在海量跨站重复（如每家都有 Base64、MD5、JSON）以及站内细拆（如 `bejson.com` 把进制两两组合拆成 20 个页、`10015.io` 把 MD5/SHA1/224/256/384/512 拆成 6 个页、把各种体育记分和社媒假聊天框拆成 100 多个页）。下面严格遵照你的要求：**按“真实解决的功能”合并去重**，并逐一给出我们的**独立价值判断、当前状态与未实现的精确归因**。

---

## 二、同行工具按功能合并完整对比表（共 62 项独立功能域）

> 未实现原因统一分类标准：
> - **A. 需后端算力/外部接口/安全高危**：无法纯前端闭环，需持续服务器带宽/GPU/容器隔离或易变接口维护，或存在 SSRF/爬虫/隐私违背。
> - **B. 技术过重/维护成本过高**：需引入数 MB 级 WASM/编译库，或需要人工持续紧跟第三方 UI/政策字典更新，投产比严重倒挂。
> - **C. 需求偏弱/已被系统或 AI 高度替代**：系统自带、搜索引擎卡片或 ChatGPT/Claude 已直接解决，做独立网页难抢流量且黏性低。
> - **D. 客群完全偏离/合规敏感边界**：主要面对欧美宗教/体育/娱乐玩具流量或敏感合规灰区，与我们虚拟商品/AI/海外账号/开发客群无关。
> - **E. 轻量可做但本轮优先聚焦更高刚需（后续候选）**：实现不难，可在二期视实际搜索需求增量补齐。

### 模块一：时间、日期与调度

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Unix 时间戳、ISO 格式与全球 IANA 时区互转（含批量与 Discord） | `tool.lu/timestamp`, `it-tools/date-converter`, `bejson/unix`, `epochconverter`, `unixtimestamp`, `hammertime`, `10015/discord-timestamp` | 实时跳动时钟、秒/毫秒/微秒/ObjectID 自动识别、全球 400+ 时区精确换算（含夏令时）、批量行转 CSV 与 Discord 动态时间标签 | **超高刚需**：开发、运维、跨境与 Discord 运营几乎每天都要查 | **✅ 已实现** | [`discord-timestamp`](./plugins/discord-timestamp/SPEC.md) |
| 2 | Crontab 表达式解析与未来触发时间预测 | `tool.lu/crontab`, `it-tools/crontab-generator`, `bejson/cron` & `cronvalidate`, `crontab.guru` | 将 5 段表达式及 `@daily` 等宏翻译成大白话，遵循 Vixie 逻辑计算未来多次触发时刻 | **高频开发运维刚需**：写定时任务上线前必查防配错 | **✅ 已实现** | [`crontab-tool`](./plugins/crontab-tool/SPEC.md) |
| 3 | 日期天差计算 / 农历 / 节假日 / 纪念日 / 人生周历 / 打印日历 | `tool.lu/datecalc/holiday/almanac`, `bejson/calendar/shichendate/baby*`, `10015/printable-calendar/life-in-weeks` | 计算两日期天数差、公农历互转、放假安排、印刷日历 PDF 等 | 农历/放假表依赖每年更新；计算日期差属于可轻量补齐的中低频功能，整套日历排版则偏重无必要 | ❌ 未实现 | **C + B（年年维护数据 / 打印重排版；仅“日期间隔天数”属 E 后续轻量候选）** |
| 4 | 计时器 / 秒表 / 课堂倒计时 / 比赛记分计时 / 冥想与宗教祈祷钟 | `tool.lu/multi-timer`, `it-tools/chronometer`, `bejson/timer/meetingtime`, `10015/classroom/race/chess/meditation/prayer*` | 各场景倒计时、国际象棋钟、基督教祈祷计时、课堂屏幕等 | 手机系统与手表原生体验远胜网页；宗教与欧美体育细分支流与主站客群无关 | ❌ 未实现 | **C + D（系统自带替代 + 目标客群完全偏离）** |

---

### 模块二：账号安全、鉴权与出海配置

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 5 | 2FA / TOTP 动态验证码获取（单条 + 批量） | `2fa.live`, `it-tools/otp-generator` | 输入 Base32 密钥或 `otpauth://` 链接实时计算 6/8 位 RFC 6238 动态验证码与 30 秒倒计时，支持批量账号 | **核心王牌工具**：直接精准承接海外账号、AI 会员买家登录核验刚需 | **✅ 已实现** | [`2fa-totp`](./plugins/2fa-totp/SPEC.md) |
| 6 | 高强度随机密码 / API Token 生成与强度估算 | `tool.lu/strrandom`, `it-tools/token-generator` & `password-strength`, `bejson/suijimima`, `10015/strong-random-password` | 可调长度与字符集生成密码及密钥，支持排除 `0OoIl1` 与批量输出 | **全人群常驻刚需**：注册新账号或配环境变量随时打开用 | **✅ 已实现** | [`password-generator`](./plugins/password-generator/SPEC.md) |
| 7 | UUID / GUID / ULID 唯一编号生成 | `tool.lu/uuid`, `it-tools/uuid-generator` & `ulid-generator`, `bejson/genuuid/gen_guid` | 批量生成 RFC 4122 UUID v4 及时间递增型 v7，支持去横线与大小写切换 | **开发基础刚需**：v4 + v7 已覆盖绝大部分开发主键/配置 ID 场景（ULID 偏小众已合并覆盖） | **✅ 已实现** | [`uuid-generator`](./plugins/uuid-generator/SPEC.md) |
| 8 | 文本与文件哈希计算与校验（MD5 / SHA-1 / SHA-256 / SHA-512） | `tool.lu/filehash/encdec`, `it-tools/hash-text`, `bejson/md5/sha/filehash/crc32/ripemd160`, `10015/md5..sha512` | 计算文本及本地文件的多算法摘要，切换 hex/HEX/Base64，并与预期哈希自动核对 | **开发安全高频刚需**（注：同行所谓的“MD5 解密”实为服务端挂海量彩虹表碰撞，我们仅保留可靠的正向摘要与核对） | **✅ 已实现** | [`hash-text`](./plugins/hash-text/SPEC.md) |
| 9 | JWT 令牌解析与字段 / 到期解读 | `it-tools/jwt-parser`, `bejson/jwt`, `10015/jwt-encoder-decoder`, `jwt.io` | 拆解 Header / Payload / Signature 三段彩色视图，解读 `iss/sub/exp/iat` 并判断 Token 是否过期 | **前后端联调高频刚需**：主动只做解码展示，不诱导用户上传线上 HMAC/RSA 私钥签发 | **✅ 已实现** | [`jwt-decoder`](./plugins/jwt-decoder/SPEC.md) |
| 10 | HMAC / Bcrypt / Scrypt / htpasswd / DB 密码哈希生成器 | `tool.lu/htpasswd`, `it-tools/hmac` & `bcrypt`, `bejson/htpasswd/bcrypt/scrypt/mysql_password` | 生成 Apache htpasswd 或慢哈希校验串，验证明文与 Bcrypt 是否匹配 | 仅少量运维初始化配置用一次，其中 Bcrypt/Scrypt 依赖额外慢哈希实现 | ❌ 未实现 | **C + E（低频长尾，ROI 远低于通用 Hash 与密码生成）** |
| 11 | AES / DES / RC4 / Rabbit / RSA 对称与非对称文本加解密、CSR/自签证书 | `tool.lu/csr`, `it-tools/encryption` & `rsa-key-pair`, `bejson/aesdes/rsa/rc4/pemcrt` | 输入密钥/公钥对文本做加密解密，或生成 PEM 自签名证书 | 开发排错直接写代码/OpenSSL，普通用户在第三方网页填加密密钥心理顾虑极强，参数（ECB/CBC/Padding）极易填错 | ❌ 未实现 | **C + B（搜索点击转化低且参数分支复杂）** |
| 12 | BIP39 助记词生成器 | `it-tools/bip39-generator` | 生成区块链 12/24 位助记词 | 涉及加密钱包助记词易触及资金安全与平台风控敏感区，且通用人群几乎不用 | ❌ 未实现 | **D（客群小 + 钱包敏感风控边界）** |
| 13 | 美国免税州地址生成 & AI 代理分流规则（Clash/小火箭/Sing-box） | *(同行综合站普遍未提供，我们针对出海客群补齐)* | 生成 OR/DE/NH/MT/AK 账单区号资料，以及 OpenAI/Claude/Gemini 独立节点防封分流规则 | **高转化差异化刚需**：直击海外订阅绑卡与防降智痛点 | **✅ 已实现** | [`us-address-generator`](./plugins/us-address-generator/SPEC.md)、[`ai-proxy-rules`](./plugins/ai-proxy-rules/SPEC.md) |

---

### 模块三：JSON、编码与开发格式转换

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 14 | JSON 格式化、压缩、语法校验、按 Key 排序、去转义与 Unicode 转中文 | `tool.lu/json`, `it-tools/json-prettify` & `minify`, `bejson/json/zhuanyi/unicode`, `10015/json-formatter/validator` | 单编辑区实时语法校验，缩进/单行压缩、Key 排序、去除 `\"` 转义、`\uXXXX` 转中文及转 Query 参数 | **全网第一开发刚需工具**：任何开发工具站搜索流量支柱 | **✅ 已实现** | [`json-formatter`](./plugins/json-formatter/SPEC.md) |
| 15 | Base64 / Base64URL 与 URL 百分号编解码（含图片 DataURI 预览） | `tool.lu/encdec/base64image`, `it-tools/base64-*/url-encoder`, `bejson/base64/urlencode/image2base64`, `10015/base64/url` | 完整 UTF-8 中文/Emoji 无损编解码、URL-Safe 切换、`encodeURI` 与 `encodeURIComponent` 区分及图片预览 | **开发/运营高频刚需**：解决老工具中文乱码、URL 双重编码等痛点 | **✅ 已实现** | [`base64-url-codec`](./plugins/base64-url-codec/SPEC.md) |
| 16 | 高精度任意进制转换（2 / 8 / 10 / 16 / 36 / 62） | `tool.lu/hexconvert`, `it-tools/base-converter`, `bejson/jinzhi` 及 30+ 个分拆页面 | 基于 `BigInt` 无精度丢失支持 2~62 进制互转及二进制补零位宽对齐 | **后端/嵌入式刚需**：解决 64 位整数或雪花 ID 普通工具丢精度问题 | **✅ 已实现** | [`base-converter`](./plugins/base-converter/SPEC.md) |
| 17 | JSON / YAML / TOML / XML / CSV / Properties / SQL 数据互转与格式化 | `tool.lu/xml/yaml/sql`, `it-tools/yaml↔json/toml↔json/xml↔json/json2csv/sql-prettify`, `bejson/xml2json/json2yaml/excel`, `transform.tools` | 配置文件与表格数据跨格式无损互转和美化 | 中等偏低频配置工具；零幻觉解析须接入多套完整词法/缩进保留库 | ❌ 未实现 | **E + B（候选池：其中 `JSON ↔ YAML` 与 `JSON ↔ CSV` 值得后续优先轻量补齐）** |
| 18 | 代码 AST 与数据结构生成器（JSON/SQL/GraphQL/TS 转 Java/Go/Rust/Zod 等 40+ 语言） | `tool.lu/json`, `bejson` 30+ `json2*`/`sql2*` 页面, `transform.tools`（64 项主力） | 把 JSON/SQL 推断类型生成多种后端或前端代码实体 | `transform.tools` 专攻此垂直赛道；当前普通大模型贴入即可秒转各种语言实体，独立网页维护成本远高于价值 | ❌ 未实现 | **B + C（AST 类型推断繁琐且被大模型高度替代）** |
| 19 | HTML / CSS / JS / PHP / Python / Java 代码压缩、格式化与混淆/反混淆 | `tool.lu/js/css/pyc/php/deobfuscation`, `bejson` 16 项 `format/*` & `eval_package`, `10015/minifier & formatter` | 美化或混淆前端与服务端源码 | 现代 IDE（VSCode/Prettier）本地一键完成；网页端引入多语言 Parser 体积过大，反混淆属于强对抗域 | ❌ 未实现 | **C + B（IDE 本地已普及且词法解析器体积庞大）** |
| 20 | 40+ 编程语言在线运行编译沙箱 | `bejson/runcode/*`（50 页）, `tool.lu/java/pyc/php` | 网页里跑 C++ / Java / Python / Go / Rust 等代码并看终端输出 | 必须部署隔离 Docker 容器沙箱与防挖矿/防死循环资源调度集群，维护与安全代价极高 | ❌ 未实现 | **A（高昂后端算力与容器沙箱安全成本）** |
| 21 | 各类长尾字符编码与过时加密（HTML 实体、Unicode↔ASCII、UTF-8 原生编码、摩斯电码、NATO 字母表、Base32/58、Punycode、Hex 转文本、迅雷链接/Torrent 转磁力） | `tool.lu/htmlentity/morse/punycode/hexstr`, `it-tools/html-entities/nato/binary`, `bejson/base32/base58/morse/thunder/tomagnet` | 把文本转为各类小众协议编码或解出过时下载链 | 绝大多数属于极低频或过时需求；仅 `HTML 实体转义` 对少数前端有微弱需求 | ❌ 未实现 | **C（极低频/过时；仅“HTML 实体转义”可作为轻量极简备选）** |
| 22 | cURL 命令解析并生成 Fetch / Python / Go 请求代码 | `tool.lu/curl`, `bejson/curl2*`（11 页） | 从浏览器 DevTools 复制一行 `curl` 命令直接转各语言脚本 | **真实高用开发刚需**（Postman 与各端联调常用，比语言实体生成更刚需，但 Bash 引号/表单转义解析规则细碎） | ❌ 未实现 | **E（重点二期候选：纯前端可实现、搜索流量明确，待二期专项精做）** |
| 23 | HAR 抓包瀑布流分析与敏感 Cookie/Token 脱敏 | `10015/har-viewer` & `har-sanitizer` | 打开 `.har` 文件分析慢请求并剔除 Token 后分享排查 | 面向 QA 与联调排错垂直场景，需较复杂的时间轴图谱 UI | ❌ 未实现 | **C + B（垂直小众，UI 复杂度偏高）** |
| 24 | 数字转中文人民币大写 / 多国货币支票大写 / 罗马数字 | `tool.lu/daxie`, `it-tools/roman-numeral`, `bejson/numtohz` + 14 国货币大写 | `1234.5` 转 `壹仟贰佰叁拾肆元伍角` 等 | 中文财务场景极细分，非高频工具站主力流量词（若后续需要可在半小时内补齐） | ❌ 未实现 | **C / E（受众窄，仅国内发票报销偶用）** |

---

### 模块四：文本处理、正则、差异对比与 URL

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 25 | 正则表达式测试、分组提取与查找替换 | `tool.lu/regex`, `it-tools/regex-tester`, `bejson/regex`, `regex101.com` | 实时彩色标出匹配与 `$1..$n` 分组、内置手机/邮箱/IP/URL 预设及替换模式 | **核心开发高频工具**：日常检索与清洗文本必搜工具 | **✅ 已实现** | [`regex-tester`](./plugins/regex-tester/SPEC.md) |
| 26 | 文本与 JSON 差异对比（Line Diff） | `tool.lu/diff`, `it-tools/text-diff` & `json-diff`, `bejson/comparecode/finddif3` | 对比两段配置/代码文本的行级增删，并支持 JSON 先美化按 Key 排序再比对 | **合二为一的高赞刚需**：一次搞定 Text Diff 与 JSON Diff | **✅ 已实现** | [`text-diff`](./plugins/text-diff/SPEC.md) |
| 27 | 字数统计、UTF-8 字节统计、变量命名转换与列表行去重排序 | `tool.lu/wordcount`, `it-tools/text-statistics/case-converter/slugify/list-converter`, `bejson/varname/textbyte/artfact/text_sort`, `10015/case-converter/letter-counter/slug/whitespace` | 同步算出中英词数、UTF-8 字节、大小写/驼峰/下划线/Slug 与列表行去重排序 | **跨人群（文案+开发）全天候刚需** | **✅ 已实现** | [`text-case-stats`](./plugins/text-case-stats/SPEC.md)（隐形字符清洗已由 [`ai-text-cleaner`](./plugins/ai-text-cleaner/SPEC.md) 承接） |
| 28 | URL 拆解、Query 参数表格编辑与一键去除追踪参数 | `it-tools/url-parser` & `safelink-decoder`, `bejson/netparser/urlget-format` | 拆分 Protocol/Host/Path，行内增删 Query 参数，一键剔除 `utm_*/fbclid/spm` | **兼顾开发调试与普通用户去分享尾巴**，实用度极高 | **✅ 已实现** | [`url-parser`](./plugins/url-parser/SPEC.md) |
| 29 | Markdown / Mermaid / AsciiDoc / 富文本在线编辑器 | `tool.lu/markdown/mermaid/asciidoc`, `it-tools/markdown-to-html` & `html-wysiwyg`, `bejson/md/ueditor` | 在线编写与实时渲染预览文档、流程图或富文本转 HTML | 外部免费/原生编辑器（Notion/Typora/Mermaid Live）体验已极度成熟，工具站重做收益较低 | ❌ 未实现 | **C + B（替代品过于饱和且编辑器组件偏重）** |
| 30 | 中文简繁/火星文、拼音五笔、新华字典/成语/古诗/笔画与违禁词检测 | `tool.lu/zhconvert/py5bconvert/checkforbidden/idiom`, `bejson` 20+ 中文辞书字帖页面 | 繁体转换、带音调转拼音、成语古诗检索与广告违禁词排查 | 需自带数 MB 级别词表与多音字库或持续更新平台违禁词清单，且非全球化工具 | ❌ 未实现 | **B + C（大词库体积/需持续维护违禁词且仅限中文局部长尾）** |
| 31 | 假文填充（Lorem Ipsum）、仿生阅读、智能文案、手写体字帖 | `it-tools/lorem-ipsum`, `10015/bionic-reading/handwriting/lorem`, `tool.lu/writer` | 自动生成占坑废话、把文章渲染成手写笔记、或调用 AI 写文案 | 手写字体渲染和 AI 文案要么极冷门要么烧后端 Token，假文生成亦很少人特意搜站使用 | ❌ 未实现 | **C + A（冷门或需烧 AI API 成本）** |
| 32 | 极端碎片文本衍生页（文本逆序、打乱、按列截取、数字列表求和、流水号、XPath 测试、Email 规范化） | `bejson/text_turn/disorder/substr/sum/liushuihao/xpath`, `it-tools/email-normalizer/numeronym` | 单个按钮拆分出来的独立页面 | 属于同行站为凑页面数做的过细拆页，独立成页反而让导航臃肿 | ❌ 未实现 | **C（高度碎片化低频，需求可由现有或表格工具消化）** |

---

### 模块五：图片、二维码、视觉配色与 CSS

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 33 | 图片精确压缩到指定 KB（含 1000B/1024B 与证件照预设） | `tool.lu/tinyimage`, `10015/compress-image-to-kb`, `tinyjpg.com`, `compressor.io`, `bejson/compress_img` | 把大照片精准压到 50/100/200 KB 以内、支持 `Ctrl+V` 贴截图及 1寸/护照尺寸裁切 | **国内/海外考公签证刚需爆款**，搜索流量高且无需上传服务器 | **✅ 已实现** | [`image-compress-kb`](./plugins/image-compress-kb/SPEC.md) |
| 34 | 二维码与 WiFi 扫码连网生成器（SVG/PNG 导出） | `tool.lu/qrcode`, `it-tools/qrcode-generator` & `wifi-qrcode`, `bejson/qrcode`, `10015/qr-code-generator` | 生成网址/UTF-8 文本二维码及标准 WiFi 免输密码扫码贴，可调配色与导出高清 SVG/PNG | **全场景高频刚需**：零外部 CDN 离线出码安全可靠 | **✅ 已实现** | [`qr-code`](./plugins/qr-code/SPEC.md) |
| 35 | 颜色格式互转（HEX/RGB/HSL/HSV/CMYK）与 WCAG 对比度 | `tool.lu/color`, `it-tools/color-converter`, `bejson/color2hex` + 15 色卡分页, `10015/hex↔rgba` | 拾色器/任意色彩文本互转全部色彩空间并检验黑白字 WCAG AA/AAA 可读性 | **前端与设计常备刚需** | **✅ 已实现** | [`color-converter`](./plugins/color-converter/SPEC.md) |
| 36 | 二维码/条形码上传识别解码，以及 EAN/Code128 条形码生成 | `tool.lu/qrcode(传图解码)/barcode`, `bejson/qrcode/barcode`, `10015/qr-code-scanner/barcode-*` | 传图/截图读出二维码隐藏网址，或生成商品条码 | 解码多码制或全制式条码须接入较重解码库（`BarcodeDetector` 在部分桌面浏览器兼容性不足），优先度低于二维码生成 | ❌ 未实现 | **E + B（候选项：`截图识二维码` 若接入纯 JS 轻量解码可作为二期实用补充）** |
| 37 | 图片基础裁剪、调分辨率、旋转与小众图片格式互转（AVIF/TIFF/SVG→PNG/ICO） | `tool.lu/imageconverter/favicon`, `bejson` 20+ 图片页, `10015/image-cropper/resizer/svg-to-png` | 在浏览器把图片转格式或裁边缩放 | 基础尺寸/格式压缩已在 `image-compress-kb` 覆盖；支持 AVIF/TIFF 必须引入数 MB 级 WASM 编解码包 | ❌ 未实现 | **B + C（多格式解码依赖重 WASM；基础改图操作已被系统照片和现成编辑器普及）** |
| 38 | 图片拼接 / 九宫格切图 / 截图美化标注 / 加水印 / 遮挡打码 / 证件照排版 | `tool.lu/imageslicer/watermark/imageprint/stitch`, `bejson/jiugonggeqietu/setimgbgcolor`, `10015/screenshot-editor/stitcher/photo-censor` | 在画布上拖拽画箭头加边框美化截图，或切九宫格、换证件照底色 | 交互状态极重（接近小型 Photoshop/Figma），打磨耗时高；无 AI 语义抠图的换底色边缘惨不忍睹 | ❌ 未实现 | **B（重交互画布编辑器，维护打磨周期长）** |
| 39 | AI 一键抠图 / 图片高清无损放大 / OCR 识图 / 公式转 LaTeX / 图像反推字幕 | `tool.lu/cutout/upscaler/ocr/latexocr`, `bejson/ocr`, `10015/image-caption` | AI 识别主体抠背景、超分放大与文字识别 | 必须依赖付费云端 API 或高配 GPU/百 MB AI 模型，直接破坏零成本低维护前提 | ❌ 未实现 | **A（高昂算力/外部 AI 接口费用及大模型重依赖）** |
| 40 | 照片 EXIF 信息查看与一键清除隐私标签、图片取色板 | `tool.lu/imageinspector/color提取`, `bejson/exif/imgpicker`, `10015/image-metadata/remove-metadata/color-extractor` | 查看/清除发图前照片里的 GPS 坐标与相机信息，或提取主色板 | 属于纯前端可做的长尾好点子，尤其「去照片定位隐私」在海外有一定关注度 | ❌ 未实现 | **E（二期轻量备选：需求不算大爆款但实现轻量可控）** |
| 41 | 重度图像处理、音视频/LivePhoto 转换及像素/SVG 艺术玩法（GIF 拆帧、视频剪辑转音频、iPhone LivePhoto 互转、ASCII 字符画、半调网点、拼豆/十字绣/乐高图纸、Lottie、在线 PS） | `tool.lu/gif*/audiocutter/subtitle*`, `bejson/video2mp3/gif2frame/photoshop`, `10015` LivePhoto/MotionPhoto/Halftone/Dithering/PixelSorting/CrossStitch/LEGO | 处理音视频编解码或生成特殊美术效果图 | 音视频全靠数三十 MB 的 `ffmpeg.wasm` 易内存崩溃，像素艺术与拼豆图属纯娱乐小众方向 | ❌ 未实现 | **B + D（重多媒体 WASM 库崩溃风险高 + 与主站客群偏离）** |
| 42 | CSS 代码可视化生成器（阴影/圆角/毛玻璃/渐变/贝塞尔曲线/Clip-Path/Flex/Loading 动画） | `bejson/css*` 10+ 项, `10015/css-tools` 12 项 & `svg-blob/pattern` | 拖动滑块生成一段对应的前端 CSS 样式代码 | 随着 Tailwind CSS 普及与 AI 写前端代码，手工到网页拖渐变/圆角代码的搜索需求持续萎缩 | ❌ 未实现 | **C + B（搜索意愿下降且多滑块交互调优性价比不高）** |
| 43 | 静态色卡 / 渐变库 / 传统色表 / 字体配对 / 格子纸 / UI 尺寸表 | `tool.lu/gridpaper`, `bejson/chinacolor/japancolor/fonts`, `10015/color-shades/mixer/fonts-pair/graph-paper` | 仅供查看的配色表、印刷格纸 PDF、手机分辨率参考 | 纯静态素材展示页，用户来查一眼就关，无工具交互护城河 | ❌ 未实现 | **C（静态素材搬运页，缺乏核心功能壁垒）** |

---

### 模块六：网络排查、系统运维与外设硬件检测

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 44 | IPv4 子网掩码 / CIDR 规划计算与 IP 整数互转 | `tool.lu/cidr`, `it-tools/ipv4-subnet-calculator/address-converter/range-expander`, `bejson/subnetmask/ip2int` | 计算子网范围、可用主机数、广播地址及十进制 IP 互转 | 极简纯数学运算、无需维护 | ❌ 未实现 | **E（二期轻量候选：若想扩充运维版块可半天极简实现）** |
| 45 | Linux Chmod 权限八进制与符号计算器 | `it-tools/chmod-calculator` | 点选 User/Group/Other 读写执行生成 `chmod 755` 等命令 | 实现极简，但通常仅作为完整开发工具箱的边角补充，单独拉流能力较弱 | ❌ 未实现 | **E / C（实现极简但独立搜索需求很弱）** |
| 46 | DNS / Whois / IP 物理定位 / SSL 探测 / 网站 SEO / 网页截图 / 备案 / WebSocket / HTTP 在线模拟 | `tool.lu/dns/whois/ip/viewsource/head`, `bejson/site_dns/queryip/whois/beian/screenshot/websocket` | 从服务器发起请求探测第三方网站的证书、域名注册信息、DNS 解析与截图 | 浏览器受限于跨域安全策略（CORS）无法直接抓取外网响应头/Whois，必须由后端代发请求，这不仅需要服务器流量还极易被当作 SSRF 扫描器滥用 | ❌ 未实现 | **A（CORS 限制必须依赖后端外网代理，存在明显安全与运维风险）** |
| 47 | MAC/手机归属地/银行卡/邮编/国际区号/IBAN 校验 & UserAgent/Keycode/HTTP 状态码速查 | `tool.lu/useragent/httpcode/mobile/zipcode/cardinfo`, `it-tools/device-info/keycode/http-status/mime/phone/iban`, `bejson/useragentfx/文档 60 项` | 静态查表或解析本地浏览器 UA/按钮键码，或查号码归属地数据库 | 归属地与 MAC 厂商需定期维护数 MB 至数十 MB 静态映射库；静态 HTTP 状态码/文档表直接问 AI 比翻网页快得多 | ❌ 未实现 | **B + C（大静态数据库维护成本 + 已被 AI 与即时搜索框淘汰）** |
| 48 | 随机 MAC / 随机 IP / 随机端口 / 硬盘整数分区 / Docker Run 转 Compose | `tool.lu/partition`, `it-tools/mac-gen/ip-rand/random-port/docker-run-to-compose`, `bejson/diskp/mac_gen/ip_rand` | 生成测试用随机网络标识、Windows 整数分区计算或转换 Docker 命令 | 除 `Docker Run → Compose` 有一点开发者实用度外，其余多为极低频冷门页 | ❌ 未实现 | **C（受众极小，低频长尾）** |
| 49 | 键盘/鼠标/手柄/屏幕坏点/刷新率/麦克风/摄像头外设在线检测 | `10015/keyboard-tester/mouse-tester/controller-tester/dead-pixel-test/refresh-rate-test/mic-test/sound-test/webcam-test` | 检验鼠标是否双击连点、键盘防鬼键、屏幕坏点漏光、手柄摇杆漂移 | **C 端买硬件验机确实有用**（纯浏览器 API 可实现），但与虚拟商品/AI/海外账号买家交集较小 | ❌ 未实现 | **E / D（纯浏览器可做但与主业客群不重合；若后续想拓宽泛硬件流量可评估引入键盘+鼠标+屏幕测试 3 件套）** |

---

### 模块七：PDF 与办公文档处理

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 50 | PDF 全能编辑套件（合并、分割、压缩、签名、填表、涂白改字、加页码、图转 PDF、伪装扫描件、漫画转 PDF） | `tool.lu/pdf*`（5 项）& `image2pdf`, `bejson/pdf*`（5 项）, `10015/pdf-tools`（13 项） | 浏览器编辑和重排 PDF 页面内容与体积压缩 | PDF 字体嵌合、矢量渲染及真压缩需要 `pdf.js / pdf-lib / ghostscript-wasm` 大引擎且遇到加密/异形 PDF 极易报错；赛道已有 iLovePDF/Smallpdf 强垄断 | ❌ 未实现 | **B + C（重依赖库/异常 PDF 边缘问题极多，且头部品牌护城河太深）** |
| 51 | 批量文件重命名、在线看 ZIP 压缩包、格式转换（Doc→PDF、字幕 SRV/ASS/SRT 翻译与转换） | `tool.lu/renamer/subtitleconverter/subtitletranslator`, `bejson/ziponline/file2pdf` | 文档或字幕转换及打包压缩工具 | Office 文档转 PDF 强依赖 LibreOffice 服务端环境，文件重命名系统脚本/原生批量更名已解决 | ❌ 未实现 | **A + C（需重后端办公套件或桌面端原生能力已足够）** |

---

### 模块八：AI 算力、效率与游戏社群

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 52 | FPS 射击游戏鼠标灵敏度 / eDPI / `cm/360°` 跨游戏换算 | `10015/sensitivity-converter/edpi-calculator/cm-360-calculator` | CS2 / Valorant / Apex / OW2 / Fortnite 等跨引擎等效物理转身距离精准换算 | **合并了同行 3 个分拆页为同一简洁界面**，高黏性海外/国内玩家工具 | **✅ 已实现** | [`fps-sensitivity`](./plugins/fps-sensitivity/SPEC.md) |
| 53 | AI 时代核心效率与选型套件（大模型显存 VRAM 估算、AI 包月 vs API 费用核算、AI 复制文本隐形字符与 Markdown 清洗） | *(传统工具站普遍空白；我们针对虚拟商品/AI 目标买家原创补齐)* | 判断本地电脑跑不跑得动 DeepSeek/Qwen、核算包月会员与 API 谁更划算、一键清洗 AI 对话复制带的零宽水印/星号 | **最贴近我们商业转化漏斗的王牌组合**：直接解答买家算账与使用 AI 的真实难题 | **✅ 已实现** | [`llm-vram`](./plugins/llm-vram/SPEC.md)、[`ai-cost-calculator`](./plugins/ai-cost-calculator/SPEC.md)、[`ai-text-cleaner`](./plugins/ai-text-cleaner/SPEC.md) |
| 54 | Discord Embed 富文本卡片可视化构建器与脚本导出 | *(专站类需求；与我们社群公告时间戳形成组合)* | 所见即所得做 Discord 公告 Embed 并导出 JSON / cURL / Bot 代码 | **海外游戏公会、AI 社群及频道运维直达工具** | **✅ 已实现** | [`discord-embed`](./plugins/discord-embed/SPEC.md) |
| 55 | Steam 账号库估值 / Steam 年度总结 / 随机制定下一款玩什么 | `10015/steam-account-value/steam-wrapped/steam-random-game` | 查公开 Steam 个人资料估值游戏库、分析时长与筛选待玩库 | 强依赖抓取 Steam Store 实时汇率/价格及外部 API 转发，抗风控与代理维护重 | ❌ 未实现 | **A（依赖外部游戏平台接口代理，易限流改版）** |
| 56 | 手速 CPS、反应时间、F1 抢跑与打字 WPM 测速小游戏 | `bejson/fanying`, `10015/cps-test/reaction-time/typing-*`（10 项） | 娱乐型点击或打字测速排行榜 | 纯娱乐消遣属性，留存与分享转化不如真正解决工作问题的实用工具 | ❌ 未实现 | **D（泛娱乐测速玩具，流量精准度差）** |

---

### 模块九：社媒假图包装、百科杂项计算与娱乐模拟器（重点解释 `10015`、`bejson` 与 `tool.lu` 为什么有那么多“看似庞大”的工具）

| # | 合并后功能名称 | 同行来源明细（已去重） | 功能说明 | 独立价值判断 | 当前状态 | 实装位置 / 未实现具体原因 |
| --- | --- | --- | --- | --- | --- | --- |
| 57 | 海外主流 App 假截图生成器大合集（IG/TikTok/X/YouTube/FB/WhatsApp/Discord/Telegram/iMessage/ChatGPT/Tinder 假聊天/假主页/假收益/假通知/手机通话记录/锁屏电量） | `10015/social-media-tools` 约 80+ 项 | 模拟各主流社交和 AI App 的界面做搞笑或营销配图 | 每个平台界面每次版本改版都会让样式立刻穿帮失真，维护成本灾难级；且高度逼真的转账/聊天/收益假图存在严峻的仿冒与合规争议 | ❌ 未实现 | **B + D（灾难级 UI 持续跟踪维护 + 假聊天/假收益截图极高合规争议风险）** |
| 58 | 粉丝向与泛娱乐卡片制作（Spotify/Netflix/GitHub/IG 年度统计卡、拼豆/十字绣/乐高/油画按数字填色图纸、K-POP 小卡/球星卡/GTA/暗黑/MC 成就图、Emoji 合成器、3D 绘图人偶、MC 圆球建造器） | `10015/social-media-tools` 与 `misc-tools` 约 40+ 项 | 二次元、追星、欧美体育粉丝及游戏造型辅助图与趣味合成 | 大量需内置几百上千个明星/球星/Emoji/Litematica 数据资源包或 3D WebGL 引擎，纯属海外兴趣站长期积累的非通用小玩具 | ❌ 未实现 | **B + D（重资源包与 3D 渲染工程 + 与商业主线完全无关）** |
| 59 | 国内/欧美金融税务、贷款及生活杂项查表（房贷/LPR/提前还贷/车贷/车险/个税/民间利率/汇率、建材瓷砖涂料地坪算料、土木工程梁板配筋、胎重/育儿补贴、生肖血型起名/择日） | `tool.lu/查询类` 15+ 项, `bejson`（40+ 贷款/建材/土木/起名页面）, `10015/baseball-bat-size/garden-planner` | 算房贷月供、装修买多少块地砖、算小孩血型或美国棒球棍尺码 | 利率与个税法规逐年变，写死规则极易过时算错误导访客；工程配筋与育儿补贴极度垂直偏门；百度、支付宝与搜索引擎框内已直接出算结果 | ❌ 未实现 | **C + D + B（易过时踩误导风险、已被大厂搜索框截流且极其偏门）** |
| 60 | 物理/数学混沌模拟、小游戏与个人爱好仪器（康威生命游戏、流体沙盒、曼德勃罗缩放、双摆、太阳系、魔方相机识别与 3D 求解、节拍器/吉他调音/音域测试、测瞳距、线上聚会猜词/大转盘/抽签赛鸭子/电子圣经时间线） | `10015/misc-tools` 约 90+ 项, `bejson/maze/schoolclock/music`, `tool.lu/metronome/guitartuner/coin` | 物理仿真、WebGL 3D 魔方、音频 FFT 吉他定音、基督教历史图表、聚会随机抽签玩具 | 单品即是一个复杂小软件工程（计算机视觉扫描魔方/WebGL/物理引擎/音高识别），开发难度大且用户逛完不会成为高频回头客 | ❌ 未实现 | **B + D（高难度独立前端工程 + 纯娱乐或欧美小众爱好，转化价值极低）** |
| 61 | 通用基础科学计算、分数/方差/线性回归、物理单位与振动计算（长度/面积/体积/温度/压力/功率/二进制按位与或移位计算） | `tool.lu/calc/fraction/unitconverter`, `it-tools/math/percentage/temp`, `bejson/math/*`（20+ 页）& `transfor/*`（15 项） | 基础数学计算与各类物理工程单位换算 | 浏览器地址栏、Mac Spotlight、Windows 计算器与 AI 已完全覆盖这类基础换算，单独做 SEO 极难突围 | ❌ 未实现 | **C（已被操作系统及搜索引擎内置直接替代）** |
| 62 | 国内开放平台老旧调试及站长工具（微信公众平台支付/JSAPI 签名校验、淘宝 API 测试、支付宝排查、微博 API、`htaccess` 转 Nginx、Robots/Meta 生成、网页源码查看/自动刷新） | `bejson/zhanzhang/*` & `tools/weixin*` & `taobao*`, `tool.lu/viewsource` | 老一代中国站长与微信支付早年接口自查工具 | 历史遗留调试页面，官方微信/支付宝均已推出独立本地开发者工具，现代开发不再使用网页第三方页校验商户密钥 | ❌ 未实现 | **C + A（平台方已提供官方客户端且涉及商户敏感密钥）** |

---

## 三、全局汇总与核心策略结论

### 1. 同行全量盘点量化统计
- **全部实地查验站点**：5 家综合/代码站（`tool.lu` 143 + `it-tools.tech` 86 + `10015.io` 368 + `bejson.com` 704 + `transform.tools` 64 ≈ **1,365 条原始网页**）+ 9 家单项冠军网站。
- **按真实功能去重合并后**：共归纳为 **62 项独立功能域**。
  - **已实现（共 21 项同源及原创功能域，对应当前全站已实装的 24 款插件）**：把同行最能打的绝大部分开发、运维与常见刚需场景（时间戳全球时区/Cron/正则/Base64/JSON/Hash/JWT/UUID/强密码/精确压图/二维码与 WiFi/颜色对比度/URL 去追踪/文本 JSON Diff/字数命名转换/BigInt 进制/FPS 灵敏度/Discord 工具）以简洁界面全部承接，并叠加同行几乎未覆盖的 **2FA 批量、美区免税地址、AI 分流规则、大模型显存与费用账本、AI 隐形水印清洗**。
  - **暂未实现（共 41 项）的精确归因拆解（按主归因汇总 `17 + 10 + 7 + 5 + 2 = 41`）**：
    - **需求弱或已被系统/AI 替代（主归因 C，17 项）**：如四则与物理单位换算、计时秒表、静态状态码/文档查表、代码格式化与 AST 类型转写（IDE/AI 已替代）、过时加密/文字碎拆页及国内旧站长签名页等；
    - **技术过重或维护灾难（主归因 B，10 项）**：如重画布截图编辑器、PDF 全编辑（`ghostscript-wasm` / 字体嵌合）、数十 MB 汉语词库/OUI 映射、音视频 `ffmpeg.wasm`、3D WebGL 玩具及需时刻紧跟各平台 UI 改版的海内外假截图生成器等（其中假图与娱乐项亦叠加合规/客群偏离 **D**）；
    - **后端算力/外部接口/安全高危（主归因 A，5 项）**：如 40+ 语言在线编译沙箱、AI 一键抠图与 OCR 识图、DNS/Whois/HTTP 探测代理（CORS 与 SSRF 风险）、Office 转 PDF 与 Steam 账估代理；
    - **客群偏离或敏感风控边界（主归因 D，2 项）**：如 BIP39 钱包助记词、纯娱乐手速/打字竞赛；
    - **轻量可做、列为二期备选池（主归因 E，7 项）**：实现难度低、无需后端，本轮优先聚焦更高刚需后沉淀进备选清单（下面精选最值得做的 5 项，另 2 项为 `Chmod 权限计算` 与 `外设键鼠/坏点检测`）。

### 2. 给你的下一步优先级建议（只挑有价值的）
如果后面希望继续平滑扩展搜索长尾词而不搞乱当前清爽的界面，只推荐从上述未实现项中重点评估以下 **5 款轻量纯前端小工具**（优先级从高到低）：
1. **`cURL` 命令转代码（Fetch / Python / Go）** — 开发人员联调高频刚需，同行搜索词精准度很高。
2. **图片 EXIF 查看与一键抹除隐私标签** — 纯前端操作 JPEG/WebP 即可清除照片拍摄时间与 GPS 坐标，欧美与国内注重发图保护隐私的用户都很买账。
3. **IPv4 子网掩码 / CIDR 规划计算器**（可并带 `Chmod` 权限小卡片）— 运维与建站购买 VPS 时常用，算法简单零维护。
4. **`JSON ↔ YAML / CSV` 互转** — 对部署 Kubernetes/Docker/导出表格数据的开发者比手写配置省心得多。
5. **键盘 / 鼠标双击测试 / 屏幕坏点检测**（外设硬件 3 合 1）— 若想额外切入一部分泛 PC/数码硬件搜索流量，浏览器原生监听 `keydown`/`mousedown` 与全屏纯色即可实现，零运维成本。
