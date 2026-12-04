# reach-mcp 凭据生命周期（2026-12）

设计：`docs/superpowers/specs/2026-12-03-credential-lifecycle-design.md`
计划：`docs/superpowers/plans/2026-12-03-credential-lifecycle.md`

## 现场结论（2026-12-03/04）

- **微博**：`genvisitor2` 实测 200，完整搜索 `ok:1`、1000+ 条。OWUI 里的“genvisitor2 失效”是 reach 在空结果时误挂 NOTICE + summary 截断 60 字导致的；日志里只有 12-02 04:43 一次瞬时失败。已改成空结果不报、真 mint 失败才报。
- **雪球**：`/stock/search.json` 返回 `400016`（请刷新页面或重新登录），`xq_a_token` 确实失效；公开 suggest 仍可用但只出股票代码。雪球没有可用的 refresh 端点，只能重登。
- **知乎**：`search_v3` 200、67KB，cookie 当前有效；**故意不做每日探测**——带死 cookie 打 `search_v3` 会 WAF 反噬，连热榜一起 401。
- **小宇宙**：2026-12-04 spike 用真实 refresh token 调 `app_auth_tokens.refresh`，返回 **401 openresty**，没有轮换出新 token。说明现有 refresh token 已经是死的（不是“能刷新但没持久化”）；需要按 CREDENTIALS.md 第 11 条短信重登。P2 的轮换持久化代码按计划跳过。
- **X / linux.do / Truth / YouTube / XHS**：不主动探测（太重、403 不可区分或绑 IP/UA），状态 `unknown`；真实失败靠 source NOTICE。

## 实现

- `src/reach_mcp/credentials.py`：`CredentialSpec` / `REGISTRY`、overlay 加载与应用、5s mtime watcher、status 读写、`credential_fingerprint`、`persist`/`drop_overlay_key`。
- `src/reach_mcp/credential_probes.py`：`ProbeResult` + weibo/xueqiu/youtube/xiaohongshu/xiaoyuzhou 只读探测。
- `src/reach_mcp/doctor.py`：`doctor` CLI；`--mcpo-config/--mcpo-server/--only/--force/--no-probe/--quiet`；exit 2 = 有 expired/blocked。
- `src/reach_mcp/credential_cli.py`：`credential set/list/remove`；set 从 stdin 读，写 overlay 0600，成功后 status 置 unknown。
- `__main__.py`：启动时 `install_overlay(watch=True)`；`doctor` / `credential` 子命令分发。
- `tools.py`：`list_sources` 增加 `auth` 字段；`_LIST_DESC` 同步。
- `weibo.py`：45 min TTL、418/429 冷却 30 min、空结果不再误报、两次拒绝返回 NOTICE 不 raise。
- `xueqiu.py`：`XueqiuAuthError(400016)` / `XueqiuBlockedError(403/418/429)` / `XueqiuError`；fetch 按错误类型写 NOTICE，仍回退 suggest。
- overlay 路径 `/config/credentials.json`，status `/config/credential-status.json`，均 0600；`config.json` 里的旧值保留为 fallback，overlay 优先。
- `YTDLP_COOKIES`（路径）和 `XHS_MCP_URL`（URL）不是 overlay 密钥，不能用 `credential set`。

## 运维

```bash
docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XUEQIU_COOKIE < cookie.txt
docker exec mcpo /config/reach-venv/bin/reach-mcp credential list
docker exec mcpo /config/reach-venv/bin/reach-mcp doctor --mcpo-config /config/config.json
```

- host cron：`40 4 * * *` 跑 `/home/eli/scripts/reach-credential-check.sh`（bash，`sleep $((RANDOM % 1800))`，flock），日志 `/home/eli/logs/reach-credentials.log`。
- 状态：`ok|expired|blocked|missing|unknown`；`expired/blocked` 后 7 天不重复探测同一值；换值（fingerprint 变）立刻重测；status 超过 10 天显示 unknown。
- 纪律：每天每凭据最多 1 次探测、串行、不重试 4xx；不自动登录、不过验证码、不换 UA/IP/指纹。

## 首次生产 doctor（2026-12-04 12:32 +08）

- `weibo ok`（genvisitor2 200）；但容器代理偶发 `SSL: UNEXPECTED_EOF_WHILE_READING`，0.8.2 加了一次 1s 重试（仅网络类错误，不重试 4xx）。
- `xueqiu expired 400016`（预期；待人工重登）。
- `youtube expired 2026-11-13`（cookies.txt 的过期列已经过期；需重导或换住宅代理）。
- `xiaohongshu error: cannot parse check_login_status` → 0.8.1 修复：companion v2 返回的是纯文本 `✅ 已登录`，不是 JSON。
- `xiaoyuzhou unknown`（tokens present; refresh 未探测）。
- `zhihu/linuxdo/x/truthsocial unknown`（人工层，不探测）。

## 2026-12-04 雪球二次续期（重要教训）

- 用户 14:51 改了 `config.json` 的 `XUEQIU_COOKIE`，但 `/config/credentials.json` 里的旧值（12:45，428 字符）仍然优先，线上一直用旧 cookie → 400016。
- 新 cookie（990 字符，含 `cookiesu`/`device_id`/`xq_id_token`/`is_overseas`/`acw_tc`）本身有效：宿主机直连 200；容器直连（`NO_PROXY=xueqiu.com`）200。
- 容器走 HTTP 代理时 xueqiu 报 `SSL: UNEXPECTED_EOF` / connection reset；已把 `xueqiu.com,.xueqiu.com` 加进 reach env 的 `NO_PROXY`/`no_proxy`，重启后 doctor `xueqiu ok 200`，真实 search 返回 `xueqiu:1`（贵州茅台）。
- **教训**：改了 `config.json` 不会覆盖 overlay；要么用 `credential set`，要么把值同步到 overlay。overlay 优先是设计，不是 bug。
- 可选改进（未做）：`doctor` 比较 config 与 overlay 的同名 key，值不同时打一条 “config drift; overlay wins” 警告。

## 小宇宙 spike 记录

- 先拿无效 token 打端点：`status=401 body=<html>401 Authorization Required</html>`，确认端点是活的、路径没写错。
- 真实 token：同样 401，stdout 0 字节；没有轮换。config.json 未改，运行中的 mcpo 未重启。
- 结论：当前 refresh token 已失效，需短信重登；重登后先观察一次 refresh，不要把“presence=ok”当健康。
- 重登流程见 `docs/CREDENTIALS.md` 第 11 条；拿到 `x-jike-access-token` / `x-jike-refresh-token` 后分别 `credential set`。
- 待办：重登后如果确认 refresh 可用，再补“轮换后持久化 refresh token”的 P2 代码（当前 source 只把新 access token 写内存）。

## 部署记录（2026-12-04）

- 发布：0.8.0（首版）→ 0.8.1（xhs 纯文本登录状态）→ 0.8.2（微博 genvisitor2 一次瞬时重试）。线上 `/config/reach-venv` 指向 0.8.2 manual venv；`reach_mcp.__version__` 与 dist 都是 0.8.2。
- overlay：`/mnt/docker/mcpserver/credentials.json`，8 个 key，0600，owner eli。
- cron：`40 4 * * * /home/eli/scripts/reach-credential-check.sh >> /home/eli/logs/reach-credentials.log 2>&1`；脚本 `sleep $((RANDOM % 1800))` + flock。
- 线上验证：
  - `POST /reach/list_sources`（mcpo OpenAPI）返回 `auth`；weibo ok、xhs ok、xueqiu expired、youtube expired、zhihu/xiaoyuzhou unknown。
  - 真实 `search(sources=["weibo","xueqiu"])`：weibo:5；xueqiu NOTICE 是 “search failed (URLError/SSL...)”，不是假的 “0 results”；xueqiu 近期被 WAF 567/SSL EOF 打断，先别连续打。
  - `credential set TRUTHSOCIAL_TOKEN` 写入/恢复成功，status 变 unknown，无需重启。
- 坑：`uv` 的 index 缓存会让 `update-reach-venv.sh` 在 PyPI 已发版时仍报 “no version”；已给 repo/host 脚本加 `--no-cache`。本次 0.8.2 因 PyPI JSON 边缘缓存仍报 0.8.1 current，最终手工建 venv + 切 symlink；下次更新观察 `--no-cache` 是否足够。
- 待人工：雪球重登、YouTube 重导 cookies（或住宅代理）、小宇宙短信重登。知乎当前 cookie 有效但按设计不探测。

## 手动探测（2026-12-04 15:2x，每源 1 次，网络错误才重试）

- **X**: 3 条。bird 后端走 `AUTH_TOKEN`/`CT0`，说明 cookie 仍有效；来源 summary `x:3`，无 NOTICE。
- **linux.do**: 0 条，playwright 拿到的是 CF challenge HTML（`Expecting value: line 1 column 1`），NOTICE 提示 cookie/Cloudflare；按“登录失效不重试”停手。换 cookie 也可能因 IP/UA 绑定立刻再失效。
- **Truth Social**: 0 条；直接 `verify_credentials` 和 `api/v2/search` 都是 Cloudflare `Just a moment...` 403。token 可能仍有效，是 CF 挡了容器出口；换 token 不一定解决。
- **小宇宙**: 0 条；日志 `search 401` + `app_auth_tokens.refresh 401`，access/refresh 都死了，需短信重登。
- **知乎**: 按设计不探测（死 cookie 会 WAF 反噬热榜）；12-03 实测 200 仍是最新证据。
- 结论：要换的是 YouTube 文件、小宇宙 token；linux.do/Truth 是 CF/基础设施，X 不用换。

## 小宇宙登录（2026-12-04 再次确认）

- `podcaster-api.xiaoyuzhoufm.com/v1/auth/send-code` 现在返回 **404**；2026-10-12 起官方登录改成 web/app + 人机验证，旧短信直连接口已停。
- 手机号记录：dockerno1 `/home/eli/.bash_history` 里唯一一条小宇宙 send-code 是 `+852 59289315`（未写入仓库）。
- 正确路径：浏览器登录 `podcaster.xiaoyuzhoufm.com`（或 App）→ 完成短信 + 人机验证 → DevTools 从登录响应头取 `x-jike-access-token` / `x-jike-refresh-token` → `credential set` 两条。
- 不要为了拿 token 去绕过 CAPTCHA；也不要再对旧 send-code 端点重试。

## 创作者后台 token ≠ App token（2026-12-04）

- 用户从 `podcaster.xiaoyuzhoufm.com` 扫码登录，拿到 cookie 里的 `x-jike-access-token`（667 字符）/ `x-jike-refresh-token`（435 字符）。
- 该 token 对 creator API 有效：`podcaster-api.xiaoyuzhoufm.com/v1/profile/get` → 200。
- 对 reach 用的 App API 无效：`api.xiaoyuzhoufm.com/v1/search/create` → **400 `无效参数`**；带 `Cookie` + `x-jike-allow-app-token-in-cookie` + `x-jike-device-id` 也一样。
- 结论：creator 会话 token 不能用于 reach 的 xiaoyuzhou 源；**未写入 overlay**。要是真需要播客源，只能走 App token（App 抓包/模拟器，成本高），否则跳过；它是 opt-in，不影响默认搜索。

## Podcast keyless 源（2026-12-04）

- 新增 `src/reach_mcp/sources/podcast.py`：iTunes Search API + 公开 RSS + 现有 Whisper 转写，完全无登录。
- 实测 `fetch("商业", 30, 5)` → 5 条，含 `audio_url`、`duration_min`、日期；ximalaya/wavpub feed 正常，`feed.xyzfm.space` 有的返回 HTML 会被跳过。
- `CATEGORIES["podcast"] = ["podcast"]`；`xiaoyuzhou` 移入 `LEGACY_SOURCES`，只能显式 `sources=["xiaoyuzhou"]` 请求；`DEFAULT_EXCLUDED = ("podcast","xiaoyuzhou")`。
- 源总数 33→34；README/AGENTS/CREDENTIALS 已同步。
- 版本 0.9.0；待发布/部署后做一次线上 `search(category=["podcast"])` 验证。

## Podcast 0.9.0 发布/部署（2026-12-04）

- PyPI 0.9.0；updater 首次仍报 `no version of reach-mcp[tiktok]==0.9.0`（simple index 已更新但 uv 解析边缘未刷新）；随后手动 `uv pip install --no-cache --refresh -c /config/uv-constraints.txt reach-mcp[tiktok]==0.9.0` 成功，venv `reach-venv-0.9.0-manual-20261204083230`，symlink 已切；`reach-venv.prev` 指向 0.8.2。
- 重启 mcpo 后 `list_sources` 34 个源，`podcast` available=true、needs_auth=false。
- 线上实测 `search(query="商业", category=["podcast"], synthesize=false, limit=3)` → HTTP 200，`podcast:13`，items 含 `audio_url`/`duration_min`，无 xiaoyuzhou 噪声。
- `xiaoyuzhou` 仍 available=true（overlay 里旧 token），但不在 podcast category，只能显式请求；后续可清理旧 token 或等 App token。

## YouTube 误报修复（0.9.1，2026-12-04）

- 用户换了 `/config/youtube_cookies.txt`（2362 bytes，2026-12-04 07:33 UTC），实测 `search(sources=["youtube"], query="OpenAI")` → `youtube:20`，cookie 登录态可用。
- 旧 `probe_youtube` 取所有 cookie 的 **min expiry**；`YSC` 只到 2026-12-05，导致 doctor 误报“expires soon/expired”。改为：优先看 auth cookie（`LOGIN_INFO`/`SID`/`SAPISID` 等）的 **max expiry**，detail 里附最短 cookie 日期。
- 换文件后 doctor 仍显示旧 `expired`，因为 `probe_gate` 指纹只含 `YTDLP_COOKIES` 路径、`next_probe_after` 7 天内跳过。新增 `CredentialSpec.probe_always`，YouTube 设为 True：每次 doctor 都重读文件（本地解析，无网络）。
- 文件权限从 664 改为 600；docs §9.5 补充验证顺序和 `--force`。
- `fetch_content` 单个视频返回 500 "no content" 是既有行为（无字幕/IP 限制），不是 cookie 过期。

## 0.9.1 部署与 updater 重试（2026-12-04）

- YouTube probe 改为 auth-cookie max expiry + `probe_always`；0.9.1 已发布并部署（`reach-venv-0.9.1-manual-20261204105526`），`doctor --only youtube` → `ok login expires 2027-12-31 (shortest cookie 2026-12-05)`；线上 `search(sources=["youtube"])` → `youtube:20`。
- `/config/update-reach-venv.sh` 增加 4 次 × 20s 安装重试；之前每次新版本都会被 uv 的 stale index 卡住、需手工建 venv。host 脚本已同步，sha256 `f14b6f56…`。
- YouTube 单视频 `fetch_content` 仍可能 500 "no content"（无字幕/数据中心 IP），不是 cookie 问题。

## 2026-12-04 19:04 手动复测（每源 1 次）

- **知乎**：`zhihu:13`，status ok，cookie 有效；`doctor` 仍显示 unknown 是因为设计上不探测（WAF 反噬），不代表失效。无需换。
- **linux.do**：0 条；NOTICE "cookie may be stale or Cloudflare blocked the render"；日志 `Expecting value: line 1 column 1` = CF challenge HTML。一次即停；换 cookie 也可能因 CF clearance/IP 绑定继续 403。
- **Truth Social**：0 条；直接 `/api/v2/search` 返回 **403 `Just a moment...`**（Cloudflare）。token 未能证明失效，是出口被 CF 挡；需要美国住宅出口，换 token 不一定解决。
- 结论：这三个里只有知乎健康；另两个是基础设施限制，不在代码层修。

## linux.do 新 cookie 复测（2026-12-04 21:39）

- 用户提供新 `LINUXDO_COOKIE`（len=1915），`credential set` 成功，watcher 已应用。
- `search(sources=["linuxdo"])` 仍 0；日志 `Expecting value: line 1 column 1`，Playwright 拿到的仍是 Cloudflare challenge HTML。
- 结论：不是 cookie 没写进去；`cf_clearance` 绑 IP+UA，源里 UA 是 Chrome 126、容器出口是 PassWall 1090（约 145.241.242.232），与用户浏览器生成 cookie 时的 UA/出口很可能不一致。需要用户提供生成 cookie 的浏览器 UA + `api.ipify.org` 出口，才能判断是改 UA 还是改路由。
- 未再重试；NO_PROXY 实验已回滚。

## linux.do 打通（2026-12-04 22:0x，0.9.2）

- 用户指出 gacc 已有 `bin/socks-relay.py`：本地无认证 SOCKS5 → 上游带认证 SOCKS5（Firefox/Playwright 都不支持 SOCKS5 认证）。
- 复用该脚本（vendored `sources/_socks_relay.py`）：`LINUXDO_PROXY_UPSTREAM=192.168.254.253:18886`，出口 **129.146.247.77**，与浏览器 cookie IP 一致；`LINUXDO_PROXY_USER/PASS` 在 config.json（600）。
- 源改用 Playwright **Firefox** + `LINUXDO_USER_AGENT=...Firefox/161.0` + `LINUXDO_COOKIE`；线上实测 `linuxdo:20`，status ok。
- 路由器未改：之前加的 PassWall 1092/1093 已删除，1090 random 原样。config 备份 `config.json.bak-linuxdo-firefox-20261204-220128`。
- Firefox 安装加入 `update-reach-venv.sh` / `entrypoint.sh`；updater 的 `install-deps firefox` 补了 `PLAYWRIGHT_NODEJS_PATH=/usr/bin/node`（否则 bundled node 缺 libatomic）。
- Truth Social 仍是 Cloudflare 403；需要它自己域名的 cf_clearance 或浏览器路径，未在本轮解决。

## 回滚

- 停 cron；旧版本忽略 `credentials.json`，不会启动失败。
- 非轮换 group：删除 overlay 会回退到 config.json 的旧值。
- 小宇宙：refresh token 已死，回滚到旧版本也需要重登；不要把旧 config 当可用备份。
