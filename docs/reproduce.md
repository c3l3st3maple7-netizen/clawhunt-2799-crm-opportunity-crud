# 复现说明（三层证据）

本单不依赖外部服务、模型或密钥，所有层都能在一台干净的 Linux + PostgreSQL 16 上复现。

## 第 0 层：安装（干净环境）

```sh
python3 --version            # 3.11+（本次实测 3.12.16）
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'      # 依赖全部来自 PyPI，无私有源、无本地 wheel
```

`pyproject.toml` 里带 `[build-system]` 与 `[tool.setuptools] packages`，所以 `pip install -e` 在全新机器上
不会因为「多个顶层目录」而失败（这是本次第三方 QA 修掉的缺陷之一）。

## 第 1 层：离线静态门禁

```sh
python -m ruff check --force-exclude crm tests
python -m mypy crm tests
sh scripts/test.sh          # 内部含 alembic check
```

- `ruff`：E/F/I/UP/B/SIM/C4，0 条。
- `mypy`：`check_untyped_defs`、`no_implicit_optional`，0 条。
- `alembic check`：`No new upgrade operations detected.` —— 模型与迁移零漂移。

不需要数据库即可判定「代码静态正确」，但它不能证明 SQL 与事务行为。

## 第 2 层：真实 PostgreSQL 16 + 从空库迁移

```sh
# 独立集群（首次 initdb，之后复用；口令与端口都是可覆盖的配置）
PG_PORT=55807 sh scripts/pg_start.sh
DATABASE_URL=postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55807/qa_2799 \
  python -m alembic upgrade head
DATABASE_URL=... python -m alembic check
DATABASE_URL=... python -m pytest -v --cov=crm --cov-report=term-missing --cov-fail-under=80
sh scripts/pg_stop.sh
```

`scripts/test.sh` 就是这三条命令的串联，并额外做两件事：

1. **从空 schema 开始**：`DROP SCHEMA public CASCADE; CREATE SCHEMA public`，证明迁移能在空库一次装成。
2. **测试跑在迁移建出的表上**：`tests/conftest.py` 不调用 `create_all`，而是断言 `alembic_version` 存在，
   表结构与模型的一致性由 `alembic check` 与 `tests/test_migration.py`（up → down → up + 列类型/约束断言）证明。

连接方式为 TCP + `scram-sha-256`，与生产一致（不是 trust、不是 socket）。

## 第 3 层：完整 HTTP 面

测试用 `httpx` 的 `TestClient` 走完整 ASGI 请求/响应链路：路径参数、请求体校验、依赖注入（权限/租户）、
异常处理器、响应模型序列化都被执行，不是直接调用 service 函数。

```sh
DATABASE_URL=... pytest -v tests/test_opportunities.py tests/test_edges.py tests/test_concurrency.py
```

覆盖：4 个端点的成功与失败、422/403/404/409 的每一个 code、跨租户 404、封闭态锁、乐观锁并发
（双线程 `[200, 409]`）、软删除、金额与面积的边界值、`no-500` 扫描。

## 第 4 层：CI（第三方环境）

`.github/workflows/ci.yml` 在 GitHub Actions 的 `ubuntu-latest` + `postgres:16` service 容器里重复第 0~2 层，
全部步骤 `success`（URL 见交付说明）。

## 已知边界

- 本仓库只交付 S2-CRM-014 这一单；企业、IAM、线索、阶段推进都是桩（README §9 写明替换点）。
- `scripts/pg_start.sh` 在本沙箱里用的是一次性 `PG_TEMPLATE` 复制（该环境 uid 没有 passwd 记录，
  `initdb` 拒绝运行）；CI 与普通机器走标准 `initdb`，脚本对两者都支持。
