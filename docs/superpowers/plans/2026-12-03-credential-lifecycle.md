# reach-mcp 凭据生命周期 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Status (2026-12-04):** Tasks 1–8 implemented; Task 9 spike failed (refresh token already 401) → persistence skipped; Task 10 docs/version done; Task 11 deployed 0.8.2 + cron (see memory note).

**Goal:** 让 reach-mcp 的登录态 cookie/token 可以热更新、可体检、可分层续期，且不再用「空结果」误报 genvisitor2/cookie 失效。

**Architecture:** 新增 `credentials.py`（注册表 + overlay 热加载 + status 存储）、`credential_probes.py`（只读探测）、`doctor.py` / `credential_cli.py`（CLI）。source 只改三处行为：微博 TTL/NOTICE、雪球错误分类、小宇宙刷新持久化。overlay 文件 `/config/credentials.json` 是密钥的权威来源；`/config/credential-status.json` 由 doctor 和 `credential set/remove` 写入。

**Tech Stack:** Python 3.10+、httpx、asyncio、pytest/pytest-asyncio、ruff；无新依赖。

**Spec:** `docs/superpowers/specs/2026-12-03-credential-lifecycle-design.md`

## Global Constraints

- Python `>=3.10`；不新增运行时依赖。
- 默认 `pytest -q` 必须 hermetic（零 egress）；所有 probe 在测试里 mock。
- `ruff check .` 通过（line-length 100，E501 ignored）。
- MCP 工具面保持 5 个：`search`、`list_sources`、`synthesize`、`fetch_content`、`read_url`；只给 `list_sources` 的结果加 `auth` 字段。
- 密钥只出现在 `/config/credentials.json`（0600）和进程 env；日志/异常/CLI 输出只打 key 名与长度，绝不打值。
- 不自动登录、不处理验证码、不换 UA/IP/指纹。
- 版本号只在 Task 10 bump（0.8.0），`pyproject.toml` 与 `src/reach_mcp/__init__.py` 必须一致。
- 部署目标是 `eli@dockerno1` 的 `mcpo` 容器，宿主目录 `/mnt/docker/mcpserver/`；改 config 前备份，改后 `python3 -m json.tool` 校验。

## Review Focus

- 运行中的 reach 在 5s 内看到 `credential set` 的新值；删除非轮换 key 回退到 config 基线，删除轮换 key 被拒绝。
- 小宇宙 refresh 轮换后 access+refresh 都写回 overlay；重启/崩溃不丢新 refresh token；并发只刷新一次。
- doctor 对过期/被封凭据只打一次请求、不重试；知乎不被探测（避免 WAF 反噬热榜）。
- `credential set` 后 `list_sources.auth` 不再显示旧的 `expired`；status 超过 10 天显示 `unknown`。
- 微博空结果不出现 genvisitor2 NOTICE；真 mint 失败/418 才出现，且有冷却。

---

### Task 1: 凭据注册表 + overlay 应用（无 watcher）

**Files:**
- Create: `src/reach_mcp/credentials.py`
- Create: `tests/test_credentials.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class CredentialSpec`，字段：`group: str`、`env: tuple[str, ...]`、`probe_gate: tuple[str, ...]`、`sources: tuple[str, ...]`、`tier: str`、`required: bool`、`rotates: bool`、`docs: str`、`probe: str | None = None`、`refresh: str | None = None`
  - `REGISTRY: dict[str, CredentialSpec]`，按 spec §6.2 的 9 个 group 建表
  - `SECRET_ENV: frozenset[str]` = 所有 `env` 的并集
  - `DEFAULT_OVERLAY: Path` = `/config/credentials.json`；`DEFAULT_STATUS: Path` = `/config/credential-status.json`
  - `overlay_path() -> Path`（读 `REACH_MCP_CREDENTIALS_FILE`，否则默认）
  - `status_path() -> Path`（读 `REACH_MCP_CREDENTIAL_STATUS`，否则默认）
  - `load_overlay(path: Path | None = None) -> dict[str, str]`（读 `{"credentials": {...}}`；文件不存在返回 `{}`；坏 JSON 抛 `CredentialFileError`）
  - `apply_overlay(values: dict[str, str]) -> list[str]`（只应用 `SECRET_ENV`；未知 key WARN 并忽略；返回实际变更的 key）
  - `restore_baseline() -> None`（把本模块改过的 key 恢复成应用前的值）
  - `is_secret_env(name: str) -> bool`

**Steps:**
- [ ] **Step 1: Write failing tests** in `tests/test_credentials.py`:
  - `test_load_overlay_returns_credentials_map`：写临时 JSON `{"credentials":{"XUEQIU_COOKIE":"a=b"}}`，断言返回该 dict。
  - `test_apply_overlay_sets_only_allowlisted_env`：`monkeypatch.delenv("XUEQIU_COOKIE", raising=False)`；apply `{"XUEQIU_COOKIE":"v","PATH":"evil"}`；断言 `os.environ["XUEQIU_COOKIE"]=="v"` 且 `PATH` 未变、返回 `["XUEQIU_COOKIE"]`。
  - `test_apply_overlay_ignores_unknown_key`：apply `{"NOT_A_CREDENTIAL":"x"}`，断言返回 `[]` 且 env 未新增。
  - `test_apply_overlay_restores_baseline`：`monkeypatch.setenv("ZHIHU_COOKIE","old")`；apply `{"ZHIHU_COOKIE":"new"}`；`restore_baseline()`；断言 env 回到 `"old"`。
  - `test_apply_overlay_does_not_restore_rotating_key`：`monkeypatch.setenv("XIAOYUZHOU_REFRESH_TOKEN","old")`；apply new；`apply_overlay({})`（模拟删除）；断言仍是 new（rotating 不回退）。
  - `test_load_overlay_bad_json_raises`：写 `{bad`，断言 `CredentialFileError`。
- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_credentials.py -q`
Expected: FAIL/ERROR with `ModuleNotFoundError: reach_mcp.credentials`

- [ ] **Step 3: Implement `credentials.py`** with the registry and the functions above. `apply_overlay` keeps `_BASELINE: dict[str, str | None]`；对 `rotates=True` 的 spec，删除时跳过恢复。日志用 `log.info("credentials: applied %s", names)`，只打名字。
- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_credentials.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/credentials.py tests/test_credentials.py
git commit -m "feat(credentials): registry and overlay apply"
```

---

### Task 2: Overlay watcher + persist（热更新）

**Files:**
- Modify: `src/reach_mcp/credentials.py`
- Modify: `tests/test_credentials.py`

**Interfaces:**
- Produces:
  - `install_overlay(path: str | Path | None = None, watch: bool = True, interval: float = 5.0) -> bool`（文件不存在返回 False；应用一次；`watch=True` 时起 daemon 线程）
  - `stop_watcher() -> None`
  - `reload_if_changed() -> list[str]`（mtime 变了才读/应用；坏 JSON 保留上一次好值）
  - `persist(values: dict[str, str], path: Path | None = None) -> bool`（合并写 overlay；`fcntl.flock`；临时文件 `os.replace`；0600；尽量 chown 到 `config.json` 的 uid/gid；无文件/无权限返回 False 并 WARN）

**Steps:**
- [ ] **Step 1: Write failing tests**:
  - `test_install_overlay_missing_file_returns_false`。
  - `test_reload_if_changed_applies_new_value`：写文件 → `install_overlay(path, watch=False)` → 重写文件 → `reload_if_changed()` → 断言 env 新值。
  - `test_reload_if_changed_keeps_last_good_on_bad_json`：先好值，再写 `{bad`，`reload_if_changed()` 不抛、env 仍旧值。
  - `test_watcher_applies_within_timeout`：`install_overlay(path, watch=True, interval=0.02)`；写新值；`await asyncio.to_thread(wait_until, lambda: os.environ.get(...)==...)` 或轮询 1s；断言新值；`stop_watcher()`。
  - `test_persist_writes_0600_and_merges`：`persist({"XUEQIU_COOKIE":"v"}, path=tmp)`；`stat().st_mode & 0o777 == 0o600`；再 persist 另一个 key，断言两个都在。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_credentials.py -q`
Expected: FAIL with `AttributeError: module ... has no attribute 'install_overlay'`

- [ ] **Step 3: Implement** the watcher with `threading.Event` + daemon thread；`persist` 用 `tempfile.mkstemp(dir=path.parent)` + `os.fchmod` + `json.dump` + `os.replace`；`stop_watcher` set event + join(timeout=1)。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_credentials.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/credentials.py tests/test_credentials.py
git commit -m "feat(credentials): hot-reload watcher and atomic persist"
```

---

### Task 3: status 存储 + `list_sources.auth`

**Files:**
- Modify: `src/reach_mcp/credentials.py`
- Modify: `src/reach_mcp/tools.py`
- Modify: `tests/test_credentials.py`
- Modify: `tests/test_tools.py`

**Interfaces:**
- Produces:
  - `read_status(path: Path | None = None) -> dict`（缺文件/坏 JSON → `{}`）
  - `write_status(records: dict[str, dict], path: Path | None = None) -> None`（read-merge-write；`flock`；原子；0600）
  - `auth_for(group: str, path: Path | None = None, max_age_days: int = 10) -> dict`（返回 `{"state","checked_at","detail"}`；缺失/超过 10 天 → `{"state":"unknown"}`）
  - `credential_fingerprint(names: tuple[str, ...]) -> str`（sha256 of `\x00`.join(values)，缺失按空串）
- `tools.py`：`_SOURCE_TO_GROUP` 映射；`list_sources()` 增加 `"auth": auth_for(group)`（无凭据 source 为 `None`）；更新 `_LIST_DESC`。

**Steps:**
- [ ] **Step 1: Write failing tests**:
  - `test_auth_for_missing_status_is_unknown`。
  - `test_auth_for_expired_record`：status 写 `{"xueqiu":{"state":"expired","checked_at":now_iso,"detail":"400016"}}`；断言 state/detail。
  - `test_auth_for_stale_record_is_unknown`：`checked_at` 11 天前 → unknown。
  - `test_write_status_merges_groups`：先写 xueqiu，再写 zhihu，断言两条都在。
  - `test_list_sources_includes_auth`（`tests/test_tools.py`）：mock `reach_mcp.tools.auth_for` 返回 `{"state":"expired"}`；`build_mcp(Settings())`；`call_tool("list_sources")`；解析 JSON；断言 weibo 的 `auth.state=="expired"`，hackernews 的 `auth is None`。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_credentials.py tests/test_tools.py -q`
Expected: FAIL (missing functions / missing `auth` key)

- [ ] **Step 3: Implement**; `list_sources` 里用 `next((s.group for s in REGISTRY.values() if source in s.sources), None)`。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_credentials.py tests/test_tools.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/credentials.py src/reach_mcp/tools.py tests/test_credentials.py tests/test_tools.py
git commit -m "feat(credentials): status store and list_sources auth"
```

---

### Task 4: `credential set/list/remove` CLI

**Files:**
- Create: `src/reach_mcp/credential_cli.py`
- Modify: `src/reach_mcp/__main__.py`
- Create: `tests/test_credential_cli.py`

**Interfaces:**
- Produces:
  - `set_credential(name: str, value: str, path: Path | None = None) -> None`：校验 `is_secret_env(name)`、非空、无 NUL；`persist`；`write_status({group: {"state":"unknown","detail":"credential updated; awaiting probe","fingerprint":...}})`；清 `next_probe_after`。
  - `remove_credential(name: str, path: Path | None = None) -> None`：rotating group 抛 `CredentialError`；否则从 overlay 删除并恢复基线。
  - `list_credentials() -> list[dict]`：`[{"group","env","state","checked_at","detail"}]`，不含值。
  - `credential_main(argv: list[str]) -> int`
- `__main__.py`：`sys.argv[1] == "credential"` → `credential_main(sys.argv[2:])`；否则走现有 parser。

**Steps:**
- [ ] **Step 1: Write failing tests**:
  - `test_set_credential_writes_and_redacts`：tmp overlay；`set_credential("XUEQIU_COOKIE","xq_a_token=secret")`；读 JSON 断言值；capsys 输出不含 `secret`。
  - `test_set_credential_rejects_gate_only_env`：`YTDLP_COOKIES`、`XHS_MCP_URL` 抛 `CredentialError`。
  - `test_set_credential_rejects_empty`。
  - `test_set_credential_marks_status_unknown`：先写 expired status，再 set；断言 state `unknown`、`next_probe_after` 清空、`last_ok_at` 保留。
  - `test_remove_credential_refuses_rotating`：`XIAOYUZHOU_REFRESH_TOKEN` 抛错。
  - `test_remove_credential_removes_non_rotating`：删除后 overlay 不含该 key。
  - `test_credential_list_no_values`。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_credential_cli.py -q`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement** `credential_cli.py` + dispatch. `set` 从 `sys.stdin.read()` 读；`credential_main` 支持 `list`、`set NAME`、`remove NAME`；错误打印到 stderr，返回 1。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_credential_cli.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/credential_cli.py src/reach_mcp/__main__.py tests/test_credential_cli.py
git commit -m "feat(credentials): set/list/remove CLI"
```

---

### Task 5: 只读 probes

**Files:**
- Create: `src/reach_mcp/credential_probes.py`
- Create: `tests/test_credential_probes.py`

**Interfaces:**
- Produces:
  - `@dataclass class ProbeResult`：`state: str`、`detail: str = ""`、`http_status: int | None = None`、`error_code: str | None = None`
  - `async def probe_weibo() -> ProbeResult`
  - `async def probe_xueqiu() -> ProbeResult`
  - `def probe_youtube() -> ProbeResult`（同步，读文件）
  - `async def probe_xiaohongshu() -> ProbeResult`
  - `async def probe_xiaoyuzhou() -> ProbeResult`
  - `PROBES: dict[str, Callable[..., ProbeResult | Awaitable[ProbeResult]]]`
- 同时（为了让 probe 能捕获）在 `src/reach_mcp/sources/xueqiu.py` 先定义异常层级：
  - `class XueqiuError(Exception)`；`class XueqiuAuthError(XueqiuError)`（`code="400016"`）；`class XueqiuBlockedError(XueqiuError)`（403/418/429）。
  - 本任务只加类，不改 `_search_stock`；Task 8 再让 `_search_stock` 抛它们。
- 状态约定：`ok|expired|blocked|missing|error`；`missing` 用于 gate 未设；`error` 用于网络/5xx。

**Steps:**
- [ ] **Step 1: Write failing tests**：
  - `test_xueqiu_exception_hierarchy`：`issubclass(XueqiuAuthError, XueqiuError)` 等。
  - `test_probe_weibo_ok`：mock `reach_mcp.sources.weibo._visitor_cookies` 返回 `{"SUB":"a","SUBP":"b"}` → ok。
  - `test_probe_weibo_error`：返回 `None` → `error`。
  - `test_probe_xueqiu_ok` / `_400016` / `_403` / `_network`：mock `reach_mcp.sources.xueqiu._search_stock`；`400016` 抛 `XueqiuAuthError`；断言 state。
  - `test_probe_xueqiu_missing`：`monkeypatch.delenv("XUEQIU_COOKIE")` → missing（不调用 `_search_stock`）。
  - `test_probe_youtube_ok`：tmp Netscape 文件，expiry 未来 → ok。
  - `test_probe_youtube_expired`：两行 expiry 过去 → expired。
  - `test_probe_youtube_missing`：`monkeypatch.delenv("YTDLP_COOKIES")` → missing。
  - `test_probe_xiaohongshu_logged_in`：mock httpx 返回 `{"result":{"content":[{"type":"text","text":"{\"logged_in\":true}"}]}}` → ok。
  - `test_probe_xiaohongshu_logged_out` → expired。
  - `test_probe_xiaoyuzhou_tokens_present` → ok；缺一个 → missing。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_credential_probes.py -q`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement**：
  - 先在 `xueqiu.py` 加异常类；`probe_xueqiu` 先查 `XUEQIU_COOKIE`，空 → missing；非空才 `await _search_stock("600519", 1)`；捕获 `XueqiuAuthError` → expired/400016；`XueqiuBlockedError` → blocked；其他异常 → error。
  - weibo 直接 `await weibo._visitor_cookies()`，`None` → `error`（detail 含 "genvisitor2"）。
  - youtube 解析文件：跳过空行/`#`（`#HttpOnly_` 先剥前缀），tab 分隔，第 4 列 int；`0` 视为 session；取最小非零 expiry；早于 now → expired，14 天内 → ok + "expires soon"。
  - xhs JSON-RPC `initialize` + `tools/call` `check_login_status`（无参）；解析 text block；接受 `logged_in` 或 `is_logged_in` 两种 key。
  - xiaoyuzhou 只检查两个 env 非空。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_credential_probes.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/credential_probes.py tests/test_credential_probes.py
git commit -m "feat(credentials): read-only probes"
```

---

### Task 6: `doctor` CLI

**Files:**
- Create: `src/reach_mcp/doctor.py`
- Modify: `src/reach_mcp/__main__.py`
- Create: `tests/test_credential_doctor.py`

**Interfaces:**
- Produces:
  - `load_mcpo_env(config_path: str | Path, server: str = "reach") -> dict[str, str]`：读 `mcpServers`/flat map；server 不存在抛 `DoctorError`；返回 `env`（只保留 str 值）。
  - `run_doctor(argv: list[str] | None = None) -> int`
  - `doctor_main(argv: list[str]) -> int`
- 参数：`--mcpo-config PATH`、`--mcpo-server reach`、`--json PATH`、`--only GROUP`（可重复）、`--no-probe`、`--force`、`--quiet`。
- 退出码：0 无 expired/blocked；2 有 expired/blocked；1 内部错误。

**Steps:**
- [ ] **Step 1: Write failing tests**：
  - `test_load_mcpo_env_selects_server`：tmp config `{"mcpServers":{"reach":{"env":{"XUEQIU_COOKIE":"v"}}}}` → `{"XUEQIU_COOKIE":"v"}`。
  - `test_load_mcpo_env_missing_server_raises`。
  - `test_doctor_writes_status_and_exit_0`：monkeypatch `PROBES` 全部 ok；tmp status/overlay；`run_doctor([...])` 返回 0；status 有 9 个 group。
  - `test_doctor_exit_2_on_expired`：xueqiu probe 返回 expired；返回 2；status 有 `error_code`。
  - `test_doctor_skips_next_probe_after`：status 里 xueqiu `state=expired`、`fingerprint` 与当前值一致、`next_probe_after` 未来；断言 probe 没被调用。
  - `test_doctor_force_ignores_next_probe_after`：`--force` 时调用。
  - `test_doctor_only_filter`：`--only xueqiu` 只探测一个。
  - `test_doctor_missing_mcpo_server_exit_1`。
  - `test_doctor_output_has_no_secret`：capsys 不含 cookie 值。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_credential_doctor.py -q`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement**：合并 `load_mcpo_env` → `os.environ`；`install_overlay(watch=False)`；按 `REGISTRY` 顺序串行 probe（`await` 前 `asyncio.sleep(2)`，第一个除外）；`--no-probe` 只读 status；`write_status`；表格打印（`NAME STATE DETAIL`）；`--quiet` 只打失败行；JSON 输出可选。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_credential_doctor.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/doctor.py src/reach_mcp/__main__.py tests/test_credential_doctor.py
git commit -m "feat(credentials): doctor CLI"
```

---

### Task 7: 微博 TTL + NOTICE 修正

**Files:**
- Modify: `src/reach_mcp/sources/weibo.py`
- Modify: `tests/test_sources_cn.py`

**Interfaces:**
- 常量：`_COOKIE_TTL_SECONDS = 45 * 60`、`_COOLDOWN_SECONDS = 30 * 60`。
- `_visitor_cookies()`：缓存未过期直接返回；过期重铸；HTTP 418/429 时设置 cooldown 并返回旧缓存或 None。
- `Weibo.fetch()`：mint 失败 → `last_notice = "weibo visitor cookie unavailable (...)"`，返回 `[]`；搜索 `ok != 1` → reset + 重试一次；两次失败 → NOTICE `"weibo visitor session rejected twice (...)"`，返回 `[]`（不 raise）；`ok:1` + 0 条 → 无 NOTICE。

**Steps:**
- [ ] **Step 1: Write failing tests**：
  - `test_weibo_empty_results_no_notice`：mock `_search_once` 返回 `[]`（成功）→ `fetch` 返回 `[]`、`last_notice is None`。
  - `test_weibo_visitor_failure_sets_notice`（改现有）：mock `_search_once` 返回 `[]` 且 `_visitor_cookies` None？更直接：mock `_visitor_cookies` None，`fetch` 返回 []，notice 含 "visitor cookie unavailable"。
  - `test_weibo_ttl_expiry_remints`：monkeypatch `time.monotonic` 序列，先缓存，再超过 TTL 调用，断言 `_visitor_cookies` 发起第二次 HTTP（用 fake httpx 计数）。
  - `test_weibo_418_sets_cooldown`：fake httpx 返回 418，断言第二次调用不再请求、返回旧缓存/None。
  - `test_weibo_rejected_twice_no_raise`：mock `_search_once` 两次抛 `RuntimeError`；`fetch` 返回 []，notice 含 "rejected twice"。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_sources_cn.py -q`
Expected: FAIL on the new assertions

- [ ] **Step 3: Implement**：在 `_visitor_cookies` 里判断 TTL/cooldown；`fetch` 改成返回 [] + notice；保留 `_reset_cookie_cache` 供测试。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_sources_cn.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/sources/weibo.py tests/test_sources_cn.py
git commit -m "fix(weibo): visitor TTL, cooldown, accurate notices"
```

---

### Task 8: 雪球错误分类 + NOTICE

**Files:**
- Modify: `src/reach_mcp/sources/xueqiu.py`
- Modify: `tests/test_sources_cn.py`

**Interfaces:**
- Uses（Task 5 已定义）：`XueqiuError`、`XueqiuAuthError`、`XueqiuBlockedError`。
- Produces:
  - `_search_stock`：HTTP 400 + body `400016` → `XueqiuAuthError`；403/418/429 → `XueqiuBlockedError`；其他 → `XueqiuError`；200 解析失败 → `XueqiuError`。
- `Xueqiu.fetch()`：cookie 存在时 try；auth → NOTICE `"XUEQIU_COOKIE expired (400016) — re-login required; fell back to suggest"`；blocked → `"xueqiu blocked (403) — backing off"`；network → `"xueqiu search network error — fell back to suggest"`；200 + 0 条 → 无 auth NOTICE；都 fallback 到 suggest/CLI。
- `probe_xueqiu` 复用这些异常（Task 5 已依赖；Task 8 只改 `_search_stock` 的抛出行为）。

**Steps:**
- [ ] **Step 1: Write failing tests**：
  - `test_xueqiu_400016_sets_expired_notice`：mock `_get_json` 抛 `urllib.error.HTTPError(400, ..., ..., ..., io.BytesIO(b'{"error_code":"400016"}'))`；`fetch` 走 suggest；notice 含 `400016`。
  - `test_xueqiu_403_sets_blocked_notice`。
  - `test_xueqiu_network_sets_network_notice`。
  - `test_xueqiu_200_empty_no_auth_notice`：mock 返回 `{"stocks":[]}`；notice 为 None。
  - `test_xueqiu_suggest_fallback_still_returns_rows`。
- [ ] **Step 2: Run to fail**

Run: `pytest tests/test_sources_cn.py -q`
Expected: FAIL

- [ ] **Step 3: Implement**；注意 `_get_json` 用 urllib，捕获 `urllib.error.HTTPError` 并读 body；不要吞异常。
- [ ] **Step 4: Run to pass**

Run: `pytest tests/test_sources_cn.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/reach_mcp/sources/xueqiu.py tests/test_sources_cn.py
git commit -m "fix(xueqiu): classify 400016/403/network and notice accurately"
```

---

### Task 9: 小宇宙 spike + 轮换持久化（条件任务）

**Files:**
- Create: `scripts/spike_xiaoyuzhou_refresh.py`（一次性，不入包）
- Create: `scripts/apply_xiaoyuzhou_tokens.py`（一次性，读 stdin JSON，只改 config.json 两个 key）
- Modify: `src/reach_mcp/sources/xiaoyuzhou.py`
- Create: `tests/test_xiaoyuzhou.py`
- Modify: `docs/memory/reach-mcp-credential-lifecycle.md`

**Interfaces:**
- Spike 脚本：从 env 读 `XIAOYUZHOU_REFRESH_TOKEN`，POST `https://api.xiaoyuzhoufm.com/app_auth_tokens.refresh`，headers 带 `x-jike-refresh-token` + `_APP_HEADERS`；status 和响应头 key 名打到 **stderr**（不打印值）；成功时把 `{"access_token": "...", "refresh_token": "..."}` 打到 **stdout**，供 `apply_xiaoyuzhou_tokens.py` 使用。
- 若成功，`_refresh_access_token()`：
  - `asyncio.Lock` + `fcntl` 文件锁 `/config/.xiaoyuzhou-refresh.lock`；
  - 读 `x-jike-access-token` / `x-jike-refresh-token`；
  - 更新 `os.environ` + `credentials.persist({...})`；
  - 失败返回 False，`_search_podcasts` 抛 `XiaoyuzhouAuthError`，`fetch` 设 NOTICE。

**Steps:**
- [ ] **Step 1: Back up config before the spike**：

```bash
cp -a /mnt/docker/mcpserver/config.json /mnt/docker/mcpserver/config.json.bak-xiaoyuzhou-spike-$(date +%Y%m%d-%H%M%S)
```

spike 会轮换 refresh token；此时 overlay 可能还没部署，所以成功时先把两个新 token 写回 config.json 并重启一次 mcpo；失败则不动配置。
- [ ] **Step 2: Run spike**（`scripts/spike_xiaoyuzhou_refresh.py` 先 `docker cp` 到容器 `/config/`）：

```bash
docker cp scripts/spike_xiaoyuzhou_refresh.py mcpo:/config/spike_xiaoyuzhou_refresh.py
docker exec mcpo /config/reach-venv/bin/python /config/spike_xiaoyuzhou_refresh.py \
  | tee /tmp/xiaoyuzhou-spike.json
```

Expected: `status=200 headers=x-jike-access-token,x-jike-refresh-token`。若 400/401 → 记录失败，跳到 Step 6。
- [ ] **Step 3: Persist new tokens**（成功时；用 Python 脚本只改 config.json 的两个 key，0600，`json.tool` 校验，然后重启一次）：

```bash
python3 scripts/apply_xiaoyuzhou_tokens.py --config /mnt/docker/mcpserver/config.json < /tmp/xiaoyuzhou-spike.json
python3 -m json.tool /mnt/docker/mcpserver/config.json >/dev/null
docker restart mcpo
```

重启后用真实 xiaoyuzhou search 验证（旧版还没有 `doctor`）；失败可恢复 `.bak-xiaoyuzhou-spike-*`。
- [ ] **Step 4: Write failing tests**（仅成功时）：
  - `test_refresh_persists_both_tokens`：mock httpx 返回 200 + 两个 header；断言 `credentials.persist` 被调用、env 更新。
  - `test_refresh_single_flight`：并发两次，断言只发一次请求。
  - `test_refresh_failure_sets_notice`：mock 401，`fetch` 返回 []，`last_notice` 含 "refresh failed"。
- [ ] **Step 5: Implement + pass**，然后 commit。
- [ ] **Step 6: If spike fails**：把 `Xiaoyuzhou` 的 `tier` 改成 manual（不改 source 行为），在 memory 记录失败原因；跳过 Step 4–5；commit 文档。

```bash
git add src/reach_mcp/sources/xiaoyuzhou.py tests/test_xiaoyuzhou.py docs/memory/reach-mcp-credential-lifecycle.md scripts/spike_xiaoyuzhou_refresh.py
git commit -m "feat(xiaoyuzhou): persist rotated refresh token"
```

---

### Task 10: 文档 + 版本 + 构建

**Files:**
- Modify: `docs/CREDENTIALS.md`
- Modify: `README.md`
- Modify: `AGENTS.md`
- Create: `docs/memory/reach-mcp-credential-lifecycle.md`
- Modify: `docs/memory/MEMORY.md`
- Modify: `pyproject.toml`
- Modify: `src/reach_mcp/__init__.py`

**Steps:**
- [ ] **Step 1: 写文档**：
  - `CREDENTIALS.md` 新增「生命周期与续期」：三层表、命令、overlay 路径、doctor、人工续期步骤（雪球 400016、知乎、X、linux.do、YouTube、XHS、小宇宙）。
  - `README.md` 配置表加 `REACH_MCP_CREDENTIALS_FILE` / `REACH_MCP_CREDENTIAL_STATUS` / `REACH_MCP_CREDENTIALS_WATCH`；工具说明 `list_sources.auth`。
  - `AGENTS.md` 加 3 条：凭据只走 overlay；`doctor` 每天 04:40；不自动登录。
  - memory note 记录设计、现场结论、spike 结果、运维命令；`MEMORY.md` 加索引行。
- [ ] **Step 2: bump 版本**：`pyproject.toml` 和 `__init__.py` 都改 `0.8.0`。
- [ ] **Step 3: 验证**

Run: `pytest -q && ruff check . && python -m build`
Expected: 全绿；wheel 里包含 `reach_mcp/credentials.py`、`credential_probes.py`、`doctor.py`、`credential_cli.py`。

- [ ] **Step 4: Commit**

```bash
git add docs/CREDENTIALS.md README.md AGENTS.md docs/memory pyproject.toml src/reach_mcp/__init__.py
git commit -m "docs: credential lifecycle; release 0.8.0"
```

---

### Task 11: 部署 + cron + 验证

**Files:**
- Create: `deploy/reach-credential-check.sh`
- Host: `/home/eli/scripts/reach-credential-check.sh`、crontab、`/config/credentials.json`

**Steps:**
- [ ] **Step 1: 写 host 脚本**（`deploy/reach-credential-check.sh`）：

```bash
#!/usr/bin/env bash
set -euo pipefail
sleep $((RANDOM % 1800))
exec 9>/home/eli/.reach-credential-check.lock
flock -n 9 || exit 0
docker exec mcpo /config/reach-venv/bin/reach-mcp doctor \
  --mcpo-config /config/config.json \
  --json /config/credential-status.json \
  --quiet
```

- [ ] **Step 2: 创建 overlay**（备份 config.json；只复制 secret 名；0600）：

```bash
cp -a /mnt/docker/mcpserver/config.json /mnt/docker/mcpserver/config.json.bak-credentials-$(date +%Y%m%d-%H%M%S)
python3 - <<'PY'  # 读 config.json，写 /mnt/docker/mcpserver/credentials.json
...
PY
chmod 600 /mnt/docker/mcpserver/credentials.json
```

Expected: 文件含 8 个 key，值非空；`python3 -m json.tool` 通过。
- [ ] **Step 3: 更新 venv + 重启一次**：

```bash
docker exec mcpo /config/update-reach-venv.sh
docker restart mcpo
```

Expected: 重启 84–149s；`docker exec mcpo /config/reach-venv/bin/python -c "import reach_mcp; print(reach_mcp.__version__)"` 输出 `0.8.0`（必要时重启两次）。
- [ ] **Step 4: 验证**

```bash
docker exec mcpo /config/reach-venv/bin/reach-mcp doctor --mcpo-config /config/config.json
docker logs mcpo --since 10m 2>&1 | grep -i credential
```

Expected: 表格显示 xueqiu expired（或重登后 ok）、weibo ok、youtube ok、xiaohongshu ok；无密钥输出。
- [ ] **Step 5: 验证热更新**：

```bash
printf '%s' "$SAME_XUEQIU_COOKIE" | docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XUEQIU_COOKIE
docker logs mcpo --since 1m 2>&1 | grep "credentials: applied"
```

Expected: 5s 内出现 applied 日志；无重启；`list_sources` auth 变 unknown。
- [ ] **Step 6: 安装 cron**：

```bash
install -m 755 deploy/reach-credential-check.sh /home/eli/scripts/reach-credential-check.sh
crontab -l | { cat; echo "40 4 * * * /home/eli/scripts/reach-credential-check.sh >> /home/eli/logs/reach-credentials.log 2>&1"; } | crontab -
```

- [ ] **Step 7: 雪球人工续期**：浏览器重登 → 导出 cookie → `credential set` → `doctor --only xueqiu` 确认 ok。
- [ ] **Step 8: 真实搜索验证**：

```bash
# 在 OWUI 或 MCP 客户端
search(query="茅台", sources=["weibo","xueqiu"], synthesize=false)
```

Expected: weibo 有结果；xueqiu 若仍 expired，NOTICE 明确 `400016`，不是 "0 results"；空查询不再出现 genvisitor2 NOTICE。
- [ ] **Step 9: 提交通道脚本**

```bash
git add deploy/reach-credential-check.sh
git commit -m "ops: daily credential doctor cron"
```

---

## Self-Review

- **Spec coverage:** §6.2→T1；§6.3→T1/T2；§6.4→T3/T6；§6.5→T7/T8/T9；§6.6→T7/T8；§6.7→T3；§6.8→T6/T11；§6.9→T1/T2/T4；§7→T4/T6；§8→T11；§9→各任务测试；§10→任务顺序。
- **Type consistency:** `CredentialSpec` 字段在 T1 定义，T3/T4/T5/T6 只读；`ProbeResult` 在 T5 定义，T6 使用；`auth_for` 在 T3 定义，T3 的 tools 使用；`persist` 在 T2 定义，T9 使用。
- **Review Focus:** 每条在 T2（热更新/回滚）、T9（轮换）、T6（探测次数/知乎）、T3/T4（status 翻转/10 天）、T7（微博 NOTICE）各有测试。
- **Proportion:** 计划约 400 行，spec 约 370 行；任务以接口+测试为主，未抄实现。
