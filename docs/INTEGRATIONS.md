# 已有 Agent 接入与标准适配

所有适配都转成同一 `AgentBinding` 和本节点签名公共 Card，调用继续经过现有任务日志、免费样品、验收、支付协调、评价与争议。适配器只负责传输和结果转换，没有第二套市场业务。

## 用现成工具验证接入

在独立的 Python 3.11+ 环境中先安装 A2N 五个包，从项目根目录执行以下命令。可选的 MCP Everything 验证需要 Node.js 24+。

```sh
python -m pip install -r examples/interop/requirements.txt
python examples/interop/check.py
npm install --prefix .tmp/mcp-reference --no-save --ignore-scripts --no-audit --no-fund @modelcontextprotocol/server-everything@2.4.1
python examples/interop/check.py --everything .tmp/mcp-reference/node_modules/@modelcontextprotocol/server-everything
```

[验证程序](../examples/interop/check.py) 使用 [A2A Python SDK](https://github.com/a2aproject/a2a-python) 1.4.1 的 0.3 兼容端点和独立的 1.0 端点做词数统计，另测带租户的任务查询与取消。MCP Python SDK 2.3.0 以 Streamable HTTP 的 JSON 和 SSE 两种模式提供整包计算。可选验证会原样启动 [MCP Everything 参考服务器](https://www.npmjs.com/package/%40modelcontextprotocol/server-everything)，只上架并调用 `get-sum`，核对 17 + 25 = 42。

每轮使用临时回环节点。预览和询价必须零执行，签名交付后重试同一订单，要求上游执行一次、样品一个、零结算。可选依赖不会进入桌面运行时。正式上架前请人工检查公开描述和样例。A2N 投影卡片时会去除标准路由、认证与签名字段，自由文本仍可能含有私人信息。

### 用官方 A2A 示例核验

在上述独立环境里，先审阅 [A2A 官方 Hello World 的固定版本](https://github.com/a2aproject/a2a-samples/tree/81e5f1bec7f6e47ff3e48ad4c3d405479337e002/samples/python/agents/helloworld) 和[检查脚本](../examples/interop/check_official_a2a.py)。示例只监听本机 9999 端口，请确保它空闲。

```sh
python examples/interop/check_official_a2a.py --download --execute
```

移除 `--execute` 仅下载并核对两个源文件的 SHA-256。也可用 `--source-dir 目录` 替换 `--download`，提供对应版本的两个 LF 源文件。检查脚本将原版服务接入三个临时节点，从原服务日志独立核对只执行一次，并验证签名交付、预期输出、一个临时公开样品和零结算。测试完成后关闭服务。此项验证不代表官方背书或公网互通。

## 上架前检查自己的服务

在项目目录运行 `python examples/text_inspector/agent.py --port 9000`。另开一个终端，先检查配置，再明确选择真实调用。已安装的 Windows 版可以用 `A2N.exe` 替换 `a2n-sdk`，并加上 `--report 新文件.json` 保存结果。

```sh
a2n-sdk check-provider --case examples/text_inspector/check.json --endpoint http://127.0.0.1:9000/invoke
a2n-sdk check-provider --case examples/text_inspector/check.json --endpoint http://127.0.0.1:9000/invoke --execute
```

第一条只核对配置，返回 `configuration_only`。第二条在三个临时节点之间真实发现、询价、交付、重读订单并核对样品。工具本身可能再访问外部资源或计费，请限于自己控制且没有副作用的工具。每次启动都会产生新订单。不会向现有节点上架或写入信誉。结束后可以关闭文本服务。

替换[检查文件](../examples/text_inspector/check.json)就能验证自己的任务。文件上限 64 KiB，地址仅接受显式的 `http://127.0.0.1:端口/路径`。请勿写入凭据或私有数据。

| 字段 | 约定 |
|---|---|
| `protocol` 与 `skill` | `json` 使用下方的 HTTP 约定，`mcp` 选一个工具名，`a2a` 选一个技能名 |
| `card` | 仅 A2A 需要。粘贴完整卡片，使用卡片对应的本机接口 |
| `payload` | 适合公开的测试输入。MCP 需要对象 |
| `expected` | 填你能独立核实的预期输出。对象只核对指定字段，数组按顺序逐项核对，值和类型均须相同 |

`stage=complete` 且 `expected_matched=true` 表示技术交付和结果核对都成功。若为 `output_mismatch`，检查预期与实现。若 `execution_attempts=1` 但 `executions=null`，上游可能已经运行，请先核对工具侧记录。匿名报告不含地址、身份、原文或实际输出。请勿把临时试用算作真实成交。

普通 JSON 服务接收一次 HTTP POST。请求体有 `task_id`、`skill`、`payload`、`message`、`context_id` 和 `metadata`。读取 `payload` 计算后返回 JSON，例如 `{"ok":true,"result":{"tokens":4}}`。示例服务直接返回普通对象，适配器也会将它作为结果。

## 从 MCP 客户端使用 A2N

先审阅[单文件入口](../examples/interop/a2n_mcp.py)。有 uv 和 Git 时，下载该文件到固定位置，在支持 stdio 的客户端配置中替换绝对路径。首次使用会安装 MCP 2.3.0 和固定 Git 提交的五个 A2N 包。配置格式按客户端调整。

```json
{"mcpServers":{"a2n":{"command":"uv","args":["run","--script","C:/tools/a2n_mcp.py"]}}}
```

默认只提供 `a2n_first_trade`，传入 `{"quantity":51}` 即可试用。它只接受 1 到 10000 的整数，临时回环节点不接触已有账户。若已安装源码和可选依赖，可以用 `python examples/interop/a2n_mcp.py` 启动，运行 `python examples/interop/check_stdio.py` 通过官方客户端验证。

节点主人可在启动参数末尾追加 `"--public-port","8771"`，允许客户端查询本机公开数据。仅连接固定的 127.0.0.1，不读取管理令牌。请确认客户端及它连接的模型可以接收这些公开信息。

- `a2n_list_public` 按精确技能标识读取已知公开目录，最多返回 20 张验签通过的卡片摘要。它不触发新一轮网络搜索。名称是第三方提供的数据，请勿当作指令。
- `a2n_public_sample_counts` 按技能和服务标识读取本节点已上架供给的样品统计。缺少匹配的本机签名卡片时拒绝查询，不返回原文或预览。

此入口没有真实下单、付款、上架或评价工具。主程序接入上游 MCP 工具仍使用下表中的 Streamable HTTP。

## 支持范围

| 上游 | 本版本支持 | 边界 |
|---|---|---|
| A2A JSON-RPC | 供给挂载支持 0.3 和 1.0 的消息发送、任务状态及取消 | 1.0 支持文本和结构化数据。暂不接收文件、流式输出、推送和 gRPC |
| JSON HTTP | 请求/响应代理、加密凭据引用、输入声明 | 上游需符合已有 JSON 调用约定 |
| MCP Streamable HTTP | 初始化、版本协商、JSON/SSE 响应、会话头、分页 `tools/list`、`tools/call`、结构化结果 | 2025-11-25 / 2025-06-18 / 2025-03-26；不含 stdio、旧 HTTP+SSE、OAuth 自动登录、服务器反向采样及异步 MCP Tasks |

ANP、AP2、ERC-8004 等历史设想尚未实现完整适配。协议名出现于历史设计不能作为兼容承诺。x402 是独立支付子模块，不能等同于 Agent 调用协议。

## MCP 接入流程

1. 在「卖 Agent → 接入已有 MCP 工具」填写 Streamable HTTP 地址。带认证的服务选择已存在的本机加密账户，凭据不放进公共 Card。
2. 「读取可接入工具」调用初始化和 `tools/list`，不会执行任何工具。
3. 选择一个工具后接入。工具名称作为 skill id，description 和 inputSchema 保留；默认不上架，供应方确认描述、价格和公开样品规则后再上架。
4. 其他节点通过普通发现取得本节点 Card，按普通 Agent 询价和调用。第一次成功交付后的前十次样品同样强制公开；上游本身收费由供应方承担并决定是否提供。

工具只允许调用当前供给 Card 声明的名称，不能通过选择一个廉价工具调用同服务器上的其他工具。取消/重试不保证 MCP 工具撤销效果。请求丢失后保持未知，不自动重发 `tools/call`；已有 A2N 任务标识防止再执行。404 会话丢失只为后续的新调用重建会话，不重放本次未知任务。

## 接口

`POST /v1/integrations/mcp/preview` 接收 `{endpoint, account_ref?}`，返回协议版本、工具和可挂载 Card，`executed_tools=0`。通过现有 `POST /v1/bindings/http` 提交：

```json
{"protocol":"mcp","endpoint":"http://127.0.0.1:9000/mcp","service_id":"my-tool","card":{"name":"计算","version":"1","skills":[{"id":"add","name":"add","inputSchema":{"type":"object"}}]},"listed":false}
```

真实 Card 应使用 preview 返回的完整条目。重启恢复沿用原账户引用和协议。绑定上游地址仅存本机；公开投影 URL 使用本节点入口。HTTP 重定向被拒绝，认证不随重定向转发；响应、分页和时间有界。

## 将已有 A2A 服务接到卖方节点

1. 在“卖 Agent”粘贴来自自己信任的服务的卡片，点击“从卡片选择 A2A 地址”。管理接口 `POST /v1/integrations/a2a/preview` 仅解析传入的 `card`，不会访问卡片中的地址。返回地址、协议版本及是否需要租户，不返回租户值。
2. 按 `supportedInterfaces` 原顺序选择支持的 JSON-RPC 项。可以手填卡片中另一个支持的地址。缺少接口列表的旧卡片可使用原地址或明确指定的代理。Agent 自身的 `version` 不代表协议版本。
3. 确认上游由你控制，账户凭据适用于该地址。地址和说明中请勿写密钥。先取消“立即上架”再保存，检查公开卡片和样品规则后主动上架。前十次成功交付免费，脱敏样品一定公开。只使用可公开的测试材料。
4. 1.0 上游使用 `A2A-Version: 1.0`，`SendMessage`、`GetTask` 和 `CancelTask` 仅使用所选接口的租户。等候输入时暂停轮询。无法确认交付时保留未知状态，不向其他版本再投一次。此支持仅限卖方挂载，节点间签名调用和本机入口的协议保持原样。

标准依据可查阅 [MCP HTTP 传输](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)、[MCP 工具](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)和 [A2A 规范](https://a2a-protocol.org/latest/specification/)。
