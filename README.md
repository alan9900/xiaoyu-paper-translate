# 小雨论文翻译

<img src="web/xiaoyu.png" alt="小雨论文翻译图标" width="80" height="80">

本地英文论文翻译工作台。PDFMathTranslate-next 生成简体中文译文，PDF.js 分别显示原文和译文，并同步页码和滚动位置。双语 PDF 将每一页的原文放在左侧、译文放在右侧。

## Windows 版

- **首次安装**下载完整安装包，其中包含本地英译中模型。 [Windows x64 完整安装包](https://github.com/alan9900/xiaoyu-paper-translate/releases/download/v1.2.0/Xiaoyu-Paper-Translate-1.2.0-Windows-x64-Setup.exe)
- **已有 1.1.0 或 1.1.1**先关闭软件，再运行更新包。 [1.2.0 更新包](https://github.com/alan9900/xiaoyu-paper-translate/releases/download/v1.2.0/Xiaoyu-Paper-Translate-1.2.0-Update.exe)

安装和更新会创建桌面快捷方式。安装文件未做数字签名，两个文件的 SHA-256 校验值可在发行页面下载。 [1.2.0 发行页面](https://github.com/alan9900/xiaoyu-paper-translate/releases/tag/v1.2.0)

从桌面或开始菜单打开软件。在首页拖入论文 PDF，开始翻译后可查看进度。完成后点“查看译文”，可以同步阅读原文和译文并导出双语 PDF。右上角“翻译设置”可选择自己的 OpenAI 兼容 API、免 Key 的免费云端或内置本地离线模型。“翻译记录”可重开本机保存的译文。旧版保存完整的结果可以读取，旧版文件名以“旧版翻译”显示。

安装默认为当前 Windows 用户。翻译记录、设置和 BabelDOC 缓存位于 `%LOCALAPPDATA%\XiaoyuPaperTranslate`。翻译方式、API 地址和模型名会保存在本机。API Key 仅保留在本次打开软件期间的内存和翻译请求中。安装目录中的 `开源组件与源码.txt` 可查阅主要第三方组件和对应的源码归档。

PDF 解析、版面识别、公式保护和回排均在本机进行。免费云端将待译文字发给 PDFMathTranslate-next 的社区转发服务和硅基流动，使用受对方的额度和限流约束。1.1.1 并行获取服务配置并短时复用探测结果，正文和术语提取共享连接。本地离线用 CPU 运行内置的英译中模型，适合快速粗读，术语和对应公式仍可回查原文。自己的模型接口报告用量时，任务完成后会显示 Token 数。

使用同一张样例和同一套计数口径，自动术语提取开启时共发出 24 次请求，关闭后为 15 次。用 `o200k_base` 估算的输入与输出合计从 16,199 Token 降到 9,526 Token。实际用量随 PDF、模型和供应商计数方式变化。

## 开发工作台

在 Windows PowerShell 中进入项目目录后执行下列命令。首次运行需要 `uv` 和 Node.js 24，脚本会安装锁定的 Python、PDFMathTranslate-next 和 PDF.js 依赖。

```powershell
.\start.ps1
```

打开 [本地工作台](http://127.0.0.1:8767)。可以拖入 PDF，或点击投递区选择文件。论文第 2 页的测试样例位于 `samples/`。

填写兼容 OpenAI Chat Completions 的 API 基础地址、API Key 和供应商提供的模型名。基础地址通常以 `/v1` 结尾。使用本机免鉴权的兼容服务时，可把 API Key 留空。开始翻译后，在首页查看进度。完成时点“查看译文”。API Key 不写入项目文件，原文和译文保存在本机 `.workbench/jobs/`，待译文本发给表单中选定的服务。

启动脚本默认监听 `127.0.0.1:8767`。本机端口冲突时可用 `./start.ps1 -Port 8770`。BabelDOC 首次翻译时会下载版面模型和字体，之后使用其本地缓存。

## 第 2 页实测

样例来自 Ahn、Song 与 Min 的 *Multiobjective Optimization of a Traction Motor in Driving Cycles Using a Coupled Electromagnetic–Thermal 1D Simulation*，2023，截取第 2 页用于验收。原文与运行生成的中文译文、双语 PDF 分别位于 `samples/` 和 `output/pdf/`。公开样例使用 PDFMathTranslate-next 2.10.2、BabelDOC 0.7.1 和 SiliconFlow Free 翻译。 [原文及 CC BY 许可](https://doi.org/10.1155/2023/8854778)

| 检查项 | 结果 |
| --- | --- |
| 插图 | 流程图的框线和箭头保留，热模型插图的像素内容与原图一致，尺寸和位置相同。两处图注已翻译。 |
| 表格 | 三张表的行列布局和横线保留。表 2、表 3 的个别单位和下标被重新排开，表 1 的部分电机缩写被改写，阅读时可对照左栏。 |
| 公式 | 流程图菱形框里的主公式保留，部分行内下标的间距改变。 |
| 双栏 | 正文保持两栏，译文在各自栏内重排。单页中英对照导出约为 1,199.96 × 799.99 pt。 |

网页验证包括选择 PDF、同步滚动开关、双向滚动、缩放和下载。自定义 API 链路通过本机测试接口转发到同一免费翻译服务验证，浏览器端填写的地址、Key 和模型名均参与请求。整篇论文的翻译质量另需用更多页面验证。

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

可以从现有的 1.1.0 或 1.1.1 完整暂存目录构建更新包。

```powershell
.\.venv\Scripts\python.exe .\desktop\build_update.py <1.1.x完整暂存目录>
```

## 许可证

本项目的应用源码按 GNU Affero General Public License v3.0 发布。第三方组件遵循各自的许可证。 [项目许可证](LICENSE) [第三方组件与源码](desktop/THIRD-PARTY.txt)
