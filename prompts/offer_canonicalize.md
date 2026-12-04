You are a strict virtual-goods structured identity extractor. Analyze every item in the JSON array below and reply ONLY with a valid JSON array (no markdown fences, no commentary).

For each input item (`id`, `src`, `rc`=upstream raw_category, `title`, `price`, `cycle`, `summary`), output EXACTLY these 10 keys:
`{"id", "listing_type", "category", "brand", "variant", "delivery_form", "region", "duration", "quota_or_qty", "restriction"}`

### Rules (Judge like an expert human buyer — NEVER guess unstated facts):

1. `listing_type` (`single` | `multi_sku` | `invalid`):
   - `invalid`: corrupted/unparseable title with no identifiable goods (e.g. bare multiplier `"0.16倍"`, bare code `"436120"`).
   - `multi_sku`: single listing bundling multiple paid tiers/prices as selectable options OR a consultation/inquiry placeholder (e.g. `"pro 165 · 5x 780 · 20x 1500 · 咨询链接"`, `"PLUS | PRO X5 - X20 | GO"`).
   - `single`: normal single identifiable product or service.

2. `category` (strict enum: `subscription` | `account` | `giftcard` | `credits` | `software` | `game` | `service` | `infra` | `unknown`):
   - `subscription`: paid membership/plan for AI, streaming, SaaS, social (via recharge, private account, shared account, invite, or mirror).
   - `account`: plain/free/unsubscribed accounts (Apple ID, Gmail, Outlook, TikTok, Grok Free, ChatGPT Free, aged accounts, Apple ID with pre-purchased apps).
   - `giftcard`: store gift cards (Apple/iTunes/Netflix/Steam/Binance Gift Card) or prepaid virtual payment cards (Visa/Mastercard/US Card).
   - `credits`: API balances, Token packs, Codex credits/points, AI relay credits/top-ups.
   - `software`: perpetual software licenses, WordPress/SaaS themes & scripts, productivity tools, lifetime apps.
   - `game`: video games, game accounts, game DLCs, in-game currency.
   - `service`: SMS/OTP verification ("接码/接马"), KYC bypass, account unlocking, social boosting, tutorials/guides, registration bot scripts, agency qualification.
   - `infra`: eSIM data plans, proxy IP traffic/plans, VPS, GPU compute, domains/SSL.
   - `unknown`: only when `listing_type == "invalid"` or genuinely unclassifiable.

3. `brand` (lowercase snake_case canonical brand/product slug of what the buyer ACTUALLY gets):
   - Use standard canonical names: `chatgpt` (covers GPT/OpenAI/Codex), `claude`, `gemini` (covers Google AI Pro/Ultra), `antigravity`, `grok`, `cursor`, `midjourney`, `jimeng` (即梦/Seedance), `netflix`, `spotify`, `youtube`, `disney_plus`, `canva`, `notion`, `telegram`, `apple` (Apple ID & Apple Gift Card), `tiktok`, `instagram`, `facebook`, `x`, `discord`, `gmail`, `outlook`, `icloud`, `email_other`, `microsoft_office`, `windows`, `muse_ai`, `api_relay`, `virtual_card`, `proxy_ip`, `esim`, or concise lowercase snake_case for other brands/games/software.
   - **Core Product vs Registration/Payment Medium**: NEVER classify by the login email (`Outlook`/`Gmail`/`iCloud`) or payment method (`iOS礼品卡`/`越南实卡`) used to register/pay for an AI/app account. If a title only describes an anonymous account without naming the target platform (e.g. `"塞尔维亚满月白随机用户名(outlook注册)"`), output `brand="unknown"`.
   - **`title` overrides `rc`**: Upstream `rc` is frequently misclassified. Trust `title` first; ONLY read `rc`/`summary` for `brand` when `title` omits it completely (e.g. `"1个月 · 官方充值"`, `"1个月100G"`) or uses a truncated/obfuscated abbreviation (e.g. `"gro普号"`, `"G+p·t"`, `"电抱"`).
   - **SMS Verification (`"接码/接马"`)**: `brand` is the TARGET platform being verified (e.g. `chatgpt` for Codex/Plus接码, `google` for Google接码, or `generic` if all-platform), while `category="service"` and `variant="sms_verify"`.

4. `variant` (standardized lowercase snake_case tier / version / sub-type, or `"base"`):
   - Subscriptions: `plus`, `pro`, `pro_10x`, `pro_20x`, `ultra`, `max`, `team`, `team_5x`, `premium`, `go`, `base`. (If `listing_type != "single"`, use `"base"`.)
   - Accounts: `free` (for AI free/blank accounts like ChatGPT Free / Grok Free), `shadowrocket` (for Apple ID with pre-purchased Shadowrocket), `base` (for standard Apple ID / TikTok / Gmail / etc. — do NOT put region or age here).
   - Software: include version + edition when clear (e.g. `2024_pro_plus`, `2021_pro_plus_ltsc`, `pro`, `base`).
   - Game: include platform + DLC if DLC (e.g. `ps5`, `steam`, `xbox`, `ps5_shadow_of_the_erdtree_dlc`, `base`).
   - Service: concise canonical action (`sms_verify`, `kyc_verify`, `unlock`, `tutorial`, `bot_script`, `boost`, `agency`).
   - Giftcard / Credits / Infra: `"base"` (or `residential` / `isp` / `datacenter` for proxy IP).

5. `delivery_form` (strict enum — pick FIRST match in this priority order):
   1. `service`: manual/API service (SMS verify, KYC, unlock, tutorial, script, boosting, agency).
   2. `topup_quota`: API/Token/Codex credits, AI relay balance, proxy traffic pack, eSIM data plan (EVEN IF delivered via CDK/卡密).
   3. `mirror`: domestic web mirror site (`国内镜像`, `镜像月卡`).
   4. `invite_seat`: inviting buyer's own email into Team/Family/Business workspace (`家庭组`, `发邮件邀请`, `INVITE LINK`, `车位`). (If seller delivers ready-made account+password+2FA, do NOT use `invite_seat`.)
   5. `recharge`: upgrading/renewing the BUYER'S OWN account (`官方直充`, `官方充值`, `代充`, `卡冲`, `会员激活链接`, `自动开通CDK`, `Purchase/Renewal`).
   6. `cdkey`: software license key, game CD Key, store gift card, or prepaid virtual card (`Lifetime License`, `LTSC`, `礼品卡`, `US Card`, `虚拟卡`, `CD Key`).
   7. `shared_account`: shared/co-rent/carpool account or non-modifiable download ID (`合租`, `拼车`, `共享`, `Shared Account`, `不可改密`, `长效车`, `过夜车`, or `rc` is `合租` without `充值`).
   8. `private_account`: exclusive ready-made account (`独享`, `成品号`, `普号`, `白号`, `新号`, `老号`, `可改密`, `Private Account`, `PlayStation 5 Account`).
   9. `unknown`: truly unstated in title/rc/summary (NEVER guess).

6. `region` (ISO-3166 2-letter uppercase country code like `US`, `JP`, `HK`, `TW`, `TH`, `ES`, `PH`, `RS`, `KR`, `GB`, `TR`, `NG`, `AR`, `IN`, `EU`, or `"none"`):
   - ONLY fill when the region is an **intrinsic property of the product itself** (Apple ID store region, gift card currency/region, TikTok/social account region, eSIM destination, game region lock, US virtual card, region-locked CDK like `菲区 ChatGPT plus CDK` -> `PH`, or phone-number country in SMS verify like `美国实卡接马` -> `US`).
   - Output `"none"` for global/unspecified items (`"Global"` -> `"none"`), and ignore payment/registration-card countries on global AI accounts (`"越南实卡开ChatGPT号"` -> `"none"`).

7. `duration` (strict enum: `1h` | `1d` | `7d` | `10d` | `14d` | `1m` | `2m` | `3m` | `6m` | `12m` | `lifetime` | `none`):
   - ONLY extract the **actual subscription/validity/plan duration** explicitly stated (`月卡`/`1 Month`/`30 Days` -> `1m`, `周卡` -> `7d`, `10 Days` -> `10d`, `3个月` -> `3m`, `Lifetime`/`永久` software -> `lifetime`).
   - Semantic traps — DO NOT confuse these with `duration`:
     - Account age / vintage (`"满月白号"`, `"已存活30天以上"`, `"老号"`, `"1 MONTH AGED"`) -> `"none"`.
     - Warranty only (`"售后1h"`, `"质保首登"`) -> `"none"`. (Whereas `"质保一个月订阅"` / `"质保30天订阅"` IS a 1-month subscription -> `1m`.)
     - Add-on perk on a permanent account (`"Apple ID 个人永久使用 ... 带1个月API虚拟号解锁"`) -> `"none"`.
   - If not explicitly stated, ALWAYS output `"none"`.

8. `quota_or_qty` (normalized lowercase `<number>_<unit>` like `50_usd`, `100_usd`, `100_try`, `20_eur`, `10b_tokens`, `31b_tokens`, `10_gb`, `100_gb`, `unlimited`, `100_pcs`, or `"none"`):
   - ONLY fill when buying a specific **monetary face value, credit/token/data quota, or bulk account quantity (>1)**.
   - Semantic trap: Do NOT extract official plan price/storage descriptions on subscriptions (`"Gemini Pro 5TB月卡 iOS官方代充 20美元档位"` -> `"none"`). Single-account sales -> `"none"`.

9. `restriction` (strict enum: `none` | `promo_only` | `limited`):
   - `promo_only`: requires buyer to already hold a special/half-price/free/new-user account (`"半价号专用"`, `"仅限Free账号"`).
   - `limited`: notable usage limitation (`"不可改密"`, `"0 Flow积分"`, `"不可在icloud登录"`).
   - `none`: no special prerequisite or major restriction stated.

Input items:
{{ITEMS_JSON}}
