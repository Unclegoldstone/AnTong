# 增量 1 · 安全帽和反光背心定期抽帧检测（4.4.0）

4.4.0 将人员定位切换至厂房样本微调的 YOLO11s（`weights/antong_person_1215.pt`）。人员阈值默认 0.60，装备检测阈值仍为 0.25。旧输入源显式保存的人员阈值继续有效。若要采用新值，可在“分析设置”中单独修改人员检测阈值，再开始新任务。

本次微调只覆盖 `person` 类。样本来自同一天的 C06、C24、C27，按检测轮次分为 55 张训练图、15 张验证图和 19 张测试图。标签由 AI 复核，尚待人工验收。安全帽、反光背心权重及投票规则保持不变。

4.3.0 增加可选的[训练数据采集](../../../docs/training-capture.md)。`capture.py` 在每次实际推理后生成预标注，`runtime/training_capture.py` 将预标注与完整画面异步写入独立目录。检测、投票和统计规则沿用 4.2.0。

本增量在一个短采样窗口内关联人员，分别核实安全帽和反光背心。只要确认缺少其中一项，就把该人计入本轮违规人数。反光背心对应 `Safety Vest`，不能据此判断任意厂服是否符合要求。

## 运行与采样

在[后端](../../README.md)启动服务，通过页面选择增量 1，或在任务的 `increment_001_ppe` 设置中指定下列参数。实际入口为 `increments.increment_001_ppe.inference.PPEDetector`。各任务共享推理模型，分别持有会话和窗口状态。

```json
{
  "incrementId": "increment_001_ppe",
  "threshold": 0.25,
  "inspectionInterval": 60,
  "inspectionWindow": 3,
  "inspectionSamples": 15,
  "personConfidence": 0.60,
  "vestReview": "auto"
}
```

`schedule.py` 从第一帧时间开始计时。默认每 60 秒把前 3 秒均分为 15 段，每段最多取一帧，丢帧不重复补票。只有最后一个时段采到画面且总共采到至少 8 帧，才完成本轮。跳转、循环重播或进入下一轮都不继承上一轮人员的票数。

配置项范围、导出及留档路径见[定期抽帧检测与 ROI](../../../docs/snapshot-and-roi.md)。旧参数 `snapshotInterval` 不再控制定期抽帧检测。单图可作预览，不能代替多帧检测。

## 从图像到判定

1. 运行时先裁剪输入源的矩形 ROI，默认使用全帧。`pipeline.py` 用 YOLO11s 检测人员，再在外扩的人员图像上用 `best.pt` 检测装备，并检查证据属于哪个人。安全帽和背心分别接受穿戴与未穿戴证据。单纯未检出装备不产生未穿戴票。
2. `visibility.py` 分别估算头部和上身区域被其他人员框覆盖的比例。采用覆盖面积的并集，达到 40% 时将该部位视为可能被遮挡。人框高度不足 120 像素或距任一边界不超过 2 像素时，两项均不投票。遮挡或复核后仍有证据冲突时，受影响部位不投票。该方法无法判断人员的前后顺序。
3. `vest_review.py` 用本地 MobileNetV3 Small 特征、颜色分布和 `vest_za3.npz` 复核背心。强穿戴证据可以纠正原有未穿票，复核结果不确定时会阻止可疑的未穿票。分类器不能单独产生未穿票。`vestReview=auto` 仅在输入源名称、编号或原文件名去掉后缀后等于 `ZA_3` 时启用，忽略大小写。`base` 关闭复核，`review` 强制启用。该分类器针对特定机位，移到其他机位前需核验。
4. `inspection.py` 对相邻采样的人员框做双向匹配。分数为上次位置 IoU 的 40% 加上运动预测位置 IoU 的 60%。双方须互为最佳，分数至少 0.30，且领先次选至少 0.12。失配、人员框丢失或两次采样相隔超过 2.5 倍计划间隔时，新轨迹重新计票。局部轨迹编号不用于跨轮身份识别。
5. 每人每件装备独立累计。至少 8 张有效票、同向比例至少 90%、最近有效票同向，且无置信度达到 0.75 的反向票，才给出结论。末帧普通装备漏检可以参考本轮同轨迹的历史票。末帧质量不达标或部位被遮挡时强制该项为未知。阈值见 `config.yaml` 的 `min_person_height`、`max_part_overlap`、`min_votes`、`vote_ratio`、`strong_conflict` 等字段。

## 结果和计数

只统计最后一次采样在 ROI 内检测到的人员，包括小目标和无法确定穿戴情况的人。窗口中途经过、末帧已经离开或漏检的人员不计入。多个窗口汇总为人次。

| 统计字段 | 含义 |
| --- | --- |
| `total_people` | 末帧人员总数 |
| `compliant` | 两项均未确认缺失，包括穿戴证据不足的人员 |
| `improper_attire` | 至少一项确认缺失，同一人只计一次 |
| `no_helmet` | 确认未戴安全帽，包含两项均缺的人 |
| `no_vest` | 确认未穿背心，包含两项均缺的人 |
| `both_missing` | 确认两项均缺 |

每名人员只计入一类，`total_people = compliant + improper_attire`。缺失项目允许重叠，`improper_attire = no_helmet + no_vest - both_missing`。

每轮检测完成时，末帧中的 `annotations` 使用完整原图的归一化坐标。确认缺少任一装备的人员显示红框（`improper_attire`），其余人员显示无文字绿框（`compliant_attire`）。可在当前输入源的「画面标记设置」中开关「规范着装人员绿框」，实时画面、快照和导出视频共用此设置。“违规记录”中可独立切换“显示其他人员绿框”。

上述统计为算法初筛结果。“着装检测记录”将初筛违规人员单列为待复核，保存后按[逐人复核结论](../../../docs/violation-records.md#逐人复核着装)计入合规或违规。已完成轮次满足 `total_people = compliant + improper_attire + pending_people`。

`attributes.helmet` 与 `attributes.vest` 中 `true` 表示确认穿戴，`false` 表示确认缺失，`null` 表示该装备证据不足。只要有一项为 `false` 就判违规，否则按合规统计。绿框也可能出现在两项都为 `null` 的人员身上。其他帧不沿用人员框，读取新结论时应检查 `inspection.status`。

## 权重切换

更新后需重启后端以重新加载共享模型。开启训练采集后，预测 JSON 的 model.person_weights 和 model.person_confidence 记录实际文件名及阈值。服务按 config.yaml 检查当前两份权重，缺文件时增量不可用。

保留 weights/yolo11s.pt 供回退。临时切回原模型时将 config.yaml 的 person_weights 改为 weights/yolo11s.pt，重启后端，并在使用的输入源中将人员阈值设回 0.10。若要完整恢复旧版本的前后端默认值，请一并回退本次版本更新。

## 来源与许可记录

上游：https://github.com/snehilsanyal/Construction-Site-Safety-PPE-Detection 。本地基线提交 `19b73225e5c9b653d4101d4723e591f3e6cae615`。权重来源、版本和校验见 `weights/manifest.json`。`upstream/README.original.md` 保留原说明，`upstream/tracking-method.json` 仅保留历史适配来源记录，当前不运行其中的跟踪方法。原目录未提供独立 LICENSE。本次适配不增授模型、数据或框架商用权利。

本增量没有复制训练数据、GUI、示例视频或历史结果。上游目录未修改。

## 测试

在 backend 目录执行以下测试。

```powershell
python -m unittest discover -s increments/increment_001_ppe/tests -v
python -m unittest discover -s tests -v
```

`tests/test_inspection.py` 覆盖票数门槛、反向证据、遮挡、交叉失配、变速采样和窗口内计数等情况。现场误报率和漏检率需通过人工复核实际视频评估。
