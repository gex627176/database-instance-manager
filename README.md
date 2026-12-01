# 数据库实例管理系统

Python 3.12 + Django 5.2 + Django REST Framework + Celery + Redis。
提供部门、集群、实例 CRUD、TCP 探测、密码加密轮换、每日统计和请求耗时日志。

**范围说明：本项目按要求只轮换管理系统中保存的密码，不连接目标数据库执行 `ALTER USER`。**
因此轮换后的库存密码不会自动成为真实数据库的登录密码。当前每个实例维护一个账号。

## 设计与需求对应

```mermaid
erDiagram
    Department ||--o{ Cluster : contains
    Cluster ||--o{ Instance : contains
    Instance ||--o{ PasswordRotation : records
```

| 需求 | 实现 |
| --- | --- |
| 模型与 CRUD | `Department → Cluster → Instance`，实例部门由集群推导，避免归属不一致 |
| TCP 端口探测 | `POST /api/instances/{id}/probe/`，超时、允许网段校验、探测限频 |
| 密码维护和轮换 | Fernet 加密，32 位安全随机密码，00:00 / 12:00 自动轮换，保留加密历史 |
| 每日统计 | 00:00 按部门、集群分别统计，包含零实例对象，快照写入数据库 |
| 请求耗时 | `perf_counter()`，日志及 `X-Request-Duration-Ms` 响应头，含错误响应 |

时间按 `Asia/Shanghai` 解释。午夜统计表示**任务执行时的当前存量**，不是前一天累计新增数。
延迟执行记录实际 `captured_at`，不伪造历史时点；服务停机时不会自动重建缺失的历史快照。

## 本地快速运行

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python scripts/init_env.py
python manage.py migrate
python manage.py createsuperuser
python manage.py drf_create_token <用户名>
python manage.py runserver 127.0.0.1:8000
```

Linux/macOS 激活命令为 `source .venv/bin/activate`，其余命令相同。
`init_env.py` 生成随机 Django 密钥、Fernet 密钥和 PostgreSQL 密码；已存在 `.env` 时不会覆盖。
创建的 Token 只在本地终端显示，请自行保管，不要提交到 Git。

默认 `DB_HOST` 为空，使用 SQLite，可运行接口和快速测试。
**生产和并发运行必须使用 PostgreSQL；SQLite 不提供本项目所需的行锁，不能验证并发轮换正确性。**
本地启动 `runserver` 不会自动启动 Celery 定时任务；完整运行使用下面的 Docker Compose。

浏览器打开 <http://127.0.0.1:8000/api/>，可使用页面中的 Log in 登录超级用户。
默认仅允许 `is_staff=True` 的已认证用户调用所有 API；普通用户返回 403，未认证返回 401。
部署时在反向代理提供 HTTPS，避免明文传输 Token 和密码。

## Docker Compose 完整运行

先按上面步骤安装依赖并执行 `python scripts/init_env.py`，再启动 Docker Engine：

```bash
docker compose up --build -d
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py drf_create_token <用户名>
docker compose logs -f worker beat
```

Compose 使用官方 `python:3.12-slim`、`postgres:17-alpine`、`redis:7-alpine` 镜像。
先等待 PostgreSQL/Redis 健康，再执行迁移，迁移成功后启动 Web、Worker 和 Beat。
Web 仅绑定宿主机 `127.0.0.1:8000`；数据库和 Redis 不向宿主机暴露端口。
只运行一个 Beat，Worker 可以扩展；数据和 Beat 调度状态存放在命名卷中。
容器内 `127.0.0.1` 指容器自身，探测宿主机数据库时应填写允许网段内的宿主机 IP。

不用 Docker 时，在 Linux 上配置 `.env` 中的 PostgreSQL 和 Redis 后分别启动：

```bash
celery -A config worker -l info
celery -A config beat -l info
```

Windows 本地调试可用 `celery -A config worker -l info --pool=solo`；部署推荐 Linux 容器。

## API

所有路径带结尾 `/`，请求体为 JSON，列表分页默认每页 50 条。
认证头为 `Authorization: Token <token>`。

| 路径 | 方法 | 用途 / 查询参数 |
| --- | --- | --- |
| `/api/departments/` | GET, POST | 部门列表、新建 |
| `/api/departments/{id}/` | GET, PUT, PATCH, DELETE | 部门详情、修改、删除 |
| `/api/clusters/` | GET, POST | 集群列表、新建；`department` 过滤 |
| `/api/clusters/{id}/` | GET, PUT, PATCH, DELETE | 集群详情、修改、删除 |
| `/api/instances/` | GET, POST | 实例列表、新建；`department` / `cluster` 过滤 |
| `/api/instances/{id}/` | GET, PUT, PATCH, DELETE | 实例详情、修改、删除 |
| `/api/instances/{id}/probe/` | POST | 探测已登记实例 TCP 端口，30 次/分钟/用户 |
| `/api/rotations/` | GET | 轮换记录元数据；`instance` 过滤 |
| `/api/rotations/{id}/` | GET | 单次密码记录元数据 |
| `/api/statistics/` | GET | 快照；`date`、`dimension`、`object_id`、`department_id_snapshot` 过滤 |
| `/api/statistics/{id}/` | GET | 单条快照详情 |

创建示例（curl，Windows 可使用 `curl.exe` 或 `Invoke-RestMethod`）：

```bash
curl -X POST http://127.0.0.1:8000/api/departments/ \
  -H 'Authorization: Token <token>' -H 'Content-Type: application/json' \
  -d '{"name":"研发部","description":"业务研发"}'

curl -X POST http://127.0.0.1:8000/api/clusters/ \
  -H 'Authorization: Token <token>' -H 'Content-Type: application/json' \
  -d '{"name":"生产集群","department":1}'

curl -X POST http://127.0.0.1:8000/api/instances/ \
  -H 'Authorization: Token <token>' -H 'Content-Type: application/json' \
  -d '{"name":"orders-db","cluster":1,"host":"127.0.0.1","port":5432,"engine":"postgresql","database":"orders","username":"app","password":"Example-only-123!"}'

curl -X POST http://127.0.0.1:8000/api/instances/1/probe/ \
  -H 'Authorization: Token <token>'

curl 'http://127.0.0.1:8000/api/statistics/?dimension=department&date=2026-12-01' \
  -H 'Authorization: Token <token>'
```

示例 ID 请替换为实际响应里的 ID；示例密码仅用于演示。
创建和 PUT 需要提供 `password`；PATCH 省略密码时保留原密码。
密码长度为 12–256 字符，查询响应既不返回明文也不返回密文。
`engine` 支持 `postgresql`、`mysql`、`redis`、`other`，只作为库存属性；探测不验证数据库协议或登录权限。

TCP 成功响应示例：

```json
{"instance_id":1,"host":"127.0.0.1","port":5432,"reachable":true,"error":null,"duration_ms":0.381}
```

TCP 不可达仍返回 HTTP 200，`reachable=false`，`error` 是异常类型；实例不存在返回 404。
禁止网段、错误端口和错误筛选参数返回 400，触发限频返回 429。
只接受数值 IPv4/IPv6，避免 DNS 解析绕过网段限制。
删除仍有集群的部门或仍有实例的集群返回 409；实例删除时连同其密码历史删除，统计快照保留。

## 定时任务与一致性

- 每天 00:00 / 12:00 遍历实例并逐个派发轮换任务，消息只包含实例 ID。
- 按半日窗口去重：新建/手动改密发生于当前窗口时，本窗口不再重复改密，下一窗口参与轮换。
- 单实例事务内锁定实例行，密码更新和加密历史同时提交；失败回滚，60 秒后重试，最多 3 次。
- API 修改同样锁定实例，避免手动修改与定时任务互相覆盖。不同实例轮换相互独立。
- 每日统计采用 PostgreSQL REPEATABLE READ，两个维度读取同一数据快照。
- `StatisticsRun` 和统计行在同一事务提交；同一天重复执行保持第一次快照，失败不留下完成标记。
- 快照保存对象 ID 和名称，不使用级联外键，所以删除或改名不改写历史。
- 单 Beat 避免重复派发，数据库事务和窗口校验用于处理重试、重复消息。

手动验证任务（不需要 Redis，仅同步执行任务函数）：

```bash
python manage.py shell -c "from inventory.tasks import collect_daily_statistics; print(collect_daily_statistics())"
python manage.py shell -c "from inventory.tasks import rotate_instance_password; print(rotate_instance_password(1))"
```

新建实例可能返回 `not_due`；到下一次 00:00 或 12:00 窗口即符合轮换条件。
统计任务只能记录当前状态，不提供指定过去日期的回填接口。

## 密钥与日志

Fernet 密钥从环境变量加载，启动时校验；不得将 `.env`、Token、真实数据库备份提交到仓库。
必须备份 `FERNET_KEY`：丢失后无法解密已有密码，直接换成新密钥也无法读取旧密文。
当前实现不包含加密主密钥轮换功能；生产可接入密钥管理系统。
耗时日志仅含方法、路由模板、状态码和毫秒数，不记录查询串、请求体或账号密码。
耗时统计到生成响应，不包含客户端传输时间或流式响应体的发送时长。
DRF 默认缓存限频按进程生效，多 Web 进程下需网关或共享缓存提供全局限频。

## 验证

```bash
python -m pip check
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate --noinput
python manage.py test --verbosity 2
```

测试包含 CRUD、鉴权、加密、输入验证、真实 TCP 监听与端口关闭、探测超时、错误响应耗时、
任务回滚、12 点边界、重复任务去重、零实例分组、历史快照、PostgreSQL 并发轮换。
SQLite 自动跳过依赖真实行锁的并发测试；GitHub Actions 使用 PostgreSQL 执行完整测试。
`requirements.txt` 锁定运行依赖版本；`requirements.in` 记录直接依赖的版本范围。

## 目录

```text
config/                 Django / Celery 配置和路由
inventory/models.py     模型和数据库约束
inventory/serializers.py 输入输出、密码写入
inventory/views.py      CRUD、鉴权、探测和统计查询
inventory/tasks.py      密码轮换、每日统计
inventory/middleware.py 请求耗时
inventory/migrations/   可提交的数据库迁移
inventory/tests/        行为与并发测试
scripts/init_env.py     安全生成本地环境配置
compose.yaml            PostgreSQL + Redis + Web + Worker + Beat
```

参考：[Django 事务](https://docs.djangoproject.com/en/5.2/topics/db/transactions/)、
[Celery 定时任务](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html)、
[Fernet](https://cryptography.io/en/latest/fernet/)。
