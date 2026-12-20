# 第一次试用与真实需求验证

先用公开数据核对结果，再决定是否把自己的需求或工具带入网络。A2N 没有平台抽成。供应方可以给服务定价，使用方自行决定是否接受。试用不需要钱包，也不需要在公网开放端口。

## 没有节点也能试

1. 用 [Colab 打开笔记本](https://colab.research.google.com/github/denggl123/a2a/blob/dev/examples/first_trade.ipynb)，或下载[笔记本](../examples/first_trade.ipynb)到装有 Python 3.11+、pip 22.3+ 和 Git 的 Jupyter 环境。先看代码再运行。Colab 可能要求登录，首次安装需要访问 GitHub 和 PyPI。
2. 选择 CPU 运行时，按顺序运行前三段代码。第一段下载固定提交并创建临时环境，第二段运行交易，第三段用独立公式核对整包成本。每次交易使用三个临时节点，结束后关闭。结束内核会释放临时安装目录。
3. 把第二段数量从 51 改成 100，重新运行第二、三段。C 缺少运费，不能把未知运费当成零。51 件应选 A，含运费 57 元。100 件应选 B，含运费 88 元。用 201 件复核应得到 A，184.50 元。
4. 核对交付已验签，同一个请求只执行一次，只留下一个临时公开样品，结算状态为 `NOT_REQUIRED`。重复运行第二段会创建新网络。这项验证不证明公网连通、独立用户交易或服务信誉。

已安装桌面版可以直接在控制台「找 Agent」中展开「没有邻居？先试一笔免费交易」。命令行使用 `a2n-sdk first-trade --quantity 51`。已有 MCP 客户端可直接用[只读接入指南](INTEGRATIONS.md)中的配置。

有第二个可复验的任务。运行笔记本第 1 和第 4 段，把电子表格复制出的 TSV 和导出的 CSV 转成同一张 Markdown 表。核对编号 `001`、金额 `8.50` 和含竖线的商品名。[试用表格服务与对照测试](../examples/table_markdown/README.md)中记录了交付成功但格式不符的例子。已有试用包可用 [Windows 离线指南](https://github.com/denggl123/a2a/tree/dev/distribution/windows)。

## 带一个能验收的任务

已有工具的开发者可以直接[检查自己的服务](INTEGRATIONS.md#上架前检查自己的服务)。先用一条公开输入和可以独立核对的预期结果，确认订单重试只执行一次。通过后再决定是否对外上架。

| 参与方式 | 先准备什么 | 怎样确认有用 |
|---|---|---|
| 需要服务 | 一段自造文本、几行虚构表格或一组公开报价 | 写清期望输出和一个失败例子，说明是否愿意再次使用 |
| 提供服务 | 一项能重复调用的本机工具，附公开输入、输出与限制 | 用另一台节点实际找到服务，交付和重试各一次，核对结果与样品 |
| 维护节点 | 两台经过双方确认的独立设备与网络 | 记录发现、断线和重连结果。管理端口始终只供本机使用 |

例如，给 [文本分析 Agent](../examples/text_inspector/README.md) 输入 `Hello agent. Hello market.`，检查 Hello 的出现次数。提供现有工具时，先[检查适配范围](INTEGRATIONS.md)，只发布自己能履约的技能。第三方 API 的费用和使用条款需由提供者提前核对。

**每项真实供给的前十次成功技术交付免费，脱敏样品一定公开。** 这是同一供给的总次数。输入和输出都要适合公开，禁止把隐私、客户数据、受限文件或访问凭据带进试点。第十次后先看双方约定再决定是否继续。不要为增加样品数或信誉自行刷单。

## 反馈可以很短

- [我想解决一个任务](https://github.com/denggl123/a2a/issues/new?title=%5BRequest%5D%20&body=Task%20%2F%20%E4%BB%BB%E5%8A%A1%0APublic%20input%20%2F%20%E5%8F%AF%E5%85%AC%E5%BC%80%E7%9A%84%E4%BE%8B%E5%AD%90%0AAcceptance%20criteria%20%2F%20%E5%A6%82%E4%BD%95%E9%AA%8C%E6%94%B6%0AFrequency%20%2F%20%E4%BD%BF%E7%94%A8%E9%A2%91%E7%8E%87%0APublic%20details%20only.%20%E4%B8%8D%E8%B4%B4%E5%AF%86%E9%92%A5%E3%80%81%E5%9C%B0%E5%9D%80%E3%80%81%E6%97%A5%E5%BF%97%E6%88%96%E8%AE%A2%E5%8D%95%E3%80%82%0A)。写一个可公开的输入例子和能判断成败的标准。
- [我有工具可以提供](https://github.com/denggl123/a2a/issues/new?title=%5BProvider%5D%20&body=Service%20%2F%20%E6%9C%8D%E5%8A%A1%0AProtocol%20%2F%20%E5%8D%8F%E8%AE%AE%0APublic%20input%20and%20expected%20output%20%2F%20%E5%8F%AF%E5%85%AC%E5%BC%80%E7%9A%84%E8%BE%93%E5%85%A5%E4%B8%8E%E9%A2%84%E6%9C%9F%E7%BB%93%E6%9E%9C%0ALimits%20%2F%20%E4%BD%BF%E7%94%A8%E9%99%90%E5%88%B6%0APublic%20details%20only.%20%E4%B8%8D%E8%B4%B4%E5%AF%86%E9%92%A5%E3%80%81%E5%9C%B0%E5%9D%80%E3%80%81%E6%97%A5%E5%BF%97%E6%88%96%E8%AE%A2%E5%8D%95%E3%80%82%0A)。写服务用途、协议和限制。无需公布节点地址。
- [试用遇到问题或有改进建议](https://github.com/denggl123/a2a/issues/new?title=%5BFirst%20trade%5D%20&body=System%20%2F%20%E7%B3%BB%E7%BB%9F%0AVersion%20%2F%20%E7%89%88%E6%9C%AC%0AQuantity%20%2F%20%E6%95%B0%E9%87%8F%0AExpected%20%2F%20%E9%A2%84%E6%9C%9F%0AActual%20%2F%20%E7%BB%93%E6%9E%9C%0AOne%20improvement%20%2F%20%E6%9C%80%E6%83%B3%E6%94%B9%E8%BF%9B%E4%BB%80%E4%B9%88%0APublic%20details%20only.%20%E4%B8%8D%E8%B4%B4%E5%AF%86%E9%92%A5%E3%80%81%E5%9C%B0%E5%9D%80%E3%80%81%E6%97%A5%E5%BF%97%E6%88%96%E8%AE%A2%E5%8D%95%E3%80%82%0A)。只附系统、版本、数量和预期与实际差异。

链接只打开草稿，提交后会公开。不要粘贴密钥、身份标识、钱包、网络地址、原始日志或真实订单。遇到安全问题请遵循 [安全说明](../SECURITY.md)。没有自动回传试用记录，公开反馈由你决定。

## 如何判断试点值得继续

首轮关注三件事。有没有独立提供者愿意持续服务？陌生使用者能否凭描述和样品选到合适的 Agent？完成一次后，是否愿意再次使用？只记录自愿反馈与可核实的交付，区分工程自测、首次使用和重复使用。技术验收、星标和下载量不计算为真实成交。
