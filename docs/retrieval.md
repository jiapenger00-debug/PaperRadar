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

### 学习与排序

1. 同一搜索词 10 分钟内去重。PDF 仅在窗口有焦点且标签可见时累计阅读，每 15 秒记录一次，90 秒无操作暂停，单篇计入上限 15 分钟。
2. 标题、标题词组和摘要前 2200 个字符构成稀疏 TF-IDF 向量。单篇只保留最强的 60 个特征。给标题更高权重，限制罕见词的影响。未使用向量 API。
3. 正向与负向样本分别加权聚合。搜索、有效阅读、已读、高亮与主动反馈的半衰期依次为 14、45、45、60 和 90 天。重复搜索和超长阅读的增益递减。负反馈会覆盖同一篇的阅读信号，候选文章自身的正向贡献会被扣除。
4. 在原有的方向、机构、收藏相似度、社区、影响和代码分数上混入画像匹配分。根据有效正向证据量调整影响，负面相似度单独扣分。「为你推荐」用 0.05 宽的匹配度区间分组，降低热门但弱相关条目排在强匹配论文之前的概率。

这些参数为本地启发式初值。检验时可在临时文库中分别输入一个研究方向，对比学习前后前十条标题或摘要的命中数。词项命中不能代表论文质量，也无法替代长期用户反馈。单元测试覆盖时间衰减、正负反馈、冷启动、阅读计时去重和暂停清空。

以上项目用于比较设计与接口。本次新增实现没有复制第三方仓库源码。
