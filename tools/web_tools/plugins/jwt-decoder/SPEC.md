# `jwt-decoder` · JWT 令牌解码

> 合规域：`compliant` | 所属板块：`开发与编码` | 代码入口：[view.html](./view.html) | 清单：[plugin.json](./plugin.json)

## 1. 工具定位与核心目的
参照 `it-tools.tech/jwt-parser` 打造的安全本地 JWT 解析器：粘贴一串含授权信息的 JWT Token（即使带 `Bearer ` 前缀），立刻在本地解出 `Header`、`Payload` 与真实本地过期时间，彻底打消“把线上用户凭证粘贴给陌生网站”的安全隐患。

## 2. 目标用户与使用场景
- **典型用户**：前端/后端工程师、OAuth / API 调试者。
- **高频场景**：排查 401 Unauthorized 是不是因为 Token 的 `exp` 已过期；确认当前登录态中包含哪些权限角色声明。

## 3. 设计理念与不可妥协原则
- **100% 本地只读解析**：绝不上传 Token，也不假借“验证签名”索要用户的密钥私钥。
- **自动剥离 `Bearer ` 前缀**：用户常直接从 HTTP 请求头整行复制过来，无需手动删掉开头 `Bearer `。

## 4. 核心功能、算法口径与数据真源
- 切分 `.` 分隔段，输入下展示 Header · Payload · Signature 三段对应色带高亮；UTF-8 Base64URL 解码前两段 JSON 并美化缩进。
- 支持 Payload 在 `JSON` 与 `声明明细 (Claims)` 之间切换，对标准声明（`iss / sub / aud / exp / nbf / iat / jti`）给出中英人话解释并自动将数值时间译成可读本地时间。

## 5. 用户体验关键打磨要点
- 顶部一行展示明确红/绿过期状态徽章；Header 与 Payload 各配独立复制按钮；结构错误时温和指出缺少分段或截断。

## 6. 合规域归属与业务桥接策略
- 归属 `compliant`（纯前端身份凭证调试工具）。

## 7. 明确非目标与验收清单
- **非目标**：不做线上签名秘钥输入校验与 JWT 签发工具（防止引导用户粘贴生产环境 HMAC Secret/RSA 私钥）。
- **验收要点**：`Bearer xxx.yyy.zzz` 与裸 Token 均能准确解出 Header/Payload 与过期状态。
