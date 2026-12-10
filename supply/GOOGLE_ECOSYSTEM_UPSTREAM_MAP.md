# 谷歌账号与谷歌会员资格：底层原子商品图谱与全链路溯源实证 (`GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md`)

> **文档定位**：`virtual_shop` 仓库 `supply/` 层专项实证知识库（遵循 [`AGENTS.md`](../AGENTS.md) 实证闭环与 [`BLUEPRINT.md`](../BLUEPRINT.md) 三层边界）。  
> **配套直达链接全集（29 个底层商品 × Top 5 最低价与一手源链接）**：[`GOOGLE_CHEAPEST_LINKS.md`](./GOOGLE_CHEAPEST_LINKS.md)  
> **核验基准日期**：2026-12-06  
> **汇率折算口径（2026-12 实查中间价）**：`1 USD ≈ 6.67 CNY` · `1 EUR ≈ 7.25 CNY` · `1 RUB ≈ 0.0803 CNY` · `1 VND ≈ 0.000256 CNY` · `1 INR ≈ 0.0717 CNY` · `1 TRY ≈ 0.1309 CNY` · `1 NGN ≈ 0.00491 CNY` · `1 EGP ≈ 0.1237 CNY` · `1 ARS ≈ 0.00411 CNY`。  
> **证据等级标注**：`[库内实测]`（MongoDB `virtual_shop.supply_offers` 全量 28,044 条活跃数据实算）· `[实时探活]`（对独立站/发卡后台/工具站 HTTP 200 实访提取）· `[公开API]`（ACG-Faka 公开接口 / Plati Digiseller API / 5sim Guest API 实拉）· `[公开检索]`（全网检索实证）· `[遇盾未直连]`（遇 Cloudflare/WAF/断连，依规未绕过）。

---

## 〇、核心结论摘要与全链路供应链全景图

### 1. 数据审计与全库收口结论
- **全库盘点**：`virtual_shop.supply_offers` 共 **34,982** 条记录，其中活跃（`active=True`）**28,044** 条（100% 完成 `canon_stage=2` AI 语义清洗）。
- **谷歌生态精准抽提**：初筛命中 8,172 条记录；剥离 **2,052 条跨品牌伪关联噪音** 后，净得 **3,571 条有效活跃谷歌生态报价**（核心商品 **3,216** 条 + 配套工具/服务 **355** 条），**100% 收敛为 29 个互不重叠（MECE）的底层原子商品（25 个核心原子 SKU + 4 个配套原子 SKU），未归类 `0` 条**。
- **关键纠偏（极易误判的“伪谷歌”噪音）**：
  1. **OpenAI / Codex `5x / 10x Team` 轮转车（131+ 条）**：`aiapiprice` 错将大量 `Team 5x / 10x 过夜车 / 9席位口水车 / 额度500-1000刀` 归入 Gemini 类目，标题里写的 `谷歌邮箱 / G歌 / gm` 仅指登录该 ChatGPT Team 子号的邮箱载体，**底层 100% 是 OpenAI 账号，不是谷歌会员**。
  2. **`GFree`（iCloud/Hotmail 载体）与跨平台成品号（1,800+ 条）**：`GFree`、带 `AT+RT 可反代生图` 的 iCloud 号、以及标有 `Gmail注册` 的 ChatGPT / Claude / Apple ID / GitHub / TikTok / Kiro / Muse 账号，本质是下游平台账号。
  3. **纯 API 按 Token 计费中转（30+ 条）**：如 `Gemini API Token 50/100/200刀` 属于中转站额度，非账号或官方会员。

### 2. 四层垂直供应链穿透全景（Tier-0 → Tier-3）

```mermaid
flowchart TD
    subgraph T0["Tier-0：全球底层生产工艺 / 官方区域与活动补贴源头"]
        T0_REG["官方低价区直充<br/>Google One(AR $0.20/EG $0.25)<br/>YTB Prem(NG $1.24/EG $1.29/IN $1.55)<br/>AI Pro(AR $5.01/TR $5.28/EG $5.04)"]
        T0_PROMO["硬件/运营商/学习平台赠礼与学生机制<br/>Jio 18月 / Pixel 12月 / Xiaomi 3-6月<br/>Coursera 3月 / SheerID 12月活动"]
        T0_ULTRA["高阶消费与企业池机制<br/>iOS 低价区/正价内购 (5x/20x 母号)<br/>25000积分 Admin CDK / 家庭组4-5席拆卖"]
        T0_FARM["号商批量生产工厂<br/>5sim SMS ($0.0445印尼 ~ $0.45美国)<br/>住宅/家宽IP + 指纹环境 + 企业/EDU域名池"]
    end

    subgraph T1["Tier-1：全球一手批发集散与底层 CDK 中枢（库外主阵地）"]
        T1_RU["俄语系批发集市<br/>Plati/Digiseller · DarkStore · AccsMarket · Retriv<br/>例: Plus 2月 $0.78 | GCP300 $15 | YTB $3.73"]
        T1_VN["越南 MMO 批发源头<br/>Taphoammo.vn / 工作室直批<br/>例: 新Gmail ¥0.25-1.3 | 老号 ¥2.5-13 | GV ¥3.8-13"]
        T1_CDK["底层自动化 CDK 兑换与过码中枢（Hop 3 实访）<br/>1key.pw (VCC/SMS/学生/正价) · 86ai.one (Gemini)<br/>antigravityup.top (提RT/过码) · cdk.yuzuai.shop · giga-chad.shop"]
    end

    subgraph T2["Tier-2：国内发卡母站与垂直源头店铺（库内最低底价）"]
        T2_ACG["ACG-Faka 32站共享集群母站<br/>zhanghao66.com / onlyai.pro / haocunai.cn CDN<br/>例: 7天Gmail ¥5.5 | Pro月号 ¥40 | Ultra ¥200"]
        T2_LDXP["链动/16688 极低价源头店（实测克隆链底端）<br/>牟利ai (反重力¥4.5 / Plus链接¥5.5) · 天才程序员j36cecfg (OTP ¥0.47)<br/>怪兽源头guai (Ultra 20x Admin ¥608) · 旧梦/土豆AI/麦当蟹"]
        T2_VERT["高垂直度谷歌专科独立站（Hop 2 实访）<br/>google7676.top (81%谷歌/RT¥15) · tcc99.top (Gmail批¥9)<br/>web3chirou.com (30品) · 123456787kelie.top (Workspace ¥0.63)"]
    end

    subgraph T3["Tier-3：下游共享分站、杂货铺与比价雷达表层"]
        T3_SUB["同ID克隆分站与多级二道贩子<br/>lxyai.top / token6.us / abogain.de5.net 等30+站<br/>加价 1.25x ~ 10.53x（如 OTP ¥0.47→¥4.95）"]
        T3_RADAR["公开比价雷达（已入库聚合层）<br/>openprice.club · cardnav.xyz · aiapiprice.com · quanqusou.com"]
    end

    T0_FARM --> T1_RU
    T0_FARM --> T1_VN
    T0_FARM --> T2_VERT
    T0_PROMO --> T1_CDK
    T0_ULTRA --> T1_RU
    T0_ULTRA --> T2_LDXP
    T0_REG --> T1_RU
    T0_REG --> T2_LDXP
    T1_CDK --> T2_LDXP
    T1_RU --> T2_VERT
    T1_VN --> T2_VERT
    T2_ACG --> T3_SUB
    T2_LDXP --> T3_SUB
    T2_VERT --> T3_RADAR
    T3_SUB --> T3_RADAR
```

### 3. 五大核心溯源发现（直接颠覆表层认知）
1. **32+ 个独立发卡站实为同一套 ACG-Faka 共享树**：通过对 26 个暴露 `/user/api/index/commodity` 的独立站实时抓取比对，发现 `zhanghao66.com`、`onlyai.pro`、`dalooai.com`、`lxyai.top`、`token6.us`、`abogain.de5.net`、`aiyu.store`、`ai.abostack.com` 等站存在 **165 组完全相同的商品 ID（如 `ID=16/155/488/513/546/564`）、精确到个位数的相同已售量（如 `sold=2406 / 5975 / 18106`）、相同图床 CDN（`static.haocunai.cn` 与 `imgurloss.xqd.cn`）与 `allow_distribution=1`**。其中 **`zhanghao66.com` 在 Top-20 对比簇中 9 次居于绝对最低价**，实证为该集群的核心上游母站；下游分站直接挂对接加价 **+10% ~ +100%**。`[2026-12-07 实测纠偏]`：将同属该集群（共用 `static.haocunai.cn` 与完全一致的实时精确库存 `stock_raw`）的 **`https://ai1hc.com`** 纳入 `commodityDetail` 子 SKU 级对照后，实测 **`ai1hc.com` 在 19/29 共同商品上比 `zhanghao66.com` 便宜 3%~12%**（如 `ID=488` ¥93.5 vs ¥100、`ID=513` ¥17.6 vs ¥20、`ID=127` ¥760 vs ¥780、`ID=701` ¥660 vs ¥680、`ID=546` ¥7.5 vs ¥8.0）；因此该集群应以 `ai1hc.com` 作为首选低价对接主源头，`zhanghao66.com` 仅作多出 6~7 个独有 SKU 及 `ID=51`（低 ¥1）等少数单品的补充。
2. **链动小铺/16688 内部存在 1.25×~10.53× 克隆加价链**：“杂货铺/AI百货”与“真源头”价格差距惊人：同一段标题的商品（如 `GitHub注册专用Gmail临时邮箱`）在 `天才程序员 (j36cecfg)` 仅 **¥0.47**，到下游克隆店涨至 **¥4.95（10.53 倍）**；`Gemini Ultra 20X Admin CDK` 在 `怪兽源头小铺 (guai)` 为 **¥608**，下游克隆至 **¥808**；而挂名“大铺”的某些高曝光店（如 `土豆的AI小铺`）在多条克隆链中反而处于 **最贵顶端（¥7.5 vs ¥5.5、¥343.85 vs ¥284.9）**。
3. **顺藤摸瓜挖出 7 个底层 CDK/自动化基础设施站**：从商品描述与跳转线索实访验证了 `1key.pw`（一站式 VCC/SMS/SheerID 学生认证/正价订阅兑换台）、`86ai.one`（带 `API文档` 的 Gemini 优惠批量提交中枢）、`antigravityup.top`（支持单次 1,000 条批量过反重力验证并自动提取 RT）、`giga-chad.shop`（俄区 24/7 Pro 3M CDK 站）、`cdk.yuzuai.shop`（`@YuzuSupport`）、`google111111.asia`（批量取码收件台）、`gmailcheck.com`（批量验活工具）。
4. **跳出库外可获得 2×~5× 的一手底价断崖**：
   - **GCP $300 赠金号**：库内最低 **¥368**（`土豆的AI小铺`），库外 **Plati (`wall058`) 仅 $15.00（≈ ¥100 CNY，已售 47 单）**，相差 **3.68 倍**！
   - **Google AI Plus（入门档）**：国内普遍 ¥15~¥60，库外 **Plati (`DAMHUBMARKET`) 2 个月成品号仅 $0.78（≈ ¥5.20 CNY，已售 1,389 单）**，FunPay 家庭组低至 **$0.29（≈ ¥1.93 CNY）**。
   - **Google AI Ultra 5x / Antigravity**：国内直充/成品普遍 ¥375~¥750，Plati (`Sneelipo_615`) **Ultra 5x + Antigravity 仅 $40（≈ ¥266.8 CNY，已售 1,051 单）**；Pro + Antigravity 在 `G-Flash` 仅 **$7.20（≈ ¥48 CNY，已售 2,054 单）**。
   - **Gmail 短信接码生产底价**：`5sim` 公开 `/v1/guest/prices` 实测 Google 服务接码 **印尼最低 $0.0445 USD（≈ ¥0.30 CNY）**，**美国高质量可用段 $0.45~$0.50 USD（≈ ¥3.00~¥3.34 CNY）**——直接解释了为什么“未接码/印尼批量新 Gmail”能卖到 ¥0.04~¥0.60，而“正经美区实卡精养号”成本底线就在 ¥3~¥8 以上！

---

## 第一部分（动作一）：谷歌账号与会员资格「底层原子商品」全图谱

经过对 3,571 条活跃报价逐条语义对齐与规格归并，全市场看似杂乱的 455 种表层标题/马甲，底层事实上仅由 **25 个核心原子商品 + 4 个配套原子商品** 构成。

### 1.1 五大支柱与 29 个原子商品全景总表 `[库内实测]`

> 注：下表“库内最低价”已剔除 `≤ ¥0.5` 的询价占位链接（如标题写明“咨询链接/Pro 165 5x 780 20x 1500”却标价 ¥0.11 的引流项）；括号内为原始外币报价按 2026-12 汇率折算的人民币参考价。

| 原子 SKU 编号 | 所属支柱 | 底层事实商品名称 | 活跃报价数 / 店铺数 | 库内最低价 (CNY) | P10 价 (CNY) | 中位价 (CNY) | 最高价 (CNY) | 最大单店库存 |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `A1_GMAIL_DISPOSABLE_OTP` | A 账号 | 一次性/短效接码 Gmail 与母号分裂子邮箱 | 161 / 89 | 0.20 | 0.38 | 0.55 | 51.70 | 27,165 |
| `A2_GMAIL_NEW_BASIC` | A 账号 | 个人普通全新/随机 Gmail 成品号 | 156 / 104 | 0.04 | 0.60 | 6.00 | 73.00 | 96,645 |
| `A3_GMAIL_AGED_HIGH_TRUST` | A 账号 | 个人精养/高权/老号 Gmail 成品号 | 285 / 152 | 0.58 | 7.00 | 13.00 | 160.00 | 2,494 |
| `A4_GOOGLE_WORKSPACE_CORP` | A 账号 | Google Workspace 非教育企业域谷歌号 | 75 / 49 | 0.63 | 0.94 | 1.65 | 17.85 | 12,406 |
| `A5_GOOGLE_EDU_ACCOUNT` | A 账号 | Google EDU 教育谷歌账号与高校 `.edu` 邮箱 | 44 / 32 | 0.18 | 0.30 | 1.96 | 60.00 | 107,278 |
| `A6_GOOGLE_VOICE` | A 账号 | Google Voice (GV) 虚拟语音号码成品 | 1 / 1 | 50.00 | 50.00 | 50.00 | 50.00 | 0 |
| `B1_GOOGLE_AI_PLUS` | B AI会员 | Google AI Plus 订阅（400GB/入门AI档） | 312 / 176 | 1.93 | 6.25 | 19.34 | 391.00 | 69 |
| `B2_GOOGLE_AI_PRO_PROMO_LINK_CDK` | B AI会员 | Google AI Pro 活动/协议兑换码与激活链接 | 84 / 63 | 1.00 | 9.10 | 14.69 | 100.00 | 4,673 |
| `B3_GOOGLE_AI_PRO_READY_ACCOUNT` | B AI会员 | Google AI Pro 独享成品号（含普通与反重力RT版） | 555 / 219 | 6.30 | 24.50 | 41.80 | 888.00 | 4,979 |
| `B4_GOOGLE_AI_PRO_TOPUP` | B AI会员 | Google AI Pro 个人原号代充（iOS直充/特渠慢充） | 183 / 121 | 5.50 | 14.00 | 135.00 | 432.00 | 4,693 |
| `B5_GOOGLE_AI_ULTRA_5X_OWNER` | B AI会员 | Google AI Ultra 5x（100美元档）母号与个人直充 | 360 / 203 | 96.05* | 375.00 | 630.00 | 12,000.00 | 500 |
| `B6_GOOGLE_AI_ULTRA_5X_SEAT` | B AI会员 | Google AI Ultra 5x 家庭组拼车车位 | 43 / 32 | 159.14 | 185.00 | 212.00 | 504.00 | 76 |
| `B7_GOOGLE_AI_ULTRA_20X_OWNER` | B AI会员 | Google AI Ultra 20x（200美元/2.5万积分）母号与直充 | 318 / 204 | 180.00* | 579.00 | 776.50 | 1,899.00 | 500 |
| `B8_GOOGLE_AI_ULTRA_20X_SEAT` | B AI会员 | Google AI Ultra 20x 家庭组拼车车位 | 226 / 137 | 150.00 | 188.00 | 258.50 | 1,562.00 | 219 |
| `B9_GOOGLE_ONE_STORAGE` | B AI会员 | Google One 纯云存储低价区订阅 | 10 / 2 | 1.33 | 1.67 | 3.64 | 30.45 | 100 |
| `C1_ANTIGRAVITY_FREE_ACCOUNT` | C 反重力 | Google Antigravity 资格白号（不含Pro/Ultra） | 53 / 44 | 13.00 | 19.31 | 30.80 | 165.00 | 46 |
| `C2_ANTIGRAVITY_VERIFY_SERVICE` | C 反重力 | Google Antigravity 自助/人工过验证与提 RT 服务 | 128 / 92 | 3.90 | 4.95 | 15.88 | 247.50 | 2,249 |
| `D1_YTB_PREMIUM_INDIVIDUAL` | D YouTube | YouTube Premium 个人会员（直充/CDK/成品/低价区） | 69 / 47 | 7.68 | 10.74 | 50.60 | 383.00 | 19 |
| `D2_YTB_PREMIUM_FAMILY` | D YouTube | YouTube Premium 家庭组会员与车位邀请 | 35 / 27 | 30.00 | 40.00 | 50.00 | 548.90 | 5 |
| `D3_YTB_CHANNEL_BASIC_AGED` | D YouTube | YouTube 频道基础号与历史老号资产 | 16 / 8 | 2.20 | 3.99 | 33.13 | 539.00 | 1,601 |
| `D4_YTB_YPP_MONETIZED` | D YouTube | YouTube 粉丝频道与 YPP 获利创收频道 | 9 / 2 | 639.00 | 639.00 | 3,467.00 | 9,246.00 | 1 |
| `D5_YTB_PROMO_VIEWS` | D YouTube | YouTube 播放量推广代刷服务 | 1 / 1 | 104.00 | 104.00 | 104.00 | 104.00 | 0 |
| `E1_GCP_300_ACCOUNT` | E 云/卡/学 | Google Cloud Platform (GCP) $300 赠金成品号 | 3 / 2 | 368.00 | 368.00 | 452.35 | 477.25 | - |
| `E2_GOOGLE_PLAY_GIFTCARD` | E 云/卡/学 | Google Play 区域礼品卡兑换码 | 14 / 14 | 0.06* | 0.11* | 0.94 | 12.54 | 1 |
| `E3_SHEERID_STUDENT_VERIFY` | E 云/卡/学 | Google Gemini SheerID 学生资格认证与认证成品号 | 75 / 47 | 8.00 | 15.00 | 38.00 | 1,800.00 | 22 |
| `F1_ANC_SMS_OTP` | F 配套 | [配套] Google/Gmail/YouTube 短信接码服务 | 126 / 77 | 1.00 | 1.68 | 3.32 | 100.00 | 971 |
| `F2_ANC_VCC_CARD` | F 配套 | [配套] Gemini 学生认证/绑卡专用虚拟信用卡 (VCC) | 100 / 46 | 0.84 | 5.78 | 27.00 | 89.60 | 2,769 |
| `F3_ANC_TUTORIAL` | F 配套 | [配套] 谷歌账号/改区/扫码/反重力排坑教程与支持 | 98 / 46 | 0.60 | 1.10 | 2.38 | 218.50 | 2,674 |
| `F4_ANC_MULTI_MIRROR` | F 配套 | [配套] 含 Gemini 的多模型 AI 镜像站与全家桶拼车 | 31 / 8 | 0.08 | 0.73 | 12.20 | 1,250.00 | 14 |

> **表注（防价差幻觉）**：  
> - `B5_GOOGLE_AI_ULTRA_5X_OWNER` 最低 ¥96.05（Plati `G-Flash` $14.4）为多档位链接起拍价（含 Pro 档）；真正 **1 个月 Ultra 5x 全量直充/母号在库 P10 为 ¥375、中位 ¥630**。  
> - `B7_GOOGLE_AI_ULTRA_20X_OWNER` 最低 ¥180（`大发AI交流交易` `Gemini Ultra 2.5w积分`）及 ¥183.89（Plati `Цифро Хаб` 多档起拍价）；真正 **1 个月 20x 独享母号/Admin CDK/iOS 正价直充在库 P10 为 ¥579、中位 ¥776.5**。  
> - `E2_GOOGLE_PLAY_GIFTCARD` 最低 ¥0.06/¥0.11 为 FunPay 按 1 TRY/小面额单位起拍，实际印度 10 INR（面值约 ¥0.72）实售价约 $0.134（≈ ¥0.89 CNY）。

---

### 1.2 分支柱详拆：黑话马甲还原与价格决定因子

#### 支柱 A：基础谷歌账号体系（6 个原子商品，共 722 条报价）
1. **`A1_GMAIL_DISPOSABLE_OTP`（一次性/短效接码 Gmail 与母号分裂子邮箱）**
   - **底层真相**：并非真正可长期持有的个人谷歌账号，而是号商用批量自建收信端/IMAP 池或“谷歌母号 + 点号/加号别名分裂”提供的 **20 分钟~24 小时一次性收码通道**（用于注册 OpenAI/Claude/GitHub/AWS/TikTok/Muse）。
   - **常见马甲**：`谷歌母号临时邮箱`、`Gmail API-非分裂接马邮箱`、`1次卡/50次卡【GPT专用】`、`SQK邮箱平台充值卡`、`CDK自助兑换单次验证码`。
   - **决定价格因子**：单次接码 ¥0.20~¥0.60；50 次 VIP 卡约 ¥20.8。
2. **`A2_GMAIL_NEW_BASIC`（个人普通全新/随机 Gmail 成品号）**
   - **底层真相**：利用低成本住宅/混拨代理 + 自动化脚本或印尼/东南亚极低价 SMS（~$0.04/条）批量注册的 `@gmail.com` 白号。
   - **常见马甲**：`GMail accounts | mix`、`Google长效稳定账户`、`全新未使用随机地区`、`带Cookie快捷登录CDK`、`Registration date 2026`。
   - **决定价格因子**：是否已开 2FA（免首次扫码）、是否带原始 Cookie/快捷 URL、是否需要登录时二次手机验证（俄系 $0.278~$0.41 号常注明 `May require confirmation via SMS`）。
3. **`A3_GMAIL_AGED_HIGH_TRUST`（个人精养/高权/老号 Gmail 成品号）**
   - **底层真相**：真正具备抗风控能力的核心账号资产，分为三条技术路径：(a) **养号新号**（美区家宽/真机 iOS/安卓手工创建，静置 5~15 天带 2FA）；(b) **年份沉淀老号**（2006~2024 年注册，部分带历史邮件“有痕迹”）；(c) **特殊预置资质号**（已绑实卡/过谷歌人机/可开 GCP/带 YTB 试用或越南实卡 30 天质保）。
   - **常见马甲**：`美国家宽一卡一ip精养`、`iOS干净ip不卡原始号码`、`06到24经典老Gmail`、`包GCP谷歌老号`、`越南实卡一卡一绑`、`需申诉人机号（残次低价）`。
   - **决定价格因子**：地区权重（美区/日区/越南实卡 > 随机混区）、注册年份（2010-2019 > 2020-2024 > 满7天新号）、是否“不卡原始手机号”。
4. **`A4_GOOGLE_WORKSPACE_CORP`（Google Workspace 非教育企业域谷歌号）**
   - **底层真相**：号商注册廉价域名（`.com` / 杂牌后缀）并开通 Google Workspace 商业/非盈利/历史免费版后批量生成的管理员子号，**后缀非 `@gmail.com`**。
   - **关键拆分**：**全功能型**（可发信、可看 YouTube、带 2FA，¥1.15~¥3.8） vs **仅收件/短效型**（不可发件、不可授权第三方，¥0.63~¥1.50）。
5. **`A5_GOOGLE_EDU_ACCOUNT`（Google EDU 教育谷歌账号与高校 `.edu` 邮箱）**
   - **底层真相**：完全不同的两类底层物：(a) **Workspace EDU 子号/杂牌教育域短租**（3 天~30 天，¥0.18~¥3.9，常在自建端收信）；(b) **真实独立高校 `.edu` 学生/大龄校友邮箱**（注意：库内大量国内高校如四川大学/西华大学/UCLA 校友邮箱在 `edu_email` 大类下属于通用高校邮箱，未必绑定 Google Workspace，美区真实 `.edu` 约 ¥35~¥150，名校校友别名号 ¥388~¥4,999）。
6. **`A6_GOOGLE_VOICE`（Google Voice 虚拟语音号码成品）**
   - **底层真相**：绑定了美国 +1 VOIP 号码的 Google 账号。国内发卡库内极稀缺（仅 `zhanghaoya.com` 有 1 条库存 0 的 ¥50 报价），真源头几乎全在海外（Plati/BHW/AccsMarket/越南）。

#### 支柱 B：Google AI / Gemini / Google One 订阅会员体系（9 个原子商品，共 1,969 条报价）
> **2026 年官方产品线底座事实 `[公开检索]`**：Google 消费级 AI 会员分为三档——**AI Plus**（美区 $4.99/月，400GB 存储 + 2× 限额）、**AI Pro**（原 AI Premium，美区 $19.99/月，2TB~5TB 存储 + 1,000 Flow 积分 + Antigravity 基础/4× 限额）、**AI Ultra**（**5x 档** $99.99/月含 20TB + 10,000 Flow 积分；**20x 档** $199.99/月含 30TB + 25,000 Flow 积分 + 最高 Antigravity 配额 + 家庭组含 YouTube Premium）。

7. **`B1_GOOGLE_AI_PLUS`（Google AI Plus 订阅）**：库内 312 条。核心分水岭在于**活动白嫖链接（6个月/12个月，需自备干净外币卡绑卡 vs 免绑卡链接）**，价位仅 **¥5.5~¥19**；而正价月卡/日区代充在 **¥35~¥75**；FunPay 家庭组 1~6 个月切片低至 **$0.29~$0.58（¥1.9~¥3.9）**。
8. **`B2_GOOGLE_AI_PRO_PROMO_LINK_CDK`（Google AI Pro 活动/协议 CDK 与激活链接）**：库内 84 条。包括 **3个月“协议开通 CDK”**（极易随机掉订阅，又称“体验版/3小时到3个月随机掉”，最低 **¥1~¥15**）、Coursera/学生/Pixel 活动链接。
9. **`B3_GOOGLE_AI_PRO_READY_ACCOUNT`（Google AI Pro 独享成品号）**：库内 **555 条（最大单品）**！存在巨大的 **3 倍价差断层**：
   - **普通协议新号（不包 Antigravity / 不包 GCP / 随时掉）**：**¥6.3~¥27**；
   - **老号 + 已过 Antigravity 验证 + 带 RT 凭证（可用 Gemini 4 / Claude Opus 5.5）**：**¥35~¥105**；
   - **Pixel / 12-18 个月长效成品号**：**¥29.8~¥160**；
   - **正规卡充/质保月号**：**¥130~¥165**。
10. **`B4_GOOGLE_AI_PRO_TOPUP`（Google AI Pro 个人原号代充）**：库内 183 条。强烈双峰分布：
    - **协议/特渠慢充 3~12 个月（无质保或仅保开通）**：**¥5.5~¥28.88**；
    - **iOS 渠道 / 正价美卡直充月卡（质保 30 天、可开票）**：**¥110~¥175**。
11. **`B5_GOOGLE_AI_ULTRA_5X_OWNER`（Google AI Ultra 5x 母号与直充）**：库内 360 条。真正 1 个月 5x 独享母号/iOS 直充在库 P10 **¥375**、中位 **¥630**（低价区/iOS 渠道集中于 ¥330~¥450；官网直充正价在 ¥670~¥780）；而在 Plati.market 上俄系/国际渠道可低至 **$40（≈ ¥266.8）**。
12. **`B6_GOOGLE_AI_ULTRA_5X_SEAT`（Google AI Ultra 5x 家庭组车位）**：库内 43 条，集中于 **¥159~¥212/月**。
13. **`B7_GOOGLE_AI_ULTRA_20X_OWNER`（Google AI Ultra 20x 母号与直充）**：库内 318 条。官方 $199.99/月（约 ¥1,334）。库内灰色“实付/bug/土区/iOS 渠道”母号或 2.5 万积分 Admin CDK 集中在 **¥579~¥808**；正价卡充渠道 **¥1,199~¥1,590**（注：`大发AI` 有 ¥180 标价的 `2.5w积分` 共享/快消耗项）。
14. **`B8_GOOGLE_AI_ULTRA_20X_SEAT`（Google AI Ultra 20x 家庭组车位）**：库内 226 条。**同一家庭组内存在 3 倍价格分级**：
    - **0 Flow 积分 / 共享 Antigravity 额度席**：**¥150~¥217/月**；
    - **随机积分 / 25,000 积分共享席**：**¥170~¥285/月**；
    - **100% 独享 Antigravity 配额席（其余 4 席只用网页/积分不用反重力）**：**¥500~¥583/月**。
15. **`B9_GOOGLE_ONE_STORAGE`（Google One 纯存储低价区）**：库内 10 条（GeoPriced 阿根廷 $0.20/月 = ¥1.33、埃及 $0.25/月 = ¥1.67；国内埃及卡代充月卡 ¥30.45）。

#### 支柱 C：Google Antigravity（反重力）专项生态（2 个原子商品，共 181 条报价）
16. **`C1_ANTIGRAVITY_FREE_ACCOUNT`（Antigravity 资格白号）**：库内 53 条，**¥13~¥44**。本质是不含 Pro/Ultra 付费会员、但已过地区限制（非中港澳俄）、18+ 年龄及手机/风控校验，并由号商脚本通过 OAuth Loopback 流程**预先提取出长期有效 `Refresh Token (RT)`** 的 Gmail 成品号（可直接导入 Antigravity-Manager 等多号面板或用于开 Ultra 家庭组子号）。
17. **`C2_ANTIGRAVITY_VERIFY_SERVICE`（Antigravity 过验证与提 RT 服务）**：库内 128 条，**¥3.9~¥15.9（单次） / ¥44~¥63（10 次卡）**。底层由 `antigravityup.top`、`86ai.one` 等协议提交台驱动：买家输入卡密 + 谷歌账密 + 2FA，后端利用纯净住宅 IP + 接码池自动过风控并返回 RT。【2026-12-11 实证更新：一验降级通道已遭 Google 服务端 `MypxBd HTTP 400` 封禁，`google7676.top/item/34` 已下架，现存 ¥4~¥5 链动在售品多为失效僵尸清仓，详见 [`ANTIGRAVITY_VERIFY_UPSTREAM_REPORT.md`](./ANTIGRAVITY_VERIFY_UPSTREAM_REPORT.md)】

#### 支柱 D：YouTube 账号、频道资产与 Premium 会员（5 个原子商品，共 130 条报价）
18. **`D1_YTB_PREMIUM_INDIVIDUAL`（YouTube Premium 个人会员）**：69 条。低价区基准（尼日利亚 $1.24 = ¥8.27、埃及 $1.29 = ¥8.60、印度 $1.55 = ¥10.34）；国内 YTB 试用号 **¥7.68**（可列卡网）、兑换 CDK/代充 **¥15~¥88**；Plati 1 个月官方促销码 **$3.73（¥24.9）**。
19. **`D2_YTB_PREMIUM_FAMILY`（YouTube Premium 家庭组与车位）**：35 条。国内车位/家庭邀请 **¥30~¥45/月**，家庭主号月费 CDK **¥44~¥101/月**。
20. **`D3_YTB_CHANNEL_BASIC_AGED`（YouTube 基础频道与老号）**：16 条。企业 2FA 可看号 **¥4.95~¥11.25**、美国号码验证号 **¥2.2~¥45.6**、2010~2019 老频道 **¥22~¥539**。
21. **`D4_YTB_YPP_MONETIZED`（YouTube 粉丝/YPP 创收频道）**：9 条。600 粉起 **¥639**，已过 YPP 获利审核 1K~10K+ 粉 **¥1,533~¥9,246**（主要来自 `maihao.ai` 等跨境站）。
22. **`D5_YTB_PROMO_VIEWS`（YouTube 播放量推广）**：1 条（¥104）。

#### 支柱 E：GCP / Google Play / SheerID 学生认证（3 个原子商品，共 92 条报价）
23. **`E1_GCP_300_ACCOUNT`（GCP $300 赠金成品号）**：库内仅 3 条（美区 **¥452~¥477**、印区 **¥368**），而 Plati (`wall058`) 仅 **$15（¥100）**！
24. **`E2_GOOGLE_PLAY_GIFTCARD`（Google Play 区域礼品卡）**：库内 14 条（印度 10 INR 约 ¥0.89），Plati 土区 100 TRY 约 **$2.58（¥17.2）**。
25. **`E3_SHEERID_STUDENT_VERIFY`（SheerID 学生资格认证与成品号）**：库内 75 条。单次代过（不包绑卡）**¥8~¥38**；日区慢速 CDK **¥50**；5~10 次卡 **¥50~¥95**；已过 SheerID 4 个月成品号 **¥260~¥299**。

#### 配套工具 F：支撑上述商品的 4 类刚需周边（共 355 条报价）
- **`F1_ANC_SMS_OTP`**（126 条，¥1~¥100）：谷歌系短信接码（单次或 16~100 天美国实体卡 T-Mobile/AT&T 长效保号接码）。
- **`F2_ANC_VCC_CARD`**（100 条，¥0.84~¥89.6）：专门过 Gemini 绑卡的 $0~$5 一次性万事达/Visa 虚拟卡（高频 BIN：`555659`、`537872`、`4859`）。
- **`F3_ANC_TUTORIAL`**（98 条，¥0.60~¥218.5）：扫码验证、改区、Antigravity 防 403、菲区/日区防封订阅教程。
- **`F4_ANC_MULTI_MIRROR`**（31 条，¥0.08~¥1,250）：含 Gemini 的多模型免翻镜像站或“五大 AI 全家桶”。

---

## 第二部分（动作二）：全链路溯源实证——从下游杂货铺直探最便宜上游源头

### 2.1 全品类溯源总表：Tier-0 理论底价 → Tier-1 全球一手 → Tier-2 库内源头 → 溢价倍率

| 原子 SKU | Tier-0 生产机制 / 官方最低成本底线 | Tier-1 库外全球一手批发源 `[公开API/实访/检索]` | Tier-2 库内最低 / 高垂直源头 `[库内实测/探活]` | 库内中位价 vs 一手底价溢价 & 风险提示 |
| :--- | :--- | :--- | :--- | :--- |
| **`A1_GMAIL_DISPOSABLE_OTP`** | 1 个母号分裂无限别名 或 自建域名/IMAP 批号（边际成本 < ¥0.02/次） | 批量邮件池自建 / `google111111.asia` 批取平台 | `天才程序员 (j36cecfg)` `wzyp.cn` **¥0.47~¥0.53**；`AI贝贝` `wzyp.cn/catfk` **¥0.20** | 下游克隆加价高达 **10.53×**（¥0.47→¥4.95） |
| **`A2_GMAIL_NEW_BASIC`** | `5sim` 印尼接码 **$0.0445 (¥0.30)** + 代理/电费 ≈ **¥0.35~¥0.60**；无手机环境脚本成本 ≈ **¥0.03** | 越南批号（新号 ¥0.25~¥1.3）；`AccsMarket` Mix **$0.278 (¥1.85)**；`Retriv.store` | `LDXP / qingwaAA` **¥0.04**；`zhanghaoya.com` 批采 API **¥0.18+**；`zhanghao66` 7天新号 **¥5.5** | 低价 ¥0.04 号无售后且常触发首次手机验证；**可用级新号合理底价 ¥1.8~¥5.5** |
| **`A3_GMAIL_AGED_HIGH_TRUST`** | `5sim` 美国 SMS **$0.45~$0.50 (¥3.0~¥3.34)** + 家宽/真机养号 | `AccsMarket` USA IP **$0.463~$0.925 (¥3.1~¥6.2)**；`DarkStore` **7.25 RUB (¥0.58)**；越南老号 **¥2.5~¥13** | `tcc99.top` **¥9.0**；`123456787kelie.top` **¥3.67~¥9.6**；`zhanghao66.com` 2406单爆款 **¥15** | 年份越老溢价越高；需防“二手洗号/找回” |
| **`A4_GOOGLE_WORKSPACE_CORP`** | Workspace Education Fundamentals（0 元）或印度 Starter 批量域名子号（摊薄成本 < ¥0.10/号） | 域名自建 Workspace / 印度区代理商开户 | `123456787kelie.top` **¥0.63**；`AI贝贝` `wzyp.cn` **¥0.85**；`zhanghao66.com` | **全网最稳低价长期收件号**（非 `@gmail` 后缀，不能开全部消费级活动） |
| **`A5_GOOGLE_EDU_ACCOUNT`** | 高校 EDU 管理员批量分配 Gmail Only 免费席位（0 边际成本） | 独立高校 `.edu` 校友/学籍源头 | `zhanghaoya.com` **¥0.18**；`TOPSTAR` `wzyp.cn` **¥0.30** | 杂牌 EDU 短命（3~7 天），真名校 `.edu` 稀缺昂贵 |
| **`A6_GOOGLE_VOICE`** | 实体美国卡接码 + 老美号池脚本转入 GV（真实卡+人工成本 ~¥10~¥20） | **BHW / 越南 MMO 批发 $2.5~$4.0 (¥16.7~¥26.7)**；AccsMarket $4.6+ (¥30.7+)；Plati `RnShop` **$10 (¥66.7)** | `zhanghaoya.com` **¥50.0**（当前无货） | 国内库存极缺，**必须走海外 Tier-1 拿货** |
| **`B1_GOOGLE_AI_PLUS`** | 官方：印度 ₹399 (¥28.6) / 土耳其 ₺200 (¥26.2) / 尼日利亚等；**学生/新兴市场促销链接 0 元本金** | **Plati `DAMHUBMARKET` 2月号 $0.78 (¥5.20, 1389单)**；FunPay 切片 **$0.29 (¥1.93)** | `牟利ai` (`wzyp.cn`) 12月需绑卡链 **¥5.5** / 6月免卡链 **¥9.5** | 绑卡链需配合 ¥0.84~¥6 一次性 VCC；免绑卡链更省心 |
| **`B2_GOOGLE_AI_PRO_PROMO_LINK_CDK`** | Jio 18月 / Pixel / Xiaomi / Coursera / 试用协议免费赠礼链接（本金 0~¥3） | `giga-chad.shop`（俄区 3M CDK 站）；`86ai.one`（批量优惠 CDK 台）；Plati `G-Flash` **$7.20 (¥48)** | `lzz_Codex` (`16688.store`) **¥1.0**；`ai.abostack.com` **¥8.06**；`牟利ai` **¥10~¥15** | **“协议3个月”随机 3h~3m 掉订阅**，不可当长效稳定品卖 |
| **`B3_GOOGLE_AI_PRO_READY_ACCOUNT`** | 免费/低价活动 Pro + 可选过反重力接码（$0.3~¥3）提取 RT | **Plati `G-Flash` / `G-shopf` $7.20 (¥48, 3154+单)**；`northernlights` | `旧梦 AI` **¥6.3** / `zhanghao66` **¥13**（普通不包反重力）；`zhanghao66` 正规月号 **¥40**；`web3chirou.com` / `google7676.top` | **不包反重力仅值 ¥6~¥25**；带老号+过码+RT 才值 ¥35~¥100 |
| **`B4_GOOGLE_AI_PRO_TOPUP`** | **官方最低地区（`geopriced` 实测）**：**AR $5.01 (¥33.4) / EG $5.04 (¥33.6) / TR $5.28 (¥35.2)** | Plati `Zynova` / `Verified Seller Shop` $13.5~$18.99；`86ai.one` 自助提交端 | 特渠慢充 `PAXOVOVJ` **¥5.5**；正规 iOS 月充 `海神` / 源头 **¥110~¥135** | 正规代充价差主要在 **支付通道损耗 + 汇率 + iOS 税** |
| **`B5_GOOGLE_AI_ULTRA_5X_OWNER`** | 官方美区 $99.99 (¥667)；埃及 EGP 8,800+；存在未公开苹果/跨区或企业折价渠道 | **Plati `Sneelipo_615` 5x + Antigravity $40 (¥266.8, 1051单)** | `zhanghao66` 5x/20x **¥200+**；国内 iOS 5x 母号 P10 **¥375**、常见 **¥330~¥450** | **Plati $40 (¥267) 显著低于国内 P10 ¥375** |
| **`B6_GOOGLE_AI_ULTRA_5X_SEAT`** | 5x 母号成本 ÷ 4~5 家庭席位（若母号 ¥267~¥375，单席成本 **¥55~¥95**） | 海外家庭组邀请 / 俄区代拉 | `梦泽Ai` (`16688.store`) **¥159.14**；`小北AI` **¥176** | 单席卖 ¥159~¥212，**母号自拆拼车毛利极高**（需防风控掉组） |
| **`B7_GOOGLE_AI_ULTRA_20X_OWNER`** | 官方美区 $199.99 (¥1,334)，25,000 Flow 积分 + 30TB | **Plati `Digital Grocery` $30起 / `Super Man` $78.88**；正价质保 `1Subs` $197.99 | `怪兽源头 (guai)` Admin CDK **¥608**；iOS 渠道母号 **¥579~¥760** | 注意辨别“低价黑卡/零元购”与“质保 30 天 Admin CDK/iOS 正充” |
| **`B8_GOOGLE_AI_ULTRA_20X_SEAT`** | 20x 母号 ¥608 ÷ 4~5 席 = **¥122~¥152/席**（若含独享 2.5w 积分或全额反重力，母号仅能卖给 1 人 = ¥500+） | 同上（母号自拆为最优源头） | `RISA AI` (`cdstools.shop`) **¥150**；`doroai` **¥158**；`pchen1901` 2.5w积分席 **¥170** | **0 积分席 ¥150~¥200 vs 独享反重力席 ¥500~¥580**，绝不可混同 |
| **`C1_ANTIGRAVITY_FREE_ACCOUNT`** | 干净老/新 Gmail + 1 次低成本 SMS 过验证（成本 ~¥1~¥5）+ OAuth 脚本提 RT | `antigravityup.top`（CDK 批量提 RT 工具） | `yh-mo.xyz` **¥13.0**；`google7676.top` **¥15.0**；`llid.me` / 链动各店 **¥20~¥35** | `antigravityup.top` + `A3` 邮箱可自行批量低成本生产 |
| **`C2_ANTIGRAVITY_VERIFY_SERVICE`** | 1 次干净接码 + 住宅代理过风控自动化（单次边际成本 < ¥1~¥2） | `antigravityup.top` / `86ai.one` 自助协议端 | `llid.me` **¥3.90**；`牟利ai` (`wzyp.cn`) **¥4.50**（29 店克隆底端） | 下游翻倍卖 ¥9~¥15.88；直接对接 `牟利ai` 或采购 CDK 站母码；**⚠️ 2026-12-11 实证一验通道已封禁失效，`google7676.top/item/34` 已下架，勿再对接/盲拍** |
| **`D1_YTB_PREMIUM_INDIVIDUAL`** | **官方最低区（`geopriced` 实测）**：**NG $1.24 (¥8.27) / EG $1.29 (¥8.60) / IN $1.55 (¥10.34) / TR $1.69 (¥11.27)** | **Plati `kostet624` 官方促销码 $3.73 (¥24.9, 2215单)**；`The Cheap One` $4.5 (¥30, 4493单)；GamsGo 年付 ~$49 | `123456787kelie.top` 试用号 **¥7.68**；国内代充/CDK 常见 **¥40~¥88** | 跨区自充受当地实体银行卡限制，**Plati 官方促销码与 GamsGo 极具性价比** |
| **`D2_YTB_PREMIUM_FAMILY`** | 低价区家庭组 ÷ 5~6 人（若埃及/印区/港台拼车，单人成本约 **¥6~¥25/月**） | `nf.video`（年卡约 ¥150~200）；Plati `WallStreat` 家庭 1 月 $11.38 (¥75.9, 2178单) | `virtual自由市场` (`shop.auto-subscribe.com`) **¥30**；`888.xykj888.org` **¥36.41** | Google 严查跨区家庭组同住验证，需防掉组 |
| **`D3_YTB_CHANNEL_BASIC_AGED`** | 批量 Gmail 开设频道 + 手机验证（或收购 2010-2019 历史闲置 Gmail） | 俄系 `Retriv.store/category/youtube-accounts` / `AccsMarket` / 越南 MMO | `青桔AI` **¥2.20**（60天美验证）；`axinid.com` **¥3.99**；`zhanghaoya` 2010-19 老频道 **¥21.98~¥44.28** | 2010-2013 老频道买来即高权重，价格随年份跃升 |
| **`D4_YTB_YPP_MONETIZED`** | 养号/自然流量达 1,000 粉 + 4,000 小时过 YPP 审核 | **Accs-Market / SWAPD / Fameswap**（新过 YPP 起步 **$40~$500 = ¥267~¥3,335**） | `888.xykj888.org` 600粉 **¥639**；`maihao.ai` YPP **¥1,533~¥9,246** | 国内站明显比海外 SWAPD/Accs-Market 溢价更高且库存极少 |
| **`E1_GCP_300_ACCOUNT`** | 新 Gmail + 住宅环境 + 可过预授权实体卡/高过审 VCC（成本 ~¥30~¥70） | **Plati `wall058` GCP $300 成品号 $15.00 (¥100, 47单)** | `土豆的AI小铺` **¥368**（印区）/ `梦泽AI` **¥452**（美区） | **库内外差价 3.68×~4.5×！** 严禁在国内站高价二道拿货 |
| **`E2_GOOGLE_PLAY_GIFTCARD`** | 官方各区零售面值（正规通道毛利极薄，仅 1%~8% 汇差/批量折扣） | **Plati `1WayBuy` 100 TRY $2.58 (¥17.2, 2348单)**；SEAGM / Eneba / Bitrefill | FunPay 10 INR **$0.134 (¥0.89)**；`maihao.ai` 巴西 **¥12.54** | 严禁使用 VPN 兑换，极易锁区冻余额 |
| **`E3_SHEERID_STUDENT_VERIFY`** | GitHub 开源思路（高校数据生成 + SSO 跳过/伪造凭证上传，边际成本 ≈ 0）；真实人工学生证（¥5~¥15） | **`1key.pw`（学生认证服务台）**；开源 `SheerID-Verification-Tool` | `fk.gptcz.cc` (`Goutou小铺`) **¥8.0**；`土豆的AI小铺` **¥9.8**；`linshou.me` **¥10** | 不包绑卡；且 Google 常定期对高频学校域进行风控扫退 |

---

### 2.2 实锤证据一：揭穿“伪源头”——同源克隆链与 32 站 ACG-Faka 共享树

#### (1) 库内 151 条跨店克隆加价链（`forensics_clones.json` `[库内实测]`）
通过对完全相同标题（去标点归一化）跨 3 家以上店铺的比对，**同一份底层货盘在不同店铺间的价格差高达 1.25× ~ 10.53×**。下表精选最具代表性的 8 条实证链条：

| 底层商品 | 克隆铺数 | 最底端源头价 & 店铺（含库存） | 中间加价层 | 最顶端高价“杂货铺” | 溢价倍数 |
| :--- | :---: | :--- | :--- | :--- | :---: |
| `反重力antigravity 24小时自助代过` | **29 家** | **¥4.50** · `牟利ai` (`wzyp.cn`, 库存 2,059) | ¥4.81 `麦当蟹AI` → ¥4.86 `ai低价货收集` → ¥4.95 `LXY/爱搜/梦泽` | **¥10.50** · 下游克隆店 | **2.33×** |
| `GitHub注册专用Gmail临时邮箱 1次CDK` | **25 家** | **¥0.47** · `天才程序员，代理：j36cecfg` (库存 259) | ¥0.48 `二向箔` → ¥0.50 `小哈/古法卡商/XAI/梦泽` | **¥4.95** · 下游克隆店 | **10.53×** |
| `Gemini 12个月Plus激活链接 需要绑卡` | **25 家** | **¥5.50** · `牟利ai` (`wzyp.cn`) | ¥5.87 `麦当蟹AI` → ¥5.94 `ai低价货收集` → ¥6.05 `一梦/LXY` | **¥38.50** · (`土豆的AI小铺` 等) | **7.00×** |
| `Google AI Ultra 20x 家庭组月权益` | **23 家** | **¥177.00** · `低价AI会员订阅` (`16688.com.cn`) | ¥180~¥210 多家 16688/链动店铺 | **¥298.00** · 下游店 | **1.68×** |
| `Gemini 6个月Plus激活链接 无需绑卡` | **22 家** | **¥9.50** · `牟利ai` (`wzyp.cn`) | ¥10.45 `XAI店铺` (`16688.com.cn`) | **¥11.88** | **1.25×** |
| `谷歌母号临时邮箱注册G-openAI专用` | **20 家** | **¥0.53** · `天才程序员，代理：j36cecfg` (库存 211) | ¥0.55~¥0.60 多家链动铺 | **¥1.00** | **1.89×** |
| `Gemini ultra 20X 独享1个月25000积分Admin CDK` | **18 家** | **¥608.00** · `怪兽源头小铺【对接:guai】` (`wzyp.cn`, 库存 6) | ¥650~¥730 多家转售店 | **¥808.00** | **1.33×** |
| `【随机】个人谷歌邮箱全新精养满周带2FA` | **15 家** | **¥9.80** · `AI贩子` (`16688.com.cn`) | ¥10.8~¥12.5 多家店 | **¥13.50** (`云际 Aixuvo` 等) | **1.38×** |

#### (2) Hop-4 实访还原：32 站 ACG-Faka 共享货盘矩阵 `[公开API]`
在 Hop 2/4 对独立发卡站直接请求公开只读 API（`GET /user/api/index/data` 与 `/user/api/index/commodity`）时，实锤了 **24 个站点存在谷歌商品，且多达 32 个挂载节点共享同一套上游商品数据库（165 个同 ID 簇）**：
- **铁证指标**：
  - 同一商品 ID（如 `ID=16`、`ID=155`、`ID=488`、`ID=513`、`ID=546`、`ID=564`）在不同独立域名下，拥有 **完全一致的标题、完全一致的库存状态、精确到个位数的相同总销量**（如 `ID=513` 全部显示 `sold=5975`；`ID=546` 全部显示 `sold=1340`；`ID=564` 全部显示 `sold=18106`），甚至共享同一套图片 CDN（`static.haocunai.cn` 与 `imgurloss.xqd.cn`），且全数开启 `allow_distribution=1`！
- **母站 vs 分站定价实测对比**：
  - **`zhanghao66.com`（原对照母站，Top-20 对比簇中 9 次最低价；`[2026-12-07 实测纠偏]` 同集群 `https://ai1hc.com` 在 19/29 共同商品详情 SKU 上更低 3%~12%，如 `ID=488` ¥93.5、`ID=513` ¥17.6、`ID=546` ¥7.5）**：
    - `ID=16` Gemini Pro 成品号：**¥13.0**（分站 `token6.us` 卖 **¥26.0**，翻倍！）
    - `ID=155` 超高权重谷歌邮箱：**¥15.0**（`token6.us` 卖 **¥15.4**，下游至 **¥32.0**）
    - `ID=488` Gemini Ultra 5x/20x 成品：**¥200.0**（`lxyai.top` 卖 **¥266.0**，下游至 **¥355.0**）
    - `ID=513` Gemini 正规充值 Pro 1月：**¥40.0**（`abogain.de5.net` 卖 **¥59.5**，下游至 **¥72.0**）
    - `ID=546` 注册满 7 天全新 Gmail：**¥5.5**（`abogain.de5.net` 卖 **¥7.7**，下游至 **¥10.0**）
  - **其余共享/对接分站（切勿误当一手源）**：`onlyai.pro`、`dalooai.com`、`lxyai.top`（微信 `YZ234567`）、`abogain.de5.net`、`aiyu.store`、`ai.abostack.com`、`ai.wkshop.top`、`ai.mianbaoshuai.com`（QQ `3492403223`）、`aizzx.me`、`token6.us`（QQ `1109541401` / `1225670760`）。

---

### 2.3 实锤证据二：顺藤摸瓜挖出的底层 CDK 兑换与过码中枢（Hop 3 实访 `[实时探活]`）

卡网只卖“卡密（CDK）”，真正的验证、开卡、接码、绑卡订阅和提 RT 动作全部发生在外部独立工具域上。本次实访全部返回 HTTP 200 的 7 个核心基础设施节点如下：

| 底层服务台域名 | 实访状态 | 核心承载功能与定位 | 发现的关联线索 / 源头价值 |
| :--- | :---: | :--- | :--- |
| **`https://1key.pw/`** | `200 OK` | **「1KEY · 客户服务台」五合一总控台**：同时集成 **虚拟卡兑换 (VCC)、接码服务 (SMS)、学生认证 (SheerID)、官方正价订阅、账号卡密兑换** 五大模块，前端调用 `/api/prepareDetail` 等接口 | 极其稀缺的一站式底层供给中枢——大量卡网售卖的虚拟卡、SheerID 认证码、短效接码 CDK 实际均汇入此台核销！ |
| **`https://86ai.one/`** | `200 OK` | **「Gemini 优惠」自助开通与批量提单中枢**：支持单账号/批量提交（账号+密码+2FA/备用码），强制要求先“关闭支付资料+开启2FA”，顶部直接挂有 **`📄 API文档`** 入口 | 属于典型的上游代开协议网关，可查最近 5 条任务进度，说明上游支持商户 API 批量充值接口 |
| **`https://antigravityup.top/`** | `200 OK` | **「Antigravity UP」批量过验证与提 RT 台**：输入兑换码后支持单次提交或 **单次最多 1,000 条账号批量导入**，自动完成反重力验证并提取 RT，支持 `/replace_code` 置换卡密 | 实锤了“Antigravity 白号/过验证”的工业化批处理上游入口 |
| **`https://giga-chad.shop/`** | `200 OK` | **俄语区「GIGA CHAD」Google AI Pro 3M 24/7 自动激活门户** | 国内“Pro 3个月自助 CDK”的跨国上游/同源激活引擎之一 |
| **`https://cdk.yuzuai.shop/`** | `200 OK` | **「Yuzu — CDK Redemption Portal」**：俄/英双语自助兑换与订单进度追踪台 | 暴露官方 TG 客服 **`@YuzuSupport`** (`https://t.me/YuzuSupport`) |
| **`https://google111111.asia/`** | `200 OK` | **「Secure Verification Inbox」**：单号或 **单次最多 50 个邮箱批量收件+2FA工具** | 解释了批量短效接码 Gmail 与自建收件号的后台交付形式 |
| **`https://gmailcheck.com/`** | `200 OK` | **Gmail 批量验活、数据分割重组与去重工具** | 暴露站长直联：**`youyou333999@gmail.com`** / TG **`@you3366`** |

---

### 2.4 实锤证据三：库内高垂直独立源头铺 & 直联联系网络（Hop 1/2 实访 `[实时探活]`）

排除 32 站共享分站后，实访验证了一批**自营高垂直度独立站与关键源头铺**（均已提取真实公开 API/联系入口）：

| 店铺/域名 | 平台系统 | 实测 Google 垂直度 / 实时商品数 | 价格与代表货源 | 实访提取直联方式 (TG / QQ / 微信 / 对接码) |
| :--- | :--- | :--- | :--- | :--- |
| **`google7676.top`**（以太 AI） | ACG-Faka 公开 API | **81.3% (13/16)** · 实时 12 品 | Pro 3月/6月/12月、Antigravity RT 白号 **¥15** | TG `https://t.me/EthGemini` / `t.me/yitaierc20` · 微信 `deepseek_76` |
| **`web3chirou.com`**（蔚莱云） | ACG-Faka 公开 API | 实时 **30 品** | 最低 **¥7.5**，覆盖 Gemini/Gmail/出海号 | TG `@web3_chirou` / `https://t.me/chiroukyc2` |
| **`tcc99.top`**（Tcc谷歌批发） | ACG-Faka 公开 API | 实时 **12 品**（纯谷歌批发） | 美区/混区 Gmail 老号、9 元起批发 | TG `https://t.me/tcc99top` / `https://t.me/AlanNala01` |
| **`123456787kelie.top`**（可列卡网） | ACG-Faka 公开 API | 实时 **28 品** | Workspace 企业号 **¥0.63**、老 Gmail **¥3.67**、YTB 试用 **¥7.68** | TG `https://t.me/zyzhbbqq0` / `https://t.me/bbqqzyzhjc` |
| **`catcard.uk`**（猫咔源头批发） | 独角/自建 | 专项 Gemini 源头 | **¥8.8 起** | TG `https://t.me/catcard_uk` |
| **`yh-mo.xyz`** | ACG-Faka 公开 API | 实时 3 品高性价比 | Antigravity 资格白号 **¥13.0**（全网库内最低） | TG `https://t.me/yhmoai` / `yhmoai666` |
| **`llid.me`**（老霖出海） | 自建商城 | 专项出海/反重力 | Antigravity 过验证 **¥3.90**（全库最低） | 站内直购 |
| **`tuzifaka.net`**（兔子发卡） | 自建/独角 | 实时 **10 品**（老号专精） | 5年以上美区超级老号 ¥79 | TG `https://t.me/+KTrj5TLDDLEwMDBl` / `@tuzifaka_kefu_bot` |
| **`zhanghaoya.com`**（账号鸭） | 自建 + 提取 API | **全站 1,494 品**，Google 18 品 | EDU **¥0.18**、Gmail 多国批号、有 `/store/ga/account` API | TG `https://t.me/yaya9588` |
| **`牟利ai`** (`wzyp.cn`) | 链动小铺 | 多链最底端 | 反重力代过 **¥4.5** / Plus 12月链 **¥5.5** / 6月链 **¥9.5** | 链动小铺平台内「一键对接」 |
| **`天才程序员`** (`wzyp.cn/shop/3V6XRTOJ`) | 链动小铺 | 接码/OTP 最底端 | GitHub Gmail OTP **¥0.47** / 母号 **¥0.53** | 代理对接码 **`j36cecfg`** · QQ `1073546817` / `706767208` |
| **`怪兽源头小铺`** (`wzyp.cn`) | 链动小铺 | Ultra 20x 源头 | Ultra 20x 2.5w 积分 Admin CDK **¥608** | 代理对接码 **`guai`** |
| **`梦泽AI`** (`wzyp.cn/shop/mengze`) | 链动小铺 | 高活跃 28 品 | Ultra 5x/20x 车位与 GCP 美区 | TG `https://t.me/mengzeAi` · QQ `1124534396` |
| **`👑XAI店铺`** (`wzyp.cn/shop/AIDP`) | 链动小铺 | 764 品超市 | 多品类聚合（偏中间商） | TG `https://t.me/Xaidp` · QQ `1061025948` |

---

### 2.5 实锤证据四：跳出库外的全球一手源头与官方区域底价对照 `[公开API/实访/检索]`

#### (1) Plati.market / Digiseller 公开 API 实测爆款一手源（`plati.io/api/search.ashx`）
| 品类 | 卖家名 | 商品标题摘要 | 实时价格 (USD → CNY) | 历史真实成交量 |
| :--- | :--- | :--- | :---: | :---: |
| **GCP $300 赠金号** | `wall058` | Аккаунт Google Cloud Platform (GCP) \| Кредит $300 | **$15.00 (≈ ¥100.05)** | **47 单** |
| **Gemini Plus 2个月** | `DAMHUBMARKET` | Gemini Plus VEO3.1 Google AI (2 месяца) Аккаунт | **$0.78 (≈ ¥5.20)** | **1,389 单** |
| **Antigravity + AI Pro** | `G-Flash` / `G-shopf` | Antigravity + Google AI PRO / ULTRA \| Gemini 4 | **$7.20 (≈ ¥48.02)** | **2,054 + 1,100 单** |
| **Google AI Ultra 5x** | `Sneelipo_615` | Google Gemini AI Ultra x5 \| Antigravity Ultra \| 0 credits | **$40.00 (≈ ¥266.80)** | **1,051 单** |
| **YouTube Premium 1月** | `kostet624` | YouTube Premium 1个月官方授权促销码 | **$3.73 (≈ ¥24.88)** | **2,215 单** |
| **YouTube 家庭组 1月** | `WallStreat` | YouTube Premium 家庭组 1个月直充原号 | **$11.38 (≈ ¥75.90)** | **2,178 单** |
| **Google Play 土区 100 TRY** | `1WayBuy` | ТУРЦИЯ ГУГЛ ПЛЕЙ 100 TL 礼品卡码 | **$2.58 (≈ ¥17.21)** | **2,348 单** |
| **Google Voice Business** | `RnShop` | GOOGLE VOICE \| GOOGLE VOICE BUSINESS | **$10.00 (≈ ¥66.70)** | 5 单 |

#### (2) 全球批号市场（俄系 & 越南系）与生产级 SMS 成本底线
- **5sim Google/Gmail/YouTube 公开接码 API (`5sim.net/v1/guest/prices?product=google`, 350 个运营商通道 `[公开API]`)**：
  - 全网最低（印尼 `virtual66`，库存 1,320，成率 18.27%）：**$0.0445 USD（≈ ¥0.30 CNY）**；菲律宾：$0.0708（≈ ¥0.47）。
  - 美国高成率通道（`usa/virtual63`，成率 72.73%）：**$0.4999 USD（≈ ¥3.33 CNY）**；`usa/virtual51`（库存 59,110，成率 47.62%）：**$0.50 USD（≈ ¥3.34 CNY）**。
- **AccsMarket 实测 Gmail 与 GV 行情 (`[实时探活/检索]`)**：
  - Mix IP 新 Gmail：**$0.278~$0.407（≈ ¥1.85~¥2.71 CNY）**；USA IP 注册 Gmail：**$0.463~$0.925（≈ ¥3.09~¥6.17 CNY）**；Google Voice 成品：**$4.60~$7.40（≈ ¥30.7~¥49.4 CNY）**。
- **越南 MMO 市场（Taphoammo.vn / BHW 批发区间 `[公开检索]`）**：
  - 新创/批量 Gmail：1,000~5,000 VND（**¥0.26~¥1.28 CNY**）；养号老 Gmail：10,000~50,000 VND（**¥2.56~¥12.80 CNY**）；Google Voice 批量价（100+）：**$2.50~$4.00（¥16.7~¥26.7 CNY）**。

#### (3) 官方全球区域价对比基准（`geopriced` / `apppricelens` + 2026 检索 `[库内实测/公开检索]`）
| 官方服务 | 最低官方地区（`geopriced` 实测美元 / 折 CNY） | 2026 官方政策调整与实操卡点 |
| :--- | :--- | :--- |
| **Google One（基础云存储）** | **阿根廷 $0.20 (¥1.33)** · 埃及 $0.25 (¥1.67) · 乌克兰 $0.42 (¥2.80) · 越南 $0.46 (¥3.07) | 需当地发卡行支付方式；纯存储最便宜底线 |
| **YouTube Premium（个人）** | **尼日利亚 $1.24 (¥8.27)** · 埃及 $1.29 (¥8.60) · 印度 $1.55 (¥10.34) · 土耳其 $1.69 (¥11.27) | Google 2026 严查纯 VPN 跨区；印度/尼日利亚/土耳其均强制要求当地实体银行卡与账单国匹配 |
| **Gemini Advanced / AI Pro** | **阿根廷 $5.01 (¥33.4)** · 埃及 $5.04 (¥33.6) · 土耳其 $5.28 (¥35.2) · 尼日利亚 $6.52 (¥43.5) | 美区正价 $19.99 (¥133.3)；印度 ₹1,950 (~¥140)。低价区差价高达 **4 倍**，也是国内“iOS/低价区直充”的主要利润来源 |
| **Google AI Plus** | 印度 ₹399 (~¥28.6) · 土耳其 ₺200~₺250 (~¥26~¥33) | 美区 $4.99 (¥33.3)；另有学生/新兴市场 6~12 月免/半价激活链接 |

---

## 第三部分：实操采购对接策略、风控边界与受阻探测台账

### 3.1 分场景最优拿货与对接路线图（严格遵守 `BLUEPRINT.md`）

1. **自动化可直连对接（国内发卡生态 · 零囤货自动发货）**：
   - **链动小铺 (`ldxp.cn` / `wzyp.cn`)**：若以发卡一键对接为主，优先直接对接**克隆链最底端源头店**而非“大型AI百货铺”：
     - 反重力代过 / Plus 链接：直对 **`牟利ai`**（¥4.5 / ¥5.5 / ¥9.5）
     - Gmail 一次性接码 / 母号：直对 **`天才程序员`（对接码 `j36cecfg`）**（¥0.47 / ¥0.53）
     - Ultra 20x 2.5w Admin CDK：直对 **`怪兽源头小铺`（对接码 `guai`）**（¥608）
   - **ACG-Faka 共享店铺体系**：优先向 **`ai1hc.com`**（`[2026-12-07 实测纠偏]` 该好存系 32 站共享集群实际最低价主母站，19/29 共同商品低于 `zhanghao66.com` 3%~12%）及同源补充母站 **`zhanghao66.com`**（补独有 SKU 与少数单品），或专科站 **`google7676.top`** / **`123456787kelie.top`** / **`tcc99.top`** / **`web3chirou.com`** 申请共享店铺对接码，跳过 `token6.us` / `lxyai.top` / `onlyai.pro` / `dalooai.com` 等加价 3%~100% 的二级分站。
2. **跨国一手采购高毛利洼地（人工/API 低价采购转卖）**：
   - **GCP $300 赠金号**：放弃国内 ¥368~¥477，转向 **Plati (`wall058`) $15 (¥100)** 一手拿货。
   - **Google AI Ultra 5x & Pro + Antigravity**：关注 **Plati (`Sneelipo_615` $40 / `G-Flash` $7.2)** 及 **`86ai.one` / `antigravityup.top` / `1key.pw`** 源头批量 CDK 通道。
   - **YouTube Premium / 家庭组**：正价稳定走 **GamsGo / GoingBus / 银河录像局 (`nf.video`) CPS 返佣**（免资金过手与封号赔付），或 **Plati 官方促销码 ($3.73)**。
   - **Google Voice / YPP 获利频道**：海外一手走 **AccsMarket / SWAPD / Fameswap / 越南 MMO**。
3. **合规与物理隔离红线（硬性执行）**：
   - 所有 Gmail 成品号、Antigravity RT 号、SheerID 代过、协议 Pro 号均属官方 ToS 高敏灰区（`isolated_grey`），**必须部署在独立未备案域名与物理隔离服务器**，绝不可与实体备案站点、国内实名收款主体混用。
   - 前台严禁拿“协议 3 个月随机掉订阅（体验版）”冒充“质保 3 个月稳定号”售卖，必须显式标注交付形态、质保底线与封号风险。

### 3.2 探活受阻与未直连核验台账（透明留痕，不绕过 WAF/CAPTCHA）

| 探测阶段 | 目标站 / URL | HTTP 状态 | 阻断 / 失败原因 | 后续替代获取方案 |
| :--- | :--- | :---: | :--- | :--- |
| Hop 2 独立站 | `aiaimallss.cn` | `None` | `ConnectError`（源站不可达） | 已在库内通过 `quanqusou` 保留快照，暂不作主推荐 |
| Hop 3 工具台 | `https://www.quanqi.pw/` | `None` | `ConnectError`（VCC 兑换台连不通） | 改用 `1key.pw` 虚拟卡服务台 |
| 全球 Tier-1 | `https://taphoammo.net/danh-muc/tai-khoan-email` | `403` | `challenge_blocked:cloudflare`（CF 盾） | 转通过 `taphoammo.vn` 入口与公开检索核验价格区间 |
| 全球 Tier-1 | `https://taphoammo.net/api/getProducts` | `None` | `ReadTimeout`（API 需授权/超时） | 需注册商户账号并在人工浏览器环境下查看 |
| 全球 Tier-1 | `https://hstock.org/category/gmail` | `403` | HTTP 403 访问拦截 | 改用 `accsmarket.com` / `darkstore.bz` / `plati.market` 公开通道 |
