# 参与 A2N

A2N 是公益取向的 Agent 供需网络，交易抽成为零。请先读 [当前文档索引](docs/README.md)。

业务主线与当前边界见 [项目状态](docs/PROJECT-STATUS.md)，支持的安装、巡检和验收入口见 [脚本说明](scripts/README.md)。运行 `python scripts/project_audit.py` 核对源码与本机发行产物。加 `--desktop` 核对单机安装，`--installed` 适用于已启动的四节点实验环境。两种检查均不产生调用或结算。

## 本地开发

需要 Python 3.11 或更新版本。运行 `python scripts/bootstrap.py` 安装五个包，再向该环境安装 `requirements-test-payment.txt`。Windows 构建另需 `PyInstaller==6.22.3`。

提交前运行：

```text
python scripts/release_check.py
python -m pytest tests
node scripts/runtime_logic_check.js
```

测试必须使用临时目录、测试钱包和无现实价值的测试币。不得默认连接或修改参与者现有节点。真实公网网络测试单独执行，不作为本机测试成功的推论。

## 模块边界

- 节点装配注入网络、验收、支付和执行端口。
- SDK 库只依赖标准库；协议适配不得读取积分账本、样品计数或信誉策略。
- 发现只取得候选，筛选、个人排序和结算分别执行。
- 前十次样品完全跳过结算；未知付款或交付只能恢复原单。
- 新增协议要注明准确版本和支持范围，并提供真实 HTTP 互通及失败恢复测试。

## 提交说明

写清用途、改变的接口、兼容处理、验证证据和剩余限制。修改公开行为时同步当前文档、版本与验收。历史设计稿不得作为当前实现的唯一依据。

贡献以项目 Apache-2.0 许可提交；请保留第三方许可证和来源。不要提交钱包、口令、访问凭据、用户账本、私有任务或发布者私钥。
