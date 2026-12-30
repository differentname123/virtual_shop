# ChatGPT 邮箱自助换绑模块 (`tools/chatgpt_rebind`)

独立隔离的本地/公网自助换绑模块，遵循低耦合、高内聚、最小职责拆分：

## 目录分工（每文件只管一件事）

| 文件 | 单一职责 |
| :--- | :--- |
| `models.py` | 数据契约、任务状态与错误码（零外部依赖） |
| `config.py` | 读取 `config.local.json` 与默认值（端口/代理/是否显示浏览器） |
| `store.py` | SQLite 卡密状态（仅成功核销）与脱敏实证统计（严禁存密码/2FA） |
| `browser_flow.py` | 独立临时 Chrome 自动登录 + 2FA + 发起换绑 + 填新邮箱 6 位码验证 |
| `service.py` | 校验 5 栏输入、卡密锁定与结算、有界并发调度与验证码同步桥 |
| `web_server.py` | 4 个极简 HTTP 接口 + 单页前端托管 |
| `static/index.html` | 5 栏独立输入前端页（卡密 / 原邮箱 / 原密码 / 2FA 密钥 / 目标新邮箱） |
| `run.py` | 无命令行参数一键启动本地服务（默认 `http://127.0.0.1:8092`） |
| `open_profile.py` | 输入账号目录/邮箱直接打开可见 Chrome 窗口手动查看与调试（目录默认存 `W:\temp\chatgpt_accounts\<账号>`） |
| `keys.py` | 无命令行参数批量生成卡密与查看脱敏通过率汇总 |

## 本地快速启动

1. 如需自定义代理或浏览器是否无头，复制 `config.example.json` 为 `config.local.json` 修改即可（`config.local.json` 已被 `.gitignore` 忽略）。
2. 直接运行 `tools/chatgpt_rebind/run.py`，控制台会打印访问地址与自动生成的本地测试卡密。
3. 浏览器打开 `http://127.0.0.1:8092`，依次填入 5 栏内容点击 **开始自动换绑** 即可体验。

## 后续扩展设计

- **改登录/换绑流程**：只改 `browser_flow.py`，无需动卡密、前端或服务编排；
- **接入第三方上游兜底**：实现与 `execute_rebind` 同签名的执行函数，在 `service.py` 注入或失败切换即可；
- **挂 `.top` 公网域名**：参考 `tunnel/frpc.example.toml` 复制为 `tunnel/frpc.toml` 并映射到云端 Nginx 即可。
