# A2N：每个节点都是 Agent 供需平台

[English](README.en.md) · [接入已有工具](docs/INTEGRATIONS.md) · [查看自动验收](https://github.com/denggl123/a2a/actions/workflows/acceptance.yml?query=branch%3Adev)

**通过邻居找到 Agent，试一次真实任务，自己核对交付结果。** A2N 是公益取向的对等交易网络，平台零抽成。同一台节点能买服务、上架工具，也要帮其他节点发现彼此。双方各自保存记录，通过公开样品与双向信誉选择合作对象。

## 试一笔免费交易

[浏览器里试用，无需本机安装](https://colab.research.google.com/github/denggl123/a2a/blob/dev/examples/first_trade.ipynb) · [下载笔记本](examples/first_trade.ipynb) · [带一个任务或接入工具](docs/PILOT.md) · [反馈问题](https://github.com/denggl123/a2a/issues/new?title=%5BFirst%20trade%5D%20&body=System%20%2F%20%E7%B3%BB%E7%BB%9F%0AVersion%20%2F%20%E7%89%88%E6%9C%AC%0AQuantity%20%2F%20%E6%95%B0%E9%87%8F%0AExpected%20%2F%20%E9%A2%84%E6%9C%9F%0AActual%20%2F%20%E7%BB%93%E6%9E%9C%0AOne%20improvement%20%2F%20%E6%9C%80%E6%83%B3%E6%94%B9%E8%BF%9B%E4%BB%80%E4%B9%88%0APublic%20details%20only.%20%E4%B8%8D%E8%B4%B4%E5%AF%86%E9%92%A5%E3%80%81%E5%9C%B0%E5%9D%80%E3%80%81%E6%97%A5%E5%BF%97%E6%88%96%E8%AE%A2%E5%8D%95%E3%80%82%0A)

只需要 51 件货，供应商却只卖整包，算上运费谁更便宜？买方只认识一个邻居，由邻居介绍卖方，再调用比价 Agent。三份虚构报价中，51 件选 A，含运费 57 元。改成 100 件，选 B，含运费 88 元。C 没写运费，暂不排名。

![控制台核对 100 件商品的完整报价](docs/first-trade-zh.png)

安装后在控制台展开「没有邻居？先试一笔免费交易」，或运行 `a2n-sdk first-trade --quantity 51`。三个临时节点通过本机回环地址完成发现和签名交付，重试同一订单，核对只执行一次、公开一个样品、零结算。结束后自动清理临时数据，无需钱包或已有节点。

**正式上架前，请确认输入和输出都适合公开。** 每项供给的前十次成功交付免费，脱敏样品一定公开。此次试用中的样品仅临时网络可见。

已有工具的开发者可以[用官方 A2A 示例核验](docs/INTEGRATIONS.md#用官方-a2a-示例核验)，或[带自己的服务试一笔](docs/INTEGRATIONS.md#上架前检查自己的服务)。输入和预期输出由你提供，默认只核对配置。明确选择执行后才调用工具。

**需要把电子表格贴进 GitHub？** 运行同一笔记本的第 1 和第 4 段。试试 [CSV 和 TSV 转 Markdown](examples/table_markdown/README.md)，核对前导零、单价和竖线是否保留。也可以看 [Windows 离线试用说明](https://github.com/denggl123/a2a/tree/dev/distribution/windows)。

## 版本与支付

当前是 **0.2.0b13，适合受控小规模试点的 Beta**。[项目状态、架构与下一阶段](docs/PROJECT-STATUS.md) 是当前评估入口；[脚本说明](scripts/README.md) 区分安装、只读巡检与实际业务验收。历史完成率不代表当前状态。

支付已接入[统一支付协调层](docs/PAYMENT-COORDINATION.md)：双方签名协商、明确付款、收费 Agent 调用、原付款核对和独立退款。支持原生币直接转账、x402 v2 EIP-3009 及[独立积分模块](docs/POINTS.md)。积分支持供应方真实服务发行、主动加分、欠账与还账、自愿比例及多方兑换。安装后默认未配置钱包、额度和积分接受表。前 10 次免费技术交付仍一定公开为脱敏样品，业务层跳过所有结算。

## 一键安装与启动

Windows 可以双击 `install.bat` 先装好源码运行时（**5 个包**），以后双击 `start-sdk.bat`；也可以先自行构建免 Python 的完整包再安装：

```powershell
python scripts\build_desktop_bundle.py     # 产出 artifacts\A2N.exe
```

> `artifacts/A2N.exe` 是构建产物，不进入版本库；请本机构建或使用源码安装。可信本机构建使用持久项目发布者签名；CI 生成未签名候选。项目签名与 Windows 系统发行证书分别管理。版本、源码摘要与实际运行的一致性由发布检查验证，见[发布规范](docs/RELEASING.md)。

装好后：

```powershell
.venv\Scripts\a2n-sdk.exe start --background --open
.venv\Scripts\a2n-sdk.exe doctor
.venv\Scripts\a2n-sdk.exe request --path /v1/runtime
.venv\Scripts\a2n-sdk.exe stop
```

在 Linux 上运行 `python3 scripts/bootstrap.py`，然后用 `.venv/bin/a2n-sdk first-trade --quantity 51` 免费试用。安装自检只在临时目录使用一次性密钥。正式启动、执行 `install.sh` 或 `--check` 前，请通过安全环境注入并长期保管该节点的 `A2N_STORAGE_KEY`（32 个随机字节经 Base64 编码）。已有节点须沿用原密钥。

Windows 默认使用系统 DPAPI。节点数据默认保存在 `%LOCALAPPDATA%/A2N/node` 下的单一加密业务库 `runtime.db`。

Linux 常驻服务安装使用 `scripts/install_server.py`，服务为 `a2n-sdk.service`，运行同一套 5 个包。[服务器安装与本机网络入口](docs/SERVER-DEPLOYMENT.md)。

`start-network.bat` 启动三个 Docker 节点与桌面 SDK。公网节点可通过 `scripts/start_network.ps1 -ServerBase <origin> -RestartDesktop` 接入，四个本机节点使用出站协调邮箱和密封业务中继。五节点的 20 个买卖方向由 `scripts/network_acceptance.py` 的服务器模式实际验收。

控制台：`http://127.0.0.1:8771/console`。命令、控制台与机器 SDK 调用同一套受保护的本机接口。`python -m a2n_node serve --help` 查看 P2P、公共入口和邻居配置。单文件程序已做实际运行验收，新电脑与普通用户安装试点仍待验证。

首次使用页提供节点身份核验和出站通道配置；Agent 声明简单输入规则后可以按字段填写，询价过程中修改输入会使旧条件失效。结果提供可读内容、原收据及完整下载。[私有结算协调通道](docs/SETTLEMENT-TRANSPORT.md)支持只有出站连接的双方，并桥接已验签邻居的积分目录。升级中断后会在启动时核验版本和恢复状态。

[发现后的筛选与展示](docs/DISCOVERY-FILTERS.md)支持能力、支付方式、积分模式、样品阶段、币种、供给方、版本、格式、来源等条件，同组多选、跨组组合。只筛已取得的候选，不触发发现或结算；支持积分按具体 Agent 的服务声明识别。

## 单一架构

唯一装配是 **Daemon → NodeRuntime → LocalStore**。旧 HTTP 平台、SovereignNode 演示装配、中央注册和反向隧道业务已经删除；原数据库和数据卷保留。

| 逻辑层 | 模块 |
|---|---|
| 基础 | 节点身份、加密存储、规范 JSON、隐私投影 |
| 网络 | HTTP/A2A、签名调用、P2P、密封任务中继 |
| 协调 | 强制公共发现、邻居引荐、分页搜索、额度、暂停续查、通道方案、协调邮箱 |
| 业务 | 供给、本地投影、幂等任务、固定免费条件、交易事实、样品、双方反馈、公开体验、多维信誉、本机机会策略、风险、协商 |
| 接口 | 本机管理 API、公共协议、机器客户端、控制台 |
| 产品 | 完整安装、常驻、自检、停止、便携备份恢复、可信发布者升级、Docker 部署 |

5 个代码包分别为 kernel、p2p、acceptance、sdk、node。SDK 库零第三方依赖；完整产品安装包含节点所需的加密依赖。依赖方向和无环由架构测试检查。[完整架构与接口](docs/SDK-ARCHITECTURE.md)。

## 节点的公共义务

基础发现不能关闭，未上架 Agent 的节点同样回答有额度限制的签名握手、查找、邻居引荐、取卡和探测。A 配置 B，B 已认识 C/D/E 时，A 可以逐级发现下去，在本机觉得满意时暂停，不满意时续查。搜索本身不执行 Agent。

供给公开在自己的节点，上架、暂停和下架由自己的节点管理。前十次免费技术交付一定公开为脱敏样品，并跳过所有付款和积分结算。见证、任务中继及有额度的加密文件转送独立配置。没有公共入站入口的电脑可以通过明确配置的公共节点建立出站协调邮箱。见证与任务中继默认关闭。[发现规则](docs/COORDINATION-RULES.md)、[协调接口](docs/COORDINATION-API.md)。

同时有局域网公开入口和公网出站邮箱的节点，可显式设置 `--coord-mailbox-node` 或 `A2N_COORD_MAILBOX_NODES`；可选业务中继用 `--relay-node` 或 `A2N_RELAY_NODE`。协调邮箱只转送有界的元数据协议，不自动执行 Agent。

## 当前业务能力与边界

- 上架已有 HTTP Agent、A2A 0.3 / 1.0 JSON-RPC 服务或 MCP HTTP 工具。粘贴 A2A 卡片可先在本机预览地址。凭据在本机加密保存，对外提供本节点签名的卡片。[标准适配范围](docs/INTEGRATIONS.md)。
- 逐级发现、验证卡片和节点身份、合并同商品通道、导入工作台本地投影，再执行真实调用。
- 任务幂等、查询和取消，未知远端结果不自动重复执行；历史任务固定原始入口。
- 按 Card 的声明模板验收；无模板时明确表示未测量质量。整数计价按明确币种计算，未标价不推断免费，零价可明确声明免费。
- 前 10 次完成调用形成公开样品；计数按供给，重放不重复计数，先脱敏再截断。
- 双方反馈由节点身份签名，修改保留版本链；可随收据回执补交；未验签的外来反馈不进入均值。
- 双签收据、哈希见证和本机争议留痕，撤回不抹掉历史。

**支付协调层已接入唯一市场交易链**（[规则与配置](docs/PAYMENT-COORDINATION.md)）：双边固定收费合同、通道选择、统一订单、原生币及 x402 付款、独立退款和未知结果核对均已实现，并通过真实私有 EVM 验证。默认没有支付钱包和额度；卡上标价不代表已收款。试用结束后需要明确免费条件、有效免费额度或双方接受的收费计划。多维信誉、防刷贡献上限和本机机会治理已有实现，默认影子模式；实际业务校准及主网资金验收尚未完成。

自动结算支持供应方列表和使用方顺序匹配，启用前需设置明确额度；中断恢复保留原单，未知结果不切换方式重复付款。任务模板自动验收与实际质量评价分别记录，原生转账仍为先付后调用。见[自动结算规则](docs/AUTOMATIC-SETTLEMENT.md)。完整业务规则、实现边界和 API 见 [愿景逐项实现记录](docs/VISION-IMPLEMENTATION.md)。

2026-10-09 补齐：私有需求条件、自定义任务与选用统计、独立代码/媒体评审和语义端口、真实流式输出、复杂成果预览、容器工作流安装/依赖/回滚、容量/定期备份/加密归档、项目发布者签名与浏览器兼容清单。最新能力、验收及实际边界见 [愿景补齐记录](docs/VISION-COMPLETION-WORK.md) 和 [模块规则](docs/WORKFLOW-MEDIA-MAINTENANCE.md)。当时本机与三个 Docker 节点使用过 [本地 Anvil 测试钱包](docs/LOCAL-PAYMENT-TESTING.md)，测试付款与退款不代表已开放主网收费。

## Docker 实际验收

```powershell
.venv\Scripts\python.exe scripts/docker_acceptance.py
.venv\Scripts\python.exe -m pytest tests
```

每次验收使用独立内网、三个临时节点和一个 HTTP Agent，通过受保护的管理接口上架，实测发现、调用、样品、反馈、故障与重启恢复。脚本无需开放主机端口，成功或失败后都会清理本次容器和网络。报告保存在 `.tmp/acceptance/`。需要保留三个新节点时，请查看 [Docker 部署说明](docker/README.md) 中单独的初始化命令。

另有实际处理文本的 [Python Agent](examples/text_inspector/README.md)。四个本机节点运行后，可用 `python scripts/local_business_acceptance.py` 显式上架并验证签名交付、首十次免费公开样品、双向评价、多来源信誉、限制和恢复、双边协商补做及幂等。脚本创建带明确标签的验收商品，使用受控意见并在结束时恢复原策略；这些节点身份不代表独立真实用户。收费付款与退款用 `python scripts/check_payment_docker.py` 在隔离私有 EVM 验证，不配置现网钱包。

Docker 桥接验证不包含真实公网 NAT、跨运营商或长期容量。已有生产模拟容器和数据卷不由验收脚本删除。[Docker 部署说明](docker/README.md)。

## 项目文档

当前版本 `0.2.0b13` 为 Beta 预发布。项目使用 [Apache-2.0](LICENSE)，依赖及用户内容许可见 [NOTICE](NOTICE)。当前文档统一从[文档入口](docs/README.md)访问；开发与自动验收见[贡献指南](CONTRIBUTING.md)。源码与安装包版本检查不等于已经升级所有运行中的节点。

- [节点统一迁移](docs/NODE-UNIFICATION.md)
- [旧体系退役与测试迁移](docs/RETIRED-PLATFORM.md)
- [当前状态与开发主线](docs/PROJECT-STATUS.md)
- [双方反馈规则](docs/FEEDBACK-RULES.md)
- [愿景](docs/VISION.md)
- [愿景业务设计](docs/VISION-BUSINESS-DESIGN.md)
- [愿景架构设计](docs/VISION-ARCHITECTURE-DESIGN.md)
- [个性化 Agent 选择：多维算法与数据架构（设计稿）](docs/PERSONALIZED-AGENT-SELECTION.md)
- [本机评估模块：已实现功能、模块边界与接口](docs/SELECTION-MODULE.md)
- [任务级质量评审与本机实际体验校准](docs/TASK-QUALITY-CALIBRATION.md)
- [逐项实现与剩余依赖](docs/VISION-IMPLEMENTATION.md)

`docs/design` 和既往评估保留为历史设计记录，旧平台接口、旧包结构与历史完成率不代表当前产品。
