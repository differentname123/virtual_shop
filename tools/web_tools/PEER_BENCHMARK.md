# 同行在线工具聚合站 & 单项冠军深度功能拆解与借鉴矩阵

> 调研方法：使用内置浏览器逐一实地访问、测试交互并拆解核心功能（零臆测，均经实际页面渲染验证）。  
> 全量同行工具去重盘点总表与“未实现项具体归因”完整审计报告详见：[PEER_FULL_INVENTORY_REPORT.md](./PEER_FULL_INVENTORY_REPORT.md)  
> 核心筛选准则：依据 [`AGENTS.md`](../../AGENTS.md) 与用户反馈——**只做“高刚需、100% 浏览器纯前端可实现、无需持续人工打磨、操作直观不堆砌”的功能；大而全但高维护或需重后端的工具一律不碰。**

---

## 一、实地调研站点清单

| 类型 | 站点 | 收录体量 / 定位 | 值得“直接拿来”的核心交互亮点 |
| --- | --- | --- | --- |
| 综合工具站 | [`tool.lu`](https://tool.lu/tool/) | 143 款开发/运维/图像/文本工具 | 时间戳实时跳动+暂停+418 时区+批量表；JSON/Hex/UUID 极简首屏；批量输出“只复制输出列” |
| 现代开源站 | [`it-tools.tech`](https://it-tools.tech/) | 86 款纯前端 Vue 开发者工具 | 左目录+居中窄卡片留白；免点击按钮实时响应；Hash 多算法/Base64 URL-Safe；`Ctrl+K` |
| 全球微工具 | [`10015.io`](https://10015.io/) | 365+ 细分轻工具 | 压图 `1000B vs 1024B` 与表单预设；同类工具横向小标签串联；本地收藏 |
| 中文高频站 | [`bejson.com`](https://www.bejson.com/) | 国内开发高频工具集合 | URL `encodeURI` 与 `encodeURIComponent` 并排双输出+内容互换；JSON 去转义/Unicode 转中文/排序 |
| 时间戳标杆 | [`epochconverter.com`](https://www.epochconverter.com/) | 全球时间戳标准参考站 | 实时时钟（点击暂停/复制/单位切换）；10/13/16/19 位自动识别提示；秒数转天时分；批量导出 CSV |
| 时区标杆 | [`unixtimestamp.com`](https://www.unixtimestamp.com/) | 时间戳与多城世界时钟 | UTC / 本地分栏清晰；`From Zone → To Zone` 时区互换对比；多城市对照 |
| 社群时间 | [`hammertime.cyou`](https://hammertime.cyou/en) | Discord 动态时间标杆 | 时区选择直接显示当前时间+GMT 偏移；自然语言偏移与分享锁参链接 `?t=...&tz=...` |
| 2FA 极简 | [`2fa.live`](https://2fa.live/) | 全球最知名网页取码工具 | 极简 4 控件（输入、提交、输出、复制），同时接单条与多行列表 |
| JWT 标杆 | [`jwt.io`](https://www.jwt.io/) | JWT 官方调试器 | 三段彩色高亮（Header/Payload/Sig）；`iat/exp/nbf` 自动译成可读时间；字段人话说明 |
| Cron 标杆 | [`crontab.guru`](https://crontab.guru/) | Cron 表达式权威解析站 | 醒目的一句人话解释 + 接下来多次执行时间 + 一键常用/随机预设 |
| 正则标杆 | [`regex101.com`](https://regex101.com/) | 专业正则测试台 | 实时高亮匹配与分组提取 + 常见正则速查芯片点击插入 |
| 压缩标杆 | [`tinyjpg.com`](https://tinyjpg.com/) | 图片压缩体验标杆 | 原图 vs 压缩体积直观对比、省去百分比徽章与即时下载 |

---

## 二、典型功能“可实现性”评估与取舍

### A. 现有 16 款工具查漏补缺（对比同行后暴露出的明确短板与修复）

| 工具 Slug | 对比同行暴露的短板 | 简单可实现改造方案（纯前端 JS） | 复杂度 |
| --- | --- | --- | --- |
| `discord-timestamp` | **严重缺失**：无实时跳动时钟、无法复制当前时间戳、**完全没有时区选择器**、缺少批量行转换与标准格式导出，只盯着 Discord 语法 | 重构升级为 **「时间戳与时区转换」**（保留原路径兼容）：① 顶部**实时跳动当前时间戳**（带 `秒/毫秒` 切换、`暂停/继续`、`复制`、`填入`）；② 完整 IANA **时区选择器**（常用城市置顶 + `Intl.supportedValuesOf('timeZone')` 全量时区，实时显示当前偏移与本地钟点）+ 多时区对照；③ 单个转换输出目标时区、UTC、ISO 8601、RFC 2822、SQL、相对时间与 Mongo ObjectID，自动识别 10/13/16/19 位；④ **三页签分段**：`单个转换` \| `批量转换`（多行输入 + 仅复制输出列 + 导出 CSV） \| `Discord 标签`；⑤ 折叠内含今日/本月边界时间戳与秒数时长拆解 | 简单（原生 `Intl` API，无外部依赖） |
| `json-formatter` | 缺少 `bejson` 极高点击的去转义/加转义、Unicode 转中文、`it-tools` 的 Key 排序 | 保留主编辑器清爽布局，在工具条下方折叠抽屉增加：**Unicode ↔ 中文**、**加/去斜杠转义**、**按 Key 排序** 与 **转 URL Query 参数** 一键操作 | 极简（~35 行纯 JS） |
| `hash-text` | 缺少 `it-tools` 的输出编码切换（小写/大写/Base64）与 `tool.lu/filehash` 的本地文件摘要校验 | 在结果列表顶增加编码分段切换（`hex 小写 \| HEX 大写 \| Base64`）；折叠区内支持 **选择本地文件计算摘要** 与 **粘贴预期哈希一键比对一致/不一致** | 简单（WebCrypto + 既有纯 JS fallback） |
| `base64-url-codec` | URL 模式缺少 `bejson` 的 `encodeURI` vs `encodeURIComponent` 区分；Base64 缺少 URL-Safe 选项与图片 DataURI 预览 | URL 模式可选 `完整地址 (保留 /?&=)` vs `参数值 (全编码)`；Base64 模式增加 `URL-Safe (-_ 无 =)`；解码 `data:image/...` 时自动显示图片缩略图与下载 | 极简（原生浏览器 API） |
| `jwt-decoder` | 缺少 `jwt.io` 直观的三段彩色区分、常见声明人话解释与 `iat/nbf/exp` 统一日期翻译 | 输入下方展示 **Header · Payload · Signature 三段分色条**；Payload 旁切换 `JSON \| 声明明细 (Claims)` 视图，自动注释 `iss/sub/aud/iat/nbf/exp` 含义并翻译对应本地时间 | 极简（~45 行纯 JS） |
| `uuid-generator` | 仅支持随机 v4，缺少近年后端常用的按时间排序 **UUID v7** | 首行精简选择器支持 `UUID v4 (随机) \| UUID v7 (时间戳有序)`，其余保持 `tool.lu/uuid` 极简风格 | 极简（~12 行纯 JS） |
| `password-generator` | 仅单条生成，缺少 `tool.lu/strrandom` 的**批量生成**与**剔除易混字符 (`0OlI1`)** | 保持首屏极简 4 开关 + 滑块，折叠项补充 **排除易混字符 (`0OlI1`)** 与 **批量条数 (`1 / 5 / 10`)** | 极简（~15 行纯 JS） |
| `image-compress-kb` | 仅有单一 1000B 算法与原比例，缺少 `10015.io` 的 1024B/证件尺寸常见上限预设 | 折叠区补充 `1000 B (严格表单) / 1024 B (系统读数)` 换算切换与常用尺寸快捷预设（护照/头像） | 极简（~20 行纯 JS） |

---

### B. 筛选落地的简单高价值新工具（对比 `tool.lu` / `it-tools` / `10015.io`）

| 筛选策略 | 工具 Slug & 中文名 | 核心借鉴来源 | 为何“简单、高用、低维护” | 本轮结论 |
| --- | --- | --- | --- | --- |
| **直接实现** | `qr-code`（二维码生成与 WiFi 扫码） | `tool.lu/qrcode` + `it-tools/qrcode-generator` + `wifi-qrcode-generator` | 文本/网址/WiFi 通用超高刚需；采用纯 JS 字节模式 QR + GF(256) Reed-Solomon 编码渲染矢量 SVG + Canvas PNG 下载，**零 CDN、纯离线、无需后端** | ✅ 本轮实现 |
| **直接实现** | `regex-tester`（正则测试与替换） | `tool.lu/regex` + `regex101.com` + `it-tools/regex-tester` | 浏览器原生 `RegExp`；实时彩色标出匹配片段、提取捕获组、`匹配 \| 查找替换` 切换、含邮箱/手机/IP/中文等高频预设与 JS/Python 片段 | ✅ 本轮实现 |
| **直接实现** | `crontab-tool`（Crontab 解析与调度计算） | `crontab.guru` + `tool.lu/crontab` + `it-tools/crontab-generator` | 纯 JS 解析 5 段表达式（兼容 `@daily/@hourly` 与 Vixie `DOM/DOW` 并集逻辑），即时输出中英人话解释 + **未来 7 次触发时间** + 常用预设 | ✅ 本轮实现 |
| **直接实现** | `text-diff`（文本与 JSON 差异对比） | `tool.lu/diff` + `it-tools/text-diff` + `json-diff` | 纯 JS LCS 行/词对比，支持行号高亮增删计数、忽略空白/大小写及 **一键 JSON 格式化+键排序后再比对**（同时解决 Text Diff 与 JSON Diff） | ✅ 本轮实现 |
| **直接实现** | `color-converter`（颜色互转与对比度） | `tool.lu/color` + `it-tools/color-converter` + `10015.io` | 拾色器/任意文本实时转 HEX、RGB、HSL、HSV、CMYK，并计算 **WCAG 黑/白字可读对比度**，助力前端与设计 | ✅ 本轮实现 |
| **直接实现** | `url-parser`（URL 拆解与参数编辑） | `it-tools/url-parser` + `10015.io` | 原生 `URL` 拆解协议/主机/端口/路径，表格化编辑/增删/复制每组 `Key=Value` Query 参数，外加“一键清除 UTM 追踪参数”实用小按钮 | ✅ 本轮实现 |
| **直接实现** | `text-case-stats`（字数统计与命名转换） | `tool.lu/wordcount` + `it-tools/case-converter` + `text-statistics` | 实时统计总字符/中文字/英文词/行数/UTF-8 字节，并一键转换 `camelCase` / `snake_case` / `kebab-case` / `PascalCase` / Slug + 文本行去重排序 | ✅ 本轮实现 |
| **直接实现** | `base-converter`（高精度进制转换） | `tool.lu/hexconvert` + `it-tools/base-converter` | 基于 JS 原生 `BigInt` 无精度丢失支持 2~62 进制互转，同屏输出 2/8/10/16/36/62 进制与 8/16/32/64 位补零视图 | ✅ 本轮实现 |
| **明确舍弃（高复杂度/需重后端/低性价比）** | 一键抠图、图片高清放大、OCR、在线编译（Java/Python/PHP）、DNS/Whois 查询、AI 智能生成 Cron | `tool.lu` 重工具 | 需持续烧钱 GPU/后端接口/外部反爬维护或大模型重依赖，违背纯前端免维护铁律 | ❌ 舍弃 |

---

## 三、灵感启发（同行没做好、但我们结合起来极好用的点）

1. **「统一时间戳台」= `it-tools` 实时多格式 + `tool.lu` 400+ 时区与批量表 + `epochconverter` 自动位宽检测**：同类工具长期割裂（有实时多格式的不能选时区；能选时区的要手动点提交），将三者克制地统一在一张干净面板中，一次满足开发排查、跨区运营与 Discord 社群三类需求。
2. **「JSON Diff + Text Diff 合一」**：多数网站将 JSON Diff 和 Text Diff 拆成两个工具，在对比工具中放一个「自动格式化 & Key 排序 JSON」开关即可一页搞定两件事。
3. **「Hash + 本地文件校验一体化」**：把单向算 Hash 与“粘贴预期校验码核对文件/文本”放在同一折叠区，避免用户拿到算出的 64 位字符串后还要肉眼比对。
4. **「URL 解析 + 极简去追踪（Strip UTM）」**：在参数编辑器旁加一键清除常见 `utm_* / fbclid / spm` 参数，普通用户分享干净链接也爱用。
5. **左侧导航高频大量工具不拥挤方案**：左侧栏支持分板块折叠与顶部即时筛选，既扩展到 24 款实用工具，又不牺牲首屏视觉呼吸感。
