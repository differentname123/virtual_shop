# 统一多上游短信接码调度中心 (`tools/sms_hub`)

本模块独立封装了 **8 家主流短信接码上游**（全球一次性接码 + 美英实体卡长效复收）的统一接口、实时行情比对、自家成交账本与反滥用防封号守卫，完全不干扰现有运行中的 `tools/hero_sms` 生产服务。

## 已封装上游（共 8 家）

- **一次性动态池（收不到码自动退余额，0 换号亏损）**：
  1. `hero_sms`：自带近 24h 大样本送达率 + `.com/.io` 自动互备
  2. `5sim`：自带国家 + 具体运营商实时成功率 + 账户信用分监控
  3. `smspool`：覆盖 1,478 项全业务（含 Cursor / Claude / Google Voice）+ 实时成功率
  4. `textverified`：美国纯正实体卡单次（V2 实时精准报价）
  5. `nonvoip`：美国 AT&T / T-Mobile / Verizon 实体卡（单次 + 30 天长效）
  6. `grizzlysms`：超低价全球多国池（V3 分卡商报价）
  7. `redline`：人民币直接结算 + 冻结不扣费 + 同号复收
- **美英实体卡长效池（2–30 天持号无限复收）**：
  8. `msg688`：美国 T-Mobile 实卡长效大仓，内置实时成功率熔断与含损耗真实成本折算

## 常用只读诊断命令

```powershell
python -m tools.sms_hub.cli balances
python -m tools.sms_hub.cli compare --app openai --pool disposable --top 12
python -m tools.sms_hub.cli compare --app google --pool long_term --top 10
python -m tools.sms_hub.cli matrix
```

> 敏感密钥统一保存在已被 `.gitignore` 忽略的 `tools/sms_hub/config.local.json` 中，绝不提交代码库。
