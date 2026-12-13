# 开发与验证

[返回首页](../README.md) · [用户指南](guide.md)

日常开发、验证和工作台更新以 `main` 为准。更新器按提交号识别新版本。同一版本号下也可以发布独立的功能提交。

## 源码结构

| 路径 | 用途 |
| --- | --- |
| `extension/layouts/fugue-desktop.json` | Herdr 中文桌面布局 |
| `extension/mods/fg-studio/` | 对话、模式切换、主控卡片、追问和审批 |
| `extension/mods/fg-sheet-side/`、`extension/mods/fg-rail/` | 项目树、用量与调用统计 |
| `extension/data/fg-studio/engine/desktop.py` | 本机请求桥接、任务队列、历史与恢复 |
| `extension/mods/fg-studio/schedules.js` | 时间识别、定时预览、写入确认和运行记录 |
| `extension/data/fg-studio/engine/schedules.py`、`timer_agent.py` | 按项目保存计划、计算触发时间、登记和卸载 macOS 后台服务 |
| `extension/data/fg-studio/engine/dispatch.py` | Herdr Core 父子任务、独立控制与结果汇总 |
| `extension/data/fg-studio/engine/workflow.py` | 方案确认、实施、审核和重试 |
| `extension/data/fg-studio/engine/providers.py` | 调用本机模型客户端并解析结构化结果 |
| `manage.py`、`install.command` | 从源码安装、识别 Git 基线与移除 |
| `extension/data/fg-studio/engine/installer.py`、`updater.py` | 受管目录安装、远端检查、三方合并、校验与备份 |
| `extension/mods/fg-new-menu/update.js` | 版本检查与一键更新对话框 |

## 验证命令

在仓库根目录使用 Python 3.10+。测试不会要求提供模型账号。

```sh
python3 -B tests/run.py
python3 -B tests/dispatch_e2e.py
python3 -B tests/timer_e2e.py
python3 -B tests/check_mods.py
node tests/lead_ui.mjs
```

- `run.py` 在临时目录运行工作流、桌面、用量和安装管理测试。深度编排覆盖中断、人工确认与拒绝、越界暂停、无效分工、延迟返工和并行问答恢复等路径。固定的示例型号仅用于测试协议断言。
- `dispatch_e2e.py` 依赖 macOS 的 Herdr Core。脚本在临时 HOME 和独立 Core 会话里启动模拟客户端，验证深度编排子终端和终审返工，轮流验证四种主控的多轮分工、追问与汇总，并覆盖缺少 Codex、分工格式异常、并行、单项失败、停止、接管和重试。
- `timer_e2e.py` 需要已登录的 macOS 桌面会话。它在临时目录登记独立的 launchd 服务，等待一次真实触发，用模拟客户端验证执行结果，最后卸载测试服务。`run.py` 中的定时测试使用模拟注册，不会登记服务。
- `lead_ui.mjs` 使用 Node.js 和模拟界面验证主控切换、型号与思考强度显示、讨论轮数、深度编排工位选择、单次授权、定时预览与写入确认。
- `test_updater.py` 由 `run.py` 调用，在临时 Git 仓库中验证更新、合并冲突、远端变化、安装锁、并发修改和备份。界面测试覆盖提交号绑定、防止重复点击、草稿保护和重试。
- `check_mods.py` 需要 PATH 中有 `herdr-app`，使用临时源码副本检查 19 个桌面组件。该检查会加载原生组件，部分组件会访问本机 Herdr Core。检查器退出时可能提示后台计时器或异步任务仍在等待。

验证环境为 macOS、Herdr 0.1.21、Herdr Core 0.1.23 和 Python 3.12。上述测试不验证供应商的实时网络、账号权限、计费或回复质量。没有验证 Windows、Linux 或远程部署。

## 数据边界

默认桌面模型偏好和独立聊天记录保存在本机 Herdr 配置下的 `data/fg-studio/`。协作过程可能在项目目录写入 `.herdr-flow/` 和 `.aris/`。项目分享前请排除本机工作记录、凭据、对话、测试输出和生成的缓存。不要将实际用户的模型偏好写入默认配置。

主控和各子任务的客户端与型号独立保存。分工和汇总使用同一条主控路由，重试和追问从已保存的对话恢复。主控返回的分工必须与子任务数量一一对应，字段缺失、多余或任务为空时暂停，等待重试。主控调度固定使用客户端只读模式。客户端工具授权由各客户端自身控制。主控只把完成项的结果作为汇总证据。每个子任务接收原始需求的前 14000 个字符，以及本任务的分工和最近最多 20000 个字符的历史。汇总每项取最近最多 12000 个字符。

深度编排由 orchestra.py 驱动。模型负责提出分工和评估交付物。调度器先校验工位、路径和依赖图，再处理进程状态、人工问答和范围检查。每次进入执行阶段都使用新的执行目录。并行读取的结果先保存，某一工位等待答复时，已经完成的同批工位无需重跑。

程序对可写工位记录项目内至多 20,000 个文件的大小和修改时间。扫描不完整则停止。版本库元数据、工作流记录、依赖和构建产物等目录按代码中的 IGNORE_DIRS 排除。范围检查只覆盖扫描到的文件，不能替代操作系统沙箱。检测出越界改动后暂停，保留基线，等待人工处理。只有范围检查通过后才提取文件片段。已有文件即使恢复原文，修改时间与基线不同也可能继续被标记。请先确认文件内容和个人改动，必要时在干净副本中另开任务。
