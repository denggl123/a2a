# A2N Windows 离线试用包 · Offline trial

[试用指南](../../docs/PILOT.md) · [English guide](../../docs/PILOT.en.md) · [浏览器试用 / Colab](https://colab.research.google.com/github/denggl123/a2a/blob/dev/examples/first_trade.ipynb) · [接入工具 / Integrations](../../docs/INTEGRATIONS.en.md)

## 试算一笔整包报价

手上有 `A2N-0.2.0b13-Windows.zip` 时，先从可信渠道核对[整个压缩包的 SHA-256](SHA256SUMS)。仓库只提供打包方法和摘要。没有压缩包时可以直接用上方笔记本运行交易，首次需要联网。

1. 在下载目录打开 PowerShell，运行下方命令。比对完整的 64 位摘要，确认匹配后再解压到独立目录。
2. 打开 `START-HERE.html` 试算整包成本。网页离线计算，不会执行 Agent。
3. 双击 `TRY-A2N.cmd`，输入同样的数量。脚本校验程序，临时启动三个本机节点，核对签名交付与同一请求重放。无需安装、登录、钱包或公网端口。单独打开 `A2N.exe` 会进入节点安装流程。
4. 比对两次结果。报价 C 缺少运费，不能参加排名。重放后供应方只执行一次，只留下一个临时样品，不涉及结算。临时节点随后关闭。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\A2N-0.2.0b13-Windows.zip
```

| 件数 / Units | 含运费最低报价 / Lowest total including shipping |
| ---: | --- |
| 51 | A · ¥57.00 |
| 100 | B · ¥88.00 |
| 201 | A · ¥184.50 |

真实上架后，每项供给的前十次成功技术交付免费，脱敏样品必定公开，完全跳过支付和积分。请只使用可公开的输入与输出。后续由供需双方约定条件，平台始终零抽成。试跑记录不计入真实交易或信誉。

## Try your first trade

Get the [archive digest](SHA256SUMS) from a trusted source and check all 64 characters with the PowerShell command above before extraction. This directory contains packaging tools and hashes. The [notebook](../../examples/first_trade.ipynb) also works without the ZIP.

Open `START-HERE.html` and choose English. Compare the estimate with `TRY-A2N.cmd` in the same folder. It checks the executable, runs three temporary peers on your PC and verifies signed delivery and replay. No separate installation, account, wallet or public port is needed. Opening `A2N.exe` directly starts setup. Offer C has unknown shipping and is excluded. Replaying a request produces one execution and one sample in the temporary network. These checks do not count as real adoption or reputation.

For each listed service, the first ten successful technical deliveries are free and always produce redacted public samples. All settlement, including points, is skipped. Use public-safe input and output. Later terms are agreed by the two peers. A2N takes zero commission.

## 验证已有服务 / Check a provider

离线指南含文本分析和 [CSV、TSV 表格转换](../../examples/table_markdown/README.md) 两个实例。分别用 Python 3.11+ 启动服务，然后用包内的 `A2N.exe check-provider` 验证一笔订单。默认只检查配置。选择 `--execute` 后核对签名交付与结果格式，重放只执行一次。

The offline guide includes text analysis and [CSV and TSV conversion](../../examples/table_markdown/README.en.md). Start each service with Python 3.11+ and use the packaged `A2N.exe check-provider`. The default check is offline. Add `--execute` to verify one signed delivery, its output and replay.

## 发布核验 / Release checks

- [六个发布文件 / Six source and desktop files](https://github.com/denggl123/a2a/blob/2304655351232c89a97aca39ae58cd226448b10b/artifacts/SHA256SUMS) · [构建与签名 / Build and sign](../../docs/RELEASING.en.md) · [开发分支验收 / Acceptance](https://github.com/denggl123/a2a/actions/workflows/acceptance.yml?query=branch%3Adev)
- 程序附 A2N 发布者签名，Windows 系统发行证书尚未配置。核对独立可信渠道提供的发布者 DID 与整包摘要。压缩包内部的文件清单无法证明下载来源。来源不明或摘要不匹配时停止。
- The executable has a detached project signature. Windows Authenticode signing is pending. Verify the publisher DID and archive digest through a separate trusted channel. An internal file list alone cannot authenticate a download. Stop on any mismatch.

## 维护者复现 / Maintainers

在仓库根目录用已安装项目的 Python 3.11+ 执行。仅 `--unit` 可脱离发布产物独立运行。其余步骤需要本版签名文件、源码包、许可清单、Git 历史和通过的桌面自检。工作流生成的未签名候选无法用于此流程。

Run from the repository root with the installed project. Unit checks work without release artifacts. Full assembly needs Git history, the original signed artifacts and a passing packaged doctor report. It rejects unsigned CI candidates. The ZIP is deterministic for the same six input files and templates. Recompiling the executable can change those inputs.

```powershell
python distribution/windows/verify.py --unit
python scripts/release_check.py --artifacts --desktop --require-signed
python distribution/windows/build.py
python distribution/windows/build.py --check
python distribution/windows/verify.py
```

生成位置为 `artifacts/A2N-0.2.0b13-Windows.zip`。打包只接收白名单文件。每次新版本都要人工核对并更新独立的 `SHA256SUMS`。Windows 全量检查在临时目录验证三组报价、两种独立工具、错误输入、默认零次上游调用、显式调用一次、签名交付和被替换的程序。

Output goes to `artifacts/`. Only allowlisted files are included. Review and update the separate `SHA256SUMS` for each release. Windows QA tests all three totals, invalid inputs, zero calls in preview, one explicit provider call, verified delivery and a replaced executable in a temporary directory.
