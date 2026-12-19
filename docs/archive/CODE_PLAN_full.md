# 工程在建项目情报平台 · 代码规划

> 版本：v0.1  
> 日期：2026-12-19  
> 对应产品计划：`PLAN.md` v0.3  
> 当前阶段：迭代 0（来源验证与样例项目）  
> 定位：北京为主、全过程工程咨询 / 项目管理业务优先，但项目类型不设行业白名单；不做“可投”预判的代码。  
> 说明：本文件只做代码规划，不是实现代码；接口片段是约定示意，不是最终实现。

---

## 0. 这份代码规划怎么用

### 0.1 回答什么问题

1. 代码怎么分层、文件和模块放哪里。
2. 公开网站的数据怎么从采集到项目卡片。
3. 数据库表、关键字段、约束和去重逻辑。
4. 每个迭代写哪些模块、先写什么、怎么验收。
5. 哪些东西首期明确不写，避免一开始做重。

### 0.2 与产品计划的关系

| 文件 | 职责 | 变更频率 |
|---|---|---|
| `PLAN.md` | 产品方向、范围、迭代目标、业务指标 | 每 2 周评审 |
| `CODE_PLAN.md` | 架构、模块、数据模型、任务拆分、测试与部署 | 每个里程碑更新 |
| `docs/adr/` | 不易回退的技术决策 | 随时 |
| Issue/看板 | 当前迭代的具体任务状态 | 每天 |

### 0.3 规划粒度

- 当前迭代（迭代 0 / M0）：拆分到模块和函数职责。
- 下一个迭代（迭代 1 / M1）：拆分到任务卡片和验收。
- 再往后（M2–M4）：只定模块边界和交付物，不提前写细任务。
- 不预测超过 6–8 周的实现细节；与产品计划的滚动节奏一致。

### 0.4 首期代码原则

1. **模块化单体。** 一个 FastAPI 应用 + 一个 PostgreSQL + 一个调度进程，不先上微服务、消息队列。
2. **同步优先。** SQLAlchemy 同步 + httpx 同步，降低调试和事务复杂度；Data 量上来再考虑异步。
3. **项目是主键。** 公告、许可、中标都是事件，`Project` 才是聚合根。
4. **Raw first。** 先保存原始响应和哈希，再解析；解析规则可重跑。
5. **幂等。** 同一页面重复抓、同一任务重复跑，不产生重复公告/项目/事件。
6. **来源隔离。** 每个来源一个 adapter，一个源改版不拖垮其他源。
7. **全量入库、排序展示。** 不因为“看起来不像我们能做的”丢数据；只在排序上偏好全过程咨询/项目管理机会。
8. **人工兜底。** 项目合并、字段冲突、来源缺失状态要可见、可复核、可撤销。
9. **先用成熟小工具。** 不上 Redis、Celery、Meilisearch、向量库、LLM 抽取，除非有指标证明需要。

---

## 1. 总体架构

```text
                     ┌─────────────────────────────────────────┐
                     │              Web 浏览器                 │
                     │      Jinja2 + HTMX + Tailwind           │
                     └──────────────────┬──────────────────────┘
                                        │ HTTP
                     ┌──────────────────▼──────────────────────┐
                     │       FastAPI Web / 轻量 JSON API       │
                     │  auth / dashboard / projects / follow    │
                     │  subscriptions / sources / review        │
                     └──────────────────┬──────────────────────┘
                                        │ 调用
                     ┌──────────────────▼──────────────────────┐
                     │                services                  │
                     │ projects / notices / followups /         │
                     │ subscriptions / sources / review / auth  │
                     └───────┬──────────────────────┬──────────┘
                             │                      │
                 ┌───────────▼──────────┐   ┌───────▼──────────┐
                 │  matching (纯函数)    │   │  notifications    │
                 │ 排序/机会提示/订阅匹配 │   │ 邮件/企微/日报     │
                 └───────────┬──────────┘   └──────────────────┘
                             │
     ┌───────────────────────▼──────────────────────────────┐
     │                  SQLAlchemy ORM                      │
     │                  PostgreSQL 16                       │
     │  projects / project_events / notices / lots / ...    │
     └───────────────────────▲──────────────────────────────┘
                             │
     ┌───────────────────────┴──────────────────────────────┐
     │               jobs（APScheduler / CLI）               │
     │   crawl_source / crawl_all / daily_digest / rescore   │
     └───────────────────────┬──────────────────────────────┘
                             │ 调用
     ┌───────────────────────▼──────────────────────────────┐
     │                  ingestion pipeline                   │
     │ snapshot → parse → notice 去重 → 项目归并 → 事件/标段   │
     └───────────────────────┬──────────────────────────────┘
                             │ 使用
     ┌───────────────────────▼──────────────────────────────┐
     │                    collectors                         │
     │  SourceAdapter（每源一个） → SourceHttpClient(httpx)   │
     │  robots / 限速 / 重试 / 原始响应 → RawRecord           │
     └───────────────────────┬──────────────────────────────┘
                             │
                ┌────────────┴────────────┐
                │ 公开网站：北京公共资源   │
                │ 交易、政府采购、住建、   │
                │ 四库一平台、发改委...    │
                └─────────────────────────┘

附件文件 → 本地磁盘 / 对象存储（DB 只存元数据、sha256、路径）
```

### 1.1 两条主流程

**采集流（写）：**

```text
CrawlRun 开始
  → adapter.discover() 列表页 → RawStub[]
  → adapter.fetch_detail() 详情页/附件 → RawRecord
  → 保存 raw_snapshot（按内容哈希去重）
  → adapter.parse() → ParsedNotice（纯函数，事务外）
  → 单条事务：Notice upsert → Project 归并 → ProjectEvent / Lot / Org 关联
  → 更新 CrawlRun 统计、项目阶段、评分
CrawlRun 结束 → 更新源健康
```

**阅读流（读）：**

```text
用户登录 → 项目列表（筛选/排序/分页）
        → 项目卡片（事实 + 时间线 + 标段 + 来源/缺失字段 + 机会提示）
        → 收藏/指派/写跟进 → 提醒
        → 订阅 → 每日/每周摘要
```

### 1.2 关键架构决定

| 决定 | 选择 | 理由 |
|---|---|---|
| 部署形态 | 模块化单体 | 3–10 人团队，先把业务跑通 |
| 数据库 | PostgreSQL 16 | JSONB、pg_trgm、事务、唯一约束、行数可控 |
| 后端 | FastAPI（同步路由） | 团队易上手，自动文档，生态成熟 |
| 前端 | Jinja2 + HTMX + Tailwind（standalone CLI） | 服务端渲染，无 SPA 构建负担；交互用 HTMX |
| 采集 | httpx + BeautifulSoup/lxml | 80% 公开页面是 HTML；JS 页面再按源启用 Playwright |
| 调度 | APScheduler + PostgreSQL advisory lock | 先单进程；多实例时锁防重复 |
| 任务队列 | 暂不用 Celery/Redis | 源数量少、日更为主；等并发和任务量需要时再引入 |
| 搜索 | PostgreSQL pg_trgm + 标准化字段 | 避免过早引入搜索服务；中文模糊匹配够用 |
| 附件 | 磁盘/对象存储，DB 存元数据 | 避免大文件进数据库 |
| 认证 | 内存/DB 用户 + 签名 Cookie 会话 | 内部工具，不做开放注册 |

---

## 2. 技术栈与依赖

### 2.1 运行时

| 组件 | 选型 | 版本建议 | 备注 |
|---|---|---|---|
| Python | CPython | 3.12+ | 团队统一 |
| 包管理 | uv | 最新稳定 | `pyproject.toml` + `uv.lock` |
| Web 框架 | FastAPI | 最新稳定 | 同步路由，依赖注入 |
| ASGI Server | Uvicorn | 最新稳定 | 开发/单机生产 |
| ORM | SQLAlchemy 2.x | 同步 Session | `Mapped` 类型风格 |
| 数据库驱动 | psycopg 3 | 二进制 | 不用 psycopg2 |
| 迁移 | Alembic | 最新稳定 | 每次改表必须迁移 |
| 数据库 | PostgreSQL | 16+ | Docker 本地/服务器 |
| 模板 | Jinja2 | 最新稳定 | 自动转义 |
| 前端交互 | HTMX | 最新稳定 | 局部刷新、表单提交 |
| CSS | Tailwind CSS standalone CLI | 最新稳定 | 不引入 Node 工程 |
| HTTP | httpx | 最新稳定 | 同步 Client |
| HTML 解析 | BeautifulSoup4 + lxml | 最新稳定 | 每源解析器独立 |
| 模糊匹配 | rapidfuzz | 最新稳定 | 项目名/单位名相似度 |
| PDF/Word | pdfplumber、python-docx | 最新稳定 | 附件文本抽取 |
| 调度 | APScheduler | 3.x | BackgroundScheduler |
| 设置 | pydantic-settings | v2 | 环境变量 |
| CLI | Typer | 最新稳定 | `python -m project_intel.cli` |
| 日志 | structlog | 最新稳定 | JSON/控制台可切换 |
| 密码哈希 | argon2-cffi | 最新稳定 | 不存明文 |
| 会话 | itsdangerous / Starlette SessionMiddleware | 最新稳定 | 签名 Cookie |
| 测试 | pytest、pytest-cov、respx | 最新稳定 | 单测/集成/HTTP mock |
| 代码质量 | ruff | 最新稳定 | lint + format |
| 可选浏览器 | Playwright | 按源启用 | 不首期默认安装，避免镜像变大 |

### 2.2 首期不引入

- Redis、Celery、RabbitMQ/Kafka。
- Meilisearch/Elasticsearch/OpenSearch。
- 向量数据库、embedding、LLM API 调用。
- React/Vue 独立 SPA。
- Kubernetes、Terraform、服务网格。
- 多租户、公开注册、对外 API。

> 升级触发条件：见第 14 节 ADR 候选。没有指标依据，不提前加组件。

---

## 3. 仓库结构

```text
building_seller/
├─ pyproject.toml
├─ uv.lock
├─ README.md
├─ PLAN.md
├─ CODE_PLAN.md
├─ .env.example
├─ .gitignore
├─ Dockerfile
├─ docker-compose.yml
├─ alembic.ini
├─ Makefile                        # 可选：常用命令入口
├─ migrations/
│  ├─ env.py
│  ├─ script.py.mako
│  └─ versions/
├─ src/
│  └─ project_intel/
│     ├─ __init__.py
│     ├─ main.py                   # create_app()，路由挂载，中间件
│     ├─ config.py                 # Settings
│     ├─ db.py                     # engine / SessionLocal / get_session
│     ├─ logging.py
│     ├─ cli.py                    # Typer 命令
│     ├─ domain/
│     │  ├─ enums.py               # StrEnum
│     │  ├─ models.py              # SQLAlchemy ORM
│     │  ├─ schemas.py             # Pydantic 输入/输出 DTO
│     │  └─ normalization.py       # 纯函数：标题/单位/金额/日期/地区
│     ├─ collectors/
│     │  ├─ base.py                # SourceAdapter ABC、RawStub/RawRecord/ParsedNotice
│     │  ├─ registry.py            # 适配器注册表
│     │  ├─ http.py                # 限速/重试/robots/UA
│     │  ├─ robots.py
│     │  ├─ parsing.py             # 通用日期/金额/文本清理
│     │  └─ sources/
│     │     ├─ bj_ggzy.py
│     │     ├─ bj_ccgp.py
│     │     ├─ bj_zjw.py
│     │     ├─ mohurd_jzsc.py
│     │     ├─ bj_fgw.py
│     │     ├─ bj_ghzrzy.py
│     │     └─ ...                 # 一个来源一个文件
│     ├─ ingestion/
│     │  ├─ pipeline.py            # 单条记录的入库编排
│     │  ├─ project_resolver.py    # 项目匹配/新建/合并候选
│     │  ├─ dedup.py               # 公告/事件/单位去重
│     │  ├─ stage.py               # 阶段推断
│     │  └─ attachments.py         # 附件下载/解析/哈希
│     ├─ services/
│     │  ├─ auth.py
│     │  ├─ projects.py
│     │  ├─ notices.py
│     │  ├─ followups.py
│     │  ├─ subscriptions.py
│     │  ├─ sources.py
│     │  ├─ review.py              # 合并复核
│     │  └─ dashboard.py
│     ├─ matching/
│     │  ├─ service_fit.py         # 服务类型/关键词偏好
│     │  ├─ scoring.py             # 排序分与理由
│     │  ├─ opportunity.py         # 下一步机会规则
│     │  └─ subscription_match.py
│     ├─ notifications/
│     │  ├─ email.py
│     │  ├─ wecom.py               # 迭代 3 再启用
│     │  └─ digest.py
│     ├─ jobs/
│     │  ├─ scheduler.py
│     │  ├─ crawl.py
│     │  ├─ digests.py
│     │  └─ maintenance.py
│     └─ web/
│        ├─ deps.py                # current_user、db session、模板
│        ├─ routes/
│        │  ├─ auth.py
│        │  ├─ health.py
│        │  ├─ dashboard.py
│        │  ├─ projects.py
│        │  ├─ followups.py
│        │  ├─ subscriptions.py
│        │  ├─ sources.py
│        │  └─ review.py
│        ├─ templates/
│        │  ├─ base.html
│        │  ├─ auth/login.html
│        │  ├─ dashboard/index.html
│        │  ├─ projects/list.html
│        │  ├─ projects/detail.html
│        │  ├─ followups/index.html
│        │  ├─ subscriptions/index.html
│        │  ├─ sources/index.html
│        │  ├─ review/index.html
│        │  └─ partials/
│        └─ static/
│           ├─ css/
│           └─ js/
├─ scripts/
│  ├─ verify_sources.py            # 迭代 0：来源可行性验证
│  └─ seed_samples.py              # 导入 20 条样例项目卡片
├─ tests/
│  ├─ conftest.py
│  ├─ unit/
│  │  ├─ test_normalization.py
│  │  ├─ test_dedup.py
│  │  ├─ test_stage.py
│  │  ├─ test_scoring.py
│  │  └─ test_subscription_match.py
│  ├─ collectors/
│  │  └─ test_<source>.py          # 每个源一份 HTML fixture 回归
│  ├─ integration/
│  │  ├─ test_pipeline_idempotency.py
│  │  ├─ test_project_resolution.py
│  │  └─ test_migrations.py
│  ├─ web/
│  │  └─ test_routes.py
│  └─ fixtures/
│     ├─ sources/<source_code>/
│     │  ├─ list_page_1.html
│     │  ├─ detail_1.html
│     │  └─ expected_1.json
│     └─ golden/
│        ├─ project_pairs.yaml     # 同一项目/不同项目标注
│        └─ sample_projects_seed.yaml
├─ samples/
│  └─ beijing_20_projects.md       # 迭代 0：20 个样例项目卡片
└─ docs/
   ├─ adr/
   │  ├─ 0001-sync-stack.md
   │  ├─ 0002-jinja-htmx.md
   │  ├─ 0003-project-as-aggregate.md
   │  └─ 0004-source-admission.md
   └─ sources/
      ├─ bj_ggzy.md
      ├─ bj_ccgp.md
      ├─ bj_zjw.md
      └─ mohurd_jzsc.md
```

### 3.1 分层依赖规则

| 模块 | 可以依赖 | 禁止依赖 |
|---|---|---|
| `domain` | 标准库、SQLAlchemy、Pydantic | 任何其他业务层 |
| `collectors` | `domain.enums/schemas`、`collectors.http` | DB、FastAPI、services |
| `ingestion` | `domain`、`collectors.base`、SQLAlchemy Session | FastAPI、web |
| `matching` | `domain.enums/schemas`、纯函数 | DB、HTTP、FastAPI |
| `services` | `domain`、matching、Session | FastAPI、模板、HTTP 采集 |
| `notifications` | services、外部邮件/企微客户端 | 采集、web 路由 |
| `jobs` | collectors、ingestion、services、notifications | 模板渲染（除非摘要） |
| `web` | services、matching 的只读结果、模板 | 直接写 ORM、直接发 HTTP 采集 |

**目的：**
- adapter 可以脱离数据库单测。
- 纯函数（归一化、去重、阶段、排序）可以大量表驱动测试。
- 以后拆任务进程或换前端，不动领域逻辑。

---

## 4. 核心接口约定

> 以下是代码规划层的接口草案；实现时可以调整字段名，但不能破坏职责边界。

### 4.1 采集适配器

```python
@dataclass(frozen=True)
class FetchContext:
    source_code: str
    since: datetime | None
    cursor: dict[str, Any]
    limit: int

@dataclass(frozen=True)
class RawStub:
    source_code: str
    external_id: str | None
    detail_url: str
    list_fields: dict[str, Any]     # 列表页能拿到的标题/日期/地区等
    record_hint: str | None         # notice/permit/award/...

@dataclass(frozen=True)
class RawRecord:
    source_code: str
    external_id: str | None
    url: str
    record_type: NoticeType
    fetched_at: datetime
    http_status: int
    content_type: str
    body_bytes: bytes | None
    list_fields: dict[str, Any]

@dataclass(frozen=True)
class ParsedNotice:
    source_code: str
    external_id: str | None
    url: str
    notice_type: NoticeType
    title: str
    publish_time: datetime
    content_text: str
    project_hint: ProjectHint
    organizations: list[OrgHint]
    lots: list[LotHint]
    attachments: list[AttachmentHint]
    raw_fields: dict[str, Any]
```

```python
class SourceAdapter(ABC):
    code: ClassVar[str]
    display_name: ClassVar[str]
    base_url: ClassVar[str]

    @abstractmethod
    def discover(self, ctx: FetchContext, http: SourceHttpClient) -> DiscoveryResult:
        """抓列表页/查询页，返回条目摘要和下一页 cursor。"""

    @abstractmethod
    def fetch_detail(self, stub: RawStub, http: SourceHttpClient) -> RawRecord:
        """抓详情页/附件列表，返回原始记录。列表页信息足够时可不抓详情。"""

    @abstractmethod
    def parse(self, raw: RawRecord) -> ParsedNotice:
        """纯函数：解析 HTML/JSON 为统一 DTO；不访问网络、不访问数据库。"""
```

```python
@dataclass(frozen=True)
class ProjectHint:
    name: str | None
    project_code: str | None          # 投资项目代码
    owner_name: str | None
    district: str | None
    address: str | None
    industry: str | None
    project_type: str | None
    investment_yuan: Decimal | None
    stage_hint: ProjectStage | None
    permit_no: str | None

@dataclass(frozen=True)
class OrgHint:
    name: str
    role: OrganizationRole
    credit_code: str | None = None

@dataclass(frozen=True)
class LotHint:
    lot_no: str | None
    name: str | None
    scope: str | None
    control_price_yuan: Decimal | None
    qualification_text: str | None
    deadline_at: datetime | None

@dataclass(frozen=True)
class AttachmentHint:
    url: str
    filename: str | None
    content_type: str | None
```

**约定：**
- 每个来源一个模块、一个 `code`（如 `bj_ggzy`），并在 `collectors/registry.py` 注册。
- 每个 adapter 只关心自己的页面结构；通用日期/金额解析函数放 `collectors/parsing.py`。
- 解析失败抛 `ParseError`（带来源、URL、原因），由 pipeline 记录到 `crawl_runs` / 日志，不阻塞其他条目。
- Adapter 不写数据库、不发通知、不写业务规则。
- 添加一个来源必须同时提交：adapter、HTML fixture、expected JSON、`docs/sources/<code>.md`。

### 4.2 HTTP 客户端

`SourceHttpClient` 封装：

- 每个源独立配置：`timeout_seconds`、`min_interval_seconds`、`max_retries`、`max_pages`、`user_agent`、`respect_robots`。
- 请求前检查 robots.txt；不允许的路径直接跳过并记录。
- 指数退避重试：仅对网络错误、429、5xx；4xx 不盲目重试。
- 429 读取 `Retry-After`；连续失败触发源告警。
- 响应大小上限（例如 10 MB）和附件大小上限（例如 50 MB）；下载文件校验 `Content-Type` 和扩展名。
- 附件 URL 只允许 http/https，且解析到公网地址；禁止访问内网/回环地址（防 SSRF）。
- 统一编码处理：优先 `response.encoding`，异常时尝试 UTF-8/GB18030。
- 不在日志里打印敏感头、Cookie、个人信息；本项目原则上不需要登录 Cookie。

### 4.3 入库管线

```python
def ingest_raw_record(
    session: Session,
    source: Source,
    raw: RawRecord,
    parsed: ParsedNotice,
    snapshot_id: int,
    crawl_run_id: int,
) -> IngestOutcome:
    ...
```

`IngestOutcome` 至少包含：`notice_id`、`project_id`、`created_notice`、`created_project`、`linked_existing`、`merge_candidates`、`warnings`。

---

## 5. 数据模型规划

### 5.1 枚举

```python
class NoticeType(StrEnum):
    PROJECT_APPROVAL = "project_approval"        # 立项/核准/备案
    PLANNING_PERMIT = "planning_permit"          # 用地/工程规划许可
    CONSTRUCTION_PERMIT = "construction_permit"  # 施工许可
    TENDER = "tender"                            # 招标/资格预审/采购公告
    CORRECTION = "correction"                    # 更正/澄清/延期
    AWARD = "award"                              # 中标候选人/中标结果
    CONTRACT = "contract"                        # 合同公告
    COMPLETION = "completion"                    # 竣工验收
    OTHER = "other"

class ProjectStage(StrEnum):
    UNKNOWN = "unknown"
    INITIATED = "initiated"       # 立项/备案
    PLANNING = "planning"         # 规划许可/前期
    DESIGN = "design"             # 设计阶段
    TENDERING = "tendering"       # 招标阶段
    CONSTRUCTION = "construction" # 施工许可/在建
    COMPLETED = "completed"       # 竣工验收
    SUSPENDED = "suspended"       # 暂停/终止

class ServiceType(StrEnum):
    FULL_PROCESS_CONSULTING = "full_process_consulting"  # 全过程工程咨询
    PROJECT_MANAGEMENT = "project_management"            # 项目管理
    AGENT_CONSTRUCTION = "agent_construction"            # 代建（相关，可配置）
    SUPERVISION = "supervision"
    COST_CONSULTING = "cost_consulting"
    BIDDING_AGENCY = "bidding_agency"
    DESIGN = "design"
    CONSTRUCTION = "construction"
    OTHER = "other"

class OrganizationRole(StrEnum):
    OWNER = "owner"                  # 业主/建设单位
    AGENCY = "agency"                # 招标代理
    DESIGN = "design"
    CONSTRUCTION = "construction"
    SUPERVISION = "supervision"
    COST = "cost"
    CONSULTING = "consulting"        # 全过程咨询/项目管理
    OTHER = "other"

class FollowUpStatus(StrEnum):
    WATCHING = "watching"            # 值得跟/观察
    CONTACTING = "contacting"        # 已联系业主
    BIDDING = "bidding"              # 准备投标
    PAUSED = "paused"
    ABANDONED = "abandoned"

class ProjectStatus(StrEnum):
    ACTIVE = "active"
    MERGED = "merged"
    ARCHIVED = "archived"

class MergeStatus(StrEnum):
    PENDING = "pending"
    MERGED = "merged"
    REJECTED = "rejected"
```

> 重点服务类型以配置项 `PRIMARY_SERVICE_TYPES` 管理，默认 `full_process_consulting`、`project_management`、`agent_construction`；不要在代码里写死业务偏好。

### 5.2 表清单

| 表 | 用途 | 关键约束/索引 |
|---|---|---|
| `users` | 内部用户 | `email` 唯一；`password_hash`；`role`（admin/member） |
| `sources` | 来源注册表 | `code` 唯一；`enabled`；`config` JSONB |
| `source_cursors` | 每源增量游标 | `source_id` 唯一；`cursor` JSONB |
| `crawl_runs` | 每次采集运行 | `source_id` + `started_at` 索引；`status` |
| `raw_snapshots` | 原始响应快照 | `(source_id, url, body_hash)` 唯一；`crawl_run_id` |
| `notices` | 归一后的公告/记录 | `fingerprint` 唯一；`(source_id, external_id)` 部分唯一；`project_id` 索引 |
| `attachments` | 附件元数据 | `(notice_id, sha256)` 唯一；文件在磁盘/对象存储 |
| `projects` | 项目主档 | `project_code` 唯一（可空）；`normalized_name` trigram；`stage`/`district` 索引 |
| `project_identifiers` | 项目多类标识 | `(kind, value)` 唯一；`project_id` 索引 |
| `project_aliases` | 项目别名 | `(project_id, normalized_alias)` 唯一 |
| `project_events` | 项目时间线 | `project_id` + `event_date`；`dedup_key` 唯一 |
| `organizations` | 单位/业主/参建方 | `credit_code` 唯一（可空）；`normalized_name` trigram |
| `project_organizations` | 项目-单位-角色 | `(project_id, organization_id, role)` 唯一 |
| `lots` | 标段/包 | `notice_id` 索引；`(notice_id, lot_no)` 唯一 |
| `merge_candidates` | 待人工确认的项目合并 | `(left_project_id, right_project_id)` 唯一；`status` |
| `subscriptions` | 订阅规则 | `user_id` 索引；`enabled` |
| `follow_ups` | 项目跟进 | `(project_id, user_id)` 唯一；`next_due_at` 索引 |
| `notification_logs` | 推送幂等日志 | `(user_id, kind, channel, payload_hash)` 唯一 |
| `audit_logs` | 人工操作审计 | `entity_type` + `entity_id`；`created_at` |

### 5.3 核心字段（重点表）

**`projects`**

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | bigserial PK | |
| `project_code` | varchar nullable unique | 投资项目在线审批代码，可能为空 |
| `name` | varchar not null | 规范名称 |
| `normalized_name` | varchar not null | 归一化名称，用于模糊匹配/搜索 |
| `owner_id` | FK organizations nullable | 业主/建设单位 |
| `district` | varchar nullable | 北京区名，后续映射行政区划码 |
| `address` | text nullable | 地址/位置 |
| `industry` | varchar nullable | 行业分类（房建/市政/交通/水利/能源...） |
| `project_type` | varchar nullable | 项目类型（新建/改建/扩建/装修...） |
| `construction_nature` | varchar nullable | 建设性质（政府投资/企业投资/其他） |
| `scale_text` | text nullable | 建设规模原文 |
| `investment_yuan` | numeric(18,2) nullable | 总投资（元），解析时统一单位 |
| `stage` | enum not null default unknown | 当前阶段 |
| `stage_confidence` | numeric(3,2) nullable | 阶段推断置信度 0–1 |
| `start_date` / `completion_date` | date nullable | 计划/实际开竣工 |
| `first_seen_at` / `last_seen_at` | timestamptz | 首次/最近一次见到 |
| `status` | enum not null | active/merged/archived |
| `merged_into_id` | FK projects nullable | 被合并到哪个项目 |
| `priority_score` | numeric(5,2) | 排序分（不是过滤条件） |
| `priority_reasons` | JSONB | 排序理由/标签 |
| `confidence` | numeric(3,2) | 项目聚合置信度 |
| `created_at` / `updated_at` | timestamptz | |

**约束与索引：**
- `project_code` 唯一（PostgreSQL 唯一索引允许多个 NULL）。
- `normalized_name` 建 `gin (normalized_name gin_trgm_ops)`。
- `(stage, district)`、`last_seen_at`、`owner_id` 建 btree。
- 同一项目被合并后 `status=merged`，`merged_into_id` 必须非空；应用层 + `CHECK` 约束。

**`project_identifiers`**

| 字段 | 说明 |
|---|---|
| `project_id` | FK |
| `kind` | `investment_project_code` / `construction_permit_no` / `tender_project_code` / `land_cert_no` |
| `value` | 标识值（归一化后） |
| `source_id` | 来源 |
| 唯一 | `(kind, value)` |

> 一个项目可能同时有立项代码、施工许可号、招标项目编号，不能都塞进 `projects` 的单个字段。

**`notices`**

| 字段 | 说明 |
|---|---|
| `source_id` / `external_id` | 来源与来源内 ID |
| `url` | 原文链接 |
| `title` / `normalized_title` | 标题 |
| `notice_type` | 枚举 |
| `publish_time` | 发布时间（timestamptz，入库统一 UTC，展示北京时间） |
| `content_text` | 清洗后正文文本 |
| `content_hash` | 正文/关键字段哈希 |
| `fingerprint` | 公告级唯一指纹（见 6.2） |
| `raw_snapshot_id` | 原始快照 |
| `project_id` | 可空，未归并的公告保留在待复核区 |
| `first_seen_at` / `last_seen_at` | |
| `status` | active/ignored/duplicate |

**`project_events`**

- `event_type`（NoticeType）、`event_date`、`title`、`summary`、`notice_id`、`source_id`、`evidence_url`、`confidence`。
- `dedup_key` 由 `source_code + external_id/url + event_type` 生成，唯一。
- 项目时间线按 `event_date` 排序；同一天多个事件保留，前端合并展示。

**`lots`**

- 标段号、名称、招标范围、控制价（元）、资格条件原文、投标截止时间、保证金（元）。
- 资格条件/评分办法首期保留原文；结构化字段后续迭代再加，不提前做复杂抽取。

**`follow_ups`**

- 跟进状态、下一步动作、下次提醒时间、备注。
- 迭代 3 增加跟进变更历史（`follow_up_events` 或 audit_logs 扩展）；MVP 可先只保留当前状态 + audit。

**`subscriptions`**

- 关键词列表、排除词、区域列表、项目类型、阶段、服务类型、金额上下限、是否启用。
- 首期“任一关键词命中 + 排除词不命中 + 其他条件满足”；不做复杂布尔表达式，避免过早复杂化。

**通用字段：** 所有表带 `created_at` / `updated_at`（`timestamptz`，应用侧统一 UTC 写入）。

### 5.4 金额、日期、地区的统一约定

- **金额：** 数据库只存“元”（`investment_yuan` / `control_price_yuan`）；解析 `万元`/`亿元` 时统一换算；原文保留在 `raw_fields` 或 `scale_text`。
- **日期：** 时间点用 `timestamptz`（UTC 入库，Asia/Shanghai 展示）；只有日期意义的事件用 `date`。
- **地区：** 先存北京区名（东城/西城/朝阳/海淀/丰台/石景山/门头沟/房山/通州/顺义/昌平/大兴/怀柔/平谷/密云/延庆），再映射行政区划码；未知留空。
- **单位名称：** `name` 保留原文，`normalized_name` 存归一化结果；不要用归一化结果覆盖原文。

### 5.5 迁移策略

- Alembic 是唯一 schema 变更入口；生产/测试都不用 `create_all`。
- 每个迁移必须可升级（`upgrade`）；回滚（`downgrade`）尽量支持。
- CI 中执行：`alembic upgrade head` + 空库从头升级测试。
- 数据修复（backfill）单独写脚本，不放迁移里做重计算。

---

## 6. 采集层规划

### 6.1 来源优先级（迭代 0 验证后再定）

| 优先级 | Adapter code（建议） | 来源（示例域名，需验证） | 主要拿什么 |
|---|---|---|---|
| P0 | `bj_ggzy` | 北京市公共资源交易服务平台（ggzyfw.beijing.gov.cn） | 北京招标/中标/更正公告 |
| P0 | `bj_ccgp` | 北京市政府采购网（ccgp-beijing.gov.cn） | 政府采购/咨询类采购公告 |
| P0/P1 | `bj_zjw` | 北京市住建委（zjw.beijing.gov.cn） | 施工许可、竣工验收、资质等 |
| P1 | `mohurd_jzsc` | 全国建筑市场监管公共服务平台（jzsc.mohurd.gov.cn） | 项目、施工许可、参建单位 |
| P1 | `bj_fgw` | 北京市发改委（fgw.beijing.gov.cn） | 立项/核准/备案、招标方案核准 |
| P1 | `bj_ghzrzy` | 北京市规自委（ghzrzyw.beijing.gov.cn） | 用地/工程规划许可 |
| P2 | `cn_ceb` | 中国招标投标公共服务平台 | 全国招标公告 |
| P2 | `cn_ggzy` | 全国公共资源交易平台 | 全国交易公告 |
| P2（探索） | `private_*` | 企业官网/采购平台、产权交易所、代理机构网站 | 个人业主/民营公司采购；先验证来源，不先写代码 |

> 上表是候选，不是承诺。每个源必须经过 `PLAN.md` 的来源准入评分和合规检查后，才允许进入 `collectors/sources/`。

### 6.2 公告指纹与幂等键

```text
notice_fingerprint = sha256(
    source_code + "|" +
    (external_id if exists else canonical_url) + "|" +
    notice_type + "|" +
    published_date + "|" +
    content_hash
)
```

- `content_hash`：正文文本 + 关键字段（标题、业主、金额、截止时间）归一化后的哈希。
- 同一公告被重复抓取：`notices` 更新 `last_seen_at`，不新建；原始快照按 `(source_id, url, body_hash)` 去重。
- 同一项目在不同来源发布：公告分别保留（各自来源不同），通过 `project_id` 聚合到同一个 `Project`。
- 公告内容变更（更正/延期）：`content_hash` 不同 → 新公告或更新同一公告？**规则：**
  - 来源 + 外部 ID 相同，内容变化：更新 `notices` 当前正文，保留旧快照；新增 `ProjectEvent`（更正/延期）；不要覆盖历史事件。
  - 外部 ID 缺失/变化：按指纹新建，再用项目归并连起来。

### 6.3 列表页与详情页

- **列表页**：只做发现和翻页。能拿到多少字段就放 `RawStub.list_fields`，但不强求全部。
- **详情页**：公告正文、附件、截止时间、资格条件等以详情页为准；列表页的日期只作为候选，解析后以详情页为准。
- **增量抓取**：优先使用来源的日期筛选/分页；没有筛选时，连续翻页直到遇到“已见过的外部 ID/URL”或超过 `max_pages`。不无限制翻历史。
- **回填**：迭代 2 增加回填命令（按时间范围抓历史），默认关闭，避免误抓全站。

### 6.4 反爬与合规边界

- 只抓公开页面；不登录、不绕验证码、不碰付费墙、不伪造来源。
- 每个源在 `docs/sources/<code>.md` 记录：robots 结论、条款结论、建议频率、字段说明、已知缺口、联系人（如有）。
- `SourceHttpClient` 默认每源最小请求间隔（例如 2 秒）和并发上限 1；按源调整，不搞全站高并发。
- 网站条款/robots 不允许时：停止该源；改用官方接口/开放数据/商业 API/人工补充，不绕过。
- JS 渲染页面：只有确认必要且合规时才启用 Playwright；不默认全站走浏览器。

### 6.5 来源验证脚本（迭代 0）

`scripts/verify_sources.py` 目标不是生产爬虫，而是验证：

1. 列表页是否可匿名访问、有无分页/日期筛选。
2. 详情页字段完整度：标题、发布时间、正文、业主、地区、金额、截止时间、附件。
3. robots.txt / 条款 / 是否需要登录或验证码。
4. 请求频率试验（低频）与响应大小、编码。
5. 输出一份 `docs/sources/verification_report.md`，并提出 P0 源选择建议。

---

## 7. 入库管线与项目归并

### 7.1 单条记录入库步骤

```text
ingest_raw_record(session, source, raw, parsed, snapshot_id, crawl_run_id):
  1. 生成 notice_fingerprint
  2. upsert Notice（存在则更新 last_seen_at/正文快照引用；不存在则插入）
  3. 如 notice_type 对应项目事件，生成 EventHint
  4. resolve_project(parsed.project_hint, parsed.organizations):
       - 命中项目标识 → 直接关联
       - 模糊匹配 → 自动关联 / 新建 provisional + 合并候选 / 新建项目
       - 无匹配 → 新建项目（如果项目名/业主足够）
  5. 写入 ProjectEvent（dedup_key 唯一），关联 notice
  6. upsert Organization（信用代码优先；否则标准化名称）
  7. 写 ProjectOrganization（业主、代理、设计、施工、监理等）
  8. 写 Lot（标段）
  9. 重新计算项目阶段（stage.infer_stage）
 10. 更新项目 priority_score / priority_reasons（matching.scoring）
 11. 返回 IngestOutcome
```

**事务策略：**
- 解析在事务外完成（CPU 操作）。
- 单条公告入库一个事务；失败只回滚这一条并记录 `warnings`，其他条目继续。
- `CrawlRun` 统计在所有条目结束后统一写；中途崩溃通过 `status=running` + 超时清理。

### 7.2 项目匹配规则

按顺序尝试：

| 顺序 | 规则 | 处理 |
|---|---|---|
| 1 | `project_code` / 施工许可号 / 招标项目编号在 `project_identifiers` 命中 | 直接关联 |
| 2 | 归一化项目名 + 业主 + 区县 完全相同（或别名表命中） | 直接关联 |
| 3 | 名称相似度 ≥ 自动阈值，且业主相同/区县相同/时间窗口接近 | 自动关联（记录匹配理由） |
| 4 | 名称相似度在“候选区间” | 新建 provisional 项目 + 写 `merge_candidates` |
| 5 | 低于候选阈值，或没有项目名 | 公告先 `project_id` 为空，进“未归并公告”列表；后续人工或规则再归并 |

**实现约定：**
- 名称归一化（`domain/normalization.py`）：去空白、全角转半角、统一括号、去除“项目/工程”等泛词只在相似度计算时处理，不修改展示名。
- 相似度：`rapidfuzz` 的 `token_set_ratio` / `partial_ratio` 组合 + 字符 bigram Jaccard；阈值放配置，用金标准集调。
- 项目名短或通用（如“XX 改造工程”）时降低自动关联，必须业主+地区+时间同时满足。
- 阈值初始建议：自动 ≥ 88、候选 70–87；最终以 `tests/fixtures/golden/project_pairs.yaml` 的评测结果为准，不在代码中写死。
- 任何自动关联都写 `project_aliases`/`project_events` 证据，并在 UI 显示来源。

### 7.3 项目阶段推断

`ingestion/stage.py` 纯函数：

```text
infer_stage(events) -> (ProjectStage, confidence)
```

事件优先级（高到低，示意）：

1. 竣工验收 → `COMPLETED`
2. 施工许可 → `CONSTRUCTION`
3. 招标公告/资格预审/中标结果 → `TENDERING`
4. 设计招标/设计结果（如接入） → `DESIGN`
5. 规划许可 → `PLANNING`
6. 立项/备案 → `INITIATED`
7. 无有效事件 → `UNKNOWN`

**规则：**
- 事件有日期时按日期；无日期按入库顺序兜底。
- 更正/延期/终止：不直接改变阶段，但终止可标 `SUSPENDED`（需人工确认规则）。
- 多条冲突（先有施工许可又有新立项公告）保留所有事件，阶段取“最新有效证据”，并在 UI 显示依据。
- 置信度：0.9 硬证据（许可/验收）、0.7 招标/中标、0.6 立项、0.3 仅靠关键词。只做提示，不做承诺。

### 7.4 机会提示（不是“可投”判断）

`matching/opportunity.py` 规则输出“值得关注的机会提示”，附理由和不确定性：

| 项目状态/事件 | 提示（示例） | 说明 |
|---|---|---|
| 刚立项/备案，业主已知 | 全过程咨询/项目管理早期接触 | 建议业务确认，不是招标事实 |
| 设计/前期阶段 | 关注设计管理、全过程咨询采购 | 依赖规则 |
| 招标公告标题/标段含“全过程工程咨询 / 项目管理 / 代建”等 | 直接服务机会（待核资格） | 优先展示，资格条件看原文 |
| 施工许可/开工 | 项目已开工，关注后续咨询/管理/分包机会 | 不假设一定会再招标 |
| 多次更正/延期 | 截止/计划变化，建议复核 | 避免错过时间 |

- 关键词表放配置/数据库，不放死在模板。
- 每条提示带“推断”标签 + 依据事件链接，业务可标记“有用/无用”，用于迭代 3 调规则。
- 系统绝不输出“我们能投/不能投”的结论。

### 7.5 单位（Organization）归并

- 优先统一社会信用代码（如公告/四库一平台提供）。
- 无代码时，按标准化名称 + 地区；先做“同一名称合并 + 别名维护”，不做激进模糊合并。
- 常见后缀处理保守：`有限公司`、`有限责任公司`、`（北京）` 等只作为辅助相似度，不要直接删除后展示。
- 业主与“招标人/采购人”可能是同一单位不同角色；归并到同一 `Organization`，角色通过 `ProjectOrganization` 区分。

### 7.6 人工复核（Review）

- `merge_candidates` 列表：左右两项目卡片并排，展示名称、业主、地区、时间线、证据链接、相似度理由。
- 操作：合并（选择保留哪个主项目）、拒绝（记为不同项目）、稍后。
- 合并动作：
  - 被合并项目 `status=merged`、`merged_into_id=target`；
  - 迁移 notices/events/lots/project_organizations/identifiers/aliases；
  - 冲突字段不覆盖，保留多值或写警示；
  - 写 `audit_logs`；支持撤销（迭代 2 加“拆分”前先保证审计可追溯）。
- 公告未归并（`project_id` 为空）的列表：可手动指定项目或新建项目。

---

## 8. 排序、订阅与通知

### 8.1 排序分（只影响顺序，不隐藏）

`matching/scoring.py` 输出 0–100 分 + 理由列表：

| 维度 | 权重（配置项） | 说明 |
|---|---|---|
| 服务匹配 | 40 | 标段/公告标题/项目类型命中全过程咨询、项目管理、代建等 |
| 阶段/时效 | 25 | 近期有新事件；早期阶段（立项/设计/招标前）加权 |
| 项目完整度 | 15 | 业主、地区、金额、规模等字段完整 |
| 地域匹配 | 10 | 北京/目标区优先 |
| 订阅/人工加权 | 10 | 用户订阅命中、手动关注 |

- 权重组放在配置（后续可放数据库）；不改变“全部项目”列表的可见性。
- `priority_reasons` 示例：`["服务类型：全过程工程咨询", "阶段：立项", "最近 2 天内新事件"]`。
- 列表默认“综合排序”，可切“最新更新/最新发布/最近跟进”；不提供“只看能投的”。

### 8.2 订阅匹配

`matching/subscription_match.py`：

```text
matches(subscription, project, latest_events) -> bool
```

- 关键词：对项目名、最新公告标题、标段名、业主名做包含匹配（标准化后）。
- 排除词：命中则排除。
- 地区/项目类型/阶段/服务类型/金额范围：结构化过滤。
- 首期不做复杂 AND/OR 布尔表达式；一个订阅多条规则足够。

### 8.3 日报/摘要

- 每日 08:30（Asia/Shanghai）生成：
  - 新项目（首次出现）
  - 有重要新事件的项目（新招标、更正、中标）
  - 订阅命中的项目
- 邮件 HTML + 纯文本；每个项目一行：名称、业主、地区、阶段、最近事件、机会提示（标注推断）、链接。
- 用 `notification_logs` 做幂等：同一用户同一内容只发一次；重跑不重复发送。
- 推送渠道：迭代 1 只做 SMTP 邮件；企业微信机器人/钉钉在迭代 3 通过 `notifications/` 接口加入，不影响业务逻辑。
- 每封邮件带“管理订阅”和“退订/暂停”链接（内部用户也可在页面关闭）。

### 8.4 实时提醒（后续）

- 迭代 3：对“跟进中”的项目，新公告/截止时间变化触发即时提醒（企微/邮件）。
- 迭代 1–2 不做实时，避免噪音和复杂度。

---

## 9. Web 页面与路由规划

### 9.1 页面清单

| 路径 | 页面 | 核心内容 | 迭代 |
|---|---|---|---|
| `/login` | 登录 | 内部账号登录/退出 | M1 |
| `/` | 工作台 | 今日/本周新项目、全过程咨询类机会、我的跟进、源健康摘要 | M1 |
| `/projects` | 项目列表 | 筛选（关键词/地区/阶段/类型/服务机会/来源）、排序、分页；卡片/表格切换 | M0 只读样例 → M1 真实数据 |
| `/projects/{id}` | 项目卡片 | 事实字段、阶段时间线、参建单位、标段/公告、来源与缺失字段、机会提示、跟进面板、合并/拆分入口 | M0 只读样例 → M1 跟进 |
| `/followups` | 跟进池 | 按状态分组、下一步、到期提醒 | M1（简版）/ M3 |
| `/subscriptions` | 订阅 | 增删改查、预览命中 | M2 |
| `/sources` | 来源健康 | 成功率、最近运行、条数、失败原因、手动触发（admin） | M1 |
| `/review` | 合并复核 | 待复核项目对、未归并公告（admin/数据运营） | M2 |
| `/admin/users` | 用户 | 内部用户管理 | M2 |
| `/healthz` | 健康检查 | 进程存活 + DB 可用 | M0 |
| `/readyz` | 就绪检查 | DB/迁移状态可选 | M1 |

> 迭代 0 的 M0 只要求：`/healthz` + 只读 `/projects`、`/projects/{id}` 展示 20 个样例卡片；先验证结构，不接真实采集。

### 9.2 项目卡片信息顺序（重要）

从上到下：

1. **标题区：** 项目名、阶段徽章、综合排序分（若启用）、跟进按钮、来源链接。
2. **一句话事实：** 业主、地区、投资额、建设规模、当前阶段、最近更新时间。
3. **机会提示区：** “全过程咨询/项目管理相关线索（推断）”，列依据；标明“不是招标事实”。
4. **关键时间线：** 立项 → 规划 → 招标 → 中标 → 施工许可 → 竣工；每个节点带日期、来源、原文链接。
5. **正在招标/可投标段：** 标段名称、截止时间、资格条件摘要、原文附件；没有则显示“暂无”。
6. **参建单位：** 业主/代理/设计/施工/监理/咨询；未知留空。
7. **关联公告：** 列表 + 类型 + 发布时间 + 来源。
8. **信息来源与缺失字段：** 每个关键字段来自哪个源；哪些字段未知；合并/冲突提示。
9. **跟进面板：** 负责人、状态、下一步、下次提醒、备注、操作历史。

**UI 原则：**
- 不用“能不能投/可投”字样；用“值得跟/跟进中/已放弃”。
- 所有推断内容有“推断”标签，所有事实有来源链接。
- 未知字段显示“未知”，不编造、不隐藏缺失。
- 原始公告 HTML 不作为富文本渲染；只展示清洗后的纯文本/安全转义内容，附件单独下载。

### 9.3 表单与交互

- HTMX 处理：列表筛选局部刷新、收藏/跟进状态、订阅预览、合并候选操作。
- 表单 POST：
  - CSRF token 校验。
  - 服务端校验（Pydantic）。
  - 成功后重定向或返回 HTMX 片段。
- 错误提示面向业务人员：例如“来源页结构变化，抓取失败，已通知管理员”，不展示堆栈。

### 9.4 权限

| 角色 | 权限 |
|---|---|
| `member` | 查看项目/列表、收藏/跟进、管理自己的订阅、查看来源健康 |
| `admin` | 以上 + 用户管理、来源启停/手动采集、合并复核、字段修正 |

- 不开放公开注册；账号由 admin 创建或 CLI 创建。
- 所有页面登录后可见（health 除外）。
- 写操作记录 `audit_logs`（合并、拆分、字段修改、来源变更）。

---

## 10. 任务调度、运维与部署

### 10.1 调度任务

| 任务 | 默认时间（Asia/Shanghai） | 说明 |
|---|---|---|
| `crawl_sources(p0)` | 每日 06:00 | P0 源采集 |
| `crawl_sources(p1)` | 每日 06:30 | P1 源采集 |
| `rescore_projects` | 每次采集后 | 只重算受影响项目 |
| `send_daily_digest` | 每日 08:30（工作日可配置） | 日报邮件；幂等 |
| `check_source_health` | 每小时 | 最近运行失败/零条数告警 |
| `cleanup_raw_snapshots` | 每月 1 日 03:00 | 按保留期清理旧快照 |
| `backup` | 每日 02:00（运维脚本） | `pg_dump` + 附件目录打包 |

- 任务用 APScheduler `BackgroundScheduler`，启动时从配置读取；生产建议单独进程运行 scheduler，Web 进程不跑定时任务（避免多 worker 重复）。
- 每个源采集前获取 PostgreSQL advisory lock（按 source_code），结束后释放；防止重入/多进程重复。
- `crawl_runs` 记录触发方式（schedule/manual/cli）、起止时间、条数、失败数、cursor_before/after、错误摘要。
- 手动“立即采集”只允许 admin，且同样走锁。

### 10.2 CLI 命令

```text
project-intel init-db                     # alembic upgrade head
project-intel create-user --email ... --role admin
project-intel crawl --source bj_ggzy --limit 20
project-intel crawl-all --priority P0
project-intel seed-samples                # 导入迭代 0 样例项目卡片
project-intel digest --date 2026-12-19 --dry-run
project-intel rescore --all
project-intel verify-source --url ...     # 开发期来源检查（低频）
project-intel export-sample --project-id ...
```

### 10.3 部署形态（首期）

```text
云服务器（单台，2C4G 起步，按数据量升级）
  ├─ Docker Compose
  │   ├─ app（FastAPI + Uvicorn，1 worker）
  │   ├─ db（PostgreSQL 16，数据卷）
  │   └─ scheduler（同镜像，RUN_MODE=scheduler）
  ├─ 附件目录（宿主机卷；后续可换对象存储）
  ├─ Nginx/Caddy（HTTPS，可选；先安全组/VPN 访问）
  └─ 备份 cron（pg_dump + 附件）
```

- 访问方式：先公司内网/VPN/白名单 IP；不公网匿名开放。
- 环境变量（`.env`，不入库）：`DATABASE_URL`、`SECRET_KEY`、`APP_ENV`、`TZ=Asia/Shanghai`、`SMTP_*`、`MAIL_FROM`、`ADMIN_EMAIL`、`WECOM_WEBHOOK`（后续）、`CRAWL_USER_AGENT`、`ATTACHMENT_DIR`、`RAW_RETENTION_DAYS`、`PRIMARY_SERVICE_TYPES`。
- 日志：structlog JSON 到 stdout；Docker 日志轮转；错误日志保留请求 ID/源/URL，不打印正文中的个人信息。
- 备份：每日 `pg_dump -Fc` + 附件增量；保留 7 日/4 周；每季度演练一次恢复。
- 监控：`/healthz` + 源健康页 + 邮件/企微告警；不引入 Prometheus/Grafana 直到需要。

---

## 11. 测试与质量

### 11.1 测试分层

| 层 | 范围 | 工具/方式 | 是否进 CI |
|---|---|---|---|
| 单元测试 | 归一化、金额/日期解析、指纹、阶段推断、排序、订阅匹配 | pytest，表驱动 | 是 |
| 适配器测试 | 每个来源列表/详情解析 | 固定 HTML fixture + expected JSON | 是 |
| 集成测试 | pipeline 入库、幂等重跑、项目归并、合并迁移 | pytest + 真实 PostgreSQL 测试库 | 是 |
| 合并金标准 | 项目对是否同项目、阈值评测 | `project_pairs.yaml` + 指标输出 | 是 |
| Web 测试 | 登录、列表筛选、详情、跟进、权限 | FastAPI TestClient / httpx | 是 |
| 迁移测试 | 空库 upgrade head | Alembic | 是 |
| 在线冒烟 | 真实网站低频抓取 | 标记 `@pytest.mark.live`，手动/每日非阻塞 | 否（默认跳过） |

### 11.2 关键测试用例

1. 同一 fixture 解析两次，字段一致。
2. 同一公告重复入库，不新增 notice / event。
3. 同一公告内容更新（更正），更新当前内容并新增 event，不丢旧快照。
4. 同一项目来自不同来源，经标识/名称+业主+地区归并到同一 project。
5. 错误合并不丢数据；merge 后 queries 返回目标项目及其关联。
6. 项目阶段推断：立项 → 招标 → 施工许可 → 竣工，按预期变化。
7. 排序分变化不影响“全部项目”可见数量。
8. 日报重复运行不重复发（notification_logs）。
9. 未登录访问重定向登录页；member 不能访问 `/review`、`/sources` 的写操作。
10. 来源解析失败：记录失败，不抛到整批任务中断。

### 11.3 Fixture 规则

- 每个源至少保存：列表页 1 份、详情页 2 份（不同类型）、异常/空页面 1 份。
- fixture 来自真实公开页面，但必须**脱敏**：去掉个人手机号、身份证号、联系人姓名（或替换为占位符）；保留结构与业务字段。
- 每份 fixture 配 `expected_*.json`；改解析器必须同步改期望并 review。
- 来源改版时，先更新 fixture 复现失败，再修 adapter（测试驱动）。

### 11.4 CI 流程

```text
push / PR
  → ruff format --check + ruff check
  → alembic upgrade head（空库）
  → pytest（unit + collectors + integration + web，排除 live）
  → docker build（合并到主分支时）
```

- 覆盖率：关注 `domain/`、`ingestion/`、`matching/` 行覆盖 ≥ 80%；不追求全仓库数字。
- 新来源未附 fixture/expected/`docs/sources` 的 PR 不合并。
- 性能暂不做专门基准；单条入库和列表查询加基本耗时日志即可。

### 11.5 Definition of Done（代码任务）

- 代码 + 测试 + 迁移（如有）+ 必要 fixture。
- 日志/错误处理明确；不吞异常。
- 无明文密钥、无个人隐私。
- 手动验证：本地 Docker Compose 能跑；UI 任务能看到页面。
- 文档：改了来源/架构/配置，更新 `docs/sources`、`docs/adr` 或 `.env.example`。

---

## 12. 安全与合规在代码里的落点

| 要求 | 代码落点 |
|---|---|
| 只抓公开页面 | `SourceHttpClient` + 来源白名单；不实现登录/验证码/付费墙逻辑 |
| robots/条款 | `collectors/robots.py` + 每源运行前校验；失败记录 |
| 频率限制 | `SourceHttpClient.min_interval_seconds`；默认单并发 |
| 不抓个人隐私 | 解析器字段白名单；正则清理手机号/身份证号；fixture 脱敏 |
| HTML 注入 | Jinja2 自动转义；抓取正文只以纯文本输出；不用 `|safe` 渲染抓取内容 |
| CSRF | 所有表单带 token；`SameSite=Lax` + `HttpOnly` Cookie |
| 密码/会话 | Argon2 哈希；会话 Cookie 签名；无效/过期会话清理 |
| SQL 注入 | ORM 参数化查询；原生 SQL 必须绑定参数 |
| 附件安全 | 大小限制、类型校验、文件名清洗、下载到 Web 根目录外；禁止访问内网 URL |
| 操作审计 | `audit_logs`：合并/拆分/字段修改/来源变更/用户管理 |
| 数据保留 | `raw_snapshots` 默认保留 180 天（配置）；附件按需；不删业务事实表 |
| 备份恢复 | 每日数据库 + 附件备份；恢复文档；每季度演练 |
| 商业 API | 若接入，单独记录授权范围/到期时间；不把数据再分发 |
| 法务审查 | 全国扩展/对外服务前触发；代码不替法务决定合规 |

---

## 13. 迭代与代码里程碑

### 13.1 总览

| 里程碑 | 对应产品迭代 | 周期 | 代码主题 | 退出标准 |
|---|---|---|---|---|
| M0 | 迭代 0 | 1 周 | 骨架 + 数据模型 + 来源验证脚本 + 20 条样例卡片（只读） | `docker compose up` 可访问；样例卡片可浏览；来源验证报告完成 |
| M1 | 迭代 1 | 2 周 | 北京 2 源端到端 MVP | 连续 5 个工作日自动采集；3 人使用；日报可发 |
| M2 | 迭代 2 | 2–3 周 | 项目档案 / 在建追踪 / 合并复核 / 订阅 | 100+ 项目；完整率/去重/关联达标 |
| M3 | 迭代 3 | 2–3 周 | 排序 / 机会提示 / 跟进池 / 提醒 | 70% 跟进项目有明确下一步；推送可用 |
| M4 | 迭代 4 | 3–4 周 | 全国适配器 / 投标助手 / 看板 | 15 省覆盖；资格/截止抽取准确率达标 |
| M5 | 迭代 5 | 按需 | 个性化、API、多租户、移动端 | 业务确认后再定 |

### 13.2 M0：骨架与样例（迭代 0 并行，1 周）

**目标：** 不写正式爬虫，先把可运行骨架、数据模型、来源验证工具和 20 条样例卡片准备好。

| ID | 任务 | 产出 | 依赖 | 规模 |
|---|---|---|---|---|
| M0-1 | 仓库初始化 | `pyproject.toml`、uv、ruff、pytest、pre-commit（可选）、CI | — | S |
| M0-2 | 应用骨架 | `main.py`、`/healthz`、配置、日志、Dockerfile、docker-compose（app+db） | M0-1 | S |
| M0-3 | 数据模型 v1 + 迁移 | `domain/models.py`、Alembic 初始迁移、迁移测试 | M0-2 | M |
| M0-4 | 采集接口与 HTTP 基类 | `collectors/base.py`、`registry.py`、`http.py`、`robots.py` | M0-2 | M |
| M0-5 | 来源验证脚本 | `scripts/verify_sources.py` + 首轮验证报告 | M0-4 | S/M |
| M0-6 | 20 条样例项目数据 | `samples/beijing_20_projects.md` + `tests/fixtures/golden/sample_projects_seed.yaml` | 迭代 0 调研 | S |
| M0-7 | 样例导入 + 只读页面 | `seed-samples` CLI；`/projects`、`/projects/{id}` 模板 | M0-3、M0-6 | M |
| M0-8 | 认证最小实现 | 登录/退出、用户表、会话、admin 建用户 | M0-3 | S |
| M0-9 | 测试基线 | 迁移测试、样例导入幂等、页面冒烟 | M0-3/7/8 | S |

**M0 验收：**
- 本地 `docker compose up` 启动 app + db；`/healthz` 返回正常。
- `alembic upgrade head` 成功；空库重跑无错误。
- 浏览器登录后能看到 20 条样例项目卡片（含阶段、来源、时间线占位、缺失字段标注）。
- `verify_sources.py` 对 3 个候选源输出可用性/字段/合规结论。
- 无真实生产爬虫、无定时任务。

### 13.3 M1：北京两源端到端 MVP（迭代 1，2 周）

**目标：** 从“手工样例”切到“真实公开源自动采集 → 项目卡片 → 每日日报”。

**前置：** 迭代 0 来源验证完成，选定 2 个 P0 源（建议 `bj_ggzy` + `bj_ccgp`；具体以验证报告为准）。

| ID | 任务 | 产出 | 依赖 | 规模 |
|---|---|---|---|---|
| M1-1 | SourceHttpClient 完成 | robots、限速、重试、大小限制、错误分类、单测 | M0-4 | M |
| M1-2 | 源 A adapter（如 `bj_ggzy`） | 列表/详情/解析 + fixture + expected | M0-4、M0-5 | M |
| M1-3 | 源 B adapter（如 `bj_ccgp`） | 同上 | M0-4、M0-5 | M |
| M1-4 | 入库管线 v1 | snapshot → notice → project → event/lot/org；单条事务；幂等测试 | M0-3、M1-1 | M |
| M1-5 | 项目归并 v1 | 标识/名称+业主+地区规则；合并候选表；未归并公告 | M1-4 | M |
| M1-6 | 列表/详情真实数据 | 筛选（关键词/地区/阶段/类型/来源）、分页、排序（最新/综合初版） | M0-7、M1-4 | M |
| M1-7 | 跟进最小闭环 | 收藏/指派/状态（watching/contacting/bidding/paused/abandoned）、备注 | M0-7 | S |
| M1-8 | 源健康页 + 手动触发 | `crawl_runs` 展示、失败原因、admin 触发 | M1-2/3、M0-8 | S |
| M1-9 | 调度与锁 | APScheduler、per-source advisory lock、日更 06:00 | M1-2/3 | S |
| M1-10 | 每日邮件日报 | 新项目/新事件/订阅初版（可仅按用户关键词）；notification_logs 幂等 | M1-4、M1-6、M1-7 | M |
| M1-11 | 测试与 fixture 补齐 | 管线幂等、去重、源解析回归、路由权限 | M1-2..10 | M |
| M1-12 | 部署与备份 | 单机 compose 部署、备份脚本、恢复文档、基础告警 | M1-9 | S |

**M1 验收（与 PLAN.md 迭代 1 对齐）：**
- 连续 5 个工作日自动运行；源可用性 ≥ 99%。
- 目标源当日抓取覆盖率 ≥ 95%（人工抽样）。
- 发布到入库 P95 ≤ 4 小时。
- 关键字段准确率 ≥ 90%（抽样 50 条）。
- ≥ 3 名用户；每人每天至少查看 10 个项目、标记 3 个“值得跟”。
- 30+ 真实项目卡片可浏览；每个卡片有来源链接和未知字段标注。
- 日报重复运行不重复发送。

### 13.4 M2：项目档案与在建追踪（迭代 2，2–3 周）

**主要代码模块：**

- 新增源：`bj_zjw`、`mohurd_jzsc`，以及（如果验证通过）`bj_fgw`、`bj_ghzrzy`；目标 6–8 个源。
- `ingestion/attachments.py`：PDF/Word 下载、哈希、文本抽取；附件解析失败不阻塞公告。
- 项目时间线完整版：`project_events` 展示、阶段推断置信度、变更追踪。
- 项目归并 v2：`project_identifiers`、别名、合并候选金标准评测、复核页 `/review`、合并审计与撤销（先做撤销合并或拆分）。
- 参建单位：`organizations` + `project_organizations`，角色展示；业主/代理/中标人归一。
- 订阅：`services/subscriptions.py` + 页面 + 预览 + 日报按订阅过滤。
- 列表筛选增强：按服务类型/机会提示/是否有跟进/来源筛选；项目类型不设白名单。
- 数据质量页：缺失字段统计、未归并公告、失败源。

**退出标准：** 100+ 项目档案；关键字段完整率 ≥ 90%；项目-公告关联准确率 ≥ 80%；去重准确率 ≥ 98%/召回 ≥ 95%；至少 10 个项目有完整时间线。

### 13.5 M3：机会判断、排序与跟进（迭代 3，2–3 周）

**主要代码模块：**

- `matching/service_fit.py`、`scoring.py`、`opportunity.py` 完整实现与配置化。
- 项目卡片机会提示区 + 用户反馈“有用/无用”。
- 跟进池页面：状态分组、负责人、下一步、到期提醒；跟进变更历史。
- 预警：跟进项目出现招标/更正/截止变化时推送；企业微信/钉钉 adapter（通过统一 notifier 接口）。
- 周报/月报初版：新增项目、进入招标阶段、跟进统计、按区域/行业/业主统计。
- 权限细化：admin/member；审计日志覆盖人工操作。

**退出标准：** 80% 跟进项目有明确下一步；7 日内跟进率 ≥ 70%；机会提示认可率 ≥ 50%；推送打开率 ≥ 60%；排序权重可配置、可解释。

### 13.6 M4：全国扩展与投标助手（迭代 4，3–4 周）

**主要代码模块：**

- 适配器工厂/配置化来源注册；省级公共资源交易平台适配器；失败隔离与源优先级。
- 资格条件、评分办法、保证金、截止时间抽取（先规则 + 人工复核；LLM 可选但不默认）。
- 投标日历、资料检查清单、截止提醒。
- 数据看板：区域、行业、业主、代理、中标人；权限/审计。
- 全国趋势；性能优化（列表查询、批量入库、快照归档）。

**退出标准：** 覆盖 ≥ 15 个省级平台；关键字段抽取准确率 ≥ 85%；标书准备时间下降 ≥ 30%。

---

## 14. 待定技术决策（ADR 候选）

| 编号 | 决策 | 当前建议 | 何时必须定 |
|---|---|---|---|
| ADR-001 | 同步栈 vs 异步栈 | 同步（SQLAlchemy sync + httpx sync） | M0-1 |
| ADR-002 | 前端方案 | Jinja2 + HTMX + Tailwind，不做 SPA | M0-2 |
| ADR-003 | 项目作为聚合根 | 是；公告是事件来源 | M0-3，已按此规划 |
| ADR-004 | 来源准入规范 | 每源一文档 + 评分 + 合规检查；P0 只选 2 个 | 迭代 0 |
| ADR-005 | 原始快照存储 | HTML 文本入数据库；附件磁盘；180 天保留 | M0-3 |
| ADR-006 | 项目自动合并阈值 | 先用金标准集评测，再定自动/候选阈值 | M1-5 |
| ADR-007 | 搜索方案 | PostgreSQL pg_trgm；项目 > 1 万或查询慢再评估 Meilisearch | M2 |
| ADR-008 | 调度方案 | APScheduler + advisory lock；多机再 Celery | M1-9 |
| ADR-009 | 附件存储 | 本地卷；需要多机/扩容时切 S3 兼容对象存储 | M2 |
| ADR-010 | 推送渠道 | 邮件先上；企微/钉钉在 M3 | M1-10 |
| ADR-011 | 是否引入 LLM | 首期不引入；M4 如需抽取，必须证据可定位、人工复核 | M4 前 |
| ADR-012 | 自建 vs 商业 API | 按迭代 0 询价与验证结果；允许混合 | 迭代 0 末 |

### 14.1 组件升级触发条件

| 当前 | 升级为 | 触发条件 |
|---|---|---|
| APScheduler | Celery + Redis | 源 > 30 或采集任务互相阻塞、需要多机并发 |
| PostgreSQL pg_trgm | Meilisearch/OpenSearch | 项目 > 1 万且关键词搜索慢/相关性差 |
| 本地附件 | 对象存储 | 多机部署、附件 > 20GB 或需要 CDN |
| 邮件 | 企业微信/钉钉 | 业务明确要求且 M3 需要即时提醒 |
| 服务端渲染 | SPA/API | 只有需要复杂交互（看板/地图/批量操作）且 HTMX 不够时 |
| 单机部署 | 多实例/容器平台 | 用户增长、单机资源不足、需要高可用 |

---

## 15. 代码风险与规避

| 风险 | 代码层规避 |
|---|---|
| 来源改版 | fixture 回归 + 源健康 + 告警；解析失败单条不影响整批 |
| 反爬/JS 页面 | 按源启用 Playwright；不绕验证码；不通过时换源/商业 API/人工补充 |
| 项目错误合并 | 先标识后模糊；候选区间进人工复核；合并写审计；支持拆分/撤销 |
| 数据“看起来全其实缺” | 项目卡片显示缺失字段和置信度；覆盖率人工抽样；不编造 |
| 重复/变更处理错 | 指纹、内容哈希、事件去重键、唯一约束；幂等测试覆盖 |
| 中文模糊匹配差 | 归一化 + pg_trgm + rapidfuzz；阈值用金标准集调；先不做语义搜索 |
| 时间/金额单位错 | 统一“元”、UTC 入库、Asia/Shanghai 展示；解析器单测表驱动 |
| 范围蔓延 | 每轮按里程碑验收；不提前上 Redis/Celery/LLM/多租户 |
| 定时任务重复跑 | 单 scheduler 进程 + advisory lock + crawl_runs 状态 |
| 人才依赖 | 每源 adapter 文档化 + fixture；轮值；代码评审 |
| 合规问题 | 来源准入评分 + 法务意见 + 审计日志 + 数据保留策略 |

---

## 16. 下一步（M0 开始前）

1. 先完成 `PLAN.md` 迭代 0 的“验证公开源 + 20 条北京样例项目卡片”（已选定的下一步）。
2. 用验证报告确认 M1 的两个 P0 源，不凭猜测开工 adapter。
3. 写 4 个 ADR 草案：同步栈、Jinja2+HTMX、项目为聚合根、来源准入。
4. 按第 13.2 节建 M0 任务卡片；每个任务附验收标准。
5. M0 结束评审：样例卡片能否回答“北京有什么项目在做/将做，谁业主，到哪步，接下来可能招什么”；通过后再进入 M1。

> 本代码规划只锁定 M0（骨架与样例）和 M1（两源 MVP）的详细实现；M2–M4 只定模块边界和退出标准，等每轮迭代评审后再细化。

---

## 17. 变更记录

| 版本 | 日期 | 变更 | 作者 |
|---|---|---|---|
| v0.1 | 2026-12-19 | 初稿：架构、技术栈、仓库结构、接口、数据模型、采集/入库/排序/页面、测试、部署、里程碑 | — |
