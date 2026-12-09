# 芽课 · 社区园艺课程提醒互斥实验

虚构的碧湾社区活动馆每周开育苗观察、盆栽记录等小课堂。家庭同意接收提醒，但不同志愿服务组各自分名单，经常同时推两条实验消息。报名者已经约满时再收到召集。芽课核对家庭轮次、课表和实验互斥层，在一个事务预留提醒占位，给值班人员发送建议。

查询围绕社区园艺课堂选课提醒家庭轮次，交付带互斥凭证和容量降级的待报名提醒决定。同家庭不得同时消费两条提醒实验，候补占位和停课状态实时阻断提醒。

## 启动和复盘

需要 Python 3.11.2。以下命令在仓库根目录运行。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app call workshop-reminder-budget --role viewer --body '{"code":"SEED-09","at":400}'
python3 -m unittest
docker compose up -d --build --wait
curl http://127.0.0.1:19905/health
```

服务 HTTP 的 `POST /session` 接受 `role` 和 `password` 并发放短期令牌。以 `Authorization: Bearer` 提交到 `POST /commands/<命令>`。`GET /commands` 列出当前权限范围。演示账号为 `admin`、`operator`、`viewer`，默认密码分别为 `admin-demo`、`operator-demo`、`viewer-demo`。

## 业务命令

| 模块 | 命令 | 用途 |
|---|---|---|
| 课程开放与候补状态 | `workshop-reminder-budget` | 从保留给候补组的空位计算可提醒席位。 |
| 家庭提醒轮次 | `household-contact-window` | 根据同意和冷却窗口派发，轮内匿名家庭是唯一干扰单元。 |
| 试验提醒互斥卡 | `eligible-garden-trial` | 选出同层当前有效且符合兴趣和容量的唯一实验，稳定散列给出变体。 |
| 送达干扰计数 | `trial-disturbance-status` | 按来源最近窗口去重干扰日志，超过干扰率和绝对计数则停实验。 |
| 家庭轮次提醒占位 | `claim-garden-contact` | 事务内认领家庭轮次并返回唯一试验提醒，已发后只看回执，熔断或改班时退回基线或不发送。 |
| 育苗课回单批次 | `register-receipt` / `ingest-receipt-batch` | 户级签收回单按组连续编号，每批十户、组内家庭不重叠；迟到批次按原序号补齐，不重排既有回单。 |
| 回单对账与干扰查询 | `receipt-reconciliation` / `receipt-disturbance-status` | 90 分钟窗口内按户去重汇总送达/打扰户数，与签收单申报总数对账，沿用 15/5/0.2 的原停试门槛；聚合全部下推 SQL，2048 张回单的检查额外内存远低于 0.5 MiB。 |
| 缺批临近截止决策 | `receipt-dispatch-decision` | 按计划批次数报告缺失/残缺批次，用每批十户的最坏情形界定风险：已熔断或缺批可能掩盖熔断时建议基线提醒，齐全且健康才放行变体。 |

`receipt-*` 命令同样经过角色权限、修订历史（`revise-receipt`、`withdraw-receipt`、`revisions-receipt`）、游标浏览（`browse-receipt`、`get-receipt`）和同一事务审计。`claim-garden-contact` 在原投诉计数之外，还会读取回单汇总的熔断状态：回单迟到补齐后，新领取按真实户数适用原门槛；老家庭重试只返回原认领，不改写其回执组别与变体钉选。

在线算法采用稳定桶位分派、干扰预算与容量触发熔断。有效记录、修订证据和操作回执经 SQLite WAL 持久化；命令执行和审计提交在同一事务。接口可用相应 `get-*`、`browse-*` 和 `revisions-*` 命令复核旧值与修订来源。

`fixtures/day.json` 包含虚构业务样例、操作和预期响应。第二次运行 `seed` 保留在线修订。`demo` 使用独立临时数据库并逐步输出 JSON。

容器包含 API、HTTP 网关、后台检查、SQLite 一致性备份与审计处理。默认数据库为 `data/service.sqlite3`。本地操作与容器的配置方法见 [运行手册](docs/operating.md)。项目采用 [MIT License](LICENSE)。
