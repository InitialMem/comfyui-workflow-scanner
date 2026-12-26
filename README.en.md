# ComfyUI Workflow Scanner

[简体中文](README.md)

Scan PNG, JPG/JPEG, and WebP images for embedded ComfyUI canvas workflows or execution data. The portable app runs offline on Windows x64 without installing Python or ComfyUI. Its interface is in Simplified Chinese.

![Chinese interface showing demo images, workflow details, and the Clear cache button](docs/assets/gallery.png)

## Download and launch

1. Download `ComfyUIWorkflowScanner-<version>-win-x64-portable.zip` from **Assets** on the [GitHub Releases page](https://github.com/InitialMem/comfyui-workflow-scanner/releases/latest). Use the accompanying `.zip.sha256` file to verify your download.
2. Extract the entire ZIP to a writable location and open the extracted `ComfyUIWorkflowScanner` folder.
3. Double-click `ComfyUIWorkflowScanner.exe` and keep the adjacent `_internal` folder with the executable. The bundled `使用说明.txt` is a Chinese offline user guide.

## Common tasks

- Drop in an image folder or choose **浏览…** (Browse). Select the formats and click **开始扫描** (Start scan). Filter by detection status and sort the results.
- Search by **文件名** (Filename) or switch to **生成参数** (Generation parameters) to search recognized prompts, models, LoRAs, seed, steps, CFG, or sampler. Enter a case-insensitive keyword or fragment. The detection status filter still applies when you clear the search.
- Check **监听所选目录** (Watch selected directory) to pick up new and overwritten images once writes settle and remove deleted images. Watching starts after a successful scan of the selected folder, formats, and subfolder setting. Scan again after changing any of these options. Uncheck to stop watching and keep the current results. Watching is off each time you open the app.
- Click an image for details and parameters, or double-click for a large preview. In the preview, scroll to zoom and hold the left mouse button to drag the image. Drag an original image containing a canvas workflow onto ComfyUI, or export its canvas JSON and load that. Images with execution data only can be used with the API.
- Hold Ctrl to select individual images, Shift to select a range, or press Ctrl+A in the gallery to select all filtered results. Copy original images or batch export canvas workflows and execution data.

The app stores thumbnails in a `cache` folder beside the executable and limits it to 300 MB. Use **清理缓存** (Clear cache) to remove existing thumbnails and keep originals and settings. Before sharing a portable copy, use a fresh extraction or close the app and remove `cache` and `settings.json`, which can contain personal images and paths respectively.

## Build and license

[Build and test instructions](docs/build.md) · [Portable user guide (Chinese)](docs/portable-use.md) · [MIT license](LICENSE) · [Third-party license materials](licenses/)

The project code is MIT-licensed. The portable ZIP includes third-party licenses and a version list in its `licenses` folder.

Maintained by [InitialMem](https://github.com/InitialMem).
