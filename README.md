# 安瞳 AnTong

面向施工现场的视频安全分析平台，采用 Vue 3、FastAPI 与 YOLO，支持 RTSP 摄像头和本地视频输入。

## 检测增量

- 增量1：不规范着装检测，仅在安全帽与安全服均未检出时统计并标记该人员。
- 增量2：明火与烟雾检测及时间确认。
- 增量3：多边形危险区域入侵检测。

各输入源独立选择增量和参数，进程内共享模型。违规记录支持保存原图、检测信息和人工审阅。

## 启动

使用已安装依赖和模型权重的 AnTong Python 环境。详细依赖及接口见 [后端说明](backend/README.md)。

```powershell
conda activate AnTong
cd backend
python main.py
```

另一个终端启动前端：

```powershell
cd frontend
npm ci --include=dev
npm run dev
```

默认前端 http://127.0.0.1:5173，后端 http://127.0.0.1:8000。现场服务器不构建前端时，可单独复制构建后的 frontend/dist 并提供静态服务。

## 后端持续检测

RTSP 与服务端视频文件的分析独立于浏览器：关闭或刷新前端后仍继续检测、保存证据。页面重新打开后，按输入源 ID 恢复已有任务和结果订阅，不会重复启动。单路任务使用“开始分析 / 停止分析”；页面顶部的“一键开始分析 / 一键结束分析”用于批量控制所有已配置输入源，各路沿用自己的增量和参数。批量开始会跳过已有任务，失败后继续处理其他输入源并汇总结果；批量结束保留已有统计和违规记录。当前后端同时运行任务上限仍为 4 个（包含视频导出）。

后端必须持续运行且使用单 worker。后端进程退出或服务器重启后，任务不自动恢复；RTSP 断流需处理故障后重新开始。浏览器本机摄像头仍依赖前端采集，不能在关闭页面后继续检测。

详见 [后端独立分析与验收](docs/background-analysis.md)。

## 配置与数据

- backend/data/input_sources.json：自动保存输入源、RTSP URL 和增量参数，页面打开时加载。
- backend/data/settings.json：全局设置，右上角齿轮可修改违规记录保存位置。
- outputs/bads：默认违规证据目录；可在全局设置修改。
- backend/data/results：任务摘要及完整确认告警历史。

数据目录可通过 ANTONG_DATA_DIR 指定。真实运行配置、设备凭据、日志和输出已加入忽略规则；.env.example 与 cameras.example.json 保留为示例，模型权重位于各增量的 weights 目录。

## 其他说明

- [RTSP 摄像头接入](docs/rtsp-camera.md)
- [全局设置与输入源保存](docs/global-settings.md)
- [违规记录与审阅](docs/violation-records.md)

各模型来源与许可见对应增量的 README、weights/manifest.json 及 upstream 文件。
