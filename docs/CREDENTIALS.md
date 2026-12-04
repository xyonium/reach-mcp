# reach-mcp 配置获取指南

按顺序从前往后逐个获取。每条都给出**准确入口 URL + 步骤**。所有值都是可选的——什么都不配,服务器也能跑,只是退化成"纯免费源"模式。

## 先看：凭据放在哪

| 类型 | 放哪 | 怎么改 |
|---|---|---|
| 登录态 cookie/token（雪球、知乎、linux.do、X、Truth、小宇宙） | `/config/credentials.json`（0600，权威 overlay） | `docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set NAME`（stdin）；**5 秒生效，不重启** |
| 静态配置 / API key（OpenAI、Searxng、Jina、Apify 等） | mcpo `config.json` 的 `reach.env`，或 `.env` | 改完重启 mcpo |
| YouTube cookies | `/config/youtube_cookies.txt`（`YTDLP_COOKIES` 指向它） | 换文件；`doctor --only youtube` 验证 |
| 小红书登录 | `xiaohongshu-mcp` companion 的 volume | 扫码；不要在其他网页端登同一账号 |

> ⚠️ **overlay 优先于 `config.json`**：只改 `config.json` 里的 `XUEQIU_COOKIE` 不会生效；要么用 `credential set`，要么把值同步进 overlay。完整键名见 [README 配置参考](../README.md#configuration)。

### 快速导航

| 我要… | 看哪节 |
|---|---|
| 换雪球 cookie | 第 12 节 + 本文「凭据生命周期与续期」 |
| 生成 YouTube `cookies.txt` | 第 9.5 节 |
| 小宇宙短信重登 | 第 11 节 |
| 换 X / Truth | 第 8 / 9 节 |
| 换 linux.do | 第 13 节 |
| 换知乎 | 第 14 节 |
| 播客搜索（无登录） | 第 15 节 |
| 凭据体检/状态/续期 | 本文「凭据生命周期与续期」 |

---

## 凭据生命周期与续期（先看这里）

凭据现在分三层维护，**不要再把新 cookie 只写进 `config.json` 然后重启 mcpo**。

### 三个概念

| 文件 | 作用 | 权限 |
|---|---|---|
| `/config/credentials.json` | 登录态密钥的**权威 overlay**；改完 5 秒内生效，无需重启 | 0600 |
| `/config/credential-status.json` | 最近一次体检结果（`doctor` 写；`list_sources.auth` 读） | 0600 |
| `/config/config.json` | 启动 env 的 fallback；overlay 优先 | 0600 |

`YTDLP_COOKIES`（文件路径）和 `XHS_MCP_URL`（URL）**不是** overlay 密钥，不能 `credential set`；YouTube 换 `cookies.txt`、小红书走 companion 扫码。

### 三层

| 层级 | 谁 | 怎么续 |
|---|---|---|
| A 真刷新 | 小宇宙 | `app_auth_tokens.refresh`（会轮换 refresh token；当前生产 token 已 401，需短信重登一次） |
| B 可重铸 | 微博 visitor、雪球 guest（实验） | 失败时重铸；微博 45 min TTL + 418/429 冷却 30 min |
| C 人工 | 雪球登录 cookie、知乎、linux.do、X、YouTube、小红书、Truth | 重新登录/扫码/导出后 `credential set`；**不要自动登录** |

### 常用命令

```bash
# 看状态（不发请求）
docker exec mcpo /config/reach-venv/bin/reach-mcp credential list

# 写一个 cookie/token（stdin，避免 shell history；5 秒生效，不重启）
docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XUEQIU_COOKIE < /path/to/cookie.txt

# 每日体检（host cron 也会跑；失败 exit 2）
docker exec mcpo /config/reach-venv/bin/reach-mcp doctor --mcpo-config /config/config.json

# 只测一个分组
docker exec mcpo /config/reach-venv/bin/reach-mcp doctor --mcpo-config /config/config.json --only xueqiu
```

`list_sources` 的 `auth` 字段：`ok` / `expired`（要重登）/ `blocked`（WAF/限流）/ `missing`（没配）/ `unknown`（人工层，不探测）；超过 10 天未体检也显示 `unknown`。

### 反机器人纪律（重要）

- 体检每天最多 1 次，04:40 起 0–30 min 随机抖动，串行，单凭据单请求，不重试 4xx。
- `expired`/`blocked` 后 7 天内不再探测同一值；换了值（fingerprint 变）才立刻重测。
- **不自动登录、不过验证码、不换 UA/IP/指纹**。定时登录比 cookie 过期更容易被封。
- 知乎故意不探测：带死 cookie 打 `search_v3` 会 WAF 反噬，连热榜一起 401。

### 各站续期要点

- **雪球**：`400016` = 登录 cookie 失效，没有 refresh 端点。浏览器重登 → 导出 `xueqiu.com` 的 Cookie header → `credential set XUEQIU_COOKIE`。公开 suggest 只能出股票代码。
  - **`xueqiu.com` 必须在 `NO_PROXY`/`no_proxy` 里**：走容器 HTTP 代理会 `SSL: UNEXPECTED_EOF` / connection reset，看起来像 cookie 坏了；直连（宿主机或 NO_PROXY）同一个 cookie 返回 200。
- **知乎**：`z_c0` 通常 7–14 天；重登后复制完整 Cookie header。搜索失败会自动降级热榜，NOTICE 会写清楚。
- **X**：`auth_token` + `ct0` 必须来自同一次会话；退出全部设备/改密会一起失效。重登后一起换。
- **linux.do**：`cf_clearance` 约 30 分钟且绑 IP/UA；容器 IP 和浏览器不一致时随时失效，属基础设施限制。
- **YouTube**：导出 `cookies.txt` 后关掉那个浏览器 profile；继续用同一浏览器会 1–2 小时就轮换失效。
- **小红书**：companion 单网页会话；扫码后不要在别的网页端登同一账号，否则会把 MCP 踢下线。
- **小宇宙**：2026-12-04 实测现有 refresh token 已 401（不是“能刷新但没持久化”）。需要按第 11 条重新短信登录；登录后 `credential set XIAOYUZHOU_ACCESS_TOKEN` 和 `XIAOYUZHOU_REFRESH_TOKEN` 各写一次。刷新会轮换 refresh token，当前代码还没持久化轮换值，重登后先观察，别频繁刷新。

---

## 第 0 级 · 核心(强烈建议先配)

### 1. OpenAI 兼容网关(`OPENAI_BASE_URL` + `OPENAI_API_KEY`)

这是唯一影响**主体验**的键:没有它,搜索仍返回原始结果,但**没有 LLM 重排和简报**。

- 需要一个 OpenAI 兼容的 chat completions 网关(任何提供商:OpenAI、本地 vLLM/Ollama、各家转发网关均可)
- `OPENAI_BASE_URL` 是网关 base URL,**不要带** `/v1/responses`(reach-mcp 会自动拼 `/chat/completions`)
- `OPENAI_API_KEY` 是密钥
- 默认模型 `REACH_MCP_RERANK_MODEL` / `REACH_MCP_BRIEF_MODEL` 是 `gemini-flash-lite`——如果你没有 Gemini 网关,记得改成你的提供商支持的模型名

### 2. Searxng(`SEARXNG_URL`)

`web` 源的必需后端(默认 `http://searxng:8080`)。不是 API 键,是一个要跑起来的服务。

- 最省事:`docker compose` 加一个 `searxng/searxng:latest` 服务(参考 [docker-compose.yml](../docker-compose.yml) 底部)
- 或 [searxng 官方文档](https://docs.searxng.org/) 直接部署

---

## 第 1 级 · 免费月度配额(注册即得,每月重置,推荐配)

### 3. Jina(`JINA_API_KEY`)

免费主后端(LinkedIn 搜索 + `read_url` 工具)。

1. 打开 [jina.ai](https://jina.ai/) 注册
2. 登录后进 [API Keys 页](https://jina.ai/keys/)(Reader API key)
3. 复制 `jina_...` 密钥 → 设 `JINA_API_KEY`

免费 key 是**月度配额**(无 key 时 20 RPM,免费 key 500 RPM,付费 5000 RPM),**不是一次性额度**。`s.jina.ai`(搜索)必须有 key;`r.jina.ai`(读网页)无 key 也能用但限速更低。

### 4. Brave(`BRAVE_API_KEY`) —— `web` 源加速

[brave.com/search/api](https://brave.com/search/api/) 注册,控制台生成 `BSA_...` key。**$5 免费额度/月(每月重置)**,配合 Searxng 并行检索、去重合并。注册即得,无需绑卡。

### 5. Apify(`APIFY_API_TOKEN`) —— threads + tiktok/instagram/pinterest

[apify.com](https://apify.com) 免费计划(**$5 额度/月,月度重置**,够跑数百次搜索)。一个 token 点亮 4 个源:

- `threads` — 唯一可用的免费服务端路径(Meta 官方 API 要应用审核)
- `tiktok` / `instagram` / `pinterest` — 首选后端

1. 注册 → Settings → **Integrations**
2. 复制 `apify_api_...` token → 设 `APIFY_API_TOKEN`

### 6. GitHub(`GITHUB_BASE_URL` / `GH_TOKEN`)

优先级:`GITHUB_BASE_URL`(proxy) → `GH_TOKEN`(直连) → 匿名直连。

- 有自建 GitHub API proxy(如 firecrawl 栈的 `research-proxy`,自带 token 池轮询)时设 `GITHUB_BASE_URL=http://<proxy-host>`;reach-mcp 不带 token,rotate 在服务端做。proxy 挂了自动回落直连(有 `GH_TOKEN` 用 token,否则匿名),search 报告里会标 fallback。
- 否则 [github.com/settings/tokens](https://github.com/settings/tokens) → 创建 **fine-grained token**,只给 `Public Repositories (read-only)` → 设 `GH_TOKEN`。

都不配也能搜,但未认证限速 60 req/hr vs 5000 req/hr。

### 7. Bluesky(`BSKY_HANDLE` + `BSKY_APP_PASSWORD`)

[bsky.app](https://bsky.app) → Settings → **App Passwords** → 新建。app password 是 `xxxx-xxxx-xxxx-xxxx` 格式。不配用公开 API 也能搜,配额更低。

---

## 第 2 级 · 登录态类(从浏览器抓,有风控风险,谨慎)

### 8. X / Twitter(`AUTH_TOKEN` + `CT0`)

1. 登录 x.com → DevTools(F12)→ Application → Cookies → `x.com`
2. 复制 `auth_token` 和 `ct0` 的值
3. 写入 overlay（两条命令，stdin；5 秒生效）：

   ```bash
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set AUTH_TOKEN < auth_token.txt
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set CT0 < ct0.txt
   ```

> ⚠️ 建议用**专用小号**;API 式使用可能触发平台反机器人检测。

### 9. Truth Social(`TRUTHSOCIAL_TOKEN`)

用 Mastodon 兼容 API(bearer token,免费)。

1. 浏览器登录 truthsocial.com
2. DevTools(F12)→ Network 面板 → 找一个发往 `truthsocial.com` 的 API 请求
3. 复制请求头里 `Authorization: Bearer ...` 的值(只要 token 部分)
4. 写入 overlay：

   ```bash
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set TRUTHSOCIAL_TOKEN < truth_token.txt
   ```

### 9.5. YouTube(`YTDLP_COOKIES`)—— `cookies.txt` 怎么产生

reach 的 youtube 源用 yt-dlp 搜 + 抓字幕。**从服务器（数据中心 IP）直连通常会被 YouTube bot-wall**（"Sign in to confirm you're not a bot"）——不是代码问题，是 YouTube 对数据中心 IP 的限制。

**方案 A（推荐）：住宅 IP 出口**

如果你有住宅 IP 的代理/中继，设 `YTDLP_PROXY`：

```
YTDLP_PROXY=socks5://<住宅代理>:<port>    # 或 http://...
```

普通数据中心代理没用，必须是**住宅/非数据中心 IP** 出口。

**方案 B：浏览器 cookies**

`--cookies` 只认 **Netscape cookies.txt**，不是 JSON，也不是 `name=value; ...` header 字符串。

| `YTDLP_COOKIES` 值 | 用途 | 要求 |
|---|---|---|
| **文件路径** | `--cookies <path>` | Netscape 格式的 cookies.txt |
| **浏览器名**（chrome/firefox） | `--cookies-from-browser` | 容器里要有该浏览器 profile（一般没有，不可行） |

**生成步骤（关键：用一次就关掉的隔离 profile）**

1. 开一个**隐私窗口/无痕窗口**（或专用浏览器 profile，之后不再使用）。
2. 在里面登录 youtube.com（普通账号即可）。
3. 打开 `https://www.youtube.com/robots.txt`（确保 cookie 已落到 youtube.com 域）。
4. 用插件导出 cookies.txt，格式选 **Netscape / tab-separated**：
   - Chrome: *Get cookies.txt LOCALLY*
   - Firefox: *cookies.txt*
   - Cookie-Editor 要选 "Netscape / cURL"，选 "Header string" 不行
5. **关掉这个隐私窗口，之后不要再打开**。YouTube 会在活跃标签页里轮换 cookie；继续用同一会话，导出的文件 1–2 小时就失效。
6. 放进容器（生产已经设 `YTDLP_COOKIES=/config/youtube_cookies.txt`，只需换文件）：

   ```bash
   docker cp youtube_cookies.txt mcpo:/config/youtube_cookies.txt
   ```

   或直接写宿主 bind mount：`/mnt/docker/mcpserver/youtube_cookies.txt`。

7. 验证过期列（不跑网络）：

   ```bash
   docker exec mcpo chmod 600 /config/youtube_cookies.txt
   docker exec mcpo /config/reach-venv/bin/reach-mcp doctor --mcpo-config /config/config.json --only youtube
   ```

   `doctor` 现在看**登录态 cookie**（`LOGIN_INFO`/`SID`/`SAPISID` 等）的到期，不再被 `YSC` 这种短命 cookie 误判成明天过期；如果 detail 里出现 "shortest cookie"，那是 `YSC` 的正常短周期，登录仍然有效。0.9.1 起换文件后会自动重读；旧版若仍显示 `expired`，加 `--force`。

   > 验证顺序：先 `doctor --only youtube` 看 `ok`，再跑一次真实搜索。搜索能出结果说明 cookie 登录态可用；`fetch_content` 仍可能返回 "no content"（该视频无字幕，或数据中心 IP 拿不到可播放格式），这属于已知基础设施限制，不是 cookie 过期。

   期望 `youtube ok cookies.txt expires YYYY-MM-DD`；`expired` 就是文件里的过期时间已经过了。

> ⚠️ `YTDLP_COOKIES` 是**路径**，不是 cookie 内容；不要用 `credential set` 写它。cookies 会过期，失效后重新导出。

---

## 第 3 级 · 中文源

### 10. 小红书(`XHS_MCP_URL`)—— 需要 companion 服务,不是 key

用社区背书的 [xiaohongshu-mcp](https://github.com/xpzouying/xiaohongshu-mcp) Go 服务器(15K+ star)做后端。`XHS_MCP_URL` 指向它,默认 `http://localhost:18060/mcp`。

**部署(compose 参考 [`docker-compose.yml`](../docker-compose.yml) 底部):**
```yaml
xiaohongshu-mcp:
  image: xpzouying/xiaohongshu-mcp:latest
  ports: ["18060:18060"]
  restart: unless-stopped
  init: true
  tty: true
  volumes:
    - ./data:/app/data        # 必须:cookies + 运行数据持久化
    - ./images:/app/images    # 仅发笔记需要
  environment:
    - COOKIES_PATH=/app/data/cookies.json
    - HOME=/app/data/home
    - XDG_CONFIG_HOME=/app/data/config
```

**扫码登录(一次性,用 MCP Inspector):**
```bash
npx @modelcontextprotocol/inspector
# connect 到 http://localhost:18060/mcp
# 调 `get_login_qrcode` 工具 → 出二维码 → 小红书 App 扫码(旧版叫 `login`,v2.0.0 改名)
# 调 `check_login_status` 确认(旧版叫 `check_login`;必要时再扫一次)
```
注意:先打开 App 再扫(二维码会过期);登录后别在网页端再登同账号(单点登录会踢出 MCP)。

> ⚠️ **境外手机号注册的账号会分流到 rednote(国际版小红书)**,在国版小红书 App 里扫码会一直显示"未登录"或跳到 rednote。确认你用国版 app + 国版账号扫码。

**cookies 存在 `./data` volume**——没挂 volume 则容器重建后登录态丢失,需重新扫码。无需 proxy(国内直连即可);如需要可设 `XHS_PROXY`。

### 11. 小宇宙（legacy，需要 App token）+ Whisper(`XIAOYUZHOU_ACCESS_TOKEN` + `WHISPER_BASE_URL`)

小宇宙(xiaoyuzhou)播客搜索 + 转写。

> 📌 reach 的 `podcast` category 已改用无登录的 **第 15 节 Podcast** 源；小宇宙保留为显式 `sources=["xiaoyuzhou"]` 的 legacy 选项。
>
> ⚠️ **创作者后台 token ≠ App token**：`podcaster.xiaoyuzhoufm.com` 是创作者后台，扫码登录拿到的是 creator 会话 token（对 `podcaster-api` 有效，实测 `/v1/profile/get` 200）；但 reach 的 xiaoyuzhou 源走 App API，实测 `api.xiaoyuzhoufm.com/v1/search/create` 返回 `400 无效参数`，**用不了**。reach 需要的是 App token；拿不到就跳过这个源（它是 opt-in，不影响默认搜索）。

**2026-10 起旧短信直连接口已暂停**：`podcaster-api.xiaoyuzhoufm.com/v1/auth/send-code` 现在返回 404；官方登录改成 web/app + 人机验证。不要再按旧 curl 发码。

**获取 token（官方登录 + DevTools）：**

1. 浏览器打开 [podcaster.xiaoyuzhoufm.com](https://podcaster.xiaoyuzhoufm.com)（或小宇宙 App），用手机号 + 短信验证码登录，完成人机验证。
2. DevTools(F12) → Network，过滤 `auth` / `login`；登录成功后找返回 `x-jike-access-token` / `x-jike-refresh-token` 的**响应头**，两个都复制。
   - 也可以点任意站内 API 请求，从 Request Headers 里取 `x-jike-access-token`；refresh token 通常只在登录响应头里。
   - 如果 web 端把 token 放 localStorage：Application → Local Storage → `podcaster.xiaoyuzhoufm.com`，找含 `token` 的键。
3. 写入 overlay：

   ```bash
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XIAOYUZHOU_ACCESS_TOKEN < access.txt
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XIAOYUZHOU_REFRESH_TOKEN < refresh.txt
   ```

4. 验证：`doctor --only xiaoyuzhou` 只查存在性（不会主动 refresh）；真实 search 有结果即可。

> 旧的 `send-code` / `login-with-sms` curl 流程仅作历史参考，2026-10 后不可用；不要尝试绕过人机验证。

没有注册?打开小宇宙 App 用手机号注册一个即可(免费,普通听众账号就行)。

**转写走 OpenAI 兼容 Whisper**(不再用 Groq):
  1. 默认指向 OpenAI 官方 `WHISPER_BASE_URL=https://api.openai.com/v1`(模型 `whisper-large`；也可指向自托管 LocalAI 等 OpenAI 兼容端点)
  2. `WHISPER_API_KEY` 可空(LocalAI 不校验);`WHISPER_MODEL` 默认 `whisper-large`
  3. 换任意 OpenAI 兼容端点即可(如 Groq 的 `api.groq.com/openai/v1`)

### 12. 雪球(`XUEQIU_COOKIE`)—— 需要登录 cookie,不是 key

雪球搜索 API 需要**登录 cookie**(Agent-Reach 明确标注 "需要登录 Cookie")。acw_tc 反 DDoS cookie 不够,还要 `xq_a_token` 等登录 cookie。

**获取 `XUEQIU_COOKIE`(从 Chrome 导出):**
1. 浏览器登录 [xueqiu.com](https://xueqiu.com)
2. DevTools(F12)→ Application → Cookies → `xueqiu.com`
3. 把 **所有 cookie** 导出为 `name=value; name2=value; ...` 字符串(可右键复制,或按 Cookie-Editor 插件的 "Header String" 格式)
4. 写入 overlay：

   ```bash
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set XUEQIU_COOKIE < xueqiu_cookie.txt
   ```

   `xueqiu.com` 必须在 `NO_PROXY`/`no_proxy`（见「凭据生命周期」），否则容器代理会 SSL EOF。

> ⚠️ 用专用账号;雪球对异常 API 调用有风控。**opencli 只是获取 cookie 的方式之一,不是运行时必需**——有 cookie 字符串即可直接用 API。

---

### 13. linux.do(`LINUXDO_COOKIE`)—— Cloudflare + Discourse

linux.do 前面有 Cloudflare；容器里纯 HTTP 带 cookie 也会 403。reach 现在用 **Playwright Firefox + gacc `socks-relay.py`**：Firefox 种 cookie，经本地无认证 SOCKS5 中转到 `LINUXDO_PROXY_UPSTREAM`（带认证的上游），访问 `search.json` / `top.json`。

当前生产配置（`config.json` 的 reach env，600）：

```text
LINUXDO_PROXY_UPSTREAM=192.168.254.253:18886
LINUXDO_PROXY_USER=scprx
LINUXDO_PROXY_PASS=***
LINUXDO_USER_AGENT=Mozilla/5.0 (X11; Linux x86_64; rv:161.0) Gecko/20100101 Firefox/161.0
```

`LINUXDO_PROXY_*` 只影响 linux.do；1090 random 代理不动，也不需要改路由器。上游 18886 的出口必须和 cookie 的 IP 一致（当前 129.146.247.77），UA 必须和导出 cookie 的 Firefox 版本一致。

1. 浏览器登录 [linux.do](https://linux.do)，正常过 CF 盾。
2. DevTools(F12) → Application → Cookies → `linux.do`，导出**所有** cookie 为 `name=value; name2=value; ...`（至少含 `_forum_session`、`cf_clearance`）。
3. 写入 overlay：

   ```bash
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set LINUXDO_COOKIE < linuxdo_cookie.txt
   ```

4. 验证：`doctor` 不探测它（人工层）；跑一次真实 search，NOTICE 说 "cookie may be stale or Cloudflare" 就是失效。

> ⚠️ `cf_clearance` 约 30 分钟且绑 **IP + UA**。reach 侧现在通过 gacc relay 固定到 129.146.247.77，并用 Firefox 161 UA；换浏览器版本（或换出口）后 cookie 会立刻失效，需要重新导出。

### 14. 知乎(`ZHIHU_COOKIE`)—— 可选，解锁真实搜索

没有 cookie 时 reach 只能浏览热榜（按关键词过滤）；有 cookie 才能走 `search_v3` 真实搜索。

1. 浏览器登录 [zhihu.com](https://www.zhihu.com)。
2. DevTools(F12) → Network → 点任意 `zhihu.com` 请求 → 复制请求头里的 **Cookie** 整串（必须含 `z_c0`、`d_c0`）。
3. 写入 overlay：

   ```bash
   docker exec -i mcpo /config/reach-venv/bin/reach-mcp credential set ZHIHU_COOKIE < zhihu_cookie.txt
   ```

4. 验证：`credential list` 会显示 `unknown`（设计上不主动探测，避免死 cookie WAF 反噬热榜）；真实 search 有结果即可。

> ⚠️ `z_c0` 通常 7–14 天；失效后搜索会降级热榜，NOTICE 会写 "ZHIHU_COOKIE rejected"。

---

### 15. Podcast(`podcast`)—— 无登录，iTunes 索引 + RSS

这是 `podcast` category 的默认源，也是小宇宙的 keyless 替代：

- 搜索：Apple Podcasts 索引（`itunes.apple.com/search?media=podcast`），中文 query 用 `country=cn`，英文用 `us`。
- 单集：读播客的公开 RSS，取标题/日期/摘要/音频 enclosure。
- 转写：`audio_url` 交给现有 Whisper 链路；`fetch_content(source="podcast", id_or_url=<audio_url>)`。

不需要任何 key/cookie。限制：

- 覆盖的是 Apple Podcasts 索引，不是小宇宙站内全量；部分播客没有公开 RSS 或 feed 是 HTML，会被跳过。
- 每个 query 会多一次 iTunes 搜索 + 最多 2 个 RSS 拉取（feed 按 10 分钟缓存）；opt-in，不进默认全源 sweep。
- 单集播放量/评论数拿不到，`engagement` 为空。

---

## 第 4 级 · RSS feeds(`RSS_FEEDS`)—— 不是 key,但值得单独推荐

逗号分隔的 feed URL 列表,`rss` 源会按查询在窗口内过滤。**免费、无需注册、立刻可用**——想快速验证 reach-mcp,配一组 RSS 是最低门槛。

### 科技媒体 / 开发社区

```bash
# 全部经 firecrawl 验证可用(返回合法 RSS/Atom)
https://hnrss.org/frontpage,https://lobste.rs/rss,https://techcrunch.com/feed/,\
https://www.theverge.com/rss/index.xml,https://feeds.arstechnica.com/arstechnica/index,\
https://www.wired.com/feed/rss,https://simonwillison.net/atom/everything/,\
https://lwn.net/headlines/rss,https://36kr.com/feed
```

| Feed | 覆盖 | 备注 |
|------|------|------|
| `hnrss.org/frontpage` | Hacker News 首页 | 技术链接信号强 |
| `lobste.rs/rss` | 编程社区精选 | 活跃、质量高 |
| `techcrunch.com/feed/` | 创业/科技新闻 | 约每小时更新 |
| `theverge.com/rss/index.xml` | 消费科技/评测/政策 | Atom,编辑质量高 |
| `feeds.arstechnica.com/arstechnica/index` | 深度科技/安全 | 持续更新 |
| `wired.com/feed/rss` | 科技/科学/文化 | 站点部分文章付费 |
| `simonwillison.net/atom/everything/` | AI/工具深潜博客 | AI 覆盖极佳 |
| `lwn.net/headlines/rss` | Linux 内核/FOSS | 全文付费,标题免费 |
| `36kr.com/feed` | 36氪 中文科技创业 | 中文全文 |

### 财经 / 市场

```bash
https://www.cnbc.com/id/100003114/device/rss/rss.html,\
https://www.cnbc.com/id/10001147/device/rss/rss.html,\
https://feeds.marketwatch.com/marketwatch/topstories/
```

| Feed | 覆盖 | 备注 |
|------|------|------|
| CNBC `id/100003114` | US 头条新闻 | 免费、持续 |
| CNBC `id/10001147` | 商业新闻 | 免费、持续 |
| `feeds.marketwatch.com/marketwatch/topstories/` | 市场/金融头条 | Dow Jones 系,WSJ 免费替代 |

### 政府经济数据 / 政策发布(官方、免费)

```bash
https://www.federalreserve.gov/feeds/press_all.xml,\
https://fredblog.stlouisfed.org/feed,\
https://www.ecb.europa.eu/rss/press.html,\
https://home.treasury.gov/rss.xml
```

| Feed | 覆盖 | 备注 |
|------|------|------|
| `federalreserve.gov/feeds/press_all.xml` | 美联储 FOMC/讲话/法规 | 官方权威,**宏观首选** |
| `fredblog.stlouisfed.org/feed` | 圣路易斯联储 FRED Blog | 经济数据分析+图表,2-3 篇/周 |
| `ecb.europa.eu/rss/press.html` | 欧央行决议/讲话 | 欧元区官方 |
| `home.treasury.gov/rss.xml` | 财政部新闻 | 质量混杂(含 FAQ/项目页) |

> SEC EDGAR 公司公告 feed 也值得单独配(见下文"公司数据")。

### 政治 / 军事新闻

```bash
http://feeds.bbci.co.uk/news/world/rss.xml,\
https://www.aljazeera.com/xml/rss/all.xml,\
https://www.theguardian.com/world/rss,\
https://rss.dw.com/rdf/rss-en-all,\
https://www.defensenews.com/arc/outboundfeeds/rss/?outputType=xml
```

| Feed | 覆盖 | 备注 |
|------|------|------|
| BBC `news/world/rss.xml` | 全球新闻 | 权威、持续 |
| `aljazeera.com/xml/rss/all.xml` | 世界/中东/政治 | 区域深度 |
| `theguardian.com/world/rss` | 全球新闻 | 持续 |
| `rss.dw.com/rdf/rss-en-all` | 德国之声英文 | 欧洲视角 |
| Defense News | 防务/军事新闻 | 专注军工业 |

### 公司数据 / 财报发布

- **SEC EDGAR**(权威公司公告 feed):
  `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&type=10-K&output=atom`
  — 按表单类型返回最近 filings(Atom,每查询约 40 条)。⚠️ SEC 要求**声明 HTTP User-Agent**(默认爬虫会被拦),建议用 `reach-mcp (+contact@example.com)` 之类。
- CNBC / MarketWatch(上文)是最好的免费财报聚合。

### 不建议的(付费墙/已死)

| Feed | 原因 |
|------|------|
| Reuters | 2020 年已砍公共 RSS(2026 仍死) |
| Matt Levine / Money Stuff (Bloomberg) | 付费墙,无官方 RSS |
| The Economist / WSJ / Barron's / Seeking Alpha | 付费墙 |
| GlobeNewswire 直接 feed | 400,无可用公开 URL |

---
