# 违规记录与巡检审阅

在输入源中勾选“自动保存增量1巡检和增量3违规记录”，启动分析。在“违规审阅与巡检”中可以查看两类记录。

- “增量1巡检历史”按执行日期、输入源编号和任务 ID 筛选。每轮记录采样情况，完成后统计总人数、合规、违规、待确认和各类缺失人数。末帧无人时记 0 人，未完成时不计入人数合计。跨轮汇总按人次计算。详细规则见[定期巡检与检测区域](snapshot-and-roi.md)。
- “违规审阅”按输入源、证据日期、增量、类别和审阅状态筛选。点击“查看证据”可核对原图、带框全景和每个人的局部图。人工结论和备注保存在 JSON 中，保留原图和算法统计。审阅状态作用于整条记录。

增量 1 的集成版本为 4.0.0。安全帽或反光背心任意一项确认未穿戴即计违规，两项都缺也只算一人。没有穿戴证据时保留待确认。多人同轮违规共用一份记录，类别为 `improper_attire`。增量 3 在危险区入侵报警确认时保存，同帧多人入侵共用一张证据。增量 2 的告警另存于任务的 `alarms.jsonl`。导出不新增记录。

## 文件布局

默认根目录为 `outputs/bads`，可在全局设置中修改。以下示例展示某轮有 2 人违规时保存的文件，以及一轮只保存统计的巡检。

```text
outputs/bads/
├── .records.sqlite3
└── camera_001/
    └── 2026-12-09/
        ├── inspections/
        │   └── <巡检ID>.json
        └── increment_001_ppe/
            ├── 08-48-21_[2].jpg
            ├── 08-48-21_[2]_overview.jpg
            ├── 08-48-21_[2]_person_01.jpg
            ├── 08-48-21_[2]_person_02.jpg
            └── 08-48-21_[2].json
```

违规 JSON 包含巡检摘要、标记、输入源、ROI、模型参数、时间与审阅记录。原始 JPG 保留整幅画面，文件同名时自动添加后缀。SQLite 提供检索，索引可从 JSON 重建。旧数据仍可查看，不会按新规则重算。巡检历史按系统执行日期汇总，图片优先采用原始画面顶部时间。无法识别时，摄像头使用系统采集时间，录像使用 `unknown_date` 和视频秒数。

## 接口

| 请求 | 用途 |
| --- | --- |
| GET /api/v1/violations/inspections | 按 source、date、task_id 筛选，分页返回巡检明细与筛选范围内总计 |
| GET /api/v1/violations | 分页查询违规记录 |
| GET /api/v1/violations/options | 源、日期和增量选项 |
| GET /api/v1/violations/{id} | 违规记录详情 |
| GET /api/v1/violations/{id}/image | 原图 |
| GET /api/v1/violations/{id}/overview | 标注全景 |
| GET /api/v1/violations/{id}/people/{index} | 人员局部图，序号从 0 开始 |
| GET /api/v1/violations/{id}/metadata | JSON |
| POST /api/v1/violations/{id}/review | 更新审阅，版本冲突返回 409 |
