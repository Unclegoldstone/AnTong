# 增量 1 接入与验收记录

验收日期：2026-10-20（Asia/Shanghai）。

## 接入内容

- 原项目：`D:\Projects\AnTong-增量开发\Construction-Site-Safety-PPE-Detection`。
- 集成位置：`backend/increments/increment_001_ppe/`。
- 真实权重：`weights/best.pt`，6,251,955 字节。
- SHA-256：`4d07bbd92ca30d5c12dd67ccf52b2f54f533c9ccfef534284124682ef9f56129`。
- 模型支持 10 类，按原推理脚本默认启用安全帽、反光衣、人员等 5 类。
- 运行环境：现有 AnTong conda 环境，Python 3.12.15、Ultralytics 8.4.183、Torch 2.14.1+cu126、OpenCV 4.11.0；自动选择可用 CUDA。

## 核心接口

增量返回 `IncrementOutput`：外层含任务、来源、帧编号、视频时间戳和状态；核心业务字段是 `statistics` 与 `annotations`。

统计是当前帧检测框数量，没有跟踪去重人数和告警事件。标记是归一化 xyxy、中文标签、类别、置信度、等级；没有伪造的稳定目标 ID。

## 实际前端验收

通过 Microsoft Edge 的前端界面主动选择原项目 `test.mp4`，点击“开始分析”，没有向前端注入模拟结果。

| 项目 | 结果 |
|---|---|
| 视频总帧数 | 1,970 |
| 视频原始时长 | 65.7844 秒 |
| 实际处理帧数 | 1,970 / 1,970 |
| 最终帧编号 | 1,969（从 0 开始） |
| 任务状态 | finished |
| 结束原因 | eof |
| 任务错误 | null |
| 服务端记录总耗时 | 173.88 秒，含模型首次加载、推理、传输和前端确认，不宣称实时速度 |
| 页面检查 | 显示“已完整处理 1970 / 1970 帧”，处理帧可见，5 项真实统计可见 |

对应任务 ID：`621e4a76ce3c448d924d6e2927e0ca8f`。服务生成摘要：`backend/data/results/621e4a76ce3c448d924d6e2927e0ca8f/summary.json`。

然后用从原视频动态截取的 120 帧短片验证最终界面：

- 暂停后当前帧编号停止增长，恢复后继续处理。
- 完整结束为 120 / 120，最后帧编号为 119。
- 当前帧 JSON 可下载，包含 statistics 和 annotations。
- 每帧图片先解码，随后同步更新标记和统计，再 ACK 下一帧。
- 该短片不存放在增量目录内。

## 自动测试

| 测试 | 结果 |
|---|---|
| 增量输出转换、ROI、真实权重、实例复用、外部视频 | 4 项通过 |
| 视频上传校验、参数校验、6 帧真实推理全流程、停止 | 4 项通过 |
| 前端基础逻辑 | 7 项通过 |
| 前端类型检查与生产构建 | 通过 |

接口测试的媒体在临时目录动态生成并清理；增量中没有静态测试视频或图片。测试代码按既定要求保留。

## 截图与输出

- `frontend/output/playwright/increment1-running.png`：原视频真实推理中的画面。
- `frontend/output/playwright/increment1-complete.png`：原视频 1970 帧完整结束。
- `frontend/output/playwright/increment1-final.png`：最终界面和标准输出查看区。
- `frontend/output/playwright/increment1-output.json`：通过界面导出的实际模型输出。

## 保留范围与边界

增量副本只含推理封装、配置、权重与清单、来源记录、必要测试。没有复制原项目 `.git`、训练数据、图表、assets、source_files、runs、output、outputs 或基础 COCO 权重。原目录没有被修改或删除。

本次完成本地录像真实推理；摄像头执行、多人跟踪去重、事件规则、完整结果录像导出不在当前增量中。模型许可与数据来源记录保留在增量 README 和 manifest 中。
