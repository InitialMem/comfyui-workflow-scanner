# 扫描样本核对

[ComfyUI 官方 Img2Img PNG](https://comfyanonymous.github.io/ComfyUI_examples/img2img/img2img_workflow.png) 原图识别为包含工作流，且能读出执行数据。原图 LoadImage 节点省略 inputs，SaveImage 省略 outputs。自动测试保留这两种结构。

用 Pillow 读取上述原图及 JSON，分别保存为 PNG、JPEG、WebP 副本。每种格式按下表逐项修改字段，12 次检测均与预期一致。原图及副本不入库。

| 副本字段 | PNG | JPEG | WebP |
| --- | --- | --- | --- |
| 两项保留 | 包含工作流 | 包含工作流 | 包含工作流 |
| 只保留 prompt | 仅执行数据 | 仅执行数据 | 仅执行数据 |
| 两项删除 | 无工作流 | 无工作流 | 无工作流 |
| workflow 改成空对象，保留 prompt | 检测失败 | 检测失败 | 检测失败 |

PNG 副本用 tEXt 写入 workflow 和 prompt。JPEG 和 WebP 用 EXIF Make (0x010F) 写入 workflow: 加 JSON，Model (0x0110) 写入 prompt: 加 JSON。JSON 使用 ASCII 转义。WebP 约定参考 [ComfyUI ImageSaveHelper](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_api/latest/_ui.py)。

JPEG 和 WebP 验证的是重编码副本，尚缺独立写入器的原始输出。未验证动画后续帧、XMP 或 EXIF UserComment 中的其他封装。
