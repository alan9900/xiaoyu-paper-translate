# 小雨论文翻译 · 1.3.0

把英文论文 PDF 翻译成简体中文，在同一个窗口对照原文阅读，也可以单独导出中文或左右对照的双语 PDF。

![小雨论文翻译 1.3.0 主界面](docs/workbench.webp)

## Windows 安装与更新

| 使用情况 | 下载 | 操作 |
| --- | --- | --- |
| 已安装 1.1.0、1.1.1 或 1.2.0 | [1.3.0 更新包 · 105.6 MiB](https://github.com/alan9900/xiaoyu-paper-translate/releases/download/v1.3.0/Xiaoyu-Paper-Translate-1.3.0-Update.exe) | 完全退出软件后运行。保留本机记录、翻译设置和离线模型。 |
| 首次安装或其他版本 | [1.3.0 完整安装包 · 832.9 MiB](https://github.com/alan9900/xiaoyu-paper-translate/releases/download/v1.3.0/Xiaoyu-Paper-Translate-1.3.0-Windows-x64-Setup.exe) | 适用于 Windows x64，包含离线英译中模型。 |

两个安装文件均未做数字签名。请在[发行页](https://github.com/alan9900/xiaoyu-paper-translate/releases/tag/v1.3.0)核对 [SHA-256 校验值](https://github.com/alan9900/xiaoyu-paper-translate/releases/download/v1.3.0/SHA256SUMS.txt)。更新后从原快捷方式打开，左下角应显示 v1.3.0。

## 使用工作台

1. 在“翻译设置”中选择免费云端、本地离线或自定义 API。可以按需开启自动术语提取。开启后会增加请求次数和用量。
2. 拖入一篇或多篇论文，确认翻译方式后点击“开始翻译”。多篇论文按提交顺序处理，翻译时可继续添加文件。
3. 在首页或翻译记录中点“取消翻译”即可停止指定任务。下一篇自动开始。关闭软件会中断未完成任务，已保存的原文和完成的译文会保留。
4. 在翻译记录中按文件名和状态查找论文。对失败、中断或取消的任务点“重新翻译”可取回本机原文。确认新的翻译方式后重新提交，翻译从头开始。
5. 点“查看译文”打开左右对照阅读器。可输入页码回车跳转，用左右方向键翻页，按 Esc 返回。在同一次使用中重新打开同一篇论文会回到上次阅读位置。工具栏可分别下载中文 PDF 和双语 PDF。

![内置样例的中英对照阅读界面](docs/reader.webp)

## 1.3.0 修复

| 现象 | 处理方式 |
| --- | --- |
| 云端不再返回进度，下一篇一直排队 | 每篇运行在独立进程。运行和排队中的任务都可取消。云端连续 180 秒、本地离线连续 900 秒无新进度时停止当前任务。重复进度不会重置计时。 |
| 服务限流时长期等待 | 收到 429 时提示限流，不继续反复请求。网络传输错误与服务端 5xx 最多额外重试一次。 |
| 首次运行一直显示 0% | 显示版面模型和字体的准备阶段及缺少字体的下载进度。已缓存的文件可复用。 |
| 引擎异常退出、记录损坏或输出不完整 | 标出异常任务，检查输出页数和可见中文。坏记录不影响其他论文加载。 |
| 刷新后失去取消入口、阅读器加载异常影响提交 | 从本机服务恢复活动队列。阅读器按需加载，预览失败仍可导出。 |
| 修改 API 地址后可能沿用旧密钥 | 编辑服务地址即清空密钥输入。密钥不写入翻译记录或设置文件。 |

## 数据与翻译方式

安装版的翻译记录、设置和缓存位于 `%LOCALAPPDATA%\XiaoyuPaperTranslate`。设置会保存翻译方式、术语选项、接口地址和模型名。API Key 仅在本次会话及相应任务中使用。旧版完整翻译仍可打开，无文件名记录的旧任务显示为“旧版翻译”。

PDF 解析、版面识别、公式保护和回排在本机进行。免费云端将待译文字发给 PDFMathTranslate-next 社区转发服务和硅基流动，受服务可用性和限流影响。自定义 API 将文字发送至所选的 OpenAI 兼容接口。离线模式使用内置 CPU 英译中模型，适合快速粗读。涉及未公开论文时，请根据保密要求选择翻译方式。程序不会自动将离线任务切换到云端。

## 开发工作台

在 Windows PowerShell 中进入项目目录后执行下列命令。首次运行需要 `uv` 和 Node.js 24，脚本会安装锁定的 Python、PDFMathTranslate-next 和 PDF.js 依赖。

```powershell
.\start.ps1
```

打开 [本地工作台](http://127.0.0.1:8767)。可以拖入 PDF，或点击投递区选择文件。论文第 2 页的测试样例位于 `samples/`。

填写兼容 OpenAI Chat Completions 的 API 基础地址、API Key 和供应商提供的模型名。基础地址通常以 `/v1` 结尾。使用本机免鉴权的兼容服务时，可把 API Key 留空。开始翻译后，在首页查看进度。完成时点“查看译文”。API Key 不写入项目文件，原文和译文保存在本机 `.workbench/jobs/`，待译文本发给表单中选定的服务。

启动脚本默认监听 `127.0.0.1:8767`。本机端口冲突时可用 `./start.ps1 -Port 8770`。BabelDOC 首次翻译时会下载版面模型和字体，之后使用其本地缓存。

## 回归测试

使用 Python 3.12 和 Node.js 安装锁定依赖。后端测试在临时目录中启动真实子进程，模拟翻译返回和云端 HTTP 响应。浏览器测试默认使用 Playwright 的 Chromium，也可用环境变量 `CHROMIUM_PATH` 指定已有 Chromium。测试不需要 API Key。

```powershell
uv sync --locked --python 3.12
npm ci --omit=optional --ignore-scripts --no-audit
uv run --locked python -B -m unittest discover -s tests -v
uv run --locked --with playwright playwright install chromium
uv run --locked --with playwright python -m tests.browser_smoke
```

浏览器测试覆盖提交多篇、停在 42% 时继续提交、运行中与排队取消、刷新恢复、限流、检索、原文重试、两种下载、多页联动、跳页和阅读位置恢复。测试中的译文使用已附带的样例，不能代表在线服务可用性或翻译质量。

## 内置对照样例

样例来自 Ahn、Song 与 Min 的 *Multiobjective Optimization of a Traction Motor in Driving Cycles Using a Coupled Electromagnetic–Thermal 1D Simulation*，2023，截取第 2 页用于验收。原文与运行生成的中文译文、双语 PDF 分别位于 `samples/` 和 `output/pdf/`。公开样例使用 PDFMathTranslate-next 2.10.2、BabelDOC 0.7.1 和 SiliconFlow Free 翻译。 [原文及 CC BY 许可](https://doi.org/10.1155/2023/8854778)

| 检查项 | 结果 |
| --- | --- |
| 插图 | 流程图的框线和箭头保留，热模型插图的像素内容与原图一致，尺寸和位置相同。两处图注已翻译。 |
| 表格 | 三张表的行列布局和横线保留。表 2、表 3 的个别单位和下标被重新排开，表 1 的部分电机缩写被改写，阅读时可对照左栏。 |
| 公式 | 流程图菱形框里的主公式保留，部分行内下标的间距改变。 |
| 双栏 | 正文保持两栏，译文在各自栏内重排。单页中英对照导出约为 1,199.96 × 799.99 pt。 |

以上结果来自既有单页样例。不同论文的公式、复杂表格和扫描件仍需逐页检查。

## 从源码更新已安装的工作台

也可在关闭软件后解压 [1.3.0 源码 ZIP](https://github.com/alan9900/xiaoyu-paper-translate/archive/refs/tags/v1.3.0.zip)，双击 `desktop/Update.cmd`。脚本复用已安装的 1.1.0、1.1.1 或 1.2.0 运行环境和离线模型，无需另装 Python。旧文件备份保存在 `%LOCALAPPDATA%\XiaoyuPaperTranslate\backups`。此方法更新工作台和应用资源，主 EXE 内嵌图标、文件属性及系统安装记录版本仍沿用原版。用上面的更新包即可同时更新程序外壳。

## 重新构建 Windows 安装包

以下命令适用于开发机。构建前需要当前项目的 Python 3.12 环境、PDF.js，以及通过 PDFMathTranslate-next 下载的 BabelDOC 版面模型和字体。构建脚本校验输入文件并复制运行环境到独立暂存目录。

```powershell
uv sync --locked --python 3.12
npm ci --omit=optional --ignore-scripts --no-audit
.\.venv\Scripts\python.exe .\desktop\make_icon.py
.\.venv\Scripts\python.exe .\desktop\fetch_windows_inputs.py
.\.venv\Scripts\python.exe .\desktop\build_windows.py --offline-assets <离线资源目录>
```

完整安装包的离线资源目录需要 `model/` 和 `libs/`。`model/` 使用 `Zoowr/opus-mt-en-zh-ct2-int8` 固定版本 `ab1bacf09e2b2666025328d0dbf109503df2cf95` 及其清单，在 `libs/` 放入 Windows x64 CPython 3.12 的 `ctranslate2==4.9.0` 和 `sentencepiece==0.2.3`。

可以从现有的 1.1.0、1.1.1 或 1.2.0 完整暂存目录构建更新包。

```powershell
.\.venv\Scripts\python.exe .\desktop\build_update.py <完整暂存目录>
```

## 许可证

本项目的应用源码按 GNU Affero General Public License v3.0 发布。第三方组件遵循各自的许可证。 [项目许可证](LICENSE) [第三方组件与源码](desktop/THIRD-PARTY.txt)
