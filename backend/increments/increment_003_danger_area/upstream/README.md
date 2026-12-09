# 增量3：多边形危险区行人入侵报警

使用现有 AnTong 环境，在本目录运行：

```powershell
conda activate AnTong
python detect_video.py "D:\视频目录\测试视频.mp4"
```

唯一必填参数是视频路径。首次运行在视频首帧绘制区域：左键加点，右键或 U 撤销，N 闭合当前区域并继续绘制下一区域，C 清空所有区域，Enter 闭合当前区域并保存、开始检测。Q/Esc 或关闭窗口退出。至少三个顶点，支持凹多边形，拒绝自交多边形。

同一视频自动复用 regions 下的配置。重新绘制：

```powershell
python detect_video.py "D:\视频目录\测试视频.mp4" --redraw
```

采用 YOLOv8n person 检测、ByteTrack 跟踪和检测框底边中心点判断，边界视为区内。按视频时间连续入侵 0.5 秒确认，连续离开 1 秒恢复，漏检宽限 1 秒；同一区域提示冷却 3 秒。持续入侵保持红色警示。冷却期内的新人员仍显示报警状态，但不重复播放提示或记录新事件。

config.json 可修改置信度、报警时间、提示音和是否保存结果视频。默认保存报警截图及 events.jsonl，不保存完整视频。结果在 outputs 的独立运行目录中；区域名称可在 regions JSON 中修改。

使用固定机位地面危险区；镜头移动、裁剪或视角改变须重新绘制。脚下点是近似位置，遮挡、小目标或跟踪 ID 切换可能导致漏报或重复事件，需使用实际视频验证。运行速度低于视频帧率时会慢放，报警仍按视频时间计算。

环境依赖见 requirements.txt；PyTorch 需与本机 CUDA 匹配。默认自动使用 GPU，无 GPU 时使用 CPU。weights/yolov8n.pt 为复用的现有 COCO 行人模型。

验证：python -m unittest test_intrusion.py

## YOLO11m 版本

```powershell
python detect_video11.py "D:\视频目录\测试视频.mp4"
```

使用 weights/yolo11m.pt 和独立 config11.json（检测置信度 0.2）。原 detect_video.py 仍使用 YOLOv8n。两个入口复用相同视频的多边形配置，--redraw 可重绘。检测分辨率、跟踪和报警规则保持一致，便于对比模型效果；ByteTrack 默认新建轨迹门槛仍为 0.25。模型变化不保证消除漏检，需要实际视频对比。
`nYOLO11m 版本默认开启视频导出（config11.json 中 save_video=true）。输出位置为 outputs/<本次运行时间>/result.mp4，保留原视频分辨率和帧率，包含危险区、行人框和报警标记；不包含原音轨及提示音。提前退出仅保存已处理片段。
