# 增量 1：人数、安全帽与安全服单帧快照检测

## 方法与输出

YOLO11s 检测当前图像中的人员，人员框外扩后由 best.pt 检测安全帽及安全服证据，并将证据关联到唯一人员。每次推理独立判断，不使用 ByteTrack、跨帧状态确认、身份去重或违规累计。

前端显示 `person`（当前人数）、`no_hardhat`（未戴安全帽人数）、`no_safety_vest`（未穿安全服人数）。`hardhat` 与 `helmet_unknown` 是隐藏辅助指标；已戴、未戴、无法确定之和等于当前人数。缺少安全帽证据、正负证据冲突、人员过小或头部被裁断时保留未知，不直接判为未戴。安全服继续使用原权重中的 Safety Vest / NO-Safety Vest 类别，表示安全背心/反光衣，不等同于识别任意款式工作服。安全帽和安全服独立判定，分别保留未知；安全服已穿、未穿、未知之和等于当前人数。

输出继续遵循 `statistics` + `annotations`。检测框来自当前采样图像，坐标归一化到完整原图；`target_id` 为空，不提供持续人员身份。

## 调用与调度

统一入口：`increments.increment_001_ppe.inference.PPEDetector`。共享模型实例，任务分别调用 `create_session(settings)`、`infer(...)`、`finish_session(...)`。会话保留配置和采样缓存，不保留人员轨迹。直接调用 infer 每次都真正推理；采样间隔由 runtime 调度。

`settings.snapshotInterval` 默认 5 秒，可设 0–3600 秒，0 表示逐帧独立检测。仅选择本增量时，录像仍逐帧解码播放、摄像头持续发送画面，只有模型推理按间隔执行。与其他增量同用时，其他增量照常处理，本增量只在采样时推理；两次采样间保留最近统计及采样时间，不在新画面上叠加旧人员框。视频导出独立处理每一帧，不受预览采样间隔限制。

每个输入源独立配置 ROI，默认全帧。runtime 在送入任意已选增量前真正裁剪图像，推理后将标记映射回完整画面。更改 ROI 后下一次任务生效；运行中请先停止该输入源。

## 来源与许可记录

上游：https://github.com/snehilsanyal/Construction-Site-Safety-PPE-Detection 。本地基线提交 `19b73225e5c9b653d4101d4723e591f3e6cae615`。权重来源、版本和校验见 `weights/manifest.json`；`upstream/README.original.md` 保留原说明，`upstream/tracking-method.json` 仅保留历史适配来源记录，当前不运行其中的跟踪方法。原目录未提供独立 LICENSE；本次适配不增授模型、数据或框架商用权利。

本增量没有复制训练数据、GUI、示例视频或历史结果；上游目录未修改。

## 测试

在 backend 目录执行：

```powershell
python -m unittest discover -s increments/increment_001_ppe/tests -v
python -m unittest discover -s tests -v
```

覆盖单帧判定、未知证据、唯一人员关联、ROI 真裁剪与坐标回映、共享模型、独立会话、采样调度和跨输入源隔离。外部实际视频可单独用于验收，不放入本增量目录。
