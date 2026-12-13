# S2-CRM-014 招商商机增删改查（空间需求嵌套结构 · 金额分整数）

FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16。商机的空间需求以**嵌套对象**进出接口，落库为
`crm_opportunity` 的 4 个平铺列；金额只收整数「分」，响应不做元换算。

- 代码位置：`crm/api/opportunities.py`（接口层）、`crm/services/opportunity_service.py`（逻辑）、
  `crm/schemas.py`（Pydantic）、`crm/models/`（ORM）、`migrations/`（Alembic）。
- 测试：`pytest` + `httpx`（`TestClient`）跑在**真实 PostgreSQL 16** 上，105 个用例，覆盖率 95.9%。

## 1. 端点

| 方法 | 路径 | 权限码 | 成功 | 主要失败 |
| --- | --- | --- | --- | --- |
| POST | `/api/crm/opportunities` | `crm.opportunity.write` | 201 商机 | 422 校验/金额；404 `CRM_COMPANY_NOT_FOUND` |
| GET | `/api/crm/opportunities/{id}` | `crm.opportunity.read` | 200 商机 | 404 `CRM_OPPORTUNITY_NOT_FOUND`（含跨 org、已软删） |
| PATCH | `/api/crm/opportunities/{id}` | `crm.opportunity.write` | 200 商机 | 409 `CRM_OPPORTUNITY_STALE`；422 `CRM_OPPORTUNITY_FIELD_IMMUTABLE`；409 `CRM_OPPORTUNITY_CLOSED` |
| DELETE | `/api/crm/opportunities/{id}` | `crm.opportunity.delete` | 204 | 409 `CRM_OPPORTUNITY_WON_LOCKED` |

### 1.1 POST 请求字段

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| `company_id` | UUID | 是 | 必须是当前 org 下未删除的 `crm_company`，否则 404 |
| `lead_id` | UUID | 否 | 只存列（S2-CRM-013 落地后补外键） |
| `name` | string | 是 | 去首尾空白后 1~200 字 |
| `owner_user_id` | string | 否 | 缺省 = 登录用户；1~64 字 |
| `expected_first_year_amount_fen` | integer | 是 | **只收整数分**，0 ~ 2^63-1 |
| `membership_tier` | enum | 否 | `flex / standard / premium / strategic` |
| `space_requirement` | object | 否 | 见 §2 |
| `expected_close_date` | date | 否 | `YYYY-MM-DD` |
| `stage` | enum | 否 | 导入用；缺省 `qualifying`。合法值同 DB CHECK：`qualifying / proposal / negotiation / won / lost` |

创建后 `stage = qualifying`（若请求未给），`org_id / site_id / created_by` 取自登录上下文，`created_at / updated_at`
由数据库 `now()` 生成。请求体中出现未知字段（含 `org_id`、`stage`）→ 422，租户字段不能由客户端指定。

## 2. space_requirement 与 4 个平铺列

```json
{
  "space_requirement": {
    "space_type": "private_office",
    "seats_needed": 24,
    "area_sqm": "120.50",
    "expected_move_in_date": "2027-03-01"
  }
}
```

| 嵌套字段 | 表列 | 类型 | 规则 |
| --- | --- | --- | --- |
| `space_type` | `space_type` | varchar(40) | 1~40 字 |
| `seats_needed` | `seats_needed` | integer | 0 ~ 2147483647 的整数 |
| `area_sqm` | `area_sqm` | numeric(10,2) | 字符串或数字；**最多两位小数**；0 ~ 99999999.99 |
| `expected_move_in_date` | `expected_move_in_date` | date | `YYYY-MM-DD` |

- **双向映射**：写入时 4 个嵌套字段落到 4 个列（`crm/services/opportunity_service.py::flat`）；读取时
  4 列还原为同一嵌套结构（`nested`）。4 列全为 `NULL` 时响应 `space_requirement: null`。
- **`area_sqm` 输出为两位小数字符串**（`"88.00"`、`"120.50"`）：DB 是 `numeric(10,2)`，用 JSON 数字会丢尾零，
  也无法和输入的 `"120.50"` 等值比较；字符串保证写入值与读回值完全相同。输入 `88`、`88.5`、`"120.500"`
  都接受并规范为两位小数，`"88.555"`、`"120,50"`、`"120㎡"`、负数、`NaN` → 422。
- **PATCH 对象即整体替换**：PATCH 里带 `space_requirement` 时按请求体重写 4 列（未给的字段置 NULL），
  传 `space_requirement: null` 清空 4 列。这与 RFC 7396 对对象值的语义一致，避免「部分字段残留」。

## 3. 金额：只收整数分

- `expected_first_year_amount_fen` 传 `1999.5`、`"199950"`、`"1999.5元"`、`true` → **422**。
- 传 `199950` → 201/200，响应原样 `199950`（`integer`），断言见
  `tests/test_opportunities.py::test_ac2_integer_fen_round_trips_unchanged`。
- 0 合法；负数、超过 2^63-1 → 422（避免 BIGINT 溢出变成 500）。

## 4. 阶段字段与关闭态锁

`stage`、`win_probability`、`lost_reason`、`closed_at` 只由**阶段推进工单**维护：

| 场景 | 结果 |
| --- | --- |
| PATCH 传 `stage / win_probability / lost_reason / closed_at` | 422 `CRM_OPPORTUNITY_FIELD_IMMUTABLE`（`fields` 列出字段） |
| `stage = won / lost` 时改 `name`、`owner_user_id` | 允许 |
| `stage = won / lost` 时改其他任何字段（含 `space_requirement`） | 409 `CRM_OPPORTUNITY_CLOSED`（`fields` 列出字段） |
| DELETE `stage = won` | 409 `CRM_OPPORTUNITY_WON_LOCKED` |
| DELETE `stage = lost` | 204 |

**校验优先于锁**：请求本身非法（422）时即使 `updated_at` 已过期也返回 422，不让一个过期令牌把契约错误
伪装成并发错误（`tests/test_edges.py::test_patch_immutable_422_wins_over_a_stale_token`）。

## 5. 乐观锁（PATCH 的 `updated_at` 令牌）

- `updated_at` 是乐观锁令牌，取自上一次 200/201 响应。**建议每次 PATCH 都带**（工作台总是带）。
- 带了但与当前值不一致 → 409 `CRM_OPPORTUNITY_STALE`，响应带 `current_updated_at`。
- 显式 `null` 或非法日期 → 422；**完全不带**时服务端不做令牌比对（兼容一次性导入/批量脚本），
  但阶段锁与租户规则照旧生效（`tests/test_opportunities.py::test_ac4_closed_state_is_enforced_without_a_lock_token`）。
- 实现是**条件 UPDATE（compare-and-swap）**：`UPDATE ... WHERE id = ? AND org_id = ? AND deleted_at IS NULL
  AND updated_at = ?`（带令牌时），`rowcount = 0` 时再区分 404 与 409。因此两个并发写者持有同一令牌时**不可能都成功**
  （`tests/test_concurrency.py`：双线程同时 PATCH 得 `[200, 409]`，且失败者的字段没有被写入）。
- 新令牌取 `max(now(), 旧令牌 + 1µs)`，保证同一行连续写入的 `updated_at` 严格递增；发送 `Z`、`+09:00`
  或省略时区（按 UTC 解释）都等价于同一时刻。

## 6. 租户与权限

- `org_id` 一律取自登录上下文；其他 org 的记录按 **404** 处理（GET/PATCH/DELETE 都是），不泄露存在性。
- 权限码：`crm.opportunity.read / write / delete`；缺权限 → 403 `IAM_PERMISSION_DENIED`（`required_permission` 指明缺哪个）。
- 统一错误信封：`{"code": "...", "message": "...", ...}`，包括 422 校验错误（`CRM_OPPORTUNITY_VALIDATION_ERROR` +
  `errors[].loc/msg/type`）和路由级 404/405。`X-Org-Id` 不是 UUID 时 422 `IAM_CONTEXT_INVALID`（不是 500）。

## 7. 错误码一览

| HTTP | code | 触发 |
| --- | --- | --- |
| 403 | `IAM_PERMISSION_DENIED` | 缺权限码 |
| 404 | `CRM_OPPORTUNITY_NOT_FOUND` | 不存在、已软删、跨 org |
| 404 | `CRM_COMPANY_NOT_FOUND` | 企业不存在、已删除或跨 org |
| 409 | `CRM_OPPORTUNITY_STALE` | `updated_at` 不是当前令牌 |
| 409 | `CRM_OPPORTUNITY_CLOSED` | won/lost 商机改非 name/owner 字段 |
| 409 | `CRM_OPPORTUNITY_WON_LOCKED` | 删除 won 商机 |
| 422 | `CRM_OPPORTUNITY_FIELD_IMMUTABLE` | PATCH 阶段字段 |
| 422 | `CRM_OPPORTUNITY_VALIDATION_ERROR` | 请求体/路径/金额/面积等校验失败 |
| 422 | `IAM_CONTEXT_INVALID` | 租户/站点头不是 UUID |

## 8. 运行与测试

```sh
# 1) 依赖（干净环境可复现）
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'

# 2) 真实 PostgreSQL 16 + 从空 schema 迁移 + 全部门禁
sh scripts/test.sh
#    内部：pg_start.sh（TCP + SCRAM）→ 重建 public schema → alembic upgrade head
#          → alembic check（模型/迁移零漂移）→ ruff → mypy → pytest（覆盖率 <80% 失败）

# 3) 只跑测试（已有 DATABASE_URL 指向已迁移库）
DATABASE_URL=postgresql+psycopg://user:pass@host:5432/db pytest -v
```

`scripts/pg_start.sh` 默认在 `127.0.0.1:55807` 建独立集群（`PG_PORT / PGDATA / PG_DB / PG_PASSWORD` 可覆盖），
`scripts/pg_stop.sh` 停库并确认没有残留 postmaster。CI 用 `postgres:16` service 容器，见
`.github/workflows/ci.yml`：安装 → 版本证明 → 迁移 → 漂移检查 → ruff → mypy → pytest（全部步骤 success，见交付说明的 run URL）。

本机实测输出见 `docs/test-results.txt`；复现步骤与三层证据见 `docs/reproduce.md`；
验收标准逐条映射见 `docs/acceptance.md`。

## 9. 对接点（其他工单落地时只换这几处）

| 依赖 | 现在的桩 | 正式落地时 |
| --- | --- | --- |
| S2-IAM | `crm/core.py::get_principal` 读 `X-User-Id / X-Org-Id / X-Site-Id / X-Permissions` | 换成 IAM 客户端，返回同一个 `Principal(user_id, org_id, site_id, permissions)`；`require()` 不变 |
| S2-CRM-001 企业 | `crm/models/company.py::Company`（同构桩表） | 换成正式 `crm_company` 表/服务；`_require_company()` 改为调用企业服务 |
| S2-CRM-003 会员等级 | `schemas.py` 的 `Tier` 与 DB CHECK 同值域 `flex/standard/premium/strategic` | 值域从 S2-CRM-003 的枚举同步（改一处 `Tier` + 一条 CHECK） |
| S2-CRM-013 线索 | `lead_id` 仅存 UUID 列，无外键 | 补 `lead_id → crm_lead.id` 外键与校验 |
| 阶段推进工单 | `stage/win_probability/lost_reason/closed_at` 只读 | 由该工单写入；本单 PATCH 仍拒绝这 4 个字段 |

## 10. 数据与保密

- 测试数据全部虚构（虚构企业、虚构商机），仓库内无真实个人信息、企业信息或客户名称。
- 不引入向境外发送数据的第三方 SDK；运行时没有任何外部网络调用（`tests/test_privacy.py` 扫描代码与全仓库）。
- 凭据只从环境变量 `DATABASE_URL` 读取，仓库与迁移脚本不含任何密钥；本地门禁的口令是抛掷型默认值。
