# 虚拟商品全量货源实证报告与 API 可行性总表 (`supply/UPSTREAM_SOURCES.md`)

> **文档定位**：`virtual_shop` 仓库 `supply/` 层（Layer 1）的唯一权威上游货源实证知识库（遵循 [`AGENTS.md`](../AGENTS.md) 实证闭环与 [`BLUEPRINT.md`](../BLUEPRINT.md) 三层边界）。  
> **本次彻底重构日期**：2026-12-02（对旧版清单与全网候选渠道共 140+ 域名/平台进行逐一 HTTP 探活、页面字段抓取与 2026 年政策检索核验）。
> **最新全量实证补录**：2026-12-07（对当前 76 个启用监控源及底层发卡平台逐一核验 API 下单/查单、站内代理对接与佣金链接，完成母站去重与 `ai1hc.com` 价格纠偏，详见第六部分）。

---

## 零、评估标准重构与旧版报告缺陷诊断

### 0.1 本报告的三大实操判定标准（不误杀好货源！）

1. **可用底线（基准线）—— 能否获取到商品信息？**
   - **只要有办法合法获取到目标平台的商品信息（名称、价格、规格/有效期、有货状态、购买或跳转链接）**——无论是免登录公开页面抓取、开源比价镜像、个人免费注册后在后台查看、还是调 API 拉取——**一律判定为【可用】**。因为拿到商品信息后，至少可以通过 `virtual_shop` 展示并**由人工去上游下单转卖**，或者**直接走 CPS 返佣链接跳转**，绝不因“没有自动下单 API”而误杀优质货源！
2. **选品吸引度（拒绝烂大街）—— 什么才算值得推的“好东西”？**
   - 虽然全量可用的渠道都会建档（不误杀），但**前台真正主力运营的货源必须避开淘宝/京东/外卖券这类烂大街低利润大路货**，优先从下方**高性价比/强信息差渠道**挑品：如远低于官方价的 AI 会员/代充/成品号、超低价海外流媒体拼车、稀缺软件与代理/算力/接码工具等（偏灰敏类目须按 [`BLUEPRINT.md`](../BLUEPRINT.md) 第六节物理隔离）。
3. **自动化加分项 —— 拆细验证两类 API 支持**
   - **读商品 API（Read API）**：能否通过 API（或公开 JSON/Markdown 数据视图）自动同步商品目录、价格与库存？
   - **自动下单 API（Order / Fulfillment API）**：买家付款后，能否通过 API 自动向上游发起采购并秒拿卡密/完成直充？还是只能人工下单 / CPS 跳转官网成交？
4. **淘汰透明化 —— 全部淘汰与暂不可用来源一律单列写明原因**
   - 对“纯软件空壳（自己无货）、死链/维护/域名易主、已停运/关停返佣、或严格企业 KYB 锁死导致个人无法获取商品与下单”的平台，全部在**第二部分**写明精确的实测淘汰依据与替代方案。

### 0.2 对旧版 `UPSTREAM_SOURCES.md` 的关键纠偏清单

- **重大事实纠错**：旧版第 19 行与第 192 行称 *“Reloadly 支持个人开发者免审批免费注册”*——**经核实错误**：Reloadly 明确为纯 B2B 平台，**拒绝个人及 Gmail/Yahoo/Outlook 免费邮箱**，必须企业域名邮箱与 KYB 企业资质。
- **死链 / 易主 / 维护 / 停运未剔除**：旧版把已变成教师资格证题库网的 `88fk.net`、已变成思坞网的 `qlchat.com`、维护中的 `bd.cn`、HTTP 521 宕机的 `wozuiok.com`、超时/断连的 `openprice.cc` / `feedov.com` / `caihongyun.cn` / `ykfaka.cn` / `heidongsup.cn` / `iruan.cn` / `91kami.com` / `51chatgpt.info`、以及已暂停/关停的 `华为云云推官`（2026-01-30 暂停）、`Notion`（暂停新联盟）、`掘金小册`（官方公开分销下线）、`SMS-Activate`（2025 年底停运）当成正常可用渠道。
- **高危与空壳混杂**：把纯售卖游戏外挂的 `711ka.cn`（暮色辅助货源站）、本身没有任何商品的软件工具（独角数卡、异次元、彩虹源码、阿奇索、发卡宝等）、纯收款前端（爱发电、快团团、有赞、小红书店铺）混作“货源”。
- **API 与结算能力笼统不实**：没有区分聚推客/蚂蚁星球/大淘客 API **只能查商品与转链、绝对不能 API 代下单**；没有说明 SiliconFlow / AiHubMix / DMXAPI 普通邀请链**只能抵扣额度不能提现**；没有指出 Make.com **仅支持 Wise 收款而大陆新注册 Wise 已基本开不出海外收款账户**的实操卡点；`Smartproxy` 已正式更名为 `Decodo (decodo.com)`。

---

## 第一部分：全量「可用」货源总清单（能拿到商品信息即入表）

> **图例说明**：
> - **获取商品信息方式**：`免登公开直抓` / `JSON·MD直读` / `个人注册后台看` / `需审资质`
> - **读商品 API**：指通过结构化 API/公开 JSON/MD 自动同步商品目录、价格、库存
> - **自动下单 API**：指程序自动扣款买货并返回卡密/直充结果（CPS 平台天然不需下单 API，写为 `走CPS直跳免下单`）

---

### 一、AI 比价雷达、卡网聚合与公开 JSON 货源（最易自动化采集）

| 平台 | 实测地址与状态 | 获取商品信息方式 | 读商品 API | 自动下单 API | 货源内容与实操细节 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **OpenPrice / 别买贵 / AI 广场** | `https://openprice.club` (`200`)<br>`https://aiapiprice.com` (`200`)<br>`https://www.aiguangchang.cn` (`200`)<br>*注：`openprice.cc` 超时* | **免登公开直抓**：聚合近 **2,000 家卡网店铺 + 568 家 API 中转站** 的超低价 AI 会员与官方低价区对比 | **`openprice.club`** 提供 `/md/index.md` + `/md/subscriptions/*.md` + `/price-changes.xml`；**`aiapiprice.com`** 提供 `/llms.txt` + `/data/<sku>.json`；`aiguangchang.cn` 公开比价页可抓 | 无（纯比价导航；每条报价直接指向原卡网或链动小铺/云猫店铺，供**人工下单转卖**或挑店对接） | 覆盖 GPT/Claude/Gemini/Grok/Cursor/Antigravity/Apple ID 等，**直接一网打尽全网偏灰超低价 AI 会员与号商** |
| **链动小铺货源广场** | `https://www.ldxp.cn` (`200 [ALIYUN_WAF]`) | **个人登录后台看**（前端有阿里云 WAF 挡裸爬，但你有账号进后台即可看全量货源广场） | 无免登公开 API（有 GitHub 辅助脚本 `miku1130/ldxp-merchant-toolkit`、`Samge0/wzyp-view`） | **平台内生一键对接**：点「一键对接」进自己店铺后，买家付款即自动向上游扣货秒发 | **你已有现成收银台**；公开广场品**无需找人要对接码**即可直接对接加价卖；含 AI 账号、流媒体、网盘、CDK 等 |
| **卡券集市 / 卡券网** | `https://www.kaquanjishi.com` (`200`)<br>`https://www.kaquanwang.cn` (`200`) | **免登公开直抓**（汇总一线餐饮/权益卡网目录与 `/price-check` 查价页） | 无统一全网公开买货 API（导航站，用来发现具体实活子站：`vip.kkam.cn` 统一社区、`api.an123.vip` AR数卡、`gl.glquanyi.cn` 卓合权益、`shop.iwany.top`、`shop.jhmdl.cn` 等） | 跳转到具体子站人工下单或申请该子站后台 API | 找到餐饮代下（肯德基/麦当劳）、低价直充等垂类一线站的核心发现入口 |
| **AI1HC / 张号66（好存系集群母站）** | `https://ai1hc.com` (`200`)<br>`https://www.zhanghao66.com` (`200`)<br>*注：`onlyai.pro` / `dalooai.com` 为加价派生站，已去重* | **免登公开直抓**（均可直接看类目、价格与质保声明） | **实测有公开免登 JSON**：`GET /user/api/index/data` 读分类 + `GET /user/api/index/commodity?category_id=...` + `commodityDetail` 读全量 SKU 价格与精确 `stock_raw` | **ACG-Faka Shared API**：`POST /shared/commodity/trade` 余额自动下单 + `query`/`queryByRequest` 查单（实锤全开 `api_status=1`）；四站共用 `static.haocunai.cn` 图床与完全一致的实时库存 `stock_raw`，经详情页 SKU 实测 **`ai1hc.com` 在 19/29 共同商品上比 `zhanghao66.com` 低 3%~12%**，`zhanghao66.com` 仅作独有 SKU 补充 | **强合规提醒**：主售 Gemini/GPT/Claude 等账号与代充，风控售后压力大，**须与国内实名资产彻底物理隔离** |
| **账号鸭** | `https://zhanghaoya.com` (`200`) | **免登公开直抓**（首页直接展示 1552+ 商品及人民币单价） | 首页 HTML 可直接抓取；同时公开了账号提取 API 文档（`/store/ga/balance`、`history`） | **有卡密提取 API**：`GET /store/ga/account?type=...&quantity=...&key=...`（须先预购/兑换 Key） | **强合规提醒**：主售海外社媒/邮箱/Google/Apple ID 账号，属高敏灰区，**须严格隔离且防死号纠纷** |

---

### 二、国内 SaaS 寄售 / 供销广场 & 货源社区（可获取货源并加价转卖）

| 平台 | 实测地址与状态 | 获取商品信息方式 | 读商品 API | 自动下单 API | 真实情况与注意 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **万码惠 / 码速达** | `https://www.wanmahui.com` (`200`) | **个人/商户注册后进入「数卡供货中心」查看 1000+ 商品** | **有开放平台 API 文档**（`https://supplier-api.wanmahui.com/`），支持同步商品库存 | **有**：支持云卡库自动发货、直充对接与免自研采购履约 | 覆盖话费、视频会员、餐饮券、点卡、兑换券；支持对接淘宝/闲鱼/抖店 |
| **半方数卡** | `https://b2b.bfsup.com` (`200`) | **个人免费注册实名后即可进后台看全网供应商报价并比价** | **有开放 API**（可接阿奇索或自研系统拉取商品与报价） | **有**：支持 API 自动采购与自动售后，或后台人工采购 | **采购端永久免费、不交保证金**；引入平安银行资金监管；覆盖影视会员、肯德基/麦当劳/星巴克代点、话费等 |
| **亿权益** | `https://www.yiquanyi.com` (`200`)<br>商城：`https://shop.yiquanyi.com` (`200`) | **个人可注册看报价**：注册弹窗邀请码点**“跳过”**即可进后台看 3200+ 商品 | **有免费 API**（登录后在 `ucenter/account?type=Tab3` 看文档，个人可先测，商业高权限通常需执照） | **有**：支持后台单采与 API 充值/提卡自动回调 | 官网页脚公开了**微信客服 `87413003`** 与 400-885-0632；覆盖网盘/办公/影音/餐饮/出行全品类 |
| **乐辰数卡** | `https://www.lcsup.com` (`200`)<br>商城：`https://shop.lcsup.com` (`200`) | **个人注册实名后即可进商城看 6000+ 权益商品实时报价** | **有免费 API**（含商品查询接口，支持单张起批无高额起订量） | **有**：支持 API 下单直充/提卡密，或网页端人工单采/批采 | 涵盖爱奇艺/腾讯/QQ音乐/京东E卡/星巴克/美团/百度网盘/WPS 等 |
| **易客权益** | `https://www.yikequanyi.com` (`200`)<br>商城：`https://shop.yikequanyi.com` (`200`)<br>备用：`https://www.yikeg.com` (`200`) | **个人可进权益商城看 3000+ 商品**（官网挂有在线客服、通知 QQ 群、对接文档） | **有**：开发者中心提供商品同步 API（需注册认证并充余额） | **有**：支持 API 发货与后台人工买货 | 青岛萤火极光旗下，常规直充/卡密齐全 |
| **蜜蜂汇云** | `https://www.feedov.cn` (`200`)<br>*注：`feedov.com` 超时* | **个人实名 0 代理费入驻后台看拿货价** | **有开放 API**（Apifox 文档：获取商品分类与实时拿货价） | **有**：API 下单充值/提卡 + 闲管家/码速达自动发货（须预充余额） | 主营三网话费、视频会员、直播币、商超餐饮代下单 |
| **千禧券** | `https://www.qianxiquan.com` (`200`)<br>*注：旧登录子域 `client.qianxiquan.com` DNS 失败* | **官网公开展示商品大类；官方说明服务个人与公司，需联系 400/微信接洽或新后台** | **有**（标准化 API 接口，需开通账户并预存充值 **500 元起**） | **有**（API 直充/卡密，或系统批量采购） | 个人实名可用但无法开票，且有 500 元预存门槛，适合确认品类利润后再接 |
| **云猫寄售 / 轻舟寄售 / 快发卡 / 数卡5188 / 千寻网寄售** | `catfk.com` (`200`)<br>`1pvf.com` (`200`)<br>`kuaifaka.com` (`200`)<br>`faka.com.cn` (`200`)<br>`qxwjs.com` (`200`) | **注意定位**：主力是帮卖家收款发卡的 SaaS 寄售平台；**其中轻舟 (`1pvf`) 等部分平台内嵌“代理/分销商品库”**，须注册商户后台看 | 各自提供商户 API 文档（用于同步自己店铺或对接供货库存） | 平台内嵌货源可自动发卡；常规情况是你把从别处拿的货上传去收银 | 选型提示：云猫费率标注 1.8%，但这批站高并发易超时/被风控，切勿重仓压款 |
| **1688 虚拟类目** | `https://www.1688.com` | **个人买家号直接搜商品、看起批量与报价、旺旺询底价** | 无免门槛公开采购 API（1688 开放平台 `alibaba.fenxiao` 等交易接口需开发权限审核） | 多为**人工沟通后批采卡密 / 旺旺自动发货 / 第三方 ERP 自动代采** | 搜：`虚拟一件代发`、`卡密自动发货`、`软件激活码代理`；严选“支持一件代发 + 3 年以上实力商家”，防黑卡 |
| **企业级数字权益 API 池** *(有营业执照/个体户可用)* | `chengquan.cn` (`200` 橙券)<br>`ofcard.com` (`200` 欧飞)<br>`quancangyun.com` (`200` 券仓云)<br>`laohugua.com` (`200` 老虎瓜)<br>`kashangyun.com` (`200` 卡商云)<br>`sup.cn` (`200` 一卡通)<br>`fulu.com` (`405` 福禄) | **官网可见产品线；具体实时批发价须注册商户 + 提交个体户/企业营业执照审过才看得到** | **全都有完善 B2B OpenAPI**（查商品、查余额、查单） | **全都有全自动下单/回调 API**（先预存余额扣款） | 纯个人无执照在 API 审核阶段通常会被卡（实名办一张零成本“纯电商个体工商户执照”即可解锁大部分） |

---

### 三、国内 0 门槛个人可直开 CPS & 网盘/知识/生活返佣（不用发卡、纯跳转吃佣金）

| 平台 | 实测地址与状态 | 获取商品信息方式 | 读商品 API | 自动下单 API / 交付方式 | 邀请码与实操门槛 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **聚推客联盟** | `https://www.jutuike.com` (`200`)<br>文档：`/document` (`200`) | **个人微信扫码免费注册**即看全网活动/商品 | **有免费公开 API**（`POST /union/act` 等，注册领 `apikey` 读美团/饿了么/电影票/餐饮/出行/电商并转链） | **走 CPS 直跳免下单**（官方禁止 API 代付下单，跳去美团/淘宝/饿了么成交） | **无需邀请码、无需执照**；补足“美团官方主账号不给个人开”的缺口；扣约 10% 技术服务费，次月结算 |
| **蚂蚁星球 (原好京客)** | `https://www.haojingke.com` (`200`)<br>开放平台：`/open/index.html` (`200`) | **个人手机号免费注册**（实测注册页无需邀请码/执照） | **有免费公开 API**（`api-gw.haojingke.com`，个人免费领 1 个 `apikey` 读京东/淘宝/拼多多/生活券库并转链） | **走 CPS 直跳免下单** | 调用淘宝/京东接口需在后台完成对应官方联盟授权 |
| **云瞻开放平台** | `https://yzcps.cn` (`200`)<br>文档：`yunzhanxinxi.com/apiDocking.html` (`200`) | **直接走官网自挂免求人入口注册看后台活动与价格** | **有开放 API**（霸王餐、快递、电影、大牌点餐、外卖、千问拉新等） | **走 CPS / CPA 直跳免下单** | 免求人官方邀请入口：`https://pub.yunzhanxinxi.com/login?inviteId=29` |
| **大淘客 / 推券客** | `https://www.dataoke.com` (`200`)<br>`https://www.tuiquanke.com` (`200`) | **个人注册免费看精选库与实时榜单** | **有成熟 API**（`/kfpt/openapi.html` 读淘客选品库、领券、高佣转链） | **走 CPS 直跳免下单**（回淘宝成交） | 需配合淘宝联盟账号与媒体备案使用 |
| **淘宝联盟 / 京东联盟 / 多多进宝** | `pub.alimama.com` / `union.jd.com` / `jinbao.pinduoduo.com` | **个人身份证+平台号免费注册即看全站带佣虚拟/实物商品** | **有官方 OpenAPI**（商品搜索、转链、订单同步） | **走 CPS 直跳免下单** | 全平台个人可直开、平台代扣个税；**注意**淘宝/拼多多虚拟卡券需遵守其风控规则 |
| **任推邦** | `https://rentuibang.app` (`200`) | **免费注册登录 App 任务大厅看各网盘/短剧/小说佣金单价** | 无公开通用买货 API（后台直接申请各任务专属推广码/口令/短链） | **走 CPA / CPS 归因**（用户转存/拉新/开会员/看剧付费即结算） | 必填邀请码，直接填官方首码：**`100001`** 或 **`188188`**；须 App 身份证+人脸实名；满 **10 元 T+1 提现** |
| **轻创优选 / 羚羊推客 / 星子助推 / 蜂小推** | `qingchuangyouxuan.com` (`200`)<br>`lingyangtuike.com` (`200`)<br>`xingziwenhua.com` (`200`)<br>`fengxiaotui.com` | **免费注册后进后台看千种拉新与短剧/网盘任务报价** | 无公开通用 API，后台一键领项目推广口令/链接 | **走 CPA / CPS 归因** | 不求人公开码：轻创优选 **`88888`/`888111`**；羚羊推客 **`000002`/`632045`**；星子助推微信小程序 **`8x25k`**；蜂小推可用行业常用码如 **`60823458`** |
| **诚通网盘** | `https://www.ctfile.com` (`200`) | **个人免费注册看 VIP 分成与下载收益规则** | 基础网盘接口 | **走分享链接 CPA/CPS** | 传统文件下载收益 + 会员分成 |
| **小报童 / 面包多 / 知识星球** | `xiaobot.net` (`200`)<br>`mbd.pub` (`200`)<br>`zsxq.com` (`200`) | **免登即可公开浏览各专栏/数字作品/星球价格**（后台看开启分销的作品） | 无公开选品买货 API（面包多支持卖家 Webhook；需人工或脚本抓公开页挑分销品） | **走 CPS 分销直跳**（小报童最高 60%，面包多自定义 20%~50%，知识星球 5%~24%+） | 个人零门槛；其中知识星球官方“分享有赏”主要对已满 30 天且 ≥50 人的星球开放 |
| **海豚知道 / 小鹅通 / 创客匠人 / 短书** | `htknow.com` (`200`)<br>`xiaoe-tech.com` (`200`) | **海豚知道**：官方选品中心选课；**小鹅通 / 创客匠人 / 短书**：须入驻具体开课商家的推广员/好课联盟才看得到该店课程 | 海豚知道/小鹅通均有开放平台 API/SDK（海豚知道查订单/分账；小鹅通云服务 API 同步店铺课程/订单，需商家授权 `client_id`） | **走 CPS 分销链接成交自动分账** | 注意：小鹅通/创客匠人/短书不是一站式大众淘宝客库，需联系具体机构商家成为其推广员 |
| **极客时间 / CSDN / 慕课网 / 知乎好物 / 论文查重 (PaperYY等)** | `csdn.net` / `imooc.com` / `paperyy.com` (`200`) | **公开课程/商品页可直接抓名称与价格**（后台看分销比例） | 课程平台无个人采购 API；**PaperYY** 等查重平台支持开通**独立代理 / OEM 分站及 API** | 课程/知乎好物走 CPS 跳转；论文查重可独立定价自动扣成本（20%~60% 空间） | 查重务必核验官方报告真伪验证码，**严禁碰论文代写** |

---

### 四、国内外正版软件、SaaS 与创意素材 / PLR 买断源头

| 平台 | 实测地址与状态 | 获取商品信息方式 | 读商品 API | 自动下单 API / 交付方式 | 实操细节与门槛 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **数码荔枝** | `https://lizhi.shop` (`200`)<br>联盟：`https://union.lizhi.shop` (`200`) | **免登公开页面直接抓全量软件价格与规格**（HTML 含价格）；联盟后台看逐款佣金 | 无公开选品 API（HTML 页面极干净易抓取，联盟后台按软件生成 `?cid=`） | **走 CPS 直跳**（5%~20%，严禁自买返利）；也可批量采购或做内容推荐 | 国内正版软件转化率与信任度最高 |
| **麦软网 / 艾维商城** | `https://www.mairuan.com` (`200`)<br>`https://www.aiviy.com` (`200`) | **免登公开页面直接抓全站软件价格**（`mairuan` 46KB、`aiviy` 均直接输出价格） | 无公开选品 API（支持网页公开抓取） | 艾维需**联系官网在线客服申请 `pid=`** 后走 CPS；麦软部分标返现或谈分销 | `ivydown.com` 已无效，务必认准 `aiviy.com` |
| **软购商城 / 软代** | `https://apsgo.com` (`200` JS 验证)<br>`apsdai.com` / `apsdai.net` (`200`) | **需浏览器加载 JS** 浏览商品（`apsgo.com` 对纯脚本返回 JS 安全验证） | 无公开免验证 API | 注册申请 `?id=` 或进软代分销体系走 CPS/代销 | 原域名 `iruan.cn` 已失效，认准 `apsgo.com` |
| **PartnerShare** | `https://www.partnershare.net` (`200`) | **个人免费入驻推广市场看入驻 SaaS 清单**（AdsPower/八爪鱼/站酷海洛/302.AI 等） | **有 OpenAPI**（`GET /partner/api/user/partner-list` 等，需 `conversion_token`） | **走 CPS 直跳**（支持支付宝 / PayPal / USDT 结算） | 极少数把国内+出海 SaaS 聚合在一个面板且支持支付宝的联盟 |
| **Whop / Digistore24 / Anderro / Affiliate.Watch** | `whop.com` (`200`)<br>`digistore24.com` (`200`)<br>`anderro.com` (`200`)<br>`affiliate.watch` (`200`) | **免登或秒注册即可在公开 Marketplace 看到商品与佣金比例** | Anderro/Affiliate.Watch 可网页抓取联盟目录；Whop 部分产品支持后台看数据 | **走 CPS 直跳**（Whop 不少商家设 `Auto-approve` 一键拿链；Digistore24 180 天 Cookie 50%~100% 佣金） | 零官网前提下最易批量挑海外高佣数字品 |
| **PartnerStack / Impact / CJ / Awin / Gumroad / ClickBank / JVZoo / WarriorPlus** | `partnerstack.com` / `impact.com` / `cj.com` / `gumroad.com`*(需境外网络)* 等 | **注册进后台 Marketplace 看成千上万 SaaS/软件佣金与价格** | Impact/CJ 等提供推广目录 Feed/API（需已审核账号） | **走 CPS 直跳** | **大陆个人关键提醒**：注册易过，但**申请大牌广告主时会审你的网站/社媒流量**；提现用 `PayPal -> PingPong` 或 `Payoneer`，避开 PayPal 直提 $35 电汇费 |
| **Freemius / Paddle** | `freemius.com` (`200`)<br>`paddle.com` (`200`) | **支持个人开发者注册**（但主力定位是帮你自己的软件收款当 MoR，不是给你拿别人货的现成选品市场） | 有 Billing/Product API（管自己上架的商品） | 若要推广别人的 Freemius 软件，须通过作者开启的 Freemius Affiliate 入口 | 定位偏“自研工具出海收银台” |
| **Envato / Creative Market / UI8 / AppSumo / Shutterstock / Artlist / Epidemic / Adobe / Canva / Setapp / Fiverr / 站酷海洛 / 稿定设计** | `envato.com` (`200`)、`hellorf.com` (`200`)、`gaoding.com` (`200`)；*注：`creativemarket`/`appsumo`/`ui8` 遇 CF 盾，`vcg.com` 403* | **公开官网均可见商品与价格**（CF 盾站点用正常浏览器访问查看） | 绝大多数无大众采购 API（站酷海洛可通过 PartnerShare 推 CPS） | **全走 CPS 直跳**（Epidemic 50% 循环、Envato Market 30%/Elements 高 CPA、Artlist 30%、Setapp $25、Fiverr $15~$150） | 适合搭配设计/剪辑教程内容变现 |
| **海外 PLR / MRR 资产库** | `resellready.co` (`200`)<br>`boundlessplr.com` (`200`)<br>`systemdigitalstudio.com` (`200`)<br>`idplr.com` (`200`)<br>`plr.me` (`200`) | **全 200 免登公开可看商品、预览图与价格** | 无自动采集/下单 API（须网页查看并手工购买下载） | **买断下载 → 汉化改版 → 放进你自己的 `ldxp.cn`/面包多售卖** | 绝对零上游缺货与封号；务必要求二次改版去同质化并留存每个产品的 License 条款 |

---

### 五、AI 工具、AI 中转、算力云与海外流媒体合租

| 平台 | 实测地址与状态 | 获取商品信息方式 | 读商品 API | 自动下单 API / 变现口径 | 真实门槛与“额度 vs 现金”必看提醒 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **海外高佣 AI SaaS（现金可提）** | `framer.com` / `webflow.com` / `lovable.dev` / `elevenlabs.io` / `heygen.com` / `synthesia.io` / `opus.pro` / `runwayml.com` / `invideo.io` / `n8n.io` / `apify.com` / `descript.com` / `vercel.com` / `suno.com`<br>*境外访问：`monica.im` / `gamma.app` / `sider.ai`* | **公开官网可见定价页**（或进 PartnerStack / Impact / PartnerShare 查看佣金条件） | 无采购 API（官方 SaaS 订阅） | **走 CPS 直跳免下单**（Framer/Webflow/InVideo 最高 50%，Apify 20%~30% 终身，Make 35%，n8n 30%，ElevenLabs 22%，Lovable $100/单） | **Make.com 警告**：Make 仅用 Wise 提现，大陆新 Wise 账户极难开通欧美收款行；**HeyGen** 需 5K+ 原创视频号审核；**Perplexity** 政策多变 |
| **RunningHub / LiblibAI / Civitai / TensorArt** | `runninghub.ai` (`200`)<br>`liblib.art` (`200`)<br>`civitai.com` / `tensor.art`*(需境外正常网络)* | **公开网站可直接看到 ComfyUI 工作流/模型/算力价格** | **均有开放 API**：RunningHub `/task/openapi/ai-app/run`、LiblibAI SDK/API、**Civitai REST/Orchestration API** | 可自包工作流/模型按调用量或授权费赚分成或算力返利；RunningHub 邀新主要返 RH 算力币；Civitai 2026 支持 Creator Studio 自主设模型授权费/售卖 | 注意：国内直连 `civitai.com` 易 404/被阻断，须境外节点；适合把工作流做成刚需工具/教程引流 |
| **硅基流动 / AIHubMix / DMXAPI / API2D / CloseAI / 302.AI** | `siliconflow.cn` (`200`)<br>`aihubmix.com` (`200`)<br>`dmxapi.cn` (`200`)<br>`api2d.com` (`200`)<br>`closeai-asia.com`<br>*`302.ai`/`ohmygpt` 需境外* | **官网公开模型单价与倍率**（且可通过 `aiapiprice.com` 批量监测 568 家中转站） | **全部支持标准 OpenAI 兼容 `/v1/models` 接口实时拉取模型清单** | **有推理调模型 API**（可自己封装 AI 工具收钱）；**重要区分**：只有 **302.AI**（走 PartnerShare）明确支持现金提现，**硅基流动 / AIHubMix / DMXAPI / CloseAI 普通个人链接返利基本只能抵扣站内额度**（用来压低你自己的 API 调用成本！） | 不要把中转站当“普通拉新直接提现”，但拿来自己转卖 API 工具或通过 `openprice/aiapiprice` 比价转卖完全可用 |
| **阿里云百炼 / 百度智能云 / 火山引擎 / 剪映可灵即梦 / Coze·Dify** | `aliyun.com` / `baidu.com` / `volcengine.com` / `coze.cn` / `dify.ai` | **公开官网可直接读全部模型/资源包/插件报价** | 各自有官方产品价格查询与云大使推广后台（Coze/Dify 支持封装智能体/MCP 自售） | **走 CPS 直跳**（阿里云百炼走云大使最高 35%~45% 现金提现；火山可走 `cakegrowth.cn` 或 BD；剪映/可灵/即梦走星图或服务商 CPS） | 国内最稳合规现金渠道 |
| **RunPod / Vast.ai / 恒源云** | `runpod.io` / `vast.ai` / `gpushare.com` | **免登即可抓取全部 GPU 型号与每小时价格** | RunPod/Vast 有官方查机器/租卡 API | **返佣区分**：**Vast.ai** 被推荐人消费 3% 可提现金（但作 Host 卖算力提现须 KYC 且满 $20）；**恒源云** 有现金/券；**RunPod** 普通推荐仅返平台 Credits | 适合做“GPU 比价表”承接开发者流量 |
| **银河录像局 / 环球巴士 / 奈飞小铺** | `https://nf.video` (`200`)<br>`https://cn.goingbus.com` (`200`)<br>`https://naifei.net` (`200`) | **官网公开展示所有合租车位/AI 代充套餐与实时价格**（可手动下单转卖或直接推 CPS） | 无公开官方采购下单 API（可抓公开商品价目） | **走 CPS 推广返佣链接直跳**（注册即生成推广链接/优惠码，5%~20%，满 100~200 元支付宝/微信提现）；也可**手动替客户下单** | 属官方 ToS 灰区，**须通过独立未备案域名外链推广** |

---

### 六、云主机、VPS、域名、SSL、代理 IP、指纹浏览器、接码与 eSIM

| 品类 | 平台（实测状态） | 获取商品信息方式 | 读商品 API | 自动下单 API / 变现方式 | 实操门槛与关键点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **国内云 & IDC** | **阿里云** / **腾讯云** / **百度智能云** / **七牛云** / **雨云** (`rainyun.com` `200`) / **西部数码** (`west.cn` `200`) | 公开官网均直接展示配置与价格；**个人实名即可注册拿推广/代理后台** | **雨云 (`api.v2.rainyun.com`) 与西部数码 (V2/V3 API) 均支持 API 查询商品与余额** | 阿里云(35%~45%)、腾讯(20%~35%)、百度(25%~35%)、七牛(25%~35% 免税月结) 走 **CPS 直跳**；**西部数码/雨云支持 API 自动购买开通实例** | **注**：国内云/域名自动开通须用户完成实名；**华为云云推官已暂停（见淘汰表）** |
| **海外 VPS / 主机 / 域名** | **Hostinger** / **BandwagonHost** / **RackNerd** / **Contabo** / **Vultr** / **CloudCone** / **DMIT** / **Namecheap** / **Porkbun** / **NameSilo** / **Bunny.net** / **Shopify** | **全部公开官网直接看套餐与价格** | Vultr / DigitalOcean / Namecheap / Porkbun / NameSilo 等有各自开发者管理 API（主要用于自管或域名分销） | **走 CPS 直跳免下单**；其中 **BandwagonHost（22% 循环，$0.01 起提）** 与 **RackNerd（15% 循环，WHMCS 一键开）** **无需网站、无需证件 KYC** 即可个人直开；也可在 RackNerd/搬瓦工等手动替客户开鸡转卖 | **注意**：`DigitalOcean` 仅返不可提现的 Cloud Credits（但仍可公开获取套餐信息手动转卖/教学） |
| **SSL 证书** | **GoGetSSL** (`gogetssl.com` `200`) | 公开官网 + 代理后台看全系列证书报价 | **有完整 RESTful API** | **有自动下单签发 API**（原生带 WHMCS / HostBill 插件，自动买并自动签发证书） | 个人分销商阶梯拿货差价，技术闭环极佳 |
| **海外代理 IP** | **Proxy-Seller** (`200`) / **Decodo (原 Smartproxy)** (`200`) / **Webshare** (`200`) / **Bright Data** / **Oxylabs** / **IPRoyal** (`403 CF`) / **LunaProxy** | **除 IPRoyal 遇 CF 盾外均 200 公开可抓报价** | **Proxy-Seller 有 API 算价**；Decodo/Webshare/IPRoyal 等主要看官网价格表 | **Proxy-Seller 支持 API 自动下单购买代理 IP**；其余主力走 **CPS 直跳**（Decodo/Bright Data/Oxylabs 最高 50%，Webshare 首月 50%+10% 循环周结但提现前需 ID KYC） | 跨境与多号刚需，循环分润极高 |
| **指纹浏览器 / 云手机 / 远控** | **AdsPower** (`200`) / **比特浏览器** (`200`) / **紫鸟** (`200`) / **MoreLogin** / **Dolphin Anty** / **雷电云** (`200`) / **红手指** / **ToDesk** / **向日葵** | **全部官网公开可见套餐价，个人可注册看后台** | 云手机/指纹浏览器仅部分大客户/商务通道开放群控 API | **全走 CPS 直跳 / 推广口令**（AdsPower 最高 30% 循环、比特永久分成、紫鸟首单 ¥30）；也可买断年卡/代理批采后手动交付 | 合规度极高、客单稳 |
| **接码平台** *(替代 SMS-Activate)* | **GrizzlySMS** (`grizzlysms.com` `200`) / **5sim** (`5sim.net` `403 CF`) / **HeroSMS** / **SMS-Man** / **SMSPVA** | 官网或公开价格 JSON 可查看各国家与业务单价 | **全部有标准读价 API**：5sim `GET /v1/guest/prices`；Grizzly/HeroSMS `action=getPrices` | **全部有全自动买号与收码 API**：5sim `/v1/user/buy/activation/...`；Grizzly `action=getNumber`；返佣多返至余额或 USDT/Payeer 提现 | **重要**：Google/OpenAI 等风控极严，低价 VoIP 极易废号，须选 Non-VoIP 并做无号/超时自动切源 |
| **旅游 eSIM & 行情收款** | **Airalo** / **Holafly** / **Saily** (`403 CF`) / **TradingView** / **Wise** / **Payoneer** | 官网均公开套餐与地区价格 | 主力走联盟后台链接，无零售采购 API | **走 CPS 直跳**（Airalo 10%，TradingView $10~$400 CPA，Wise 个人 $10/企业 $50 且 365 天 Cookie，Payoneer $25+） | 适合出海、旅游与金融场景 |

---

### 七、游戏点卡、礼品卡、游戏加速器与海外交易集市

| 平台 | 实测地址与状态 | 获取商品信息方式 | 读商品 API | 自动下单 API / 变现方式 | 实操门槛与注意点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **奇游 DMS** *(国内加速器)* | `https://dms.qiyou.cn` (`200`) | **个人手机号直接注册即可查看可用套餐与返佣比例** | 无公共选品 API，后台自助领口令/链接 | **走口令/链接 CPS 归因**（首单月卡 ~35%/季 ~20%/年 ~6%，满 ¥20 支付宝提现）；雷神/UU/迅游须找商务 BD | 个人 0 门槛即可上线 |
| **Plati.market** | `https://plati.market` (`403 DDoS-Guard`) | 网页有 DDoS-Guard 盾，但 **可通过 Digiseller XML/JSON 接口稳定拉取商品目录与价格** | **有（Digiseller 公共产品查询与分类 API）** | Digiseller API 主打**卖家自动发货 + 联盟推广 API**；买家采购可手动去网站买（需防黑卡找回） | 个人低门槛可用，俄区/全球低价 Key 常用底层源 |
| **Eldorado.gg / Z2U** | `https://www.eldorado.gg` (`200`)<br>`https://www.z2u.com` (`200`) | **200 公开可抓全量商品与实时报价** | 公共网页可抓取（Eldorado API 仅面向卖家管理自己的 Offers） | 需**人工去网页下单**采购或作比价参考 | 个人直接注册买/卖，注意交易纠纷风控 |
| **Eneba / G2A / Kinguin / SEAGM / OffGamers / Gamivo / Driffle / Fanatical / Humble / Green Man Gaming / Bitrefill / Codashop** | `greenmangaming.com`、`seagm.com`、`gamivo.com`、`driffle.com`、`bitrefill.com` 等 | **官网公开页面直接可见全部游戏 Key / 礼品卡与价格，支持手动采购转卖** | GMG 商业联盟提供 Catalog API；Eneba/G2A/Kinguin/SEAGM 读全量采购目录均需商家后台 | **核心界限**：作为**个人**可以**走 Affiliate 吃返佣**或**人工在网页下单转卖**；但若要申请 **G2A/Kinguin/Eneba/SEAGM/OffGamers 的自动下单采购 API，全部强制要求企业资质 / AML 审核！**<br>注：Bitrefill 例外——已于 2026-12-07 实测确认其官方 v2 REST API (`docs.bitrefill.com`) 开放 Personal API，个人注册即可自助生成 Bearer Key 实现余额自动下单与查单取码，无需企业 KYB。 | 大厂礼品卡毛利极薄，注意锁区（Region Lock）与信用卡拒付风险 |
| **Turgame / CodesWholesale** | `https://www.turgame.com` (`200`)<br>`https://codeswholesale.com` (`200`) | **官网 200 可浏览商品目录与零售价格**，手动下单可做 | Turgame JSON API / CWS REST API | **有自动下单提取卡密 API**，但 CWS 严格要求企业营业执照与税号，Turgame 须通过 Reseller 独立站/网店审核 | 无公司/无成熟店面时，先仅作比价与手动采购 |
| **Reloadly / EZPin** *(纯企业 B2B)* | `https://www.reloadly.com` (`200`)<br>`https://ezpin.com` (`200`) | 公开官网可见覆盖品牌与国家体系（`reloadly` 3000+ 卡与话费） | **有完善 B2B OpenAPI**（**但须通过企业审核才能拿生产 Key**） | **有自动下单 API**，但 **Reloadly 明确拒绝个人及免费邮箱**，**EZPin 强制商业执照 + $100+ 首充** | 仅列作企业主体可用项；纯个人暂不具备 API 开户条件 |
| **数据/工具 API 市集 & 阿里云市场** | `juhe.cn` (`200`) / `jisuapi.com` (`200`) / `tianapi.com` (`200`) / `rapidapi.com` (`200`) / 阿里云市场 | **全 200 免登公开可看所有 API 目录、SaaS 商品与单次/套餐价格** | 有标准接口文档（适合包装成实用工具/接口商品在自己网站卖；阿里云市场支持分销体系） | 调用各接口完成工具服务；**注意**聚合数据的话费充值 API **仅限企业营业执照**，极速/天行/RapidAPI 无个人直充国内话费接口 | 适合作为免费/付费小工具的底座能力 |

---

## 第二部分：【完整淘汰与排雷清单】为什么这些不推荐 / 被淘汰？

> 严格执行要求：凡经核实**非货源、失效、停运、高危、或当前条件下无法顺利获取/变现**的渠道，全部如实列出并写清具体原因，不藏掖、不留模糊地带。

### 2.1 非上游货源（只是软件系统 / 自动发货工具 / 收款外壳，自身零货源）

| 名称 | 实测网址与状态 | 淘汰/排除原因 | 正确定位 |
| :--- | :--- | :--- | :--- |
| **独角数卡 / 异次元 (ACG-Faka) / 风铃发卡** | 开源建站源码（如 `Tai7sy/card-system`） | **本身没有任何商品库存与货源**，只是个人自建发卡站的 PHP/Laravel 开源程序（没有统一官网） | 仅作独立隔离收银网站使用 |
| **鲸发卡 / 发货100 / 发卡宝 / 卡速售 / 亿乐·玖伍·卡乐购建站程序** | `jingfaka.cn` (`200`)<br>`fahuo100.cn` (`200`)<br>`fakabao.net` (`200`)<br>`kasushou.com` *(高并发断连)* | **发卡建站与自动发货 SaaS 工具 / 传统卡盟底层程序**，软件本身不自带一手商品，必须另找上游供货站填入对接参数才卖得出去（且市面大量以此建站的野鸡“免费供货站”实为杀猪盘骗押金） | 只作收银/自动发卡工具 |
| **阿奇索 / 闲管家 / 91 卡券仓库** | `agiso.com` (`200`)<br>`xygj.pro` (`200`)<br>`91kami.com` *(超时/断连)* | **电商自动发货中间件与仓库工具**，只负责把别人家的卡密发给淘宝/闲鱼买家；且 `91kami.com` 本身实测访问超时不稳定 | 只作电商后台串接工具 |
| **卡易信** | `kayixin.com` (`200`) | 实测官网定位已清晰写明是**企业级 SaaS 软件开发服务商**，本身不向散户供货 | 软件开发商，非直接货源 |
| **爱发电** | `afdian.com` (`200`) | **无原生分销返佣功能**（仅对创作者抽成 6%），只能用于承接自己做好的软件/资料收款 | 仅作合规个人收款落地页 |
| **有赞 / 快团团 / 群接龙 / 小红书虚拟店 / 微信小店** | 各大电商平台 | 属于**前端开店/收银/引流阵地**，不是上游商品供应源头（须从外部找好货才能上去卖） | 流量入口或收银平台 |
| **兑吧** | `duiba.com.cn` (`200`) | 面向大型企业的 B2B2C 积分商城 SaaS，须有**公司主体 + 已上线运营的 App/小程序**，完全不面向个人或小站 | 个人完全不可达，淘汰 |
| **互亿无线** | `ihuyi.com` *(实测断连)* | 主做企业短信/验证码 API，权益分销接口要求企业营业执照及 ICP 备案应用，且实测断连 | 个人无需求，淘汰 |

---

### 2.2 实测死链 / 域名易主 / 正在维护 / 无法稳定连接（已失效或高异常）

| 名称 | 原记载域名 | 2026-12-02 实测结果 | 淘汰原因与替代去向 |
| :--- | :--- | :--- | :--- |
| **88 自动发卡** | `88fk.net` | HTTP 200，标题变为 **`八八发客题库网 - 教师资格证考试培训专家`** | **域名已易主/彻底失效**，不再是发卡平台，立即踢出 |
| **千聊** | `qlchat.com` | HTTP 200，标题变为 **`思坞网 - 网络表演与网络音乐`** | **域名主体与业务已完全变更**，原千聊知识付费入口失效 |
| **711ka** | `711ka.cn` | HTTP 200，标题为 **`暮色辅助货源站 - 游戏辅助一手低价货源（三角洲/无畏契约/CF/PUBG）`** | **明确为游戏外挂/作弊辅助发卡站**，极高违法与封号收款冻结风险，坚决淘汰 |
| **BD 邦** | `bd.cn` | HTTP 200，页面直接打标 **`[MAINTENANCE]`** | 处于维护不可用状态，暂淘汰 |
| **爱小卡** | `aixiaoka.net` | HTTP 200，标题直接显示 **`系统维护中`** | 无法查看商品与下单，暂淘汰 |
| **智客发** | `zhikefa.com` | **`ConnectError (WinError 10054)` 远程主机强迫关闭连接** | 无法访问获取商品信息，暂淘汰（餐饮代下改走 **半方数卡 `b2b.bfsup.com` / 卡券集市收录站**） |
| **OK 数卡** | `wozuiok.com` / `www.wozuiok.com` | 根域 DNS 解析失败；`www` 返回 **HTTP 521（源站宕机）** | 源站已不可用，淘汰 |
| **彩虹云商城官网** | `caihongyun.cn` | 多次实测均 **`RemoteProtocolError` / `ConnectTimeout`** | 官网已断连（且本身也只是建站源码非货源） |
| **优卡 / 黑洞 SUP / 51ChatGPT** | `ykfaka.cn` / `heidongsup.cn` / `51chatgpt.info` | 全数 **`RemoteProtocolError` / `ConnectError`** | 站点失联无法获取任何商品信息，淘汰 |
| **鲨鱼灵工 / 推多多 / 新蜂客** | `shayulinggong.com` / 各小众同名 App | `shayulinggong.com` 已转型 AI 就业与 OPC 培训；`推多多` 存在大量山寨仿冒 App；`新蜂客` 受美团风控影响不稳定且存在同名供应链混淆 | 非可靠网盘/CPS 入口（改用 **任推邦 / 轻创优选 / 羚羊推客 / 蜂小推**） |
| **错误旧域名群** | `openprice.cc` / `feedov.com` / `iruan.cn` / `ivydown.com` / `client.qianxiquan.com` | 均超时、断连或 DNS 解析失败 | 已被修正为实际存活域名：`openprice.club`、`feedov.cn`、`apsgo.com`、`aiviy.com` |

---

### 2.3 官方已停运 / 已关停推广返佣 / 无公开返佣（绝对不要白送流量）

| 平台 | 淘汰 / 禁用原因 | 实证依据与替代 |
| :--- | :--- | :--- |
| **SMS-Activate** | **已于 2025 年底彻底停止运营**，旧返佣与接口全部废止（谨防仿冒钓鱼站） | 替代可用 **GrizzlySMS / HeroSMS / 5sim / SMS-Man** |
| **华为云云推官** | **官方公告已于 2026-01-30 0 点起暂停运营**，新注册不再关联返佣 | 替代可用 **阿里云云大使 / 腾讯云 / 百度智能云 / 七牛云** |
| **蜜糖商店 (MetShop)** | **已于 2026 年初确认停运**，切勿接入老优惠码或旧链接 | 替代可用 **银河录像局 / 环球巴士 / 奈飞小铺** |
| **Hetzner** | **已于 2026 年中正式彻底终止常规用户推荐返佣计划** | 替代可用 **RackNerd / BandwagonHost / Hostinger** |
| **WildCard (`bewildcard.com`) / Dupay / RedotPay / Bybit Card** | WildCard 官方页面明示 AI 开卡/充值主服务处于**暂停**；Dupay 停运淡出；RedotPay **拒绝大陆用户开户且页面 403 Access Denied**；Bybit Card **必须非大陆 KYC** | 个人海外订阅引导转向美区礼品卡或合租平台 |
| **Lemon Squeezy** | 已被 Stripe 收购，官方宣布将于 **2027-03-31 逐步关停并迁移** | 长期项目优先接 **Whop / PartnerStack / Impact / Digistore24** |
| **稀土掘金小册** | 官方标准化课程分销入口已大幅收缩/下线，不再作为大众常规分销通道 | 替代可用 **小报童 / 面包多 / CSDN / 极客时间** |
| **Notion** | 官网联盟页面显示 **“currently not accepting new affiliates”**（暂停招募） | 勿在旧文档误导下白费力气申请 |
| **Cursor / OpenRouter / Midjourney / Udio / Poe / Windsurf / Replit / flomo / 语雀 / ProcessOn / 墨刀 / 秘塔** | 实测均**无公开现金联盟返佣**：Cursor 已下线公开推荐；OpenRouter 0%；Midjourney 无官方联盟；Udio 暂无；Poe 仅 Bot 消息分成；其余仅站内积分或会员天数 | 只在需要做内容配合或买卡密差价时提，**绝不拿去当纯 CPS 导流品** |

---

## 第三部分：给 `virtual_shop` 的首期落地优先级（代码与运营直接开干）

按照仓库 [`catalog/schema.py`](../catalog/schema.py)（`slug`, `title`, `summary`, `cover`, `category`, `tags`, `price`, `content`, `url`, `enabled`）的极简结构，**建议按以下 4 级立刻打通 `supply/` 采集与选品**：

1. **最快全自动结构化抓品（今天写个 50 行 Python 爬虫就能喂满 `catalog`）**：
   - **`https://aiapiprice.com/data/<sku>.json`** 与 **`https://openprice.club/md/index.md`**：免登录、零 WAF、每小时更新、直接给出低价/质保/原店链接；
   - **`https://lizhi.shop`** 与 **`https://www.mairuan.com` / `https://www.aiviy.com`**：正版软件 100% 合规，HTML 自带价格，配合个人联盟链接直接合法躺赚 CPS。
2. **个人 0 门槛接口直拉 CPS（接 API 即用，免库存免售后）**：
   - **`聚推客 (jutuike.com)`** + **`蚂蚁星球 (haojingke.com)`** + **`云瞻 (inviteId=29)`** + **`大淘客 (dataoke.com)`**：个人免费拿 `apikey` 读商品/活动库并自动转链。
3. **个人可买可对接的实物/权益级差价货源（接进你的链动小铺收银）**：
   - **`链动小铺货源广场 (ldxp.cn)`**（后台免码一键对接）+ **`半方数卡 (b2b.bfsup.com)`**（个人免保证金比价采购/API）+ **`亿权益 (shop.yiquanyi.com 跳过邀请码)`** + **`乐辰数卡 (shop.lcsup.com)`** + **`蜜蜂汇云 (feedov.cn)`**。
4. **高佣循环美元现金长青树（技术向 / 出海用户）**：
   - **`BandwagonHost`**（22% 循环、$0.01 起提）+ **`RackNerd`**（15% 循环、免网站免 KYC）+ **`Webshare`**（50%+10% 循环）+ **`PartnerShare`**（OpenAPI 拉SaaS产品）+ **`PartnerStack / Impact`**（提现走 PayPal → PingPong 低损耗回国）。

---

## 第四部分：2026-12-02 适配器实采接口与风控边界实证补录

> 对应已落地的统一适配器框架 [`supply/`](./) 与全量采集报告 [`supply/SOURCE_INGESTION_REPORT.md`](./SOURCE_INGESTION_REPORT.md)，以下为本次 199 个数据源实跑后回写的精确技术实证：

1. **新确认可直接免登结构化拉取的高价值接口**：
   - **`aiapiprice.com`**：除 `/data/<sku>.json` 外，`/api/index.json` 索引全部 48 个 SKU，`/api/relays.json` 结构化公开 568 家 API 中转站的真实 `topup_ratio`（充值比）与三大家模型倍率。
   - **`aiguangchang.cn` / `kaquanjishi.com` / `kaquanwang.cn`**：三站共用 `POST /price-check/query` 聚合比价接口（需携带首页 `CSRF_TOKEN`、Session Cookie 及 `Referer: <base>/price-check`）。
   - **`resellready.co` & `systemdigitalstudio.com`**：支持 Shopify 标准 `/products.json` + `/cart.js`（须携带 `Cookie: cart_currency=USD; localization=US` 防止代理 IP 触发本地化币种换算失真）。
   - **`nf.video`（银河录像局）& `cn.goingbus.com`（环球巴士）**：`nf.video/8081/api/applets/goods/get/homePage` 与 `categoryGoods` 公开返回全量 SKU（注意必须携带 `Accept: application/json`，否则 Spring Boot 默认返回 XML；`price` 字段以人民币**分**为单位需除以 100）；`cn.goingbus.com/api/product/platforms/best/seller` 公开返回热销车位价格。
   - **`airalo.com` / `eldorado.gg` / `bwh81.net` / `gogetssl.com` / `z2u.com`**：`airalo.com/api/v2/countries` 公开返回各国 eSIM 套餐、`eldorado.gg/api/flexibleOffers` 公开返回游戏账号与点卡报价、`bwh81.net/cart.php`、`gogetssl.com/dv-ssl/` 等均免登直接解析价格。
   - **`5sim.net` & `grizzlysms.com` 币种实证**：两站公开 `getPrices` / `/v1/guest/prices` 返回的数值单位经对照网页与单价核算确认为 **USD（美元）** 而非 RUB。
   - **`vast.ai` / `runpod.io` / `vultr.com` / `porkbun.com` / `bitrefill.com` / `plati.io` / `driffle.com`**：均已通过官方公开 JSON / GraphQL / `__NEXT_DATA__` 稳定入库。
2. **高竞争力选品分层与反爬/证书边界（严格 Fail-Closed 不绕过）**：
   - **选品分层（`value_tier`）**：已在适配器层区分 `core_high_value` 与 `commodity_excluded`（日常餐饮外卖、话费油卡、淘宝/京东/拼多多大路货电商返利及普通商超卡默认跳过），并通过 `supply/quality_filter.py` 自动过滤引流 `¥0.01` 教程、未渲染模板与无价条目。
   - **SSL 证书异常**：`www.feedov.cn`（证书已过期）、`ofcard.com` / `www.ofcard.com`（证书域名不匹配）、`www.laohugua.com`（SSL 验证异常）。
   - **子域 vs 根域差异**：`www.catfk.com` DNS 失败，但根域 `https://catfk.com` HTTP 200 可达。
   - **人机校验 / JS 挑战拦截（不破解不绕过）**：`apsgo.com`（SHA-256 工作量证明 PoW）、`edu.csdn.net`（HTTP 521 JS WAF）、`coding.imooc.com` / `gaoding.com`（混淆 JS 挑战）、以及 `racknerd` / `dmit` / `contabo` / `namecheap` / `namesilo` / `iproyal` / `saily` / `sms_man` / `fanatical` / `gamivo` / `kinguin` / `appsumo` / `creativemarket` / `artlist` / `canva` / `ui8` / `warriorplus` / `gamma` / `tensorart` / `adobe` / `shutterstock` / `fiverr` 等（Cloudflare / 403 / CAPTCHA）。
   - **HTTP 451 / 405 / 断连**：`time.geekbang.org/serv/v3/product/list` 返回 `451`、`www.fulu.com` 返回 `405`、`boundlessplr.com` 服务端断连、`freemius.com` 返回 `520`。
3. **统一适配器按源调度入口**：
   - 运行 `python -m supply.cli list` 查看全部 241 个适配器与状态；
   - 运行 `python -m supply.cli fetch --all` 默认仅拉取高竞争力核心源（`core_high_value`），或用 `--sources <id1,id2>` / `--section <1-7>` 按需拉取；
   - 运行 `python -m supply.cli enable/disable <source_id>` 灵活控制默认启停。
4. **国外 AI & 高毛利海外会员补录建档与首期极简闭环源头清单**：
   - **新补录建档的 14 个独立/海外源**（均已正式录入适配器注册表并置为 `default_enabled=False`，通过 `python -m supply.cli list` 随时可查可启，防止遗漏；目前价格动态已由 `aiapiprice` / `openprice` 间接聚合盯盘）：
     - 海外同梯队集市：`ggsel`（`https://ggsel.net`，俄区/东欧 AI 会员与数字卡密自动发卡大市）；
     - 独立建站 AI 一手厂与老牌 API 中转站（13 个）：`catcard`（`catcard.uk`，Claude 过 KYC 普号 ¥90 / 代过 ¥100，原生招代理）、`cccrad`（`cccrad.uk`，GPT Plus 菲区 24h 官充 ¥109 / Pro 10x ¥1,015）、`ai_iq6`（`ai.iq6.cn`，GPT Go 埃及 ¥28.98 / Pro100 智利 ¥620 / Codex 接码 ¥1）、`ccdawang`（`ccdawang.win`，GPT Plus 半价 ¥55）、`qifeng_ai`（`shop.qifeng-ai.com`，Claude KYC Portal 门户 ¥200 / Persona ¥100）、`tuzifaka`（`tuzifaka.net`，Claude Max 5X 官充 ¥720）、`burstpro`（`burstpro.ai.online`，Claude Pro/Max 高库存直充 ¥140）、`xxxyan`（`xxxyan.cc`，Midjourney 代充 ¥80）、`kelie_faka`（`123456787kelie.top`，Grok Plus 月卡 ¥30.73）、`aisou_pro`（`aisou.pro`，Grok+X+Cursor 三合一 ¥52）、`aixuvo`（`aixuvo.top`，Grok Plus ¥38）、`happyapi`（`happyapi.org`，817 天老站 343 模型低价中转，须小额实测稳定性）、`tehuio`（`tehuio.com`，0 刀虚拟卡 BIN 451311 ¥6 / Codex 纯 Pro 池 ¥100 / Gemini Ultra 20x ¥690）。
   - **币种错标排雷实证**：`ellaixshop.com` 在 `aiapiprice` 中被误抓为人民币（如 `17.12`、`75.08`），核验原站实为 USD 美元定价（约 ¥123 / ¥540），**非低价源头，切勿纳入低价榜**。
   - **首期极简 5 大核心支柱（仅 6 个已跑通源头 ID）**：`openprice` + `aiapiprice`（国内全网特渠底价与中转雷达，自动盯住上述国内厂与 `16688`/`ldxp` 底价店铺）+ `driffle`（Perplexity Pro 1年 $0.59 / LinkedIn 3月 $0.71 / Notion 3月 $1.04 / YouTube 3月 $2.62 暴利激活码）+ `plati_market`（ChatGPT $4.20 / Gemini 6月 $3.24 / Netflix $0.70 / Claude API $0.05 海外自动发卡大卖）+ `fivesim` & `zhanghaoya`（OpenAI/Gemini $0.04~$0.064 接码与 ¥0.05~¥0.10 OAuth2 邮箱 5~50 倍全自动 API 基建）。
5. **全球高信息差扩展频道实证补录（2026-12-02 对 43 个候选源并发探活）**：
   - **已实测 HTTP 200 无挑战、并新注册入库的 28 个高价值频道**（均设为 `default_enabled=False` 备查，按 7 大套利维度划分）：
     - **跨区定价套利雷达（5 个）**：`apppricelens`（`apppricelens.com`，203KB，App Store/AI 50+ 国低价雷达）、`geopriced`（`geopriced.com`，347KB，全球订阅制跨区套利雷达）、`allkeyshop`（`allkeyshop.com`，468KB，全球 Key 比价聚合）、`isthereanydeal`（`isthereanydeal.com`，319KB，正版商店史低雷达/带 API）、`eshop_prices`（`eshop-prices.com`，116KB，50+ 国 Switch 跨区低价雷达）。
     - **俄区/全球超低价账号大市（5 个，均 `isolated_grey`）**：`funpay`（`funpay.com`，621KB，俄区最大 C2C 内卷市场）、`wmcentre`（`wmcentre.net`，62KB，东欧 Digiseller 老牌发卡集市）、`g2g`（`g2g.com`，364KB，全球最大英文数字托管市场）、`accsmarket`（`accsmarket.com`，882KB，全球批号老市场）、`darkstore`（`dark.shopping`，743KB，俄区自动化批号带 API）。
     - **欧美 1 折终身买断（LTD）与低价 Key（5 个，均 `compliant`）**：`stacksocial`（`stacksocial.com`，986KB，正版软件 1~2 折买断+CPS）、`dealmirror`（`dealmirror.com`，488KB，SaaS/AI 买断+CPS）、`royalcdkeys`（`royalcdkeys.com`，716KB，超低价 Windows/Office/订阅码）、`k4g`（`k4g.com`，526KB，低价 Key/订阅码）、`instant_gaming`（`instant-gaming.com`，472KB，高折游戏/充值卡+CPS）。
     - **海外头部 AI & 流媒体拼车（2 个，均 `isolated_grey`）**：`gamsgo`（`gamsgo.com`，597KB，支持中文直出、最高省 85%+联盟）、`spliiit`（`spliiit.com`，139KB，欧洲订阅拼车大站）。
     - **美国物理实卡接码 & 极低价批发邮箱 API（4 个，均 `isolated_grey`）**：`textverified`（`textverified.com`，145KB，美国纯物理 SIM 专过 OpenAI/Claude）、`juicysms`（`juicysms.com`，218KB）、`onlinesim`（`onlinesim.io`，314KB）、`firstmail`（`firstmail.ltd`，42KB，极低价 IMAP/OAuth 批发邮箱）。
     - **低价区/加密礼品卡直采（2 个，均 `compliant`）**：`mtcgame`（`mtcgame.com`，467KB，土耳其/中东折扣礼品卡）、`coinsbee`（`coinsbee.com`，112KB，加密直购各国礼品卡）。
     - **AI 模型 API & 分布式 GPU 算力聚合（5 个，均 `compliant`）**：`openrouter`（`openrouter.ai/api/v1/models`，908KB 纯 JSON 免登基准）、`deepinfra`（`deepinfra.com`，639KB，超低价开源 LLM 推理）、`together_ai`（`together.ai`，653KB）、`shadeform`（`shadeform.ai`，766KB，多云 GPU 算力聚合）、`salad`（`salad.com`，40KB，低至 $0.015/hr 分布式消费级 GPU）。
   - **同批实测淘汰/受阻记录（不盲目浪费时间）**：
     - **已停运 / 404**：`daisysms.com`（已确认停运）、`pitchground.com`（HTTP 404）。
     - **WAF / Cloudflare / 403 拦截（不破解不绕过）**：`difmark.com`、`hrkgame.com`、`cdkeys.com`、`gg.deals`、`bundlehunt.com`、`sharesub.com`、`smspool.net`、`oyunfor.com`、`dundle.com`、`hstock.org`（HTTP 403）。
     - **连接超时 / 断连**：`coosub.com`、`kopeechka.store`、`hotmailbox.me`。
6. **第一批实测协议突破、统一契约与极简代码化闭环**：
   - **Dujiao-Next 统一卡网引擎（`supply/protocols/dujiao_next.py`）**：实测确认 `cccrad.uk`、`ai.iq6.cn`、`shop.qifeng-ai.com`（及同系 `aivora.cn`、`pay.gogo77.top`）均基于 Dujiao-Next，免鉴权开放 `/api/v1/public/config` 与 `/api/v1/public/products` JSON（含精确库存 `stock`、SKU 规格、`fulfillment_type` 与 `/products/<slug>` 直达链接）；同源 `ccdawang.win` 触发 Cloudflare 403（`Just a moment...`），严格遵循不绕过原则，保留通过 `aiapiprice` 间接监控。
   - **同批直连协议打通与简化边界实证**：
     - `catcard.uk`（`catcard`）：Express JSON `/api/products` 免鉴权可用，剔除 `supply_paused` 后稳定输出直充/KYC 普号（URL `/products/<id>`）；
     - `stacksocial.com`（`stacksocial`）：Next.js App Router RSC payload (`self.__next_f.push`) 解析 `/collections/software` 与 `/collections/ai-tools`；
     - `gamsgo.com`（`gamsgo`）：Nuxt3 `__NUXT_DATA__` 数组引用解析 `product_list`，按实际出口 IP 返回真实币种（如韩元 `KRW`）且不伪造汇率折算；
     - `happyapi.org`（`happyapi`）：`/api/status` 返回 `topup_ratio=0.2` 与 `/api/pricing` 返回 343 个模型倍率（`quota_type=0` 按 `model_ratio * 2 * topup_ratio` 元/百万 token，`quota_type=1` 按次计费）；
     - **首期不直接纳入后台自动拉取的候选实证**：`apppricelens.com`（纯参考定价多页 HTML 爬虫且不直接卖货，置为 `default_enabled=False`）、`funpay.com`（`/en/lots/?q=` 404，按品类数字 ID 组织）、`accsmarket.com`（`/en/catalog/chatgpt` 404）、`royalcdkeys.com`（Shopify `/products.json` 抽样 424/500 为 PC 游戏，仅 7 软件/2 订阅，已被 `stacksocial` + `driffle` 覆盖）、`textverified.com`（`/api/pub/v2/pricing` 404 需登录鉴权）、`firstmail.ltd`（`api.firstmail.ltd/v1/market/info` 返回 403 Blocked）、`k4g.com`（`/api/v1/products` 500）、`wmcentre.net`（与已跑通纯 JSON `plati_market` 重叠）；
     - **`zhanghaoya` 并发防护**：实测全量 1,500+ 商品并发补抓详情页耗时 ~66s 并触发 Cloudflare Origin `HTTP 520`，已将详情补抓上限收口为前 40 条高曝光商品以保护源站与执行稳定。
   - **代码即配置与极简运行闭环 (`settings.py` / `run.py` / `gateway/app.py`)**：
     - 全适配器由 `BaseSourceAdapter.make_offer()` 通过 `normalize_delivery_mode()` 统一归一为封闭 `delivery_mode` 枚举，分类统一走单一真源 `infer_digital_category()`；
     - 全部运行配置集中收口至根目录 `settings.py`（改代码重运行 `python run.py` 即生效，零命令行依赖），`run.py` 集成后台定时拉取与同步前台守护线程；`gateway/app.py` 的 `/go/<slug>` 支持通过 `CUSTOM_OUTBOUND_URLS`（跳转己方发卡/收款链接）与 `AFFILIATE_QUERY_PARAMS`（追加 CPS 推广参数）直接闭合外跳链路；
     - `ellaixshop.com` 在 `aiapiprice` 中存在人民币币种错标，选品时需注意甄别。

---

## 第五部分：2026-12-03 Layer 1 协议完整度与运行态加固实证补录

1. **接口完整度与直达链接实测突破**：
   - **`cn.goingbus.com`（环球巴士）**：除了 `/api/product/platforms/best/seller`（仅 5 条），`/api/product/platforms?category_id=1..5`（及 `extra_category_ids`）免鉴权返回全部 **49** 个平台 SKU，并附带 `tags`、`aliases`、`help_link`、`updated_time` 完整字段。
   - **`nf.video`（银河录像局）**：商品 `detailRoute` 字段可直接拼出独立详情落地页 `https://nf.video/product/<detailRoute>/`（实测 HTTP 200），不再全部指向根域名 `https://nf.video/`。
   - **`gamsgo.com`（GamsGo）**：代理出口节点易触发 Cloudflare 403，而**直连** `https://www.gamsgo.com/` 实测稳定 HTTP 200 返回 91 条方案（保留页面原生结算币种，不伪造汇率）。
   - **`deepinfra.com`（DeepInfra）**：`GET https://api.deepinfra.com/models/list` 免登返回 **413** 个模型完整 JSON 与多模态计费字段（`tokens` / `input_tokens` / `image_units` / `output_length` / `input_character_length` / `input_length` / `time`），已升级为正式 `DeepInfraAdapter` 适配器。
   - **`zhanghaoya.com`（账号鸭）**：2026-12-03 实测直连与代理访问 `www.zhanghaoya.com` / `zhanghaoya.com` 均返回 `HTTP 403 (cf-mitigated=challenge)`；遵循不绕过反爬验证且不自动停用/跳过原定数据源原则，保留在 `ENABLED_SOURCES` 中按轮正常请求，失败状态与连续失败次数原样写入 `logs/supply_sync.log` 与 `supply/SOURCE_INGESTION_REPORT.md` 供人工排查。
   - **`openprice.club` & `dujiao_next` & `5sim`/`grizzlysms`**：修复 `openprice` 详情页 FAQ 重复正则导致的 74 条主键覆盖碰撞与 `[:40]` 截断；`dujiao_next` 补齐 `pagination` 全量翻页；`5sim`/`grizzlysms` 补齐确定性排序与全量快照下线，消除非全量源僵尸条目堆积。
   - **`.venv` HTTP 传输栈实证（2026-12-03 交叉验证）**：实测守护进程运行的 `.venv`（Python 3.12 + OpenSSL 3.0.16）下：`httpx 0.28.1` 会被 Cloudflare 拦截 `gamsgo` 与 `bitrefill`（HTTP 403）；`requests 2.33.1`/`urllib3` 会被 Shopify 限流 `resellready` 与 `systemdigitalstudio`（HTTP 429）；而标准库 `urllib.request`（`ProxyHandler` + `HTTPCookieProcessor` + `gzip/deflate`）在 `.venv` 与 Conda 环境下对上述站点全部稳定返回 HTTP 200（`zhanghaoya` 仍真实返回 `403 cf-mitigated=challenge`）。已将 [`SupplyHttpClient`](file:///w:/project/python_project/virtual_shop/supply/http_client.py) 统一收口为纯标准库 `urllib.request` 实现。
2. **全量有价值货源并表接入实证（`37 -> 180` 启用来源）**：
   - **唯一保留在调度池外的 61 个来源（仅排除确实无用/硬性无法接入的源）**：
     - **54 个 `commodity_excluded`**：日常外卖餐饮优惠券/生活返利、三网话费油卡/淘宝京东拼多多常规返利、`civitai`（无价格免费权重）、`freemius`/`paddle`（纯软件 MoR 收银工具）、`fiverr`（散单众包）、`wise`/`payoneer`（金融工具）、常规原价大厂云与天气/星座查询接口。
     - **3 个企业 KYB 硬锁死平台**：`reloadly`、`ezpin`、`codeswholesale`（官方条款明确拒绝个人账号及免费邮箱）。
     - **4 个纯收银/寄售工具空壳**：`catfk`、`faka5188`、`kuaifaka`、`qxwjs`（无免登公开供货目录；保留内嵌分销库的 `onepvf`）。
   - **双引擎并发与良性 SPA 护栏**：所有 180 个有用来源统一收敛在「直接/代理 HTTP」与「良性 HTTP-200 页面只读无头渲染（`render_benign_spa`，全局 `_BROWSER_SEMAPHORE(2)` 并发保护，遇 WAF/验证码/登录跳转立即中止，绝不绕过）」两大底层抓取方式下。
   - **新实测打通的公开协议与页面结构（2026-12-03 实测验证）**：
     - `aisou.pro`、`123456787kelie.top`、`tehuio.com` 均原生开放 ACG-Faka `/user/api/index/data`；
     - `aixuvo.top`、`xxxyan.cc` 均原生开放 Dujiao-Next `/api/v1/public/products`；
     - `royalcdkeys.com` 原生开放 Shopify `/products.json`；
     - `api.shadeform.ai/v1/instances/types` 公开多云 GPU 实例，`hourly_price` **以美分/小时计价（需 `/100` 折算 USD）**；
     - `onlinesim.io/api/getTariffs.php?lang=en&country=1` 免密钥公开返回各国接码价格与可用库存；
     - `k4g.com` 从 `__NEXT_DATA__` (`featured_offer.price.USD.price`) 直接解析美元/欧元报价；
     - `ggsel.net` 根域返回 HTTP 401，而 **`https://ggsel.net/en/` 稳定返回 HTTP 200** 商品卡片；
     - `accsmarket.com`（`data-cost="0,139"` 欧洲小数逗号）、`dark.shopping`（`7,25 ₽`）、`tuzifaka.net`、`dealmirror.com`、`idplr.com`、`together.ai/pricing`、`salad.com/pricing`（小时列剥离 `$/mo`）、`aihubmix.com/models`、`hero-sms.com`、`smspva.com`、`textverified.com`、`instant-gaming.com`、`eshop-prices.com`、`wmcentre.net/en/`、`allkeyshop.com/blog/` 均已补齐对应静态 HTML/表格解析；
     - 对其余被 Cloudflare/PoW 拦截或需要登录/暂时断连的有用来源（如 `zhanghaoya`、`ccdawang`、`burstpro`、`ldxp`、`apsgo`、`appsumo`、`partnershare`、`contabo`、`dmit`、`racknerd`、`gamivo` 等），全部保留在 `ENABLED_SOURCES` 中持续监控并原样落盘异常日志。
3. **2026-12-03 全品类可倒卖虚拟商品全覆盖扩展（`180 -> 255` 启用来源，总注册 `260`）**：
   - **判断准绳重构**：凡具备合法变现或倒卖价值的虚拟商品/接口/模板/会员/云算力/游戏 Key/数字权益平台（包括此前因“国内大众权益/CPS/数据 API”或“需审核资质”未启用的 56 个渠道，如 `kaquanjishi`、`kaquanwang`、分区 2 权益池、分区 3 网盘知识与查重、分区 7 数据工具 API 与企业直充入口等）全部纳入 `ENABLED_SOURCES`；**仅保留 5 个非独立可倒卖基础工具/免费权重源在池外**：`freemius`/`paddle`（MoR 开发者收银基础设施）、`wise`/`payoneer`（跨境汇款收款工具）、`civitai`（公开 API 无售价免费权重）。
   - **新增 19 个跨品类高价值虚拟商品来源**：
     - 网站模板源码 & 隐私/VPN 软件：`themeforest`、`codecanyon`（`data-item-id`/`data-price` 直采）、`proton`、`adguard`、`bitwarden`、`surfshark`；
     - 一手 AI 推理 & 算力 API 基准：`groq`、`fireworks_ai`、`replicate`、`fal_ai`、`deepseek_api`；
     - 开发者云 VPS & 全球 eSIM：`linode`（`/v4/linode/types` 官方 JSON 全量）、`digitalocean`、`hetzner`、`mobimatter`、`esimdb`；
     - 正版 PC 游戏多店史低与官方特惠 JSON：`cheapshark`（`/api/1.0/deals`）、`gog`（`/v1/catalog`）、`steam_specials`（`/api/featuredcategories` 美分折美元）。
   - **稳定性修复与失败源头网址透明透出**：
     - 移除 `render_benign_spa` 中导致绿线程关闭抛出 `asyncio.exceptions.CancelledError` 的 `page.route` 拦截，改用 Chromium 原生 `--blink-settings=imagesEnabled=false` 参数并在 `finally` 严格按 `page -> context -> browser` 关闭；
     - `SupplyHttpClient._get_opener` 显式注入融合 `certifi` 的严格 `ssl.SSLContext`，修复 Windows 偶发缺中间根证书引发的 `gogetssl` 等 `ssl_error`；
     - 健康 `PARTIAL`（已抓到公开报价且无报错 `blocker_type`）不再误报 `[WARNING]` 异常；所有失败/拦截源头在 `logs/supply_sync.log`、`logs/supply_runs.jsonl`、`SOURCE_INGESTION_REPORT.md` 第三节排查总表及工作台 `/stats?status_filter=failed` 页面**强制附带可点击原站网址、失败原因与排查建议**。
4. **2026-12-03 确证无用源头减负清理（`255 -> 221` 启用，`5 -> 39` 屏蔽）**：
   - 在已注册 **260** 个适配器中，将实测确证无可用货源的 **34** 个新源与原 **5** 个基础设施/免费社区源（共 **39** 个）统一收口至 [`settings.py`](../settings.py) `EXCLUDED_SOURCES` 并在 MongoDB 下线对应历史无效条目（保留可逆），减少人工逐站排查工作量：
     - **原已排除（5 个）**：`freemius`、`paddle`、`wise`、`payoneer`、`civitai`；
     - **非虚拟商品卖场（工具/评测目录/博客/外包/网盘/开发者数据 API，10 个）**：`anderro`、`affiliate_watch`、`naifei`、`fiverr`、`ctfile`、`jisuapi`、`juhe`、`tianapi`、`rapidapi`、`aliyun_market`；
     - **纯卖家发卡收银 SaaS 工具壳（4 个）**：`catfk`、`kuaifaka`、`faka5188`、`qxwjs`；
     - **死站 / 已关停返佣 / 仅不可提现 Credits / 查重工具（4 个）**：`burstpro`（DNS 失效）、`hetzner`（推荐返佣已停）、`digitalocean`（仅返站内 Credits）、`paperyy`；
     - **海外纯企业 KYB / 欧盟 VAT 硬锁死平台（条款明文拒绝个人，3 个）**：`reloadly`、`codeswholesale`、`ezpin`；
     - **开发者 PaaS / 开源免费模型社区 / 建站工具 / CDN / 无现金返佣推理文档（13 个）**：`coze`、`liblib`、`tensorart`、`runninghub`、`dify`、`vercel`、`shopify`、`bunny_net`、`fal_ai`、`groq`、`fireworks_ai`、`replicate`、`deepseek_api`。

5. **2026-12-04 聚合优先策略扩展与协议实证（`260 -> 266` 总注册源，`221 -> 227` 启用）**：
   - **`openprice` 协议深度升级（`156 -> 11,303` 条）**：此前仅抓取 `/md/index.md`（62 品类）与 `/md/subscriptions/*.md` 顶部速览；现改为直接遍历 `sitemap-subscriptions.xml` 全量 61 个 SSR 网页表格（支持主行与隐藏子行 `tr.cx-sub` 店铺继承），直接抽取出带原卡网外链、库存、质保与店铺销量的逐店明细 + `/md/official.md` 地区底价对照。
   - **`aiguangchang` 扩展**：`/price-check/query` 从 5 词 × `limit=30` 扩充至 13 组关键词 × `limit=200`（`128 -> 255` 条）。
   - **新增 6 个经实盘核验的公开聚合雷达（[`aggregators_extra.py`](adapters/aggregators_extra.py)）**：
     - `cardnav`（`https://cardnav.xyz`，91 品类 `5,808` 条，注意序号列为 `<th scope="row">` 且带 `utm_source=cardnav` 需剥离）；
     - `quanqusou`（`https://quanqusou.com`，54 频道 `2,157` 条 `<tr id="raw_...">` 现货与直链）；
     - `aibijia`（`https://aibijia.org`，首页 `205` 条 `<a class="offer">` 实时卡片）；
     - `tokenprice`（`https://tokenprice.cc`，12 个 `/md/relay/*.md` 与 `/md/llm-gateway/models.md` 多表格共 `1,459` 条，注意单文件含多个不同表头的 Markdown 表格需分块解析）；
     - `gpuprice`（`https://gpuprice.cn`，`/prices.json` + 105 个 GPU 详情页 `<details class="offer">` 共 `1,613` 条，注意非最低价行价格跨在无 `cost` 类名的 `<span class>` 内）；
     - `esims_io`（`https://esims.io`，31 个热门目的地/大洲 Next.js `__NEXT_DATA__` `initialFilteredProducts.products` 聚合 `464` 条跨供应商 eSIM 报价）。
   - **HTML 解析踩坑记录**：运行环境无 `lxml`，全页传给 stdlib `html.parser` 会被部分无值属性标签（如 `<span class>`）提前截断 `<tr>` 解析；针对 SSR 大表必须先按正则分段提取 `<tr...>...</tr>` / `<details...>... </details>` 再逐块交给 `parse_html_soup`。
6. **2026-12-04 全量实跑终审收口（`266 -> 73` 启用 / `193` 屏蔽）**：
   - 基于全开 `266` 源实跑快照与“**三层模糊语义等价查重 + 100% 确定才过滤 + 剔除无竞争力单一品牌官网原价页 + 排除 AI API 中转站/Token 推理赛道**”准则，将 [`settings.py`](../settings.py) 最终收口为 **`73` 个启用源**，并彻底清空 `supply_offers`/`supply_sources`/`supply_runs`/`supply_events` 历史快照与 `logs/supply_sync.log`/`logs/supply_runs.jsonl` 准备全新重跑：
     - **非商品 / 假价格噪音 / 开发者按次接口 / 博客 / 残片（`31` 个）**：`affiliate_watch`、`digistore24`、`epidemic`、`mbd`、`qianxiquan`、`juhe`/`jisuapi`、`naifei` 等；
     - **国内餐饮红海 / 淘客外卖拉新 / 知识课程 / 云手机远控 / 需登传统数卡池（`38` 个）**：`kaquanjishi`、`kaquanwang`、`alimama`/`jd_union`/`pdd_jinbao`/`jutuike`/`yzcps`、`bfsup`/`lcsup`/`wanmahui` 等；
     - **纯欧美区游戏店与游戏打赏（`12` 个）**：`allkeyshop`、`cheapshark`、`eshop_prices`、`gog`、`steam_specials`、`instant_gaming`、`humble`、`gmg`、`fanatical`、`isthereanydeal`、`eldorado`、`z2u`；
     - **纯企业 KYB/VAT 硬墙 + 证书损坏/5xx 死站 + 无公开目录联盟后台（`23` 个）**：`codeswholesale`/`ezpin`/`reloadly`/`fulu`、`feedov`/`ofcard`/`laohugua`、`awin`/`cj`/`clickbank`/`impact` 等；
     - **实测 85%~100% 几乎完全是别人已有站的重复（`23` 个）**：`aibijia`（92.2% 重合）、`shadeform`（95.1% GPU 被 `gpuprice` 覆盖）、`tehuio`/`ai_iq6`/`ai302`/`aixuvo`/`aisou_pro`/`catcard`/`salad`/`runpod`/`vast_ai`/`dalooai`/`onlyai`/`zhanghao66`/`xxxyan`/`airalo`/`cccrad`/`aliyun_bailian`，及聚合池已收录其报价的 `ldxp`/`ccdawang`/`burstpro`/`closeai`/`tencent_cloud`；
     - **无竞争力单一品牌官网透明原价页 & 国内透明正版零售（`57` 个）**：`webflow`/`envato`/`suno`/`runwayml`/`elevenlabs`/`vultr`/`linode`/`digitalocean`/`hetzner`/`aliyun`/`baidu_cloud`/`lizhi`/`mairuan`/`adobe`/`canva`/`apsgo` 等；
     - **用户明确排除的 AI API 中转站与按 Token 计价模型推理接口（`9` 个）**：`tokenprice`、`openrouter`、`happyapi`、`aihubmix`、`api2d`、`dmxapi`、`deepinfra`、`together_ai`、`siliconflow`（注：`aiapiprice` 主体为 AI 订阅与卡网比价故保留，其附带 `ai_api` 条目在工作台按分类筛除即可）。
7. **2026-12-04 免盾零出数核心源专用协议恢复（[`recovered_sources.py`](adapters/recovered_sources.py)，`73` 启用源有效出数 `43 -> 51`，总在库 `+839` 至 `37,655` 条）**：
   - 在严守合法合规、绝不绕过任何 Cloudflare 403 / WAF / 人机验证（保留 `16` 个遇盾源等待官方 API Key）的前提下，针对 HTTP 200 可达的高价值零出数源编写了 `8` 个专用适配器（批次 `d07441f04af7` 全部实盘入库）：
     - `geopriced`（`ok`，**`208`** 条）：抓取 `/cheapest/<slug>` 页面反转义 Next.js RSC JSON 节点（`countryCode` / `localPrice` / `priceUsd` / `savingsPercentVsUs`），按低价区取前 8 个国家比价基准；
     - `funpay`（`partial`，**`212`** 条）：从 `/en/` 发现 AI/SaaS/流媒体/礼品卡高价值类目页并分块解析 `<a class="tc-item">` + `tc-price[data-s]` 实时挂单；
     - `mobimatter`（`ok`，**`171`** 条）：抓取 `12` 个热门国家/地区 SSR `/travel-esim/<slug>` 卡片并限定卡片尾窗 1400 字符找价，防止 CTA 锚点跨卡片吞并；
     - `g2g`（`partial`，**`105`** 条）：实证确认直连免密公开接口 `GET https://sls.g2g.com/offer/search?seo_term=...&country=US&currency=USD`（覆 AI 账号/Cursor/Adobe/Windows/苹果卡等 `23` 个高频词）；
     - `esimdb`（`partial`，**`86`** 条）：解析 `22` 个热门目的地 `__NUXT_DATA__`；**关键踩坑**：Nuxt 3 扁平数组严格使用单层解引用 `hop1()`，严禁对原始数值递归二次索引（如 `period: 7` 若误做二次解引用会变成 `nx[7] == '🇯🇵'` 导致天数错乱），同时建立 24 位 ObjectId `provider_map` 还原 310+ 供应商名称；
     - `turgame`（`ok`，**`24`** 条）：跨区礼品卡源经 Varnish/代理出口可能交替返回 `1,97 USD` 与 `100,00 TL`/`₺` 两种币别页面，`TurgameAdapter` 对非区间组合单品页补充了本地 `TRY`/`TL`/`₺` 欧洲小数逗号解析兜底；
     - `seagm`（`ok`，**`24`** 条）& `eneba`（`ok`，**`9`** 条）：钻取详情页 `Product` JSON-LD `AggregateOffer` 读取最低卖家挂单价（随代理出口可能呈 `CNY` / `KRW` 本地结算币种）；
   - **未恢复源实证收口**：`coinsbee`、`offgamers`、`whop` 为纯前端 CSR SPA 暂无免登 SSR/公开接口（保持 `no_public_catalog`）；`partnershare`、`apsdai` 待用户填入后台 Cookie/Token；`16` 个 `challenge_blocked` 与 `g2a`（超时）保持真实状态落盘监控。
8. **2026-12-04 全量 73 源保持拉取 + 下游 6 类自动化/货源对接精准标注筛选（[`fulfillment.py`](fulfillment.py) + 工作台 `/automation` & `/`）**：
   - 遵循「上游保持全量拉取、`AGENTS.md` 单向正交边界、下游按可自动化/可对接能力精准过滤」原则：[`settings.py`](../settings.py) 恢复全量 **73 个启用源** / **193 个排除源**，MongoDB 全量恢复为 **`38,458` 条**有效商品（`51 / 73` 源活跃出货、`products = 0`）。
   - **实盘验证的全量 6 类自动化/对接分布（[`classify_offer_automation`](fulfillment.py) SSOT，与工作台 MongoDB 筛选严格 1:1 对齐）**：
     - **全部可自动化 / 可对接（`28,668` 条，占比 `74.5%`）**：
       1. **`faka_dock` 发卡一键货源对接 / 共享店铺（`21,139` 条）**：链动小铺 `wzyp.cn`/`ldxp.cn`（`13,917`）、`16688.store`/`16688.com.cn`（`5,596`）、云猫寄售 `catfk.com`（`1,414`）、ACG-Faka 异次元 `kelie_faka`（`197`）、Dujiao-Next 独角 `qifeng_ai`（`15`）；
       2. **`api_auto` 全自动采购 API（`5,742` 条）**：含工作台已接通实盘询价与 `dry_run` 的 6 路（`fivesim` 2500 / `grizzlysms` 2000 / `onlinesim` 120 / `smspva` 69 / `gogetssl` 56 / `proxy_seller` 5）以及支持 API 提取的 `porkbun`（900）、`turgame`（24）、`darkstore`（12+）、`firstmail`（3）、`textverified`（3）、`juicysms`（1）与遇盾待配 Key 的 `zhanghaoya`/`herosms`/`sms_man`；
       3. **`cps_redirect` 一次配码 CPS 直跳（`1,359` 条）**：扩展工作台 `/automation` 至 **18 个**全站统一配码源（`nf_video`、`goingbus`、`bandwagonhost`、`stacksocial`、`dealmirror`、`codecanyon`、`themeforest`、`decodo`、`eneba`、`plati_market`、`wmcentre`、`ggsel`、`mobimatter`、`driffle`、`k4g`、`g2g`、`accsmarket`、`webshare`；注 `porkbun` 已停用开放联盟改为 API/大使制，而 `mobimatter` 兼具 10% CPS 与 Partner REST API）；
       4. **`buyout_plr` 一次买断自动发卡（`428` 条）**：`resellready`（213）、`systemdigitalstudio`（200）、`idplr`（11）、`plr_me`（4）；
     - **非自动化 / 纯参照（`9,790` 条，占比 `25.5%`）**：`manual_only` 需人工去上游下单小店（`6,605` 条）+ `radar_ref` 纯价格参照（`3,185` 条）。
   - **工作台联动落地**：`/` 原始报价池支持下拉按全部 6 类自动化/可对接模式筛选并带彩色角标；`/automation` 同屏集中展示 **18 个一次配码 CPS**、**6 个全自动采购 API** 与 **发卡生态一键对接平台现货看板**，推广码保存至 `config.local.json` 后前台 `/go/{slug}` 实时热生效。
9. **2026-12-04 真实底层平台（`origin_platform` + `origin_domain`）SSOT 入库前归一化落地（[`origin.py`](origin.py) + [`schema.py`](schema.py) + [`base.py`](base.py) + [`store.py`](store.py)）**：
   - 将“抓取入口（`source_id`）”、“底层平台系统（`origin_platform`，11 个受控枚举）”与“真实卖家主域名（`origin_domain`）”彻底解耦并建双索引；对聚合内链（如 `aiguangchang.cn/site/20`、`aiapiprice.com/api-transit/...`、`esims.io`）严格将 `origin_domain` 置空不伪造，同时防止对 `driffle`（`specs.platform=Steam`）、`jzai1688.com` / `catcard.uk` 等误判。
   - **38,054 条实盘历史数据全量审计结论**：`host vs specs` 冲突 `0` 条、`unknown` 非空域名 `0` 条、Python vs MongoDB 7 种自动化查询模式 `0` 差异；成功挽回此前漏掉的 **`dujiao` 独角数卡（15 -> 377，含 AI广场 146 + 卡网聚合 216）** 与 **`acg_faka` 异次元发卡（197 -> 324，含聚合池 127）**，并单独识别 `kmdian`（62）；工作台 `/` 与 `/automation` 已消除 URL 正则重复，改为直接按 `origin_platform` 索引查询筛选。
   - 已清空历史 `supply_offers`（39,243）、`supply_sources`（73）、`supply_runs`（5）、`supply_events`（1,026）并重建全套索引（含 `(origin_platform, active)` 与 `(origin_domain, active)`），保持 `products` 与 `config.local.json` 零影响，待用户重启 `run_sync.py` 即可全量带新字段入库。
10. **2026-12-07 高凝聚/低耦合补全核心 AI 源头与对接雷达（`266 -> 269` 注册源，`33 -> 37` 启用 / `40` 暂缓 / `192` 屏蔽）**：
    - **新增/升级 4 个经实盘逐一核验的稳定高增量来源**：
      - `aiprice_club`（`https://aiprice.club/api/shop-products.json`，单次 JSON 拉取 1,800+ 在线店铺、实盘入库 **73,684** 条全量商品，补齐 `openprice` 61 个标准页之外的非标 CDK/反重力/接码/杂货）；
      - `nine_aipay`（`https://9aipay.com/api/storefront`，直出 16688/链动小铺/云猫寄售实盘 **2,743** 条 AI 批发报价，含供货价、售价、商户对接 ID 与完整质保条款）；
      - `yitai_ai`（`https://google7676.top`，直接复用 `AcgFakaAdapter`，对应 `antigravityup.top` 一手货源站，实盘 **14** 条）；
      - `z2u`（从 `EXCLUDED_SOURCES` 恢复并重构 `_parse_z2u_offers`，直采 ChatGPT / Gemini / Claude / Cursor / Perplexity / Grok / Midjourney / OpenAI / Copilot 10 大 AI 账号品类，原生支持支付宝结算，实盘 **235** 条）。
    - **链动小铺 (`ldxp`) 一手对接码补齐**：`config.local.json -> extra_agent_keys` 增配 `ym1000`（AI源头批发）、`0000001`（AI小店）、`n9k3wzqz`（gemini成品批发）、`12580`（低价反重力）、`mouli`（牟利ai），与原有 `easyeverything` 共 6 路重点供货商直拉入库。
    - **实测淘汰未接入候选（遵守高内聚低耦合、不引入脆弱采集）**：`jingxialai`（`www.jingxialai.com/aishops` 需 200+ 次分页请求且服务器强限单页 150 条，实测 6 并发抓至 43/160 家即触发 nginx HTTP 403 双 IP 封禁，且 82% 店铺已被 `aiprice_club` 单接口覆盖）、`shuita.xyz`（触发 Cloudflare Turnstile 403）、`cardnav.online`（索引数据停留在 `2026-11-15` 已停更）、`boaile.com`（外链 `/go/*` 被 CF 403 拦截且与 `aiprice_club` 75% 重合）、`shuka.cc/shop/001`（实为 `AI小店` 自建 USDT 镜像单店，货源已在 `ldxp:0000001` 覆盖）。另备注 `faka5188`（`faka.com.cn`）现已更名为 `万小铺Mall`（`mall.faka.com.cn`），仍属寄售系统故维持排除。
11. **2026-12-07 16688 卡网（`faka_16688`）实证对接与统一货源对接底座升级**：
    - **免鉴权公开 `/shopApi/*` 实证（零挑战 / 零登录）**：[`supply/faka_16688_shops.py`](faka_16688_shops.py) 验证 `POST /shopApi/shop/detail`（`{"shop_no": "<slug_or_alias>"}` 返回官方主 `shop_no`、`shop_alias`、公告 `announcement`、`params.custom_navs`、保证金与销量文本；打烊/关店返回 `code=0` 如 `该商户已关闭交易`/`店铺已打烊`/`暂时休息一段时间` 归类 `closed`）、`POST /shopApi/goods/detail`（可反查无 `/shop/` 链接商品所属 `shop_no` + `shop_alias`）、`POST /shopApi/goods/list` 与 `POST /shopApi/goodsCategory/list`（返回实时库存 `stock_available_quantity` 与店铺分类，实盘单店拉取 `2,127` / `1,259` / `528` 条畅通）。
    - **商户后台 `/merchantApi/*` 实证边界**：[`supply/faka_16688.py`](faka_16688.py) 验证需 `Merchant-Token`（`localStorage['merchant-token']`）+ `device-key` + `visitor-key` + `Cookie`。核心特性与链动小铺的差异如下：
      1. **空关键词仅返 36 条精选 & `goods_no` 前缀 `'G'` 全量通配不变量**：`/merchantApi/Auth/merchantInfo` 返回 `source_center_open: 0` 时，`POST /merchantApi/SourceGoods/list` 传 `keywords=""` 只返回 **36 条**（约 14 家商家）精选展示货源；经对 **79** 个数字、英文字母与常用中文单字交叉实测验证，因 `SourceGoods/list` 同时按 `goods_no` 匹配且所有 16688 商品编码均以 `G` 开头，**单字 `'G'` 配合 `page_size=200` 仅需 `17` 页即可 100% 召回全平台全部 `3,241` 条可检索货源**（合计 `702` 家 = `638` 家已开放 + `64` 家 `该货源商暂未开放` 残留商家），其余 79 个单字额外新增可用商家为 **`0`**。
      2. **`merchant_no` 与 `dock_code` 分离与格式铁律**：供货商 `M...` 编号不等同于对接码，`SourceMerchant/detail` 不直接返还 `dock_code`，且自定义 `shop_alias` 也未必是有效对接码，必须经过 `POST /merchantApi/Supply/resolveDockCode` 严格验真；实测官方硬规则为 **仅允许大写字母、数字与连字符，4～32 位**（`^[A-Za-z0-9-]{4,32}$`，服务端统一转大写返回），非法格式（如 `TON_`）或业务报错均统一返回 `code=0`（不可将所有 `code=0` 误判为登录态失效，仅以 `code=401` 或鉴权文案判定失效）。
      3. **免加代理先拉货 + `applyAgent`/`supplyList` 实证结论**：`POST /merchantApi/SourceGoods/list` 对 `new_agent_audit=0/1` 均在成为代理前直接返回商品列表与 `agent_price`，但响应体不含库存字段；拉取时自动联查公开 `/shopApi/goods/list` 补齐 `stock_count` 与真实分类（未联查到库存时不猜有货，`in_stock=None`）。经实盘全量对照验证（对 **`680`** 家供货商全部调用 `SourceMerchant/applyAgent` 绑定代理，`676` 新申请 + `4` 原有关联、`0` 失败），**成为代理并不会解锁额外“隐藏货源商品”**（关联前 `3,070` 条 / `638` 店有货 → 关联后 `3,071` 条 / `638` 店有货，非广场 `41` 家仍为 `0` 货源商品，且用户个人商铺 `/merchantApi/Goods/list` 保持 1 件零变动），但通过关联后读取 `/merchantApi/SourceMerchant/supplyList`（嵌套 `merchant.merchant_no` + `supply.dock_code`），成功将原先缺对接码的 **`372`** 家广场商家 100% 升级补齐官方 **`dock_code`**（`680/680` 全员含真实对接码）。
      4. **官方 Open API（`/openApi/*`）41 接口实测边界与当前停运实证（2026-12-07 实测）**：文档标明覆盖卖家商品（`create`/`changeStatus`/`delete`，无 `update` 改价）、卡密库存、订单发货/退款与买方采购查单/投诉（**不含买方下单 `purchase/create`、不含 Webhook 推送与 IM 发消息接口**）；但 2026-12-07 实调 `/openApi/merchant/balance`、`goods/list`、`goodsCategory/list`、`sourceCategory/tree` 全部返回 `HTTP 200, code=0, msg="系统长时间因爬虫、AI自动化操作OpenApi超负载，已影响平台稳定性，短时间OpenAPI不再恢复"`，故卖家商品建品/改价/急停下架/自动补码/代理开关统一通过 [`channels/`](../channels) 走 `/merchantApi/*` 实盘闭环跑通。
    - **多平台统一标准底座与实盘迁移**：[`supply/store.py`](store.py) 将原 `supply_ldxp_merchants` / `supply_ldxp_shops` 升级为标准化统一集合 `supply_dock_merchants` / `supply_dock_shops`（按 `(platform, agent_key)` 与 `(platform, shop_slug_key)` 建复合唯一索引），完成线上存量 `1,487` 家链动商家与 `2,054` 家店铺 100% 校验无损迁移；[`prompts/dock_extract_agent_key.md`](../prompts/dock_extract_agent_key.md) 与 [`supply/dock_common.py`](dock_common.py) 实现官网名、宽泛历史店名、自定义导航按钮、公告四源联合大模型提码。
    - **实盘 `run_16688.py --mode shops` + `--mode pull --auto-apply-agent` 闭环结果**：全量 16 种子深挖发现 **`703`** 家广场货源商；全网店铺汇总归集 **`966`** 家唯一 16688 店铺（已 100% 同步 `966/966`，`active=929`、`closed=33`、`not_found=4`、`0` 失败，`683` 家含公开/回收对接码）；共 **`680`** 家有效供货商全量完成代理绑定与商品拉取（`638` 家有直供货源商品，`0` 失败，`680/680` 全员含真实官方对接码），入库 **`3,071`** 条可对接货源商品（其中 **`2,517`** 条经公开库存接口确认有货，`card=2,033` / `manual=965` / `resource=73`）。

---

## 第六部分：2026-12-07 当前 76 监控源 API 下单母站 / 站内代理对接 / 佣金推广（CPS）全量实证档案

> **审计范围**：对 [`settings.py`](../settings.py) 当前 `ENABLED_SOURCES` 全部 **76 个启用监控源** 与底层发卡生态逐站实时探活、官方文档核对及开源协议源码验证（并附 `PAUSED_SOURCES` 中已验证的全自动 API 索引）。严格区分「外部程序纯 API 买方下单+查单」「平台/网站内代理对接」「推广佣金链接（CPS）」与「伪买方 API」。

### 6.1 支持外部程序纯 API 下单 + 查单的源头母站清单（已跨站去重）

> **去重与过滤铁律**：
> 1. **剔除加价派生分站**：经实测比对图床 CDN、商品编码、支付通道 ID 与详情 SKU 报价，`onlyai.pro`（均价 +3%）、`dalooai.com`（均价 +10%）为好存系派生态，统一收敛至低价首选母站 **`https://ai1hc.com`**（以 `https://www.zhanghao66.com` 作独有 SKU 补充）；`dlswang.top` 与 `ellaixshop.com` 29/29 项完全重叠且支付通道 ID 4/5/7/8/14 一致（`ellaixshop` 14 项更低、0 项更贵），剔除 `dlswang.top` 只留母站 **`https://ellaixshop.com`**。
> 2. **剔除不可外部 API 下单站**：排除仅支持站内对接的 `ldxp`（链动小铺）/ `catfk`（云猫）、未挂载 `/api/v1/upstream/` 路由的 `https://llid.me`（404）、当前 HTTP 520 宕机的 `https://123456787kelie.top`、以及多数商品 `delivery_way=1` 属人工发货的 `https://ycloudshop.com`。

#### A. 国内大盘聚合开放平台与收款/分销承接底座（1 个 · 2026-12-07 实测纠偏）

| 平台名称 | 官方与接入全链接 | 主营货盘与规模 | 下单 / 查单接口与门槛 |
| :--- | :--- | :--- | :--- |
| **16688 卡网（鲸软官方）** | 官网：https://www.16688.com.cn （镜像：https://www.16688.store ）<br>商家注册：https://www.16688.com.cn/merchant/register<br>商家登录：https://www.16688.com.cn/merchant/login<br>开店指引：https://haofutech.feishu.cn/docx/ESdldD1FXouYQlxdcZycXxx2nOf | AI 订阅、账号、CDK、卡密全品类（库内 23,758 条） | 2026-12-07 商家后台与真实调用实测：0 元个人实名即可开店；官方 `/openApi/*` 当前全站停运（返回`短时间OpenAPI不再恢复`），且文档本身无买方下单 `purchase/create`、无改价/Webhook/IM；作为卖货收款与 B2B2C 代理分销承接端时，平台聚合支付宝 H5 默认可用（服务费 2.8% 可设买家承担、支付后 24h 解冻、满 ¥10 整数提现、个人支付宝/银行卡提现 0 手续费），首期按 [`BLUEPRINT.md`](../BLUEPRINT.md) 第八节第 6 条走「自生成兑换码」方案，并通过 [`channels/`](../channels) 走 `/merchantApi/*` 实现建品/改价/急停下架/自动补码/代理开关全自动运维。 |

#### B. 海外 / 跨境标准 REST 采购 API 源头（4 个，无派生关系）

| 平台名称 | 官方与文档全链接 | 主营货盘 | 下单 / 查单接口与接入方式 |
| :--- | :--- | :--- | :--- |
| **Bitrefill** | 官网：https://www.bitrefill.com<br>API 文档：https://docs.bitrefill.com/docs/api-overview | 全球 170+ 国礼品卡、充值卡、eSIM | 个人自助开 **Personal API**（Account → Developers 拿 Bearer Key）。`POST https://api.bitrefill.com/v2/invoices`（`payment_method: "balance"`, `auto_pay: true`）秒扣余额 → `GET /v2/orders/{orderId}` 拿兑换码（支持 USDT 充余额）。 |
| **DarkStore** | 官网：https://darkstore.bz （原 `https://dark.shopping`）<br>官方 SDK：https://github.com/keystore-api/keystore-client-php | 俄区低价批量社媒号、邮箱、数字商品 | 注册后在个人后台提交 API 用途申请拿 `key`（限频 2 req/s）。支持 `userBalance` 查余额、`orderCreate` 下单、`orderStatus` 查单、`orderDownload` 拉卡密。 |
| **FirstMail** | 官网：https://firstmail.ltd<br>API 面板：https://firstmail.ltd/panel/api | 极低价批量 IMAP/OAuth 邮箱 | 个人注册充余额即开 **Market API**（程序自动买号）+ **IMAP API**（程序收件取码）。 |
| **账号鸭 (ZhangHaoYa)** | 官网：https://www.zhanghaoya.com | 批量 Outlook/Hotmail/Gmail/EDU 邮箱与社媒号 | 仅限站内 API 提取专供商品；[`fulfillment.py`](fulfillment.py) 已接入 `GET /store/ga/balance` 与 `GET /store/ga/account?type=<id>&quantity=<n>&key=`（偶发 CF 盾）。 |

#### C. ACG-Faka 独立母站 / 垂直源头（去重后 8 个主源头 + 1 个补品备选）

> **统一协议**（开源仓库 https://github.com/lizhipay/acg-faka，**`2026-12-30` 线上实测补齐真实契约**）：目标站注册后在后台「开放平台」配置出口 IP 白名单、用绑定邮箱验证码启用 API 并拿 `app_id` / `app_key`（普通会员即可免费开启，全套 12 个 `/shared/*` 接口免 Cookie/CSRF/验证码）；签名严格遵循 PHP `ksort` → 仅删 `""` 保留 `0` → `http_build_query` → 拼 `&key=密钥` → `urldecode` → 小写 MD5（绝不发送 `app_key`）；源码 `dockedCommodity()` 硬门控 `api_status === 1`（充钱前必先调 `POST /shared/commodity/items` 验证目标 SKU 在 `data[].children[]` 内）。
> **实测高危避坑清单（6 条）**：① 公开详情接口入参为 `?commodityId=<id>`（非 `id`），隐藏库存真实数字在 `stock_raw`；② **分站批发表倒挂陷阱**：实测 `xiaotiaowaai.com/item/629` 单买 `num=1~4` 为 `¥14.29/张`，一旦单笔 `num>=5` 立即触发继承自母站的旧批发表暴涨至 `¥15.79/张`（`50` 张 `¥15.59`、`500` 张 `¥15.29`），**程序采购必须恒定单笔 `num=1`**；③ `POST /shared/commodity/trade` 必传 `device=0`、`card_id=0`、绝不传 `reservation_confirm=1`（防无货被扣成预订单），且 `request_no` 严限 `<=19` 字符（推荐确定性 18 位纯数字）；④ **订单号大小写差异**：`trade` 返回驼峰 `data.tradeNo`、`query` 入参传驼峰 `tradeNo`，而 `queryByRequest` 入参传下划线 `request_no` 且返回下划线 `data.trade_no`（仅 `found=true && status=1 && delivery_status=1` 才代表已出卡）；⑤ **连续 7 天无 `code=200` 成功调用自动关闭 API**：必须配每日一次 `POST /shared/authentication/connect` 心跳（同时返回真实 `balance`，硬币不可用于 API 余额付款）；⑥ 连续分块请求偶发读超时，客户端建议显式携带 `Connection: close`。
> **好存系 `item/629`（`code=31DFD993A23E8DDB`）实测补录**：同系 26+ 分站共享同一 `/shared/*` 协议与库存池，当前低价首选分站为 **小跳蛙AI**（https://xiaotiaowaai.com/item/629 ，普客 `¥14.29` / 优选代理 `¥13.90` / 钻石合伙人 `¥13.50`，7 条在线充值通道正常；次低 `502ai.vip` / `abogain.de5.net` `¥14.30`；接口透出母站底价档位 `AI代理 ¥14.00` / `AI合伙人 ¥13.00`）；其下游核销站 https://antigravity.88888888ai.com/ 实测为无广告/无引流联系方式的纯净工具站，开放 5 个无验证码纯 JSON 接口（`GET /api/site`、`POST /api/card`、`/api/submit`[支持短链与渠道二账密+Base32 2FA]、`/api/cancel`、`/api/swap`）。

| 站点名称 | 直达链接 | 品类与去重核验说明 | 实测接口状态 |
| :--- | :--- | :--- | :--- |
| **AI1HC（好存系集群首选母站）** | https://ai1hc.com | **好存系集群最低价首选**：29 品，实锤 100% `api_status=1`，在 19/29 共同商品上比 `zhanghao66.com` 低 3%~12%（已剔除派生站 `onlyai.pro`、`dalooai.com`） | ✅ Shared API 在线 · 实锤全开对接 |
| **张号66（同集群补品备选）** | https://www.zhanghao66.com | 与 `ai1hc.com` 同库同库存（36 品），仅用于补拿多出的 6~7 个独有 SKU 及 `ID=51`（低 ¥1）等少数更低品 | ✅ Shared API 在线 · 实锤全开对接 |
| **以太 AI** | https://google7676.top | Google / Gemini / Antigravity 过验证垂直源头（14 品） | ✅ Shared API 在线（需拿 Key 调 `items` 验开放 SKU） |
| **TCC99 账号批发** | https://tcc99.top | 谷歌 / Gmail 老号垂直批采大户（221 品） | ✅ Shared API 在线（需拿 Key 验开放 SKU） |
| **蔚莱云发卡** | https://web3chirou.com | 出海号 / KYC / Gemini 多品类大站（298 品） | ✅ Shared API 在线（二开鉴权，需拿 Key 验） |
| **Aisou 智充** | https://aisou.pro | Grok / X / Cursor / AI 独立站（64 品，纯 USDT 站） | ✅ Shared API 在线（需拿 Key 验开放 SKU） |
| **特惠 AI** | https://tehuio.com | 虚拟卡 BIN / Codex / Gemini 源头（17 品） | ✅ Shared API 在线（需拿 Key 验开放 SKU） |
| **EllaiX 小铺（母站）** | https://ellaixshop.com | 2 站主从集群母站（40 品，原站多美元口径；已剔除派生站 `dlswang.top`） | ✅ Shared API 在线（需拿 Key 验开放 SKU） |
| **YH-MO 反重力铺** | https://yh-mo.xyz | Antigravity 资格白号垂直小站（8 品） | ✅ Shared API 在线（需拿 Key 验开放 SKU） |

#### D. Dujiao-Next 独立一手源头站（14 个可用独立站，实测无克隆重站）

> **统一协议**（开源仓库 https://github.com/dujiao-next/dujiao-next · 文档 https://github.com/dujiao-next/document）：注册后在个人中心「API 集成」申请 `API Key` / `API Secret` 并预充余额；`POST /api/v1/upstream/orders`（HMAC-SHA256 签名）扣余额下单 + `GET /api/v1/upstream/orders/:id` 查单。全部 14 站均已实测 `POST /api/v1/upstream/ping` 返回 `401 missing_auth_headers`（路由已挂载）且开放注册（`registration_enabled=True`）。

| 梯队 | 站点名称 | 直达链接 | 规模与主营 | 钱包在线充值通道 |
| :---: | :--- | :--- | :--- | :--- |
| **第一梯队** | **买号 AI** | https://maihao.ai | 6,859 品（社媒/LinkedIn/Steam/邮箱） | ✅ **7 路在线充值通道**（自助最顺畅） |
| **第一梯队** | **大力 AI 卡网** | https://card.dali2897.com | 51 品全自动发卡（AI/工具） | ✅ **2 路在线充值通道** |
| **第一梯队** | **VipAGII** | https://gpt.vipagii.com | 25 品（GPT Plus/Go/Codex） | ✅ **5 路在线充值通道** |
| **第一梯队** | **CDS Tools** | https://cdstools.shop | 15 品（Claude Pro/Gemini） | ✅ **5 路在线充值通道** |
| **第一梯队** | **HH681 AI** | https://hh681ai.vip | 3 品（ChatGPT Plus/Pro） | ✅ **3 路在线充值通道** |
| **第二梯队** | **GoodyHop** | https://goodyhop.com | 424 品（Gemini/Grok/多品类） | ⚠️ 暂未配在线充值（需联系站长加余额） |
| **第二梯队** | **星号铺** | https://xinghaopu.com | 169 品（微软双令牌邮箱源头） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **云际小铺** | https://aixuvo.top | 160 品（X/GPT/Discord，兼 **20% CPS**） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **乄杂货小店** | https://xxxyan.cc | 24 品（Google Voice / 一年以上美区 Gmail） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **奇风 AI** | https://shop.qifeng-ai.com | 14 品（Claude KYC 门户/Persona，兼 **3% CPS**） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **拉拉酷脑子 AI** | https://zh.lalakunaozi.fun | 14 品（GPT Plus/Pro 5x） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **PayForGPT** | https://payforgpt.com | 13 品（Claude Pro/Max 实卡成品号，兼 **10% CPS**） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **IQ6 AI** | https://ai.iq6.cn | 10 品（GPT Go/Plus/Pro 低价区官充，纯 USDT） | ⚠️ 暂未配在线充值 |
| **第二梯队** | **CC 卡网** | https://cccrad.uk | 7 品（GPT Go/Plus 24h 官充 CDK） | ⚠️ 暂未配在线充值 |

*附注受限项*：`https://linshou.me` 虽挂载路由但显式关闭钱包支付与充值（`wallet_payment_enabled=False`）；`https://llid.me` 返回 404 不支持。

#### E. 已暂停监控（`PAUSED_SOURCES`）但具备全自动采购 API 的 12 个源索引

| 赛道 | 站点与直达链接 |
| :--- | :--- |
| **短信接码 API（8 个）** | `fivesim` (https://5sim.net) · `grizzlysms` (https://grizzlysms.com) · `onlinesim` (https://onlinesim.io) · `smspva` (https://smspva.com) · `herosms` (https://hero-sms.com) · `textverified` (https://www.textverified.com) · `juicysms` (https://juicysms.com) · `sms_man` (https://sms-man.com) |
| **SSL / 代理 / 域名 / eSIM（4 个）** | `gogetssl` (https://www.gogetssl.com) · `proxy_seller` (https://proxy-seller.com) · `porkbun` (https://porkbun.com) · `mobimatter` (https://mobimatter.com) |

---

### 6.2 支持网站/平台内一键代理对接的生态清单

| 平台 / 生态 | 官网与入口链接 | 库内规模 | 站内自动对接机制与已知源头线索 |
| :--- | :--- | :---: | :--- |
| **链动小铺 (`ldxp`)** | https://wzyp.cn<br>https://pay.ldxp.cn<br>https://www.ldxp.cn | 93,873 条 | **无公开外部采购 OpenAPI**；仅限在自开链动店铺后台通过货源广场或对接码一键铺货，买家在自有链动店付款后自动扣款发货。已沉淀一线底端对接码：`mouli`（牟利ai）、`j36cecfg`（天才程序员）、`guai`（怪兽源头小铺）、`ym1000`、`0000001`、`n9k3wzqz`、`12580`、`easyeverything`。 |
| **16688 卡网 (`faka_16688`)** | https://www.16688.com.cn<br>https://www.16688.store | 23,758 条 | **双模式通吃**：既可在 16688 后台货源广场一键铺货/代理密价对接；官方 `/openApi/*` 当前停运（返回`短时间OpenAPI不再恢复`），作卖货与代理分销承接端时，按 [`BLUEPRINT.md`](../BLUEPRINT.md) 第八节第 6 条走自生成兑换码闭环，并由 [`channels/`](../channels) 走 `/merchantApi/*` 负责建品、改价、急停下架、自动补码与代理开关。 |
| **云猫寄售 (`catfk`)** | https://catfk.com | 4,700 条 | **无公开外部采购 OpenAPI**（`doc.catfk.com` 无解析、`/open` 404），仅限云猫商户后台体系内发卡对接。 |
| **ACG-Faka 共享店铺体系** | 见 6.1 C 节 8 个母站（https://ai1hc.com 等） | 2,388 条 | 自建 ACG-Faka 站点后台填入上游域名与 `app_id`/`app_key` 即可实现无感知自动进货、库存同步与发卡。 |
| **Dujiao-Next 上下游连接** | 见 6.1 D 节 14 个独立站（https://maihao.ai 等） | 3,645 条 | 自建 Dujiao-Next 后台「集成管理 → 连接管理」选择 `Dujiao OpenAPI` 即可同步分类/SKU 并自动扣余额发货。 |

*附注非自动代理项*：`https://catcard.uk`（猫咔 AI）仅提供 ¥188 付费人工开通私域代理拿货价，无自动对接协议；`https://www.kmdian.com`（卡密小店）无代理分销对接功能。

---

### 6.3 支持推广佣金链接（CPS / Affiliate）的源头网站清单（共 21 个）

| 类别 | 站点名称 | 官网与联盟/教程直达链接 | 推广参数 / 结算比例与提现门槛 |
| :--- | :--- | :--- | :--- |
| **一手发卡站原生 CPS** | **云际小铺 (`aixuvo`)** | https://aixuvo.top | Dujiao-Next 原生 Affiliate：**20%** 佣金（实测 `affiliate.enabled=True`） |
| **一手发卡站原生 CPS** | **PayForGPT** | https://payforgpt.com | Dujiao-Next 原生 Affiliate：**10%** 佣金 |
| **一手发卡站原生 CPS** | **奇风 AI** | https://shop.qifeng-ai.com | Dujiao-Next 原生 Affiliate：**3%** 佣金 |
| **一手发卡站原生 CPS** | **兔子发卡** | 官网：https://tuzifaka.net<br>代理教程：https://tuzifaka.net/agent-tutorial/ | 0 押金免费注册，动态佣金（约 **¥15~50/单**），满 ¥300 且累计 5 位不同客户成交可提 **USDT TRC20** |
| **AI/流媒体合租联盟** | **银河录像局 (`nf_video`)** | https://nf.video | `?aff=`，**5%~20%**，0 门槛，支付宝 / 微信提现 |
| **AI/流媒体合租联盟** | **环球巴士 (`goingbus`)** | https://cn.goingbus.com | `?aff=`，**5%~20%**，0 门槛，支付宝 / 微信提现 |
| **AI/流媒体合租联盟** | **GamsGo** | https://www.gamsgo.com | 官方联盟 CPS（网页直连偶发 CF 盾） |
| **俄区/全球发卡集市** | **Plati.market** | 官网：https://plati.market<br>联盟：https://plati.market/asp/affiliate.asp | Digiseller `?ai=`，卖家自设 **5%~50%**，支持 USDT / WebMoney / 卡钱包 |
| **俄区/全球发卡集市** | **WMCentre** | https://wmcentre.net/en/ | 共用 Digiseller `?ai=`，**5%~50%** |
| **俄区/全球发卡集市** | **GGsel** | https://ggsel.net/en/ | 共用 Digiseller `?ai=`，**10%~12%+** |
| **俄区/全球发卡集市** | **G2G** | 官网：https://www.g2g.com<br>联盟：https://www.g2g.com/affiliate | `?reflink=`，约 **20% 平台手续费分成**（需个人 eKYC） |
| **海外批发账号返佣** | **AccsMarket** | 官网：https://accsmarket.com<br>联盟：https://accsmarket.com/en/affiliate-system-information | `?partner=`，官网推荐返佣（平台账户 / Crypto） |
| **海外批发账号返佣** | **BuyAccs / TrueAccs** | 官网：https://trueaccs.com/en/<br>联盟：https://www.trueaccs.com/affiliate/en/ | 官网 Affiliate 返佣计划 |
| **海外批发账号返佣** | **AccountBoy (账号星球)** | 官网：https://www.accountboy.com<br>联盟：https://www.accountboy.com/zh-cn-cny/affiliate | 官网推广合作返佣计划 |
| **海外软件买断/SaaS** | **StackSocial** | 官网：https://www.stacksocial.com<br>联盟：https://www.stacksocial.com/affiliates | **10%~20%**（通过 Impact 联盟接入） |
| **海外软件买断/SaaS** | **DealMirror** | 官网：https://dealmirror.com<br>联盟：https://dealmirror.com/affiliate-area/ | `?ref=`，**20%~35%**（PayPal / Stripe 结算） |
| **海外软件买断/SaaS** | **CodeCanyon (Envato)** | 官网：https://codecanyon.net<br>联盟：https://www.envato.com/affiliates/ | **30% 首单**（通过 Impact 接入 Envato Market） |
| **海外软件买断/SaaS** | **ThemeForest (Envato)** | 官网：https://themeforest.net<br>联盟：https://www.envato.com/affiliates/ | **30% 首单**（与 CodeCanyon 共用 Envato 联盟账号） |
| **海外软件买断/SaaS** | **Gumroad / AppSumo / Whop** | https://gumroad.com/discover<br>https://appsumo.com<br>https://whop.com/discover/ | 平台 / 创作者 Affiliate CPS（Whop 多数支持 Auto-approve 一键拿链） |
| **出海 SaaS 聚合联盟** | **PartnerShare** | https://www.partnershare.net | 聚合出海 SaaS 联盟（支持 **支付宝 / PayPal / USDT** 结算） |

---

### 6.4 排雷台账：「伪买方 API」与无买方 API 监控源核验记录

| 排雷类型 | 涉及站点与链接 | 实测证伪原因 | 正确替代方案 |
| :--- | :--- | :--- | :--- |
| **仅卖家/授权 API（不可买方下单）** | `https://www.g2g.com` (`open-api.g2g.com`) · `https://gumroad.com` · `https://appsumo.com` · `https://whop.com` · `https://codecanyon.net` · `https://themeforest.net` (`build.envato.com/api`) | 仅面向卖家管理自己商品/接已售 Webhook，或仅供买方查询已购/验码（Envato v3），**无买方程序下单接口** | 全部改走 **6.3 节 CPS 联盟返佣** |
| **无买方余额直扣下单 API** | `https://plati.market` · `https://wmcentre.net` · `https://ggsel.net` | 共用 Digiseller（`https://my.digiseller.com/inside/api.asp`），结账强制跳外部支付网关（3DS/卡/WebMoney），无法纯 API 自动扣余额买货 | 走 Digiseller **`?ai=` CPS** |
| **仿站 / 语义混淆** | `https://trueaccs.com`（原 `buyaccs.com`）· `https://www.accountboy.com` | 网上流传的 `buy-accs.net` API 文档系无关竞品/仿站，`trueaccs.com` `/en/api.php` 为 404；`accountboy.com` `/api` 为 SPA 回落，所谓“API 直登”指 TG 协议登录而非下单接口 | 走官网 Affiliate 或网页人工采购 |
| **17 个纯比价雷达** | `openprice.club` · `aiprice.club` · `9aipay.com` · `cardnav.xyz` · `aiapiprice.com` · `quanqusou.com` · `aiguangchang.cn` · `apppricelens.com` · `ai.pricememo.cn` · `kawanghub.com` · `biwu.ai` · `priceai.cc` · `openprice.cc` · `aihaotan.com` · `compare.mengzeshop.com` · `aibijia.org` · `geopriced.com` | 仅展示/聚合行情（部分含只读 JSON/MD），不承接交易 | 穿透 URL 至底层母站（16688 / ACG-Faka / Dujiao-Next）下单 |
| **无买方公开下单 API 的单站/SaaS** | `https://funpay.com` · `https://www.z2u.com` · `https://www.coinsbee.com` · `https://shop.fanxiaoqin0852.com` · `https://catcard.uk` · `https://llid.me` · `https://www.kmdian.com` · `https://www.apsdai.com` | FunPay/Z2U 为 P2P 网页；Coinsbee `/en/api` 404；`llid.me` `/api/v1/upstream/ping` 404；`fanxiaoqin`/`catcard`/`kmdian` 无采购 API；`apsdai` 为软件商业化 SaaS（公开页无买方采购池，须登录后核验） | 礼品卡自动采购用 **Bitrefill**；其余人工或淘汰 |
