# Tauri v2 + Embeddable Python

[English](README.md) · [独立架构导览](architecture-guide.html)

一个可运行的 Windows x64 参考项目：Tauri v2 提供界面和 Rust 宿主，独立的官方 Embeddable Python 执行 NumPy 拟合。不使用 PyInstaller，也不需要本地 HTTP 服务。

## 整体架构

```text
src/  WebView UI
  │  invoke：start / fit / cancel / shutdown
  │  event：state / message / stderr
  ▼
src-tauri/  Rust 宿主与进程监督
  │  stdin/stdout：4 字节小端长度 + UTF-8 JSON
  ▼
python-src/  独立 python.exe
  ├─ main.py       消息分发、任务线程、取消与退出
  ├─ protocol.py   二进制帧读写与并发写保护
  └─ demo_fit.py   NumPy 拟合、进度和结果
```

私有运行时与目录隔离借鉴 [PyStand](https://github.com/skywind3000/PyStand) 的思路，但宿主由 Tauri/Rust 替代，不在 Rust 进程内调用 Python C API。Python 崩溃不会直接带走 UI；它是故障隔离，不是安全沙箱。

## 运行与构建

开发环境：Windows x64、Rust stable/MSVC、Node.js、pnpm、WebView2，以及仅用于执行 bootstrap 和集成测试的 Python 3.10+。

```bash
pnpm install
pnpm python:bootstrap
pnpm dev
pnpm build                 # 生成 NSIS 安装包
```

bootstrap 按 `scripts/python-lock.json` 下载并校验固定版本的 CPython 3.12.10 和 NumPy 2.2.6，检查 ZIP 路径和许可证，普通替换失败会恢复旧目录。安装包已经包含这些文件，最终用户不需要安装 Python；WebView2 仍是 Tauri 界面的系统依赖。应用应把安装资源视为不可变，用户数据写入 app data 目录。

## 目录与修改入口

```text
src/                    页面、交互、曲线和日志
src-tauri/src/lib.rs    Tauri 命令与退出流程
src-tauri/src/worker.rs 子进程状态、事件、取消与回收
src-tauri/src/codec.rs  Rust 端帧编解码
python-src/             Python 入口、协议和业务算法
scripts/                资源版本锁与 bootstrap
tests/                  Python 单元测试和真实子进程集成测试
```

`python-runtime/`、`python-deps/` 和 `THIRD_PARTY_NOTICES/` 是生成物，默认不提交 Git。构建时 `scripts/package_resources.py` 生成不含 `__pycache__`/`.pyc` 的 `.package-resources/`，并补入项目与 Rust/Tauri 许可证，再由 resources 映射打入安装包。调试时从项目根目录读取，发布时从 Tauri resource 目录读取。

`python-deps/` 是随应用分发的私有依赖导入目录，作用类似 `site-packages`，但不是标准的 `Lib/site-packages` 布局，也不依赖系统 Python 或 pip 环境。

### 只改拟合算法

通常只需修改 `python-src/demo_fit.py` 的 `run_fit()`。保持输入参数校验、`progress(completed, total)` 回调和结果字典结构不变，前端即可继续工作。长任务应在步骤之间检查 `cancelled`，并抛出 `FitCancelled`。

### 增加拟合参数或结果字段

1. 在 `src/index.html` 添加控件，在 `src/app.js` 的 `python_fit` payload 中传入参数。
2. 在 `demo_fit.py` 校验参数；整数参数可复用 `bounded_int()`。
3. 将新结果放入 `result` payload，并在 `src/app.js` 的 `message()` 中渲染。
4. 更新 `tests/test_python.py`，覆盖正常值、边界值和非法值。

### 增加一种新的 RPC 请求

前端通过 `invoke` 调用新的 Tauri command；在 `src-tauri/src/lib.rs` 注册命令，在 `worker.rs` 写入带唯一 `request_id` 的消息；在 `python-src/main.py` 的 `Worker.run()` 中分发新类型，并用相同 ID 返回结果。若任务会改变 `Ready/Busy` 状态，还要同步 Rust 状态转换和前端按钮逻辑。

### 增加依赖或升级 Python

纯 Python 依赖和二进制 wheel 都应放入私有 `python-deps/`，不要依赖开发机的 site-packages。升级时同步锁文件中的 URL、文件名、版本和 SHA-256，并确保解释器、DLL、标准库 ZIP、`pythonXY._pth`、wheel 的 CPython ABI 与 `win_amd64` 架构匹配，同时更新许可证。修改后重新执行 bootstrap 和全部测试。

## 通信与生命周期

每帧为 `[4 字节小端长度][UTF-8 JSON]`，最大 1 MiB。信封包含 `v`、`request_id`、`type` 和 `payload`：

```json
{"v":1,"request_id":"fit-1","type":"fit","payload":{"points":80,"steps":30,"step_ms":100}}
```

Python 的 stdout 只写立即 flush 的二进制协议帧，普通 `print()` 被重定向；日志和 traceback 走 stderr。Rust 增量处理半包和粘包，并用 `request_id` 关联请求、进度、结果、错误和取消。

worker 状态为 `Stopped → Starting → Ready → Busy → Ready`，另有 `Stopping` 和 `Failed`。正常退出先发送 `shutdown`，4 秒超时后终止进程树；异常退出会反馈 UI 并清理资源。当前只有一个 worker、一个活动拟合任务，取消是协作式的，不能保证打断阻塞中的原生 NumPy 调用。

## 验证

```bash
pnpm test:python
pnpm test:integration
pnpm test:resources
cargo test --manifest-path src-tauri/Cargo.toml --locked
cargo clippy --manifest-path src-tauri/Cargo.toml --all-targets --locked -- -D warnings
cargo fmt --manifest-path src-tauri/Cargo.toml --check
```

测试覆盖 Unicode、严格有限数值 JSON、半包/粘包、非法帧、并发写入、拟合、取消、超大请求、bootstrap 回滚，以及发布资源的缓存和许可证检查。Rust 测试直接启动真实 Embeddable Python，覆盖崩溃检测、重启、旧 generation 隔离和关闭；Python 集成测试经过含空格和中文的路径。Windows CI 还会执行 Clippy、构建后资源检查、NSIS 构建和安装包 SHA-256。安装后 UI 自动化与干净机器验证仍是发布前检查，不在当前自动测试承诺内。

## 当前边界

仅支持 Windows x64；不包含自动更新、多 worker、任务队列、跨平台打包或不可信 Python 沙箱。前端没有任意 shell spawn 权限。项目、Rust/Tauri、CPython 和 NumPy 许可证随安装包分发；`Cargo.lock` 变化后安装带 `cli` 特性的 `cargo-about` 并执行 `pnpm licenses:rust`。默认 NSIS 安装包未签名，正式发布应配置代码签名并附带 SHA-256。
