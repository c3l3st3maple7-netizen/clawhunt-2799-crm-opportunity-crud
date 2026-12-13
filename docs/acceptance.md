# 验收标准逐条映射

任务原文（4 条）：

1. 全部端点有成功与失败用例，pytest 通过，覆盖率 ≥80%
2. expected_first_year_amount_fen 传 1999.5 返回 422，传 199950 成功且响应原样返回 199950（测试断言）
3. space_requirement 写入后 4 个数据库列取值正确，读取时还原为同一嵌套结构（测试断言）
4. 对 stage=lost 的商机 PATCH expected_close_date 返回 409（测试断言）

| AC | 机制 | 测试 | 边界/失败 |
| --- | --- | --- | --- |
| 1 | `crm/api/opportunities.py` 4 个端点；`crm/core.py` 统一错误信封；`tests/` 105 个用例，实测覆盖率 95.9%（`--cov-fail-under=80` 在脚本与 CI 中强制） | `tests/test_edges.py`（每端点成功/失败矩阵、权限、租户、405/404、no-500 扫描）、`tests/test_concurrency.py`、`tests/test_migration.py`、`tests/test_privacy.py` | 422 校验、403 缺权限、404 不存在/跨 org、409 并发与封闭态 |
| 2 | `crm/schemas.py::_strict_fen`：只接受 `int`（拒绝 bool/float/str），范围 0~2^63-1；响应 `int` 原样 | `test_ac2_decimal_fen_is_rejected`（1999.5 → 422）、\`test_ac2_integer_fen_round_trips_unchanged\`（199950 → 201 且响应 199950）、`test_ac2_non_integer_fen_is_rejected`、`test_ac2_out_of_range_fen_is_rejected`、`test_ac2_patch_also_only_accepts_integer_fen` | `"199950"`、`"1999.5元"`、`true/false`、`null`、`-1`、`2^63`、`10^30` → 422 |
| 3 | `opportunity_service.py::flat` / `nested`：嵌套对象 ↔ `space_type / seats_needed / area_sqm / expected_move_in_date` 4 列；`numeric(10,2)` | \`test_ac3_space_requirement_writes_four_columns_and_reads_back\`（响应 + 原生 SQL 列值 + 再次 GET 三重断言）、`test_ac3_patch_replaces_all_four_columns`、`test_ac3_patch_null_clears_all_four_columns`、`test_ac3_all_null_space_requirement_round_trips_as_null` | 部分字段、整体清空、`"120.500"` → `"120.50"`、`"88.555"`/`NaN`/负数/`1e12` → 422 |
| 4 | `opportunity_service.py::_check_patch_allowed`：`stage in {won,lost}` 时除 `name/owner_user_id` 外一律 409 `CRM_OPPORTUNITY_CLOSED` | \`test_ac4_lost_opportunity_rejects_expected_close_date\`（lost + expected_close_date → 409）、`test_ac4_closed_opportunity_locks_every_field_but_name_and_owner`（5 个字段参数化）、`test_ac4_closed_state_is_enforced_without_a_lock_token`（不带锁令牌也必须是 409）、`test_ac4_closed_opportunity_allows_name_and_owner` | 金额/等级/线索/空间需求同样 409；won 删除 409 `WON_LOCKED` |

> 4 条 AC 都在 `pytest` 中有直接断言，不是只在 README 里声明。运行：
> `sh scripts/test.sh`（真实 PG16.4 + 迁移 + 覆盖率门限）。
