# 安瞳后端 · 增量服务

增量 1 按周期采样，在短窗口内关联人员并分别核实安全帽和反光背心。以最后一张采样图中的人员为准，算法确认任意一项缺失即标为初筛违规。其余人员按合规统计，包括穿戴证据不足者。参数、统计口径与模型来源见[增量 1 说明](increments/increment_001_ppe/README.md)。

创建任务时设置 `collect_training_data: true` 可采集增量 1 实际推理的整帧图片和预测 JSON。此功能默认关闭，独立于 `record_violations`。用法、接口及坐标定义见[采集说明](../docs/training-capture.md)。

## 启动

已使用本机 `C:\Users\12489\anaconda3\envs\AnTong\python.exe` 验证。建议独立 AnTong 环境，避免修改系统 Python。

```powershell
conda activate AnTong
cd D:\Projects\AnTong\backend
python -m pip install -r requirements.txt
python -m pip install -r increments/increment_001_ppe/requirements.txt
python -m pip install -r increments/increment_002_fire_smoke/requirements.txt
python main.py
```

服务地址 http://127.0.0.1:8000 ，API 文档 http://127.0.0.1:8000/docs 。自动选择可用 CUDA，否则使用 CPU。请使用单个 worker，共享进程内模型和增量线程池。推理受锁保护，各输入源的会话和检测状态独立。RTSP 和已上传录像由服务端独立分析线程持续运行。

前端在 `frontend` 运行 `npm run dev`，默认连接真实后端。选视频 → 增量 1 → 开始分析。原始视频预览不能播放时也可上传，由后端解码后以处理帧显示。

## 增量输出协议

`IncrementOutput` 附带任务、输入源、增量、帧编号和时间戳。读取增量 1 的最新检测结果时应同时检查 `inspection.status == 'completed'` 和 `sampled == true`。

- `statistics` 中增量 1 提供总人数 `total_people`、合规 `compliant`、违规 `improper_attire`、未戴安全帽 `no_helmet`、未穿反光背心 `no_vest` 和两项均缺 `both_missing`。两项均缺的人在违规人数中只计一次。增量 2 的实时及累计火烟统计保持原有规则。
- `annotations` 使用归一化到完整原图的 xyxy 坐标，附带标签、置信度和等级。增量 1 每轮检测完成时，末帧中的 `improper_attire` 标记违规者，`compliant_attire` 只画绿框，无标签和 ID。绿框表示未判违规，各装备的实际证据仍保存在 `attributes` 中。`target_id` 仅在本轮有效。
- `inspection` 返回当前状态 `status`、已采帧数 `collected`、计划帧数 `expected`、本轮开始时间 `window_start_ms` 和下轮开始时间 `next_ms`。`collecting` 表示采样中，`waiting` 表示等待下一轮，`completed` 和 `incomplete` 分别表示完成和未完成。未完成不按 0 人计算。非完成帧可能携带上一轮的统计，仅供显示，不能重复累计。
- ROI 是输入源级的归一化矩形，默认全帧。送入各已选模型前先裁剪，再把框映射回完整图像。

## 视频执行约定

创建任务后，RTSP 摄像头和已上传视频立即在后端运行，不需要连接 WebSocket。刷新、关闭页面或 WebSocket 断开不会结束这些任务。前端重新打开后通过 GET /api/v1/tasks?active_only=true 按 input_id 找回运行任务，再订阅原任务的 WebSocket。相同 input_id 重复开始会返回仍在运行的原任务，导出任务独立于分析任务。

增量 1 默认每 60 秒取前 3 秒，等间隔抽取 15 帧。最后一个时段采到画面且累计至少 8 帧才算完成一轮检测。按末帧人员数统计，分别依据同一人在本轮的有效证据判定安全帽与背心。连续播放期间只在每轮检测完成的那一帧绘制人员框。多增量复用源图像，其他增量按各自规则运行。详见[定期抽帧检测与 ROI](../docs/snapshot-and-roi.md)。

后台只缓存每个任务的最新画面和结果，按设置另存着装检测记录及违规证据。内存告警列表仅保留最近500条，去重ID窗口最多4096条。完整确认历史持续写入 data/results/任务ID/alarms.jsonl，累计计数不截断。GET /api/v1/tasks/{id}/alarms 按请求开始时的文件长度分块下载完整历史，下载期间新增记录不混入本次文件。客户端 ACK 仅限制该观察连接的发送，不阻塞检测和违规证据保存。视频按不高于原始帧率的节奏解码。文件支持显式 pause/resume/seek，摄像头暂停观看不暂停检测。网络摄像头首次连接失败或断流时，在原任务内自动重试，每次等待 1、2、4、8、16、30 秒，之后保持 30 秒。快照的 `reconnect_attempt` 表示连续重试次数。模型推理、录像解码或画面处理异常时使用相同的等待间隔。`task_retry_attempt`、`task_retry_delay_s`、`task_retry_error` 分别表示任务连续重试次数、本次等待秒数和错误类型。成功处理一帧后清除重试状态。摄像头恢复后重新采样与跟踪，录像从失败帧续跑。已有记录保留，手动停止可取消重试。后端服务重启后需重新开始分析。停止会等待当前原生推理完成并释放资源。任务快照的 stop_requested 用于显示清理中的状态。

## 接口

| 接口 | 用途 |
|---|---|
| GET /health | 服务健康状态 |
| GET /api/v1/cameras | 已配置摄像头清单。默认空，未伪造已接入设备 |
| GET /api/v1/increments | 真实增量目录 |
| POST /api/v1/videos | multipart `file` 上传视频，最大 1 GiB |
| POST /api/v1/tasks | 创建并启动后台分析。相同运行中 input_id 幂等 |
| GET /api/v1/tasks?active_only=true | 查找运行中的分析任务，供前端刷新后恢复 |
| GET /api/v1/tasks/{id}/result | 任务快照和最近输出 |
| POST /api/v1/tasks/{id}/stop | 请求停止 |
| GET /api/v1/violations/inspections | 分页查询增量 1 着装检测记录及所有匹配记录的汇总 |
| GET /api/v1/violations | 查询初筛记录和待复核条数、人次，可用 `pending_only=true` 筛出待复核记录 |
| PUT /api/v1/violations/{id}/people/{index}/review | 逐人保存增量 1 的人工复核结论 |
| WS /api/v1/tasks/{id}/stream | 先发送 task 状态，再订阅最新 JPEG/输出及控制。ACK 不影响后台分析 |

浏览器本机摄像头已支持实时推理：左侧“检测本机摄像头”授权、选设备预览，再开始分析。网络摄像头可直接填写完整 RTSP URL，由后端通过 TCP 取流。局域网自动扫描尚未接入。本机摄像头仍依赖浏览器供帧，因此刷新或关闭页面会结束该类任务。

## 测试

```powershell
python -m unittest discover -s increments/increment_001_ppe/tests -v
python -m unittest discover -s tests -v
```

可设置 `ANTONG_TEST_VIDEO` 指向外部实际录像，启用真实场景测试。该录像不会复制进增量目录。后台任务测试使用模拟摄像头和增量，验证无观察者时持续检测和保存、断开后继续、刷新恢复发现、幂等启动、停止清理及文件暂停与跳转。

## 保留范围

增量只保留推理封装、配置、权重及清单、来源说明和测试代码。未复制原项目示例图片/视频、训练数据、图表、runs、output、outputs、Git 历史。增量 1 默认使用 `antong_person_1215.pt` 定位人员（阈值 0.60），保留 `yolo11s.pt` 供回退。装备检测继续使用 `best.pt`，ZA_3 背心复核沿用 `mobilenet_v3_small-047dcff4.pth` 与 `vest_za3.npz`。原项目目录保持完整。

上传视频与任务摘要存放 `data/videos`、`data/results`。不属于增量包测试数据。服务重启后上传视频可保留，但内存任务不恢复。结果按帧发送，默认不保存所有帧图像或完整输出视频。

## 本机摄像头协议

浏览器使用 getUserMedia 采集（不采集音频），授权后 enumerateDevices 枚举设备。不由后端扫描用户电脑。localhost / 127.0.0.1 或 HTTPS 才能使用浏览器摄像头。

POST tasks 使用 source_type=camera、source_id=local-<deviceId>。连接原 stream WebSocket 后，发送 `{type: "camera_frame", frame_id: 0, timestamp_ms: 0, image_base64: "JPEG base64"}`。编号从 0 连续递增，时间使用任务启动后的单调毫秒时间。后端返回与录像相同的 JPEG + statistics + annotations。前端解码显示后才采集下一帧。摄像头不发送额外 ACK，下一帧即为确认。最大图像输入 1080p，前端采集缩放到不超过 1280×720。

本节仅适用于浏览器本机摄像头，不适用于后端 RTSP 取流。实时任务 total_frames=0 表示无限直播。不会以 EOF 判定结束。暂停允许当前在途帧完成，然后停止采集。恢复后读取最新画面，不回放积压帧。停止发送 `{type: "stop"}`，结束时释放会话并关闭增量2的活动事件。点击“关闭摄像头”、切换到不再分析的输入源或退出页面会释放设备。模型共享、输入源会话独立。启用自动保存时也会保存增量 1 的着装检测记录和初筛发现违规的现场图片。

## 算法参数与标记显示

增量 1 通过 `inspectionInterval`、`inspectionWindow`、`inspectionSamples` 设置周期秒数、窗口秒数和每轮计划帧数。`personConfidence` 控制人员检测阈值，`threshold` 控制安全帽和背心的检测阈值。`vestReview` 可设为 `auto`、`base`、`review`。自动模式仅在输入源名称、编号或原文件名匹配 `ZA_3` 时做背心复核。各输入源独立配置，下次开始分析时生效。标记开关只影响显示。

## 多输入源 / 1.2.0

A 栏支持独立输入源实例的添加、编辑、删除与内容绑定，同一资源可用于不同输入源。视频支持循环分析，每轮重置各增量会话及采样缓存。后端统一注册增量服务并共享模型。多增量同帧结果收齐后显示。已接入增量 1 至 4。协议、限制与双路验收见项目根目录 `docs/multi-input-services.md`。该节替代上文旧版仅以设备/文件作为列表项的操作描述。

## 视频推理位置控制（2026-10-21）

选中视频会先上传并读取分析元信息。B 栏进度条可在启动前设置分析起点。运行时松开进度条定位后继续，暂停时定位后保持暂停。跳转重置当前输入源各增量会话及采样缓存，历史片段另存 segments.jsonl。增量 1 清空本轮证据，从跳转位置开始新一轮检测，增量2重置事件关联。循环下一轮仍从视频开头开始。该节替代旧版处理帧禁止拖动、仅开始时上传的描述。协议与验收见项目根目录 `docs/video-seek.md`。

## 增量2 · 明火、烟雾检测

新增 YOLOv8 火烟检测服务，按输入源独立进行空间事件关联、时间确认与去重。C栏可选择增量1、增量2或两者同时运行。增量2提供独立参数与标记开关，统计为明火区域数、烟雾区域数及累计确认告警次数。详见 increments/increment_002_fire_smoke/README.md 和 ../docs/increment-2-fire-smoke.md。

## 按照当前配置导出视频

点击 C 栏导出按钮，将所选本地录像从头到尾按原帧序列写入视频。导出应用已选增量、模型参数、ROI 和标记开关，保留原音轨。增量 1 沿用原有的抽帧频率，仅在每轮检测完成的那一帧按标记设置绘制合规绿框和违规红框。导出使用独立会话，不新增着装检测记录或违规记录。成功后替换项目根目录 `outputs/` 下的同名文件。接口为 `POST /api/v1/exports` 和 `GET /api/v1/exports/{id}`。

## 增量 4 车辆区间测速

增量 ID 为 `increment_004_vehicle_speed`。使用 `increments/increment_001_ppe/weights/yolo11s.pt` 的 COCO 车辆类别，推理边长 1280，独立 ByteTrack 会话。配置中的 `vehicleSpeed.points` 为相对全帧的归一化坐标，按近左、近右、远右、远左排列。示例为同机位录像的设置。

```json
{
  "incrementId": "increment_004_vehicle_speed",
  "threshold": 0.1,
  "vehicleSpeed": {
    "length": 42, "width": 10, "maxSpeed": 30,
    "captureMode": "all", "imageQuality": 90, "autoCleanup": false, "retentionDays": 30,
    "points": [[0.16145833, 0.79537037], [0.83125, 0.55092593], [0.22395833, 0.22314815], [0.08229167, 0.25370370]]
  }
}
```

分析任务设置 `record_violations=true`。默认保存到 `outputs/bads/vehicle_passages/<源编号>/<通行日期>/<normal 或 overspeed>/`。抓拍模式 `all`、`overspeed`、`none` 分别表示全部、仅超速、只存数据。质量范围 1～100，保留天数 1～3650，清理默认关闭。通行与超速索引共享一份 JSON 及入口、出口两张 JPG，文件名分别以 `_entry.jpg`、`_exit.jpg` 结尾。

- `GET /api/v1/vehicle-passages` 支持 source、start、end（现场本地时间）、status（normal / overspeed）、direction（near_to_far / far_to_near）、page、page_size。返回分页和全量匹配统计。记录号 `record_no` 在同一存储目录内从 1 递增，按保存顺序分配，旧通行记录按保存时间补号。超速记录的 `passage.record_no` 与之相同。图片接口仍使用 UUID `id`。
- `GET /api/v1/vehicle-passages/export.csv` 使用相同筛选条件导出全部匹配记录。
- `GET /api/v1/vehicle-passages/{id}/image` 可用 `?gate=entry` 或 `?gate=exit` 分别查看两端，加 `&download=true` 下载。省略 gate 时返回默认照片，兼容旧单图。照片未保存或已清理返回 404。

超速仍可按 `category=overspeed` 查询。`photos.entry` 与 `photos.exit` 分别记录抓拍状态、帧号、时间及视频位置。顶层保留默认照片字段，内嵌告警时间对应确认帧。告警包含 `section_speed_kmh`、`speed_limit_kmh`、`excess_kmh`、`section_distance_m`、`section_time_s`。关闭保存仍可实时查看告警。导出视频不重复保存照片。

## 增量 1 着装检测记录与违规记录

页面默认开启增量 1 着装检测、增量 3 入侵及增量 4 车辆通行记录的自动保存。直接创建任务时传 `record_violations=true`，建议同时提供 `source_code` 和 `source_name`。关闭该开关后，增量 1 不写入着装检测记录和违规证据。导出视频和单图预览也不留档。

默认目录为项目根目录 `outputs/bads/`，可通过全局设置更改。无违规和未完成的检测记录按输入源和系统保存日期合并到 `源编号/保存日期/inspections/history.jsonl`，每轮追加一行。重建索引时也会读取旧的单条着装检测记录 JSON。有违规时，每轮向 `源编号/证据日期/increment_001_ppe/` 写入一套末帧原图、标注全景、各违规人员裁剪图及含 `inspection_summary` 的 JSON。违规图片优先使用 RapidOCR 识别的画面时间。无法识别时录像归入 `unknown_date` 并保留视频时间位置，摄像头使用系统时间。

“违规记录”保留初筛画面和人员截图。“着装检测记录”中，算法初筛违规对象先计为待复核，保存后按人工结论计入合规或违规。人工结论独立保存在证据目录的 `.attire-reviews.sqlite3`。备份或迁移时先停后端，再完整复制证据目录。请求格式和统计规则见[逐人复核着装](../docs/violation-records.md#逐人复核着装)。

`GET /api/v1/violations/inspections` 支持 `source`（源编号）、`date`（保存日期）、`task_id`、`page`、`page_size`。汇总覆盖全部匹配页，未完成的记录单列，不计入总人次及违规人次。相同人员在不同轮次中重复出现时分别计数。
