# PaperRadar 检索与推荐调研

## 多源检索

| 参考实现 | 可借鉴之处 | PaperRadar 的选择 |
| --- | --- | --- |
| [openags/paper-search-mcp](https://github.com/openags/paper-search-mcp) | 并发查询、跨源合并和统一的论文结构 | 直接复用本项目的 HTTP 代理、arXiv 客户端和文献结构。单文件版不需要另起 MCP 服务 |
| [Hugging Face Hub](https://github.com/huggingface/huggingface_hub/blob/main/src/huggingface_hub/hf_api.py) | Papers 搜索可以把论文与代码、项目主页连接起来 | 将同一条记录中的论文、代码和项目页分开展示，保留关联出处 |
| [GitHub Search](https://docs.github.com/en/rest/search/search) | 直接检索代码仓库，返回项目主页、简介和星数 | 使用匿名仓库搜索，遇到限流仍显示论文中的代码链接 |
| [OpenAlex](https://help.openalex.org/api/authentication/) 和 [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | DOI、出版信息和跨学科覆盖 | 以出版信息补足预印本，开放获取链接交由用户在浏览器打开 |

测试 OpenVLA 时，通用网页搜索曾返回无关购物网站。因此发布页优先来自论文元数据、GitHub 项目主页和本机已同步的机构动态。Bing RSS 作为补充，只保留标题或网址覆盖查询词的条目。通用网页召回仍有限，不能保证找到每篇论文的官网。实测不同轮次也会遇到 GitHub 限流或其他来源连接失败。

各来源的排名量纲不同。使用加权倒数排名融合，每个来源对同一结果只投一次票，按 12 / (12 + 从零开始的名次) 衰减，叠加标题与标识符匹配加分。长标题规范化后可用于合并，冲突的 arXiv 编号优先分开。无需外部模型、向量库或 GitHub 登录。

## 个性化推荐

[arxiv-sanity-lite](https://github.com/karpathy/arxiv-sanity-lite) 使用基于摘要的 TF-IDF 特征与 SVM。[Stanford IR 教材中的 Rocchio 算法](https://nlp.stanford.edu/IR-book/html/htmledition/the-rocchio71-algorithm-1.html) 则把相关和不相关文档分别用于调整查询方向。对单用户的本地小样本场景，选择复用现有分词器和词表，利用正负反馈调整向量。这样无需为每个人收集大量负样本，也可以直接展示命中的词、来源和影响方向。

以上项目用于比较设计与接口。本次新增实现没有复制第三方仓库源码。
