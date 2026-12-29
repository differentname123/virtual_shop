# 谷歌 / Gemini / Antigravity 登录与验证排坑指南 | Google, Gmail & Antigravity Login & Verification Troubleshooting Guide

本仓库整理 2025–2026 年 Google / Gmail / Gemini / Antigravity（反重力）登录与账号验证过程中最常见的三类高频卡点，提供**免费、可复现、按步骤操作**的排查方法与底层风控逻辑说明，并针对海外账号运营者、AI 工具开发者与独立站卖家给出环境配置建议。

> **English Summary**: A practical troubleshooting guide for Google, Gmail, Gemini and Antigravity login verification challenges in 2025–2026 — including Antigravity forced QR code & multi-step verification loops, Google QR login failures, "This phone number cannot be used for verification" errors, and undelivered SMS codes.

## 目录 | Table of Contents

1. [Antigravity（反重力）登录强制扫码、1–4 验与单选项二维码死循环完整排查指南](./antigravity-qr-code-verification-guide.md)
   - 关键词：Antigravity 扫码验证、反重力 1-4 验、Antigravity 单选项死循环、Google OAuth 扫码不过
2. [Google / Gmail / Gemini 登录跳转二维码验证扫不过去？原因解析与免美区 IP 实操方案](./google-gmail-gemini-qr-login-fix.md)
   - 关键词：Google 登录二维码扫不了、Gmail 二维码验证失败、Gemini 登录验证、免美区 IP 方案
3. [Google / Gmail / Gemini 提示「此电话号码无法用于验证」或收不到验证码？完整排查实录](./google-phone-number-cannot-be-used-verification.md)
   - 关键词：此电话号码无法用于验证、Google 收不到验证码、Gmail 短信验证失败、电话号码验证被拒

## 内容原则

- **80% 免费公开排查干货**：所有环境、网络、浏览器、系统时间、Cookie、官方设置项检查步骤均不依赖任何付费服务。
- **20% 客观服务与同行对接说明**：对于账号安全冷却期、实体号码段限制、跨境短信网关延迟等个人用户确实无法自行绕过的客观限制，文末如实介绍我们自营的辅助处理通道与同行免审对接方式，供有需要的读者自行评估。
- 所有外链均为公开商品页或公开交流群，本文不涉及任何内部域名、承诺赠码或夸大保证；具体服务规则与价格以公开商品页实时说明为准。

## 目录维护

- 文档持续根据 Google 与 Antigravity 登录策略的实际变化更新。
- 同行交流、上新通知与代理对接 QQ 群：`1141836646`；统一客服 QQ：`2290583208`。