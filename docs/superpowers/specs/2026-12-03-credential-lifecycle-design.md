# reach-mcp 凭据生命周期设计（v1）

- 日期：2026-12-03
- 状态：已批准（2026-12-04）；实施结果见 §13
- 范围：reach-mcp 的登录态 cookie / token（微博、雪球、知乎、linux.do、X、YouTube、小红书、小宇宙）
- 不在范围：API key（Jina/Brave/Apify/Exa 等，继续由 key-rotator 管）；自动登录 / 验证码绕过

## 1. 背景

reach-mcp 跑在 `dockerno1` 的 mcpo 容器里，凭据以 env 形式写死在 `/mnt/docker/mcpserver/config.json`，由 mcpo 在启动时注入。带来的问题：

1. 续期一次 cookie = 改 config.json + `docker restart mcpo`（实测 84–149s），所以大家会拖到坏了才换。
2. 没有凭据台账：`list_sources` 的 `available` 只检查 env 是否存在，雪球 cookie 已死仍显示可用。
3. 诊断不准：`weibo` 在空结果时也挂「genvisitor2 失效」，`xueqiu` 把 HTTP 400016 吞成 0 结果。OWUI 里看到的是 `source_summary` 截断后的 60 字，容易误判。
4. 部分凭据其实可以程序化续期，部分完全不能；现在没有区分，也没有告警。

## 2. 现场结论（2026-12-03 23:00 左右，dockerno1 实测）

| 凭据 | 现状 | 能否程序化续期 | 现实寿命 | 层级 |
|---|---|---|---|---|
| 微博 visitor `SUB/SUBP` | ✅ genvisitor2 200；m.weibo.cn 搜索 `ok:1`、1000+ 条 | ✅ 可重铸 | 小时级（社区 2026 实测；代码按「几天」缓存偏乐观） | 自动 |
| 雪球 `XUEQIU_COOKIE` | ❌ `/stock/search.json` → 400016；suggest 仍可用但只出代码 | ❌ 无 refresh 端点；只能重登或重取 guest | 登录 cookie ~15 天（社区估计） | 人工 |
| 知乎 `ZHIHU_COOKIE` | ✅ search_v3 200、67KB | ❌ | 7–14 天 | 人工 |
| linux.do `LINUXDO_COOKIE` | 未测 | ❌；`cf_clearance` ~30 min 且绑 IP/UA | 会话 60 天，盾很短 | 人工 |
| X `AUTH_TOKEN`/`CT0` | 未测（HTML 登录墙，不能据此判死） | ❌ | 数周–数月 | 人工 |
| YouTube `cookies.txt` | 文件 2026-11-13，未测 | ❌ | 隔离 profile 可数月；浏览器继续用则 1–2h | 人工 |
| 小红书 | companion 自管 | ❌（扫码） | 7–14 天 | companion |
| 小宇宙 access/refresh | token 存在，未测 | ✅ 唯一真 refresh，会轮换 | access ~2h，refresh 长 | 自动 |
| Truth Social | 403（Cloudflare，不确定） | ❌ | 长 | 人工 |
| Jina/Brave/Apify 等 | key-rotator 管 | 配额月度重置，不是过期 | — | 已有 |

关键事实：

- 雪球没有任何公开/社区验证过的 `xq_a_token` refresh 端点；`xq_r_token` 是伴随 cookie，不是 refresh grant。`GET https://xueqiu.com/hq` 可无 JS 重取 **guest** cookie，但 `stock/search.json` 是否认 guest 需要实测。
- 微博 visitor cookie 只有小时级；上游 2026 年改过参数。当前 `cb=visitor_callback&from=weibo.cn` 还能用，但应加 TTL 和失败退避。
- 小宇宙 refresh token **每次刷新都会轮换**；当前代码只把新 access token 写进 `os.environ`，没有持久化新的 refresh token，进程重启后可能直接失效。这是现存隐患。
- 容器出口是数据中心 IP，和浏览器登录时的 IP 不一致；自动重登既容易触发风控，也可能把账号踢下线（小红书明确单网页会话）。**因此人工续期不是偷懒，是技术约束。**

## 3. 目标 / 非目标 / 反目标

### 目标

1. 改 cookie 后 **5 秒内生效，不重启 mcpo**。
2. 一张凭据台账：每个凭据的层级、状态、最后成功、最后检查、下一步动作。
3. 每天最多一次低频体检；能自动续期的自动续，不能的提前告警并给出可执行命令。
4. `search` 的 NOTICE 只在真鉴权失败时出现；空结果不再误报。
5. 不引入新的 MCP 工具（保持 5 个工具面），通过 `list_sources.auth` 暴露状态。

### 非目标

- 不做知乎/X/linux.do/YouTube/小红书的自动登录。
- 不做验证码识别、指纹伪造、UA/IP 轮换。
- 不做跨 MCP 的凭据服务（留给未来的 B 方案）。
- 不把密钥写进 git 或日志。

### 反目标

- 因为「定期刷新」而每天定时登录 → 账号被判定为机器人。
- 体检本身变成高频请求 → 418/429/封 IP。
- 为了自动续期把登录态搬到容器 IP → 账号被踢或风控。

## 4. 凭据分层

| 层级 | 定义 | 凭据 | 策略 |
|---|---|---|---|
| **A 真刷新** | 有服务端 refresh grant | 小宇宙 | 401 时刷新，单飞 + 轮换持久化；不设定时器 |
| **B 可重铸** | 无登录、可重新 mint 的访客凭据 | 微博 visitor；雪球 guest（实验） | 失败时重铸，缓存 45 min，418/429 退避 |
| **C 人工** | 只能重新登录/扫码/导出 | 雪球登录 cookie、知乎、linux.do、X、YouTube、小红书、Truth | 体检 + 告警 + 一条命令写入，绝不自动登录 |
| **静态** | 不过期，只有配额 | API keys | 继续 key-rotator |

## 5. 方案选择

- **A. reach 内建凭据层（已选）**：overlay 文件 + 热加载 + `doctor` + 分层续期。约 2–3 天，只服务 reach，最快解决重启和误报。
- **B. 独立凭证 sidecar**：跨 MCP 复用，HTTP 提供凭据/状态；多一个服务、容器间鉴权和密钥传输，约 4–6 天。目前只有 reach 真需要 cookie，收益不足。
- **C. 只修诊断 + 人工续期**：半天，但续期仍要重启 mcpo，不解决根因。

选 A。未来 finance/scientific 也需要 cookie 时，把 A 的 registry 抽成 B。

## 6. 设计

### 6.1 总览

```
host crontab 04:40 + 0–30min jitter
  └─ docker exec mcpo /config/reach-venv/bin/reach-mcp doctor \
         --mcpo-config /config/config.json \
         --json /config/credential-status.json
       ├─ 读 /config/credentials.json（overlay，0600）
       ├─ 每个凭据最多 1 次探测（不重试）
       ├─ 写 /config/credential-status.json（原子）
       └─ exit 2（有 expired/blocked）→ 日志 + 可选 webhook

reach-mcp（mcpo 里的 stdio 进程）
  ├─ 启动：apply overlay → os.environ
  ├─ watcher 线程（5s）：mtime 变 → 重新 apply
  ├─ 各 source 每次调用读 os.environ（零改动）
  ├─ weibo：45min TTL + 失败重铸 + 418/429 冷却
  ├─ xiaoyuzhou：401 刷新，持久化轮换后的 access+refresh
  └─ list_sources：读 status 文件 → auth 字段

operator
  └─ reach-mcp credential set XUEQIU_COOKIE  （stdin → 原子写 overlay）
```

### 6.2 凭据注册表

新增 `src/reach_mcp/credentials.py`：

```python
@dataclass(frozen=True)
class CredentialSpec:
    group: str                  # 状态键，如 "xueqiu"
    env: tuple[str, ...]        # 需要 overlay 的 secret env；写进 allowlist
    probe_gate: tuple[str, ...] # 满足任一才探测；空 = 总是探测（weibo）
    sources: tuple[str, ...]    # 关联 source
    tier: str                   # refresh | remint | manual | static
    required: bool              # missing 是否算失败
    rotates: bool               # 值会轮换：overlay 权威，删除 key 不回退 baseline
    docs: str                   # CREDENTIALS.md 锚点
    probe: str | None           # 探测函数名；None = 不探测
    refresh: str | None         # 续期函数名；None = 不续期
```

三个概念要分开：

- `env`：真正需要 overlay 的**密钥**（cookie/token）。`credential set` 只接受这些名字。
- `probe_gate`：判断“这个源是否启用”的 env。`YTDLP_COOKIES` 是**路径**、`XHS_MCP_URL` 是**URL**，它们不是密钥，不进 overlay，也不能用 `credential set` 改；YouTube 用 `docker cp`/挂载替换文件，小红书用 companion 扫码。
- `rotates`：小宇宙这种刷新后旧值作废的凭据。删除 overlay key 时**不回退**到 config 里的旧值，`credential remove` 直接拒绝。

v1 注册表：

| group | overlay env | probe gate | source | tier | probe | refresh |
|---|---|---|---|---|---|---|
| `weibo` | — | —（总是探测） | weibo | remint | genvisitor2 GET | 进程内 TTL 重铸 |
| `xueqiu` | `XUEQIU_COOKIE` | `XUEQIU_COOKIE` | xueqiu | manual | `stock/search.json` | 无（guest 实验另开） |
| `zhihu` | `ZHIHU_COOKIE` | `ZHIHU_COOKIE` | zhihu | manual | 不探测（`search_v3` 带死 cookie 会 WAF 反噬热榜；靠 source NOTICE） | 无 |
| `linuxdo` | `LINUXDO_COOKIE` | `LINUXDO_COOKIE` | linuxdo | manual | 不探测（playwright+CF 太重） | 无 |
| `x` | `AUTH_TOKEN`,`CT0` | `AUTH_TOKEN`,`CT0` | x | manual | 不探测（bird 太重） | 无 |
| `truthsocial` | `TRUTHSOCIAL_TOKEN` | `TRUTHSOCIAL_TOKEN` | truthsocial | manual | 不探测（CF 403 不可区分） | 无 |
| `youtube` | — | `YTDLP_COOKIES` | youtube | manual | 解析 cookies.txt 过期列 | 无 |
| `xiaohongshu` | — | `XHS_MCP_URL` | xiaohongshu | manual | companion `check_login_status` | 无 |
| `xiaoyuzhou` | `XIAOYUZHOU_ACCESS_TOKEN`,`XIAOYUZHOU_REFRESH_TOKEN` | 同上（任一） | xiaoyuzhou | refresh | 只查存在性（不主动 refresh） | 401 时 in-process |

`missing` 只对 `probe_gate` 生效：gate 为空（weibo）永不 missing；gate 未设且 `required=true` 才算失败，否则只是 `missing`（例如没配雪球 cookie 时走 suggest）。

### 6.3 overlay + 热加载

- 文件：`REACH_MCP_CREDENTIALS_FILE`，默认 `/config/credentials.json`（不存在则 no-op）。
- 格式：

```json
{
  "schema_version": 1,
  "credentials": {
    "XUEQIU_COOKIE": "xq_a_token=...; u=...",
    "ZHIHU_COOKIE": "z_c0=...; d_c0=...",
    "AUTH_TOKEN": "...",
    "CT0": "..."
  }
}
```

- 启动时 `install_overlay()`：同步读一次，按注册表 `env` allowlist 应用；未知 key 忽略并 WARN（防止注入 `PATH`/`LD_PRELOAD`）。`YTDLP_COOKIES`、`XHS_MCP_URL` 不在 allowlist。
- watcher：daemon 线程，5s 轮询 mtime；变化才重读。解析失败保留上一次好状态，WARN 一次（不刷屏）。
- 删除语义：默认记录应用前的基线值，key 从文件删除时恢复基线（不是 unset），文件删除时全部恢复。**例外：`rotates=True` 的 group（小宇宙）没有可用基线**——刷新后旧 refresh token 已作废，删除 key 不回退，`credential remove` 直接拒绝并提示“重新登录/重新 set”；回滚时保留 overlay。
- 优先级：**overlay > 进程 env（即 config.json）**。`doctor --mcpo-config` 的合并顺序是 config < 进程 env < overlay，与运行时一致。
- 写侧：`credential set` 用 `fcntl.flock` + 临时文件 `os.replace`，权限 0600；读侧永远看到完整文件。写完后尽量 `chown` 成 `/config/config.json` 的 uid/gid（宿主 `eli`），保证宿主可备份；`chown` 失败只 WARN，不影响生效。
- `credential set` 只接受 `env` 里的 secret 名；传 `YTDLP_COOKIES`/`XHS_MCP_URL` 直接报错并指向正确做法（换文件 / companion 扫码）。
- 生效时间：≤5s；日志只打 key 名和长度，绝不打值。

### 6.4 doctor + 状态文件

CLI：

```
reach-mcp doctor [--mcpo-config PATH] [--mcpo-server reach] [--json PATH]
                 [--only GROUP] [--no-probe] [--force] [--quiet]
```

行为：

1. 合并 config env + 进程 env + overlay。`--mcpo-config` 按 `--mcpo-server`（默认 `reach`）取对应 block；找不到该 server 直接 exit 1，绝不静默全绿。
2. 对每个有 probe 且 `probe_gate` 满足的凭据，串行探测（同 host 不并发，间隔 ~2s）。
3. 每个凭据**最多 1 次请求，不重试**；超时 15s。
4. 写 `/config/credential-status.json`（原子，0600）：

```json
{
  "schema_version": 1,
  "checked_at": "2026-12-04T04:52:13+08:00",
  "credentials": {
    "weibo":   {"state": "ok", "checked_at": "...", "last_ok_at": "...",
                "detail": "genvisitor2 200", "fingerprint": "9f2c…"},
    "xueqiu":  {"state": "expired", "checked_at": "...", "last_ok_at": "...",
                "detail": "400016 re-login required", "error_code": "400016",
                "fingerprint": "1ab3…", "next_probe_after": "2026-12-11T…"},
    "youtube": {"state": "ok", "detail": "cookies.txt expires 2027-03-01"},
    "x":       {"state": "unknown", "detail": "manual tier; not probed"}
  }
}
```

5. 退出码：0 = 无 expired/blocked；2 = 至少一个 expired/blocked；1 = 内部错误（坏文件/无权限/server 不存在）。

**谁写 status：**

- `doctor` 和 `credential set/remove` 是仅有的写者；两者都对 status 文件 `flock`，读-改-写。
- `credential set` 成功后把该 group 置为 `{"state":"unknown","checked_at":null,"detail":"credential updated; awaiting probe"}`，更新 `fingerprint`，清空 `next_probe_after`，保留 `last_ok_at`。这样 `list_sources` 不会在换 cookie 后 24h 内继续说“过期”。
- source 运行时不写 status（避免多写者和锁复杂度）；真实失败只走 NOTICE。
- `list_sources` 读到 `checked_at` 超过 **10 天** 的条目按 `unknown` 展示（7 天跳过 + 抖动，正常最长约 8 天，10 天不会误判），不修改文件。

防骚扰：

- `fingerprint` = 凭据值的 sha256（不可逆），用于判断「值有没有换过」。
- `expired`/`blocked` 且 fingerprint 未变 → `next_probe_after = now + 7d`，期间跳过探测，只回报缓存状态。
- `error`（网络/5xx）→ `next_probe_after = now + 1d`。
- 操作员用 `credential set` 换了值 → fingerprint 变 → 下一次立即探测。
- `--force` 忽略 `next_probe_after`。

探测只做只读请求，不登录、不 refresh、不改任何 cookie。

### 6.5 续期适配器

**小宇宙（A 层）**

- **前置 spike（P2 第一步）**：用真实 token 在容器里调一次 `app_auth_tokens.refresh`，确认 200 且响应头同时有 `x-jike-access-token` / `x-jike-refresh-token`。现有调用只发 `x-jike-refresh-token`、没带 `_APP_HEADERS`，可能一直 400。spike 失败 → 小宇宙降为 C 层（人工重新登录），**不做**持久化/双锁/轮换测试，省半天。
- spike 成功后 `_refresh_access_token()` 改为：
  - 进程内 `asyncio.Lock` + 文件锁 `/config/.xiaoyuzhou-refresh.lock`，双保险；
  - 成功时读取响应头 `x-jike-access-token` **和** `x-jike-refresh-token`；
  - 更新 `os.environ`，并调用 `credentials.persist({...})` 原子写 overlay；
  - 失败 401 → source 设 NOTICE "xiaoyuzhou refresh failed — re-login required"（不写 status）。
- 不提供独立 cron refresh（避免与进程内刷新竞争、重复轮换 refresh token）。
- 触发条件只有 401；不按 2h 定时刷新。

**微博（B 层）**

- `_COOKIE_CACHE` 增加 45 min TTL；过期后下一次调用重铸。
- 重铸失败分因：网络 / HTTP 418/429 / JSONP 无 sub。
- 418/429 → 模块级 `_COOLDOWN_UNTIL = now + 30min`，冷却期内复用旧 cookie；无旧 cookie 才返回失败。
- 重铸请求保持现有 UA / Referer，不加随机指纹。
- `fetch()` 只在「拿不到 visitor cookie」或「搜索连续两次 ok != 1」时设 NOTICE；`ok:1` 但 0 条 = 正常空结果，不设 NOTICE。
- 可选实验（v1 不做）：`weibo.com` 首页 guest cookie 兜底。

**雪球（C 层 + 实验）**

- `_search_stock` 不再吞异常：区分 400016 / 403 / 网络 / 200-0 条。
- 400016 → NOTICE "XUEQIU_COOKIE expired (400016) — re-login required; fell back to suggest"，并记录状态。
- 403 → NOTICE "xueqiu blocked (403/WAF) — stop probing 7d"。
- 网络 → NOTICE "xueqiu search network error — fell back to suggest"。
- 可选实验：`XUEQIU_GUEST_FALLBACK=1` 时，400016 后 GET `/hq` 取 guest cookie 重试一次；只有实测能解锁 `stock/search.json` 才保留，否则删掉，不进入默认路径。

**其他 C 层**

- 只体检 + 告警，不改 source 行为；NOTICE 维持现状（知乎已经区分 auth/网络，作为模板）。
- linux.do / X / Truth 不探测，状态 `unknown`；真实失败靠现有 NOTICE。

### 6.6 诊断与 NOTICE

统一错误分类函数（`credentials.classify`）：

| 上游信号 | 状态 | NOTICE 示例 |
|---|---|---|
| 400016 / 401 / 403 auth / ok:-100 | `expired` | `XUEQIU_COOKIE expired (400016) — re-login required` |
| 403 WAF / 418 / 429 | `blocked` | `weibo blocked (HTTP 418) — backing off 30m` |
| 超时 / 5xx / DNS | `error` | `xueqiu search network error — fell back to suggest` |
| 200 + 0 条 | 正常 | 不设 NOTICE |
| 无凭据但走了降级路径 | `missing` | 现有 "not set — using public suggest API" |

规则：**NOTICE 只在降级/鉴权/封禁时出现，空结果不出现。** `render_source_summary` 逻辑不变。

### 6.7 list_sources

每个 source 增加：

```json
"auth": {"state": "expired", "checked_at": "2026-12-04T04:52:13+08:00",
         "detail": "400016 re-login required"}
```

- 无凭据的 source → `"auth": null`。
- 状态文件缺失/过期 → `"auth": {"state": "unknown"}`。
- 更新 `_LIST_DESC`：解释 `available` 是 env 门控，`auth` 是最近一次体检；`expired` 需要重新登录，`unknown` 表示未探测（人工层）。
- 不新增 MCP 工具。

### 6.8 调度与反爬纪律

- host cron：`40 4 * * *` 调 `/home/eli/scripts/reach-credential-check.sh`。脚本必须 `#!/usr/bin/env bash`（cron 默认 `/bin/sh` 是 dash，没有 `$RANDOM`），`sleep $((RANDOM % 1800))` 做 0–30 min 抖动，`flock -n` 防重入。
- 每个凭据每天最多 1 次探测；总网络请求 ≤3/天（weibo、xueqiu、xhs）。知乎不探测，避免死 cookie 触发 WAF 后连热榜一起 401。
- 串行，不同 host 之间 2s 间隔；同 host 绝不并发。
- 不重试 4xx；`Retry-After` 优先；403/418/429 → 7 天不探测。
- 不自动登录、不换 UA/IP、不模拟点击。
- 体检请求使用 source 现有 UA/Referer，看起来和正常搜索一致。
- 告警：只对 `expired`/`blocked`；`error` 只写日志，避免网络抖动刷屏。可选 `CREDENTIAL_ALERT_WEBHOOK`，POST `{"text": "...", "credentials": [...]}`，10s 超时，失败只记日志。

### 6.9 安全

- overlay 和 status 都是 0600；启动时检查，权限过宽 WARN（不阻止启动）。
- 日志/异常/`doctor` 输出只打 key 名、长度、sha256 前 8 位；绝不打值。
- `credential set` 从 stdin 读，避免 shell history；不支持 `--value` 参数。
- overlay allowlist 只含注册表里的 env 名，防止注入 `PATH`/`LD_PRELOAD`。
- config.json 里的旧值保留作为回滚 fallback；overlay 优先。验证一周后再决定是否从 config.json 删除。

## 7. CLI 规格

```
reach-mcp [--transport ...]                 # 现有行为不变
reach-mcp doctor [...]
reach-mcp credential list
reach-mcp credential set NAME [--stdin]     # 默认 stdin
reach-mcp credential remove NAME
```

- `credential list`：group、env 名、state、last_ok、next_probe_after；不显示值。
- `credential set`：校验非空、无 NUL；写 overlay；打印 `updated XUEQIU_COOKIE (len=428); effective within 5s`。
- 退出码：0 成功；1 参数/IO 错误。

## 8. 迁移与部署

1. 本地实现 + `pytest -q` + `ruff check .`。
2. 版本 bump 0.8.0（`pyproject.toml` + `__init__.py`），tag，PyPI。
3. 在 dockerno1 创建 `/config/credentials.json`：从 config.json 复制 `XUEQIU_COOKIE`、`ZHIHU_COOKIE`、`LINUXDO_COOKIE`、`AUTH_TOKEN`、`CT0`、`TRUTHSOCIAL_TOKEN`、`XIAOYUZHOU_ACCESS_TOKEN`、`XIAOYUZHOU_REFRESH_TOKEN`；0600；备份 config.json。
4. 更新 venv 并重启 mcpo（一次，加载新代码）：`docker exec mcpo /config/update-reach-venv.sh && docker restart mcpo`。
5. 跑 `doctor`，确认状态；再跑一次真实 `search` 验证微博/雪球 NOTICE。
6. 安装 host cron；观察 3 天日志。
7. 雪球：人工重新登录后执行 `docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XUEQIU_COOKIE`（`-i` 才能传 stdin），5s 生效，无需重启。

回滚：

- 停 cron；**小宇宙先不要删 overlay**（refresh token 已轮换，config 里的旧值大概率已失效）。若要完整回旧版本：保留 `credentials.json` 供新版本用，旧版本会忽略它；小宇宙若失效，按 CREDENTIALS.md 重新短信登录。
- 其他 group：删除/改名 `credentials.json` 会回退到 config.json 的旧值；旧版本本来就只读 config，所以最坏情况只是回到「重启才能换 cookie」。
- 旧版本忽略 overlay，不会因为多一个文件而启动失败。

## 9. 测试

- overlay：首次加载、mtime 变更、非 rotating key 删除恢复基线、rotating key 删除被拒绝、坏 JSON 保留旧值、未知 key 忽略、权限 WARN。
- `credential set`：原子写、0600、保留其他 key、并发 flock、拒绝 `YTDLP_COOKIES`/`XHS_MCP_URL`、成功后 status 置 unknown。
- `doctor`：mock 3 个网络 probe（weibo/xueqiu/xhs）+ 1 个文件 probe（youtube），断言 state/exit code/status JSON；`next_probe_after` 跳过逻辑；`--force`；`--mcpo-server` 不存在时 exit 1。
- `weibo`：空结果不设 NOTICE；mint 失败设 NOTICE；418 冷却；TTL 到期重铸。
- `xueqiu`：400016/403/网络/200-0 四种分类；fallback suggest 仍工作。
- `xiaoyuzhou`：spike 成功后测 401 刷新；轮换后的 refresh token 写回 overlay；单飞锁；刷新失败 NOTICE；spike 失败路径只验降级 C。
- `youtube`：cookies.txt 解析过期列（含 `#HttpOnly_` 前缀）。
- `list_sources`：auth 字段；无凭据为 null；status 缺失/超过 10 天为 unknown。
- 全量 `pytest -q` 保持 hermetic（probe 全部 mock，零 egress）；`ruff check .`。

## 10. 分阶段

| 阶段 | 内容 | 预计 |
|---|---|---|
| P0 | NOTICE 修正 + `list_sources.auth`（先读一个手写 status 也为 0） | 0.5 天 |
| P1 | `credentials.py` overlay + 热加载 + `credential set/list` + `doctor`（weibo/xueqiu/youtube/xhs/xiaoyuzhou；zhihu 只读 NOTICE 不探测） | 1–1.5 天 |
| P2 | 小宇宙 spike → refresh 持久化（失败则降 C）+ 微博 TTL/退避 + cron/告警 + 文档 + 部署 | 1 天 |
| 合计 | | 2.5–3 天 |

## 11. 需要你拍板

1. **告警渠道**：只写日志 + `list_sources.auth`，还是要 webhook（ntfy/飞书/Slack）？如果要，URL 放 config.json 的静态 env（`CREDENTIAL_ALERT_WEBHOOK`，不随 cookie 变，不需要热更新）。
2. **小宇宙 spike**：是否同意在改代码前用真实 refresh token 试一次？成功才做 A 层持久化；失败会降为 C 层（需要短信重新登录一次），省掉半天无效工作。
3. 雪球这次是重新登录后人工 `credential set`，还是先试 guest fallback（可能只恢复 ticker，不恢复帖子搜索）？
4. X / linux.do / Truth / 知乎是否接受「不主动探测、状态 unknown」？探测要么重（playwright/node），要么 403/WAF 不可区分或反噬。

已作为实现决定、不再问：overlay 路径 `/config/credentials.json`；youtube/xhs 不走 overlay；doctor 只写 status、source 只写 NOTICE；`--mcpo-server` 默认 `reach`；迁移和部署由我在 dockerno1 执行（不打印任何密钥值）。

## 12. 已知风险

- 微博 genvisitor2 上游 2026 年改过参数；当前可用，但可能再次变。加 TTL/退避只能降低影响，不能消除。
- 雪球没有 refresh，登录 cookie 通常 ~15 天；本设计只能做到「过期当天知道」，不能做到「永不过期」。
- 数据中心 IP + 浏览器 IP 不一致，linux.do 的 `cf_clearance`、小红书单会话、知乎风控都可能随时失效；这是基础设施限制，不是代码能修的。
- 小宇宙 refresh token 轮换后，config.json 里的旧值就是死的；回滚到旧版本前要接受这一点。
- 体检请求本身仍是自动化流量；已经压到每天 ≤3 次、串行、抖动，但不能保证 100% 不被风控。


## 13. 实施结果（2026-12-04）

- P0/P1 已实现：overlay + watcher、`credential set/list/remove`、`doctor`、probes、`list_sources.auth`、微博/雪球 NOTICE 修正。
- 小宇宙 spike **失败**：真实 `app_auth_tokens.refresh` 返回 401 openresty，现有 refresh token 已经是死的。按计划把 P2 轮换持久化代码跳过；小宇宙当前是人工层，需短信重登。
- 部署：0.8.0 → 0.8.2 已发布；`/config/credentials.json`（8 个 key，0600）已建；venv 切到 0.8.2 并重启 mcpo；host cron 04:40 已装。首次 doctor：weibo ok、xhs ok、雪球 expired(400016)、YouTube expired(2026-11-13)、小宇宙 unknown(需重登)。
