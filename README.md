# Local LLM Hub

> Windows + WSL2 本地多模态大模型统一编排与服务中心（面向单卡消费级 GPU 的服务管理、端口调度与模型下载工具集）。

本项目将本地常用的文本大模型、图像/视频生成（ComfyUI / MiniMax H3 / Qwen-Image / SD-Turbo）以及语音合成与识别（Qwen3-TTS / VoxCPM2 / CosyVoice3 / Whisper / SoulX-Singer）统一收归到一套机器可读的服务目录（`SERVICE_CATALOG.json`）与 PowerShell / Python 启停脚本中，避免多模型显存冲突与端口混乱。

---

## 核心特性

- **统一服务目录（`SERVICE_CATALOG.json`）**：声明式登记所有本地模型的端点、端口、资产路径、生命周期与 GPU 显存互斥关系，并附带 JSON Schema 校验。
- **回环隔离与一键启停**：所有本地 API 服务默认仅监听 `127.0.0.1`，提供 `Start-LocalModel.ps1` / `Stop-LocalModel.ps1` / `Test-LocalModel.ps1` 及组合栈脚本（`Start-ServiceStack.ps1`）。
- **多源模型下载与校验**：支持按 ModelScope、HuggingFace 镜像及官方源顺序拉取权重，并附带 SHA-256 校验脚本。
- **Web 轻量管理面板**：内置 `web/` 管理页面与 `Start-ModelManager.ps1`，支持查看服务健康状态与快捷拉起。
- **ComfyUI 工作流与额外模型路径映射**：提供标准化的 `*-Extra-Model-Paths.yaml` 与 `workflows/` JSON 模板，权重与代码完全解耦。

---

## 目录结构

| 路径 | 说明 |
| :--- | :--- |
| `SERVICE_CATALOG.json` / `.schema.json` | 本地多模态服务与 GPU 冲突规则的机器可读清单 |
| `Start-*.ps1` / `Stop-*.ps1` / `Test-*.ps1` | 各模型服务与 ComfyUI 的统一启停、冒烟检测脚本 |
| `Download-*.ps1` / `Install-*.ps1` | 模型权重下载与独立运行环境安装脚本 |
| `Generate-*.ps1` | 视频/图像生成任务调用入口脚本 |
| `services/` | Python 本地 API 封装服务（TTS / 图像 / 模型管理器等） |
| `lib/` | 公共 PowerShell / Python 工具函数库 |
| `web/` | 本地服务管理器前端界面 |
| `workflows/` | ComfyUI 标准化工作流模板 |
| `tests/` & `test_runner.py` | 契约校验与脚本单元测试 |

---

## 快速开始

1. 克隆仓库并准备本地权重目录（权重不随本仓库分发）：
   ```powershell
   git clone https://github.com/Zhengron/local-llm-hub.git
   cd local-llm-hub
   ```
2. 查看当前服务目录配置：
   ```powershell
   .\Get-LocalModelCatalog.ps1
   ```
3. 按需使用对应的 `Install-*.ps1` / `Download-*.ps1` 初始化环境，再通过 `Start-LocalModel.ps1` 或 `Start-ModelManager.ps1` 启动服务。
4. 运行自检测试：
   ```powershell
   python test_runner.py
   ```

---

## 开源许可

本项目源码采用 [MIT License](LICENSE) 开源。各第三方模型权重、ComfyUI 插件与运行时均遵循其各自上游许可证，不包含在本仓库中。
