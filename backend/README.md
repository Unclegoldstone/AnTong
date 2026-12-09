# 安瞳后端 · 增量服务

增量 1 使用单帧快照方法：YOLO11s 人员检测 → 人员裁剪安全帽/安全服检测（best.pt）→ 不规范着装人数。不使用 ByteTrack、时间确认与人员去重。具体参数、输出字段和来源见 `increments/increment_001_ppe/README.md`。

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

服务地址 http://127.0.0.1:8000 ，API 文档 http://127.0.0.1:8000/docs 。GPU 自动选择可用 CUDA，否则使用 CPU。请用一个服务 worker，确保模型在进程内仅加载一份；推理受锁保护，多任务共享两份检测模型；各任务会话独立；增量1仅保存采样缓存，增量2独立保存火烟事件状态。RTSP 摄像头和已上传视频由服务端独立分析线程持续运行，前端仅观察和控制；推理仍复用进程内模型及增量线程池，未引入独立推理服务或 GPU 批处理。

前端在 `frontend` 运行 `npm run dev`，默认连接真实后端。选视频 → 增量 1 → 开始分析。原始视频预览不能播放时也可上传，由后端解码后以处理帧显示。

## 两项输出协议

`IncrementOutput` 的业务字段只有 `statistics` 和 `annotations`。附带任务、输入源、增量、帧编号和视频时间戳。

- `statistics`：含 key/name/value/unit/scope/display；增量1只输出不规范着装人数及对应人物框；安全帽或安全服任意一项检出即不计入。增量2实时及累计火烟统计保持原有规则。
- `annotations`：当前处理图像对应的归一化 xyxy、标签、置信度、等级。增量1没有持续轨迹 ID，仅保留安全帽和安全服均未检出的人员全身框；统计仅含不规范着装人数，不输出其他人员或装备框。
- ROI 是输入源级的归一化矩形，默认全帧；送入所有已选模型前真正裁剪，再把结果框映射回完整图像。

## 视频执行约定

创建任务后，RTSP 摄像头和已上传视频立即在后端运行，不需要连接 WebSocket。刷新、关闭页面或 WebSocket 断开不会结束这些任务。前端重新打开后通过 GET /api/v1/tasks?active_only=true 按 input_id 找回运行任务，再订阅原任务的 WebSocket。相同 input_id 重复开始会返回仍在运行的原任务，导出任务独立于分析任务。

仅选增量1时，默认每5秒取一个独立快照，可调整 `snapshotInterval`（0为逐帧）。视频从选定起点逐帧播放，摄像头持续更新画面，模型按间隔采样。多个增量同时运行时，各增量复用同一源图像，增量1按自己的采样间隔执行；未重新采样时保留最近统计和时间，不在新帧叠加旧人员框。详情见 ../docs/snapshot-and-roi.md。

后台只保留每个任务最新的一组图像和结果，不缓存未观看的历史帧。内存告警列表仅保留最近500条，去重ID窗口最多4096条；完整确认历史持续写入 data/results/任务ID/alarms.jsonl，累计计数不截断。GET /api/v1/tasks/{id}/alarms 按请求开始时的文件长度分块下载完整历史，下载期间新增记录不混入本次文件。客户端 ACK 仅限制该观察连接的发送，不阻塞检测和违规证据保存。视频按不高于原始帧率的节奏逐帧分析；文件支持显式 pause/resume/seek，摄像头暂停观看不暂停检测。只有显式停止、视频结束、取流或推理错误、后端服务退出会结束后台任务。当前没有断流自动重连，也不会在后端服务重启后自动恢复任务。停止会等待当前原生推理完成并释放资源；任务快照的 stop_requested 用于显示清理中的状态。

## 接口

| 接口 | 用途 |
|---|---|
| GET /health | 服务健康状态 |
| GET /api/v1/cameras | 已配置摄像头清单；默认空，未伪造已接入设备 |
| GET /api/v1/increments | 真实增量目录 |
| POST /api/v1/videos | multipart `file` 上传视频，最大 1 GiB |
| POST /api/v1/tasks | 创建并启动后台分析；相同运行中 input_id 幂等 |
| GET /api/v1/tasks?active_only=true | 查找运行中的分析任务，供前端刷新后恢复 |
| GET /api/v1/tasks/{id}/result | 任务快照和最近输出 |
| POST /api/v1/tasks/{id}/stop | 请求停止 |
| WS /api/v1/tasks/{id}/stream | 先发送 task 状态，再订阅最新 JPEG/输出及控制；ACK 不影响后台分析 |

浏览器本机摄像头已支持实时推理：左侧“检测本机摄像头”授权、选设备预览，再开始分析。网络摄像头可直接填写完整 RTSP URL，由后端通过 TCP 取流；局域网自动扫描尚未接入。本机摄像头仍依赖浏览器供帧，因此刷新或关闭页面会结束该类任务。

## 测试

```powershell
python -m unittest discover -s increments/increment_001_ppe/tests -v
python -m unittest discover -s tests -v
```

可设置 `ANTONG_TEST_VIDEO` 指向外部实际录像，启用真实场景测试；该录像不会复制进增量目录。后台任务测试使用模拟摄像头和增量，验证无观察者时持续检测和保存、断开后继续、刷新恢复发现、幂等启动、停止清理及文件暂停与跳转。

## 保留范围

增量只保留推理封装、配置、权重及清单、来源说明和测试代码。未复制原项目示例图片/视频、训练数据、图表、runs、output、outputs、未使用权重、Git 历史。用于人员检测的 yolo11s.pt 与 PPE best.pt 均保留在本增量 weights 内。原项目目录保持完整。

上传视频与任务摘要存放 `data/videos`、`data/results`；不属于增量包测试数据。服务重启后上传视频可保留，但内存任务不恢复。结果按帧发送，默认不保存所有帧图像或完整输出视频。

## 本机摄像头协议

浏览器使用 getUserMedia 采集（不采集音频），授权后 enumerateDevices 枚举设备；不由后端扫描用户电脑。localhost / 127.0.0.1 或 HTTPS 才能使用浏览器摄像头。

POST tasks 使用 source_type=camera、source_id=local-<deviceId>。连接原 stream WebSocket 后，发送 `{type: "camera_frame", frame_id: 0, timestamp_ms: 0, image_base64: "JPEG base64"}`。编号从 0 连续递增，时间使用任务启动后的单调毫秒时间。后端返回与录像相同的 JPEG + statistics + annotations；前端解码显示后才采集下一帧。摄像头不发送额外 ACK，下一帧即为确认。最大图像输入 1080p，前端采集缩放到不超过 1280×720。

本节仅适用于浏览器本机摄像头，不适用于后端 RTSP 取流。实时任务 total_frames=0 表示无限直播；不会以 EOF 判定结束。暂停允许当前在途帧完成，然后停止采集；恢复后读取最新画面，不回放积压帧。停止发送 `{type: "stop"}`，结束时释放会话并关闭增量2的活动事件。点击“关闭摄像头”、切换到不再分析的输入源或退出页面会释放设备。模型共享、输入源会话独立。默认不保存实时摄像头图像，仅保存任务摘要。

## 算法参数与标记显示

增量1可调整人员检测阈值、安全帽阈值、快照间隔；按输入源独立配置，开始下一次任务时生效。文字标签与检测框可分别、按类别即时开关，不影响推理统计。增量1当前参数与 ROI 说明见项目根目录 `docs/snapshot-and-roi.md`；历史跟踪参数说明不再适用于增量1。

## 多输入源 / 1.2.0

A 栏支持独立输入源实例的添加、编辑、删除与内容绑定，同一资源可用于不同输入源。视频支持循环分析，每轮重置各增量会话及采样缓存。后端统一注册增量服务并共享模型；多增量同帧结果收齐后显示。当前真实接入增量1和增量2。协议、限制与双路验收见项目根目录 `docs/multi-input-services.md`。该节替代上文旧版仅以设备/文件作为列表项的操作描述。

## 视频推理位置控制（2026-10-21）

选中视频会先上传并读取分析元信息。B 栏进度条可在启动前设置分析起点；运行时松开进度条定位后继续，暂停时定位后保持暂停。跳转重置当前输入源各增量会话及采样缓存，历史片段另存 segments.jsonl；增量1从跳转位置重新独立采样，增量2重置事件关联。循环下一轮仍从视频开头开始。该节替代旧版处理帧禁止拖动、仅开始时上传的描述。协议与验收见项目根目录 `docs/video-seek.md`。


## 增量2 · 明火、烟雾检测

新增 YOLOv8 火烟检测服务，按输入源独立进行空间事件关联、时间确认与去重。C栏可选择增量1、增量2或两者同时运行。增量2提供独立参数与标记开关，统计为明火区域数、烟雾区域数及累计确认告警次数。详见 increments/increment_002_fire_smoke/README.md 和 ../docs/increment-2-fire-smoke.md。


## 按照当前配置导出视频

C栏“开始分析/停止分析”下方新增导出按钮。从头到尾逐帧处理选中的本地视频（不受增量1预览采样间隔限制），将当前已选增量、模型参数、ROI和标记开关应用于结果，保留原音轨，生成项目根目录 outputs/ 下的同名视频。输出过程中显示进度，同名旧文件在成功后替换；导出使用独立会话并复用模型。接口为 POST /api/v1/exports 和 GET /api/v1/exports/{id}，详细说明见 ../docs/video-export.md。


## 增量1违规留档与审阅

输入源默认启用增量1违规快照保存。每次实际采样中同一人员的安全帽和安全服均未检出时，向项目根目录 outputs/bads/源编号/日期/increment_001_ppe 写入原JPG和同名JSON；不做人或事件去重。增量2不接入此新保存流程，视频导出也不新增记录。

画面时间由本地RapidOCR读取，录像OCR失败归入unknown_date并保留视频秒数。顶部“违规审阅”支持筛选、查看标记和原图、保存结论与备注。详细说明、接口、同名冲突与审阅版本规则见 ../docs/violation-records.md。
