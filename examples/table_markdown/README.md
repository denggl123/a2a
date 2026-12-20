# 把电子表格转成 Markdown

[English](README.en.md) · [在浏览器试用](https://colab.research.google.com/github/denggl123/a2a/blob/dev/examples/first_trade.ipynb) · [第一次交易](../../docs/PILOT.md)

从电子表格复制几行通常会得到制表符分隔文本（TSV）。这个服务把它或逗号分隔文本（CSV）转成可贴到 GitHub 的表格。它只处理文本，不读取文件、访问网址或调用模型。先用虚构数据核对结果。

## 试一笔

在笔记本运行第 1 和第 4 段。已安装项目依赖时，也能在仓库根目录运行下面的命令。

```sh
python examples/table_markdown/trial.py
```

买方通过邻居找到供应方，核对签名交付，再重试同一订单。工具收到一次请求，三个临时节点产生一个公开样品，跳过全部结算。输出中的 `result.markdown` 应是下表，`expected_matched` 为 `true`。退出即清理临时节点。

| SKU | Product | Units |
| --- | --- | --- |
| 001 | Pen | 10 |
| 002 | Folder | 25 |

想换表格时，运行 `python examples/table_markdown/trial.py --stdin`，从标准输入传一份 UTF-8 JSON，随后结束输入。此时没有预设答案，`expected_matched` 为 `null`。终端会打印结果。

```json
{"format":"tsv","text":"SKU\tProduct\tUnits\n001\tPen\t10\n002\tFolder\t25\n"}
```

## 接入自己的节点

在两个终端分别运行服务和接入检查。去掉 `--execute` 时只核对配置，不发送请求。也可以用 Windows 试用包中的 `A2N.exe` 代替 `a2n-sdk`。

```sh
python examples/table_markdown/agent.py --port 9021
a2n-sdk check-provider --case examples/table_markdown/check.json --endpoint http://127.0.0.1:9021/invoke --execute
```

挂载时选 JSON HTTP，地址为 `http://127.0.0.1:9021/invoke`，技能为 `table-markdown`，服务描述见 [card.json](card.json)。运行和检查不会把服务上架到你的正式节点。上架前确认供应方和使用方都理解规则，每项供给的前十次成功技术交付免费，脱敏样品一定公开。请只使用输入、输出都允许公开的数据。

- 接受 UTF-8 正文，最多 16 KiB。首行是 2 到 16 个非空列名，去掉首尾空白后不区分大小写判重。正文包含 1 到 200 行，每格最多 512 个字符。
- 忽略空行，保留数字文本。去掉单元格两端的空格和制表符。转义竖线、HTML 等特殊字符。格内换行用 `<br>` 表示。列数不齐时只返回出错行号和错误码。
- 服务只监听本机。检查后用 Ctrl+C 退出。长期提供服务时需保持服务进程运行。

## 用同一份要求核验两个工具

运行 `python examples/table_markdown/compare.py --execute`，按四份固定输入逐笔检查。参考实现另用 [MarkItDown MCP](https://pypi.org/project/markitdown-mcp/) 的文本转换工具。其上游有一条关于 [TSV 支持的公开需求](https://github.com/microsoft/markitdown/issues/2022)。这组用例只核对指定格式，不代表整体能力或上游认可。

| 输入 | 表格工具 | MarkItDown MCP |
| --- | --- | --- |
| 中文与两位小数 | 符合 | 符合 |
| 竖线与引号内逗号 | 符合 | 符合 |
| 开头空行 | 符合 | 符合 |
| TSV 与前导零 | 符合 | 已交付，格式不符 |

2026-12-20 在隔离容器使用 MarkItDown 0.1.10、markitdown-mcp 0.0.1a9 和 MCP 2.3.0，仅安装文本相关依赖。参考工具输入是内嵌文本数据 URI。核对 Markdown 字符串，包含换行和标点。每个用例用独立临时网络，重放只执行一次。交付成功但格式不符时，仍产生公开样品，验收单独标记 `output_mismatch`，不产生账单。

构建镜像需要联网，执行时禁用外部网络、使用只读文件系统与普通用户。请勿挂载文件、密钥或 Docker 套接字。只运行下面的固定输入检查。比较结果以实际输出为准。

```sh
docker build -t a2n-table-base -f docker/Dockerfile .
docker build -t a2n-table-lab -f examples/table_markdown/Dockerfile .
docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=192m --cap-drop ALL --security-opt no-new-privileges --pids-limit 160 --memory 1g --cpus=1.5 --user 65534:65534 -e HOME=/tmp -e PYTHONUTF8=1 -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 a2n-table-lab
```
