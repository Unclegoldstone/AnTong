# 增量 1 跟踪与去重更新验收

日期：2026-10-20。项目：`D:\Projects\AnTong`。增量版本：1.1.0。

## 已接入

- 复用本地上游更新方案：YOLO11s 人员检测、ByteTrack、人员裁剪 PPE 检测、时间确认、按人员 ID/违规类型去重。
- 权重放在增量自身 `weights` 中；两份模型进程内共享，每个视频任务独立跟踪器、状态窗口和去重缓存。
- 保持 `statistics + annotations` 输出。轨迹 ID 放入 `target_id`，PPE 确认状态放入人员标记 `attributes`。
- 前端统计保持五项当前人数；去重累计、未知等辅助计数保留在导出和任务摘要。导出 CSV 区分当前帧和任务级指标。
- EOF、停止或异常结束时关闭活动事件，保存最终摘要并释放任务跟踪缓存。

## 验证结果

1. 增量测试 18 项通过（包含读取外部实际录像的前 12 帧、真实模型加载、ByteTrack 交错任务隔离）。
2. 后端接口测试 4 项通过（含 6 帧动态录像上传、WebSocket ACK、完整结束、隐藏去重字段、会话释放及非法输入）。
3. 前端 7 项测试及生产构建通过。
4. 浏览器访问 5173，使用前端文件按钮导入实际录像片段 `acceptance-short.avi`，启动增量后完整处理 **120/120 帧**。最后一帧编号 119，目标 ID 为 1，已戴帽 1、已穿反光衣 1、未戴帽 0、未穿反光衣 0、当前人员 1。
5. 通过页面导出按钮保存标准 JSON，检查画面显示五项人数，人员与装备均携带同一轨迹 ID。该片段没有产生违规事件；持续违规去重、恢复后复发与结束关闭由独立状态测试覆盖，不据此片段声称违规检测准确率。
6. 已重启后端，新 `/health` 返回版本 1.1.0、tracking=ByteTrack。

浏览器验收文件：

- `frontend/output/playwright/tracking-output.json`
- `frontend/output/playwright/tracking-complete.png`
- `backend/data/results/05f587273ec64b21b7502750f1b7e580/summary.json`

## 统计口径

持续未佩戴按同一轨迹 ID、同一 PPE 类型只记一次；确认恢复后再次违规产生新事件。同时缺两种装备是两次分类事件、一名当前违规人员。证据不足保留待定，不直接视为未佩戴。

当前五项人数按同一帧的跟踪 ID 去重，累计 ID 仅代表连续轨迹数量。轨迹中断、切镜、重新进入造成的新 ID 可能增加累计数；未实现跨镜头身份重识别。当前任务执行验收仍针对本地视频，摄像头实时执行未在本次新增。

参数、调用与来源记录见 `backend/increments/increment_001_ppe/README.md`、`config.yaml`、`weights/manifest.json`、`upstream/tracking-method.json`。未修改来源目录、训练数据或模型内容。
