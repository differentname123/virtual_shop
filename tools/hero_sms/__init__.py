"""Hero-SMS 一次性短信验证码独立服务模块。

职责严格分层、低耦合高内聚：
- config.py:     配置与套餐定义（无网络、无数据库、无 Web 依赖）
- client.py:     Hero-SMS 官方 HTTP 协议客户端（纯外部边界适配）
- store.py:      卡密与接码会话 SQLite 持久化（纯状态存储）
- service.py:    业务编排层（胶合 client + store + 套餐规则，强制风控不变量）
- web_server.py: 面向买家的轻量 FastAPI 入口（无核心业务逻辑）
- cli.py:        面向站长的运维命令行（发卡、查余额、看成功率、启服务）
"""
