# 开发与验证

[返回首页](../README.md) · [用户指南](guide.md)

## 源码结构

| 路径 | 用途 |
| --- | --- |
| `extension/layouts/fugue-desktop.json` | Herdr 中文桌面布局 |
| `extension/mods/fg-studio/` | 对话、模式切换、主控卡片、追问和审批 |
| `extension/mods/fg-sheet-side/`、`extension/mods/fg-rail/` | 项目树、用量与调用统计 |
| `extension/data/fg-studio/engine/desktop.py` | 本机请求桥接、任务队列、历史与恢复 |
| `extension/data/fg-studio/engine/dispatch.py` | Herdr Core 父子任务、独立控制与结果汇总 |
| `extension/data/fg-studio/engine/workflow.py` | 方案确认、实施、审核和重试 |
| `extension/data/fg-studio/engine/providers.py` | 调用本机模型客户端并解析结构化结果 |
| `manage.py`、`install.command` | 从源码安装、更新与移除 |

## 验证命令

在仓库根目录使用 Python 3.10+。测试不会要求提供模型账号。

```sh
python3 -B tests/run.py
python3 -B tests/dispatch_e2e.py
python3 -B tests/check_mods.py
node tests/lead_ui.mjs
```

- `run.py` 在临时目录运行工作流、桌面、用量和安装管理测试。固定的示例型号仅用于测试协议断言。
- `dispatch_e2e.py` 依赖 macOS 的 Herdr Core。脚本在临时 HOME 和独立 Core 会话里启动模拟客户端，轮流验证四种主控的分工、追问与汇总，并覆盖缺少 Codex、分工格式异常、并行、单项失败、停止、接管和重试。
- `lead_ui.mjs` 使用 Node.js 和模拟界面验证主控切换、型号选择、发送请求和单客户端场景。
- `check_mods.py` 需要 PATH 中有 `herdr-app`，使用临时源码副本检查 19 个桌面组件。该检查会加载原生组件，部分组件会访问本机 Herdr Core。检查器退出时可能提示后台计时器或异步任务仍在等待。

验证环境为 macOS、Herdr 0.1.21、Herdr Core 0.1.23 和 Python 3.12。上述测试不验证供应商的实时网络、账号权限、计费或回复质量。没有验证 Windows、Linux 或远程部署。

## 数据边界

默认桌面模型偏好和独立聊天记录保存在本机 Herdr 配置下的 `data/fg-studio/`。协作过程可能在项目目录写入 `.herdr-flow/` 和 `.aris/`。项目分享前请排除本机工作记录、凭据、对话、测试输出和生成的缓存。不要将实际用户的模型偏好写入默认配置。

主控和各子任务的客户端与型号独立保存。分工和汇总使用同一条主控路由，重试和追问从已保存的对话恢复。主控返回的分工必须与子任务数量一一对应，字段缺失、多余或任务为空时暂停，等待重试。主控调度固定使用客户端只读模式。客户端工具授权由各客户端自身控制。主控只把完成项的结果作为汇总证据。每个子任务接收原始需求的前 14000 个字符，以及本任务的分工和最近最多 20000 个字符的历史。汇总每项取最近最多 12000 个字符。
