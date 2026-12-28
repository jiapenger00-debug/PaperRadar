# 更新记录

## PaperRadar v1.1.0

- 多源搜索可以并行查找论文、代码仓和发布页，查看各来源状态并选择性收藏。
- 新增「为你推荐」与研究兴趣画像，根据搜索和阅读行为调整排序，支持纠正反馈、暂停、移除和清空。
- 收藏内容直接参与推荐排序。搜索后主动打开、下载或收藏的论文优先影响推荐，可查看同作者、同机构或内容相似等依据。
- 论文卡片支持星标收藏，并可通过已配置的模型自动生成一句中文摘要。生成结果缓存在本机。
- 保留原有 arXiv 检索和今日精选入口。多源搜索和兴趣学习无需配置模型密钥。

## PaperRadar v1.0.0

下载下方的 **PaperRadar.exe**，放进可写文件夹后双击运行。Windows x64 单文件版无需安装 Python。首次启动会打开中文配置向导，可以跳过 AI 和飞书。

- 追踪 arXiv 与机构官网，按研究方向、重点机构与收藏偏好推荐论文。
- 在 PDF 里划词或复制即可查看中文，支持术语表和双语高亮。
- 用 Markdown 保存笔记，按需使用全文精读、提图、论文对比和飞书同步。
- 从设置中心测试连接、管理密钥、下载文库备份。每日精读和自动发布默认关闭。

**升级**　先备份文库并退出托盘程序，再替换原目录中的 EXE。保留原来的 `data` 和 `.env`。仅分享 EXE 即可。

**校验**　Windows 版未做代码签名。下载同一版本的 `SHA256SUMS.txt`，在 PowerShell 中运行 `Get-FileHash .\PaperRadar.exe -Algorithm SHA256`，核对哈希值。

[使用指南](https://github.com/jiapenger00-debug/PaperRadar/blob/main/docs/guide.md) · [反馈问题](https://github.com/jiapenger00-debug/PaperRadar/issues)
