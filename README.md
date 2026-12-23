# ComfyUI Workflow Scanner

[English](README.en.md)

在 Windows x64 上离线扫描 PNG、JPG/JPEG 和 WebP，找出内嵌 ComfyUI 画布工作流或执行数据的图片。便携版无需安装 Python 或 ComfyUI。

![中文界面，显示示例图片、画布工作流详情和清理缓存按钮](docs/assets/gallery.png)

## 下载与启动

1. 在 [GitHub Releases](https://github.com/InitialMem/comfyui-workflow-scanner/releases/latest) 的 **Assets** 中下载 `ComfyUIWorkflowScanner-<版本>-win-x64-portable.zip`。可用同名的 `.zip.sha256` 文件校验下载。
2. 将 ZIP 完整解压到可写目录，打开解压得到的 `ComfyUIWorkflowScanner` 文件夹。
3. 双击 `ComfyUIWorkflowScanner.exe`，将同目录的 `_internal` 文件夹随程序保留。包内的 `使用说明.txt` 可离线阅读。

## 常用操作

- 拖入图片文件夹或点击 **浏览…**，选择格式后点击 **开始扫描**。可按检测状态筛选、搜索文件名和排序。
- 单击图片查看详情和参数，双击打开大图。在大图中滚动鼠标滚轮缩放，按住左键拖动查看超出窗口的部分。把包含画布工作流的原图拖到 ComfyUI，或导出画布工作流 JSON 后载入。仅执行数据可供 API 使用。
- 按 Ctrl 多选、Shift 连选，或在画廊按 Ctrl+A 全选筛选结果。可批量复制原图、导出画布工作流和执行数据。

缩略图缓存在程序同目录的 `cache` 文件夹中，最多占用 300 MB。点击 **清理缓存** 可删除已有缩略图，保留原图和设置。分享便携版时请使用全新解压的副本，或关闭程序后移除 `cache` 和含个人路径的 `settings.json`。

## 构建与许可

[构建与测试步骤](docs/build.md) · [便携版使用说明](docs/portable-use.md) · [MIT 许可证](LICENSE) · [第三方许可材料](licenses/)

项目代码采用 MIT 许可证。便携包的 `licenses` 文件夹随附第三方许可证和版本清单。

项目由 [InitialMem](https://github.com/InitialMem) 维护。
