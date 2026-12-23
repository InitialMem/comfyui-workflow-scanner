# 画廊性能基准

在同一台机器上用同一个 Python 环境复测两个源码版本。先按构建文档安装锁定依赖，再从包含基准脚本的检出目录运行。把下面的路径换成对应版本的 Git 检出目录。

```powershell
uv run --locked python tools/benchmark_gallery.py --source E:/checkouts/scanner-before --rounds 3 > before.json
uv run --locked python tools/benchmark_gallery.py --source E:/checkouts/scanner-after --rounds 3 --restart > after.json
```

脚本会生成 1,000 张 1024 × 1024 的固定颜色 PNG。每张包含一份画布工作流。程序使用离屏 Qt、96 DPI、1× 缩放、1920 × 1080 主窗口、176 像素缩略图和文件名升序。扫描完成后等待一秒，再依次滚动到 20%、40%、60%、80%、100% 和顶端。相邻动作至少间隔一秒。每轮校验所有文件名与分类，并用滚动区域中的实际像素确认可见缩略图与文件名相符。

每轮使用新的子进程和独立的临时程序目录。`first` 表示磁盘缩略图缓存从空开始。`--restart` 在每轮之后用另一个子进程扫描同一目录，保留前一次的程序目录和缓存，结果记为 `restart`。无持久化缩略图缓存的旧版只需运行 `first`。两种场景都重新检查全部原图。文件系统缓存由操作系统管理。`--work-dir` 可指定放置临时样本和程序目录的磁盘位置，比较时保持相同位置和运行顺序。

JSON 记录版本、环境、各轮结果和中位数。保留原始 JSON，以便核对各个滚动位置的结果。

| 指标 | 计时或取样方式 |
| --- | --- |
| `scan_seconds` | 从点击开始到扫描按钮恢复可用，另核对完成状态和全部分类 |
| `max_response_gap_ms` | 扫描期间 10 ms 界面线程定时器的最长实际回调间隔，包含完成时的最后一段 |
| `median_scroll_redraw_ms` | 设置滚动位置到 Qt 完成首次视口抓取的耗时，包含抓取开销，画面可以有占位图 |
| `initial_visible_fill_ms` | 从扫描完成到第一个视口内可见图片的像素全部匹配 |
| `median_scroll_visible_fill_ms` | 从每次设置滚动位置到当前视口内可见图片的像素全部匹配，检查间隔约 10 ms |
| `peak_resident_bytes` | 子进程峰值驻留内存，Windows 使用峰值工作集 |
| `cache_bytes` | 关闭窗口后，程序目录下缓存文件的字节数之和 |

离屏抓取包含软件重绘和取样开销。纯色 PNG 的解码成本、系统文件缓存、Qt 字体和机器负载都会影响数字。真实桌面需另用最大化窗口检查滚动、缩放、筛选、切换选择及大图预览。
