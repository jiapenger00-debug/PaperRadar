<div align="center">

<img src="static/logo.svg" alt="PaperRadar" width="82" height="82">

# PaperRadar · 论文雷达

**追踪 AI 研究进展，在原文旁读中文，把高亮、图表和想法整理成一篇笔记。**

面向具身智能、VLM、训练与推理优化的本地论文工作台

[![下载 Windows 版](https://img.shields.io/badge/Windows_x64-下载_PaperRadar.exe-315EF6?style=for-the-badge)](https://github.com/jiapenger00-debug/PaperRadar/releases/latest/download/PaperRadar.exe)
[![版本](https://img.shields.io/github/v/release/jiapenger00-debug/PaperRadar?style=for-the-badge&label=Release&color=137b69)](https://github.com/jiapenger00-debug/PaperRadar/releases/latest)
[![许可](https://img.shields.io/badge/License-MIT-475569?style=for-the-badge)](LICENSE)

[快速开始](#快速开始) · [功能一览](#功能一览) · [使用指南](docs/guide.md) · [更新记录](CHANGELOG.md) · [反馈问题](https://github.com/jiapenger00-debug/PaperRadar/issues)

</div>

![在 PDF 原文上选中一段，右侧直接显示译文与术语对照](docs/images/reader.png)

<p align="center"><sub>在原文上拖选，或按 Ctrl+C 复制。译文、术语和双语高亮都在右侧。截图使用独立演示文库中的示例论文、笔记和译文。</sub></p>

## 快速开始

1. [下载 PaperRadar.exe](https://github.com/jiapenger00-debug/PaperRadar/releases/latest/download/PaperRadar.exe)，放进一个可写的独立文件夹，双击运行。Windows x64 单文件版无需安装 Python。
2. 在浏览器打开的向导里选择研究方向和重点机构。**AI 和飞书都可以跳过**，检索、下载、阅读、分类和本地笔记无需 API Key。
3. 进入「多源搜索」，输入 `OpenVLA` 或「灵巧操作」，切换查看论文、代码仓和发布页。点「加入文库 → 文库详情」可以收藏、分类和下载有 PDF 来源的论文。

> 「研究线索」从 1.2.0 开始提供，「文库工具」在 1.6.0 分支加入。上方下载链接指向最近的正式版。若版本低于 1.6.0，可按[源码运行](#从源码运行)步骤体验当前分支。

如果想让第一篇论文直接出中文，打开左下角 **设置中心 → AI 服务与术语**，填入自己的密钥，点「测试模型连接」并保存。已有文库可从「设置中心」重新打开向导。

<details>
<summary><b>查看首次配置向导</b></summary>

![配置模型、测试连接和选择是否启用备用服务](docs/images/setup.png)

</details>

## 功能一览

| 想做什么 | 从哪里开始 | 可以做什么 |
| --- | --- | --- |
| 追一项工作的原文和实现 | 多源搜索 | 同查 arXiv、HF Papers、OpenAlex、Crossref、GitHub、Bing 和本地机构记录，分开浏览论文、代码与网页 |
| 从榜单追到研究团队 | 研究线索 → 评测榜单 | 按 RoboDojo、RoboTwin 赛道查看方案，分辨版本原文、同系列和团队其他工作 |
| 读综述，找关键论文 | 研究线索 → 前沿综述 / 综述引用 | 查看近期综述，优先找出多篇综述共同引用的工作，回到参考文献核对 |
| 订阅社区论文集 | 研究线索 → GitHub 清单 | 添加公开的 Awesome 清单，按 arXiv 编号去重，查看多份清单交叉收录的论文 |
| 按阅读兴趣发现论文 | 为你推荐 → 兴趣画像 | 查看研究方向、匹配词和依据，调整画像权重，通过「感兴趣」「少推荐」纠正排序 |
| 跟踪研究进展 | 重点发布 / 机构追踪 | 查看公司、实验室和高校的论文、技术报告、项目与模型更新 |
| 找到值得读的论文 | 今日精选 | 调整方向、机构、收藏相似度、社区热度、引用和代码等权重，查看推荐理由 |
| 找回原文中的一句话 | 搜索框右侧「本地」→ 全文检索与问答 | 按页搜索本机 PDF，回跳原文，核对证据后再问模型 |
| 整理论文 | 我的文库 → 文库工具 | 导入、批量下载、分类、智能文件夹与历史版本 |
| 梳理研究方向 | 文库工具 → 研究专题 | 查看时间线、代表作、方法和榜单，导出 Markdown 或预览后发布到飞书 |
| 关注一篇论文 | 卡片「…」→ 关注更新 | 在文库工具中检查版本、代码、权重和可能的后续工作 |
| 交换书目 | 文库工具 → 书目互通 | 从本机 Zotero 读取，导入导出 BibTeX 和 RIS，复制引用或打包笔记 |
| 读懂原文 | 阅读 PDF | 划选即译、复制时译、手动翻译、术语对照、双语高亮和截图 |
| 整理实验与方法 | Markdown 编辑器 → AI 精读 | 抽样或全文精读，核对引文，提取架构图和实验图 |
| 比较多篇工作 | 论文对比与问答 | 最多对比 5 篇，先看本地检索出的证据，再决定是否交给模型回答 |
| 分享研究笔记 | Markdown 编辑器 → 飞书云文档 | 选知识库或云空间，预览发布，比较云端变更，保留私密段落 |
| 每天学一篇 | 每日论文学习 | 按偏好选 1 至 3 篇并生成本地草稿，按需开启定时任务和飞书自动发布 |

### 从榜单到团队论文

进入 **研究线索**，点击「更新线索」。选中一个方案，再把「全部关联」切到「本方案」或「团队其他工作」。如果某个新版本还没有公开原文，可以用行末的放大镜继续多源搜索。

![研究线索展示 RoboDojo 的方案、团队、成绩和可以核对的技术资料](docs/images/research.png)

<p align="center"><sub>独立演示文库，榜单快照日期为 2026-12-29。关联篇数随本机已收录的资料而变化。</sub></p>

在本地搜索试试 `具身智能综述` 和 `具身智能综述引用`。前者找综述，后者找这些综述引用过的工作。点开论文卡片上的线索可以核对出处。更多操作见[研究线索指南](docs/guide.md#研究线索)，推荐权重与局限见[检索和推荐设计](docs/retrieval.md)。

### 从一段高亮到一篇笔记

在 PDF 侧栏保存双语高亮，打开 Markdown 编辑器插入原文、页码和译文。公式、表格、图片可以实时预览。按 **Ctrl+S** 保存，之后可查看历史版本、打包导出或发布到飞书。

![暗色模式下，左侧编辑 Markdown，右侧实时预览公式与实验对比表](docs/images/notes.png)

## 配置与隐私

多源搜索只将检索词发给勾选的联网来源。兴趣画像在本机学习，使用搜索、选阅、阅读时间与反馈，不使用笔记和高亮正文。可在「为你推荐 → 兴趣画像」暂停或清空。更新研究线索会联网读取公开榜单、订阅的仓库和论文信息。主动关注词在本机参与筛选，不会被拼入自动检索请求。详见[检索和推荐设计](docs/retrieval.md)。

| 使用范围 | 需要准备 |
| --- | --- |
| 本地阅读与管理 | 可写文件夹。联网检索和下载需要网络，部分机构官网需要 Chrome 或 Edge |
| 翻译、精读和问答 | 自备 MiniMax、DeepSeek、OpenAI 或兼容 Chat Completions 的 HTTPS 服务。可选 MiniMax 优先、DeepSeek 备用 |
| 飞书云文档 | 自建应用的 App ID、App Secret，以及目标目录和文档的对应权限 |
| 定时学习 | 开启计划并保持程序运行。默认关闭，自动发布需另行选择 |

- **数据位置**　默认文库在 EXE 同目录的 `data` 中。设置中心可下载 ZIP 备份，包含私密笔记。分享软件时只需发送单个 EXE。
- **密钥保存**　Windows 版支持系统凭据管理器。也可使用明文 [配置模板](.env.example)，复制为 `.env` 后按需填写，勿对外分享。
- **外部请求**　开启 AI 功能会向所选服务发送相应原文或问答证据，可能产生费用。全文精读会分段发送可提取的论文文本。启用备用服务后，同一内容也可能发给 DeepSeek。发布到飞书前请核对预览。
- **核对结果**　术语表和引文匹配有助于检查输出。模型仍可能误读结论，扫描件需要先做 OCR，复杂图表可能需要手动截图。

## 常见问题

<details>
<summary><b>关掉网页后还会运行吗？</b></summary>

Windows 版在系统托盘继续运行。右键图标可以重新打开网页、查看数据目录或退出。退出程序后定时任务暂停。

</details>

<details>
<summary><b>怎么升级或换电脑？</b></summary>

在「设置中心 → 数据与版本」下载 ZIP 备份。从托盘退出旧版后，把新 EXE 放回原目录即可沿用文库。换电脑时按[备份与迁移说明](docs/guide.md#备份与迁移)恢复，并重新配置凭据。

</details>

<details>
<summary><b>第一次同步慢，或者搜不到机构的技术报告怎么办？</b></summary>

先在「设置中心 → 基础设置」检测 arXiv 连接，到「同步设置」查看各来源的进度与错误。机构官网可能单独发布报告，可在「重点发布」查找。部分来源会限流或缺少机构署名，收录范围会受影响。

</details>

## 从源码运行

使用 Python 3.10 或更新版本。Windows 用户也可以双击 `start.cmd`。

```powershell
git clone --branch feature/research-evidence https://github.com/jiapenger00-debug/PaperRadar.git
cd PaperRadar
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe serve.py --port 8765
```

访问 [本机文库](http://127.0.0.1:8765)。更多细节见[构建 Windows 版](docs/guide.md#重新构建-windows-exe)和[测试说明](docs/guide.md#数据与代码)。

## 致谢与许可

项目采用 [MIT 许可](LICENSE)。检索与存储部分改编自 [arxiv-sanity-lite](https://github.com/karpathy/arxiv-sanity-lite)，阅读器使用 [PDF.js](https://github.com/mozilla/pdf.js)，飞书转换基于 md2feishu2md。详见[来源与许可](docs/guide.md#来源与许可)。
