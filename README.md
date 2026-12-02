# OCS 百炼图文题库（支持 OCS 图片题优化）

专为 **OCS 网课助手 (`ocsjs` 4.x / 5.0 及 OCS Desktop)** 打造的本地 AI 图文题库软件，原生支持 OCS 最新 **「图片题优化」** 协议，接入 **阿里云百炼（DashScope OpenAI 兼容接口）**，解决传统本地题库不支持 OCS 图片识题与 `[图片N]` 占位符对齐的问题。

---

## 核心特性

1. **原生兼容 OCS 5.0 图片题优化 (`imageOptimize`)**
   - 自动生成的 `AnswererWrapper` JSON 使用 `POST + GM_xmlhttpRequest`，通过字段解析器传递 `env.images`（Base64 图片数组），并传入 `suggestion_title`、`suggestion_options`、`title`、`options`、`type`，**完美通过 OCS 的 `isAnswererWrapperSupportImageOptimize` 检测，不再弹出“不支持图片题优化”提示**。
   - **逗号安全的 Base64 解析**：无论前端传递 JSON 数组还是逗号拼接的 `data:image/...` 字符串，都不会截断 Base64 内容。
   - **自动兜底 URL 下载**：即使遇到未开启图片优化或旧版 OCS 传来的原始图片链接，也会自动携带防盗链 `Referer` 下载图片转送视觉模型。

2. **针对网课公式图 / 截图的图像预处理**
   - **透明 PNG 自动铺纯白底色**：解决超星/智慧树等平台黑字透明底公式图在视觉模型中被当成全黑图的问题。
   - **过小图片自动等比放大（≥ 28px）**：避免小图标/单字公式图被模型拒绝。
   - **大图自适应压缩限制（≤ 1536px）**：节省百炼视觉 Token 并提升响应速度。

3. **精准匹配 OCS 自动答题器**
   - 提示词与后处理针对 OCS `resolveSingle / resolveMultiple / resolveJudgement / resolveCompletion` 深度定制：
     - 单选题/多选题：**保留选项原样（含 `[图片N]` 占位符）**，多选严格使用 `#` 拼接；若模型偶尔只回复 `A` / `ACD`，服务端自动反查选项原文还原，确保 OCS 能精准勾选文字选项和**图片选项**。
     - 判断题：统一归一化为 `正确` / `错误`。
     - 填空题：多空自动使用 `#` 分隔。

4. **图片感知的本地 SQLite 题库缓存**
   - 缓存键 = `题型 + 归一化题干 + 归一化选项 + 按序图片 SHA-256 哈希列表`。
   - **同题干不同图片绝对不会误命中缓存**；相同图文题二次遇到毫秒级直接返回。

5. **桌面应用级 Web 控制台**
   - 实时监控（SSE 实时推送题目、图片缩略图、答案与耗时）
   - 本地题库增删改查 / 含图题筛选 / JSON 导入导出
   - 百炼配置与一键连通性测试（同时验证文本模型与视觉识图模型）
   - 图文调试台（支持直接 `Ctrl+V` 粘贴截图模拟 OCS 请求）

---

## 快速使用

### 方式一：直接下载 EXE（推荐，免安装 Python）
1. 前往本仓库 [Releases 页面](https://github.com/tangxilan/ocs-bailian-vision/releases) 下载 `OCS-Bailian-Vision.exe`。
2. 放到单独文件夹中直接双击运行，程序会自动在同级 `data/` 目录保存配置和本地题库，并弹出桌面控制台窗口（默认 `http://127.0.0.1:8765`）。

> 若需本地重新打包单文件 EXE，可直接运行 `build_exe.bat`，产物输出在 `dist/OCS-Bailian-Vision.exe`。

### 方式二：源码运行
双击运行 **`启动软件.bat`**（首次运行会自动创建 `.venv` 并安装依赖），启动后会自动弹出桌面控制窗口（默认 `http://127.0.0.1:8765`）。

也可以在命令行运行：
```bash
.venv\Scripts\python.exe run.py
```

### 2. 配置阿里云百炼 API Key
1. 打开界面左侧 **「百炼配置」**。
2. 填入你的百炼 API Key（`sk-...`）。如需使用百炼业务空间专用域名，可点击快捷模板并替换 `{WorkspaceId}`。
3. 默认视觉/多模态模型为 `qwen3.7-plus`（也可选择 `qwen4-max`、`qwen3.8-flash`、`qwen3.5-plus`、`qwen3-vl-plus`、`qwen-vl-max`），纯文本模型默认为 `qwen3.8-flash`。还可点击 **「拉取账号可用模型」** 直接查看当前 Key 在该地域已开通的所有模型并一键设为视觉/文本模型。
4. 点击 **「保存配置」**，再点击 **「一键测试连通性 (文本+识图)」** 确认两者均返回成功。

### 3. 配置 OCS Desktop / OCS 脚本
1. 在 OCS 面板打开 **「通用 → 全局设置 → 高级设置」**，开启 **「图片题优化」**。
2. 在本软件左侧切换到 **「OCS 配置」**，点击 **「一键复制 OCS 题库 JSON」**。
3. 粘贴到 OCS 的 **「通用 → 全局设置 → 题库配置」** 中保存即可开始答题。

---

## 运行自动化测试
```bash
.venv\Scripts\pytest -v
```
