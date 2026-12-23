# 字幕抓取与摘要流水线：方案与 TODO

> 状态：方案文档。最小取文本链已实现并有测试；接入、持久化、摘要待做。
> 相关视频/调试背景：YouTube 字幕端点在限流时返回 429，且自动翻译字幕受影响最重。

## 1. 问题

现有 `libs/transcript/download.py::download_subtitle()` 把取文本压成一次 yt-dlp 调用，429 时只 sleep 2 秒原地重试：

- 限流按出口 IP / 会话计，几秒重试无效。
- 失败统一返回 `None`，无法区分「没字幕」「被限流」「需要登录」，调用方无法决定下一步。
- ASR 兜底依赖 whisper、耗时长，不能作为默认路径。
- 摘要与抓取耦合在同一个流程里，抓取失败会阻塞摘要，反之亦然。

## 2. 目标与非目标

目标：

- 对特定频道做增量抓取：已处理的视频不重复请求。
- 限流时任务延后而不是失败丢数据；换出口后可自动恢复。
- 取文本有多条路线，可按频道配置。
- 摘要是独立阶段，只读本地文本，可换模型、可重做。
- 每个视频有可查询的状态和失败原因。

非目标：

- 不做分布式队列（单机 SQLite 足够）。
- 不默认全量 ASR。
- 不改动现有 CLI 的一次性用法（`python youtumd.py <url>` 保持简单）。

## 3. 架构

```
发现(频道 → 视频列表)
  → 取文本(provider 链 + 出口限流)
  → 摘要(只读本地文本)
```

三段各自可失败、可重试、可替换。

## 4. 取文本：provider 链

统一接口：

```python
class TextProvider(Protocol):
    name: str
    def fetch(self, video_id: str, prefs: LangPrefs) -> FetchResult: ...
```

按顺序尝试：

| 顺序 | provider | 说明 |
|---|---|---|
| 1 | 手工字幕 | `--write-subs`，最稳定，优先 |
| 2 | 原语言自动字幕 | `--write-auto-subs --sub-langs zh-Hans-zh-Hans`，跳过翻译轨 |
| 3 | cookies + impersonation | `--cookies-from-browser chrome --impersonate chrome`，必要时 `--sleep-subtitles 60` |
| 4 | innertube `get_transcript` | 另一条端点，与 timedtext 限流计数不同 |
| 5 | ASR 兜底 | 本地 faster-whisper 或云端 Whisper；按频道开关 |
| 6 | 第三方字幕镜像/API | 可选，注意合规 |

失败分类（已实现于 `classify_output()`）：

| 类型 | 含义 | 处理 |
|---|---|---|
| `OK` | 成功 | 记录成功，清零退避 |
| `NO_CAPTIONS` | 确实没有字幕 | 尝试下一个 provider / 进 ASR |
| `RATE_LIMITED` | 429 | 写入退避，任务重排，不换 provider 狂刷 |
| `BLOCKED` | 需登录 / PO token / 人机验证 | 提示补 cookies 或 PO token，停止 |
| `TRANSIENT` | 网络抖动 | 有限重试 |

## 5. 限流治理

- 一个出口一个限速器：`EgressLimiter`（已实现），状态持久化，所有任务共享。
- `egress_key` 由用户/环境指定（如节点名或出口 IP），换节点即换 key，天然恢复。
- 429 时 `next_attempt_at = now + backoff`，指数退避 + 上限（默认 60s 起，最长 1h），可加抖动。
- 同一视频只保留一条 job；成功后再也不请求。

## 6. 持久化：SQLite 状态机

```sql
CREATE TABLE jobs (
  video_id     TEXT PRIMARY KEY,
  channel_id   TEXT NOT NULL,
  state        TEXT NOT NULL,          -- pending/fetching/text_ready/summarizing/done
  text_path    TEXT,
  summary_path TEXT,
  attempts     INTEGER NOT NULL DEFAULT 0,
  last_error   TEXT,
  retry_after  INTEGER NOT NULL DEFAULT 0,
  next_attempt_at INTEGER NOT NULL DEFAULT 0,
  updated_at   INTEGER NOT NULL
);
```

状态流转：

```
pending → fetching → text_ready → summarizing → done
              ↓            ↓
      failed_retryable  failed_permanent
```

- 限流、断网、进程被杀都不丢进度。
- 重跑只处理缺的部分。
- 可按频道统计成功率与 429 次数。

## 7. 摘要

- 输入永远是 `text_ready` 的本地文件，不碰网络抓取。
- provider 链可替换：本地模型 → API（OpenAI 兼容引擎档案 / DashScope），配置选择。
- 长文本按章节切块，逐块摘要后合并，保留时间轴引用。
- 输出固定结构：核心主题 / 关键观点 / 重要结论 / 可行动点。
- 原文与摘要分开存，允许只重跑摘要。

## 8. 配置

在频道配置（`channels.yaml` 或订阅配置）中增加：

```yaml
languages: [zh-Hans, en]      # 语言优先序
allow_asr: false              # 是否允许 ASR 兜底
providers: [manual, auto, cookies]  # 允许的取文本路线
summary_model: deepseek       # 摘要模型（engines.toml 引擎档案）
```

cookies、token、出口 key 只从环境变量或 cookies 文件读取，不进仓库。

## 9. 代码结构

```
libs/transcript/
  providers.py      # 取文本路线，统一接口         [已实现最小版]
  limiter.py        # 按出口的退避与状态持久化      [已实现]
  jobs.py           # SQLite 状态机                 [TODO]
services/transcript.py   # 编排：发现 → 取文本 → 落库   [待接入]
services/summary.py      # 只读文本 → 摘要             [待改]
```

## 10. TODO

### 已完成

- [x] 失败分类 `classify_output()`
- [x] 候选排序 `candidate_options()`（手工 → 原语言自动，跳过翻译轨）
- [x] 出口退避 `EgressLimiter`（持久化、成功清零）
- [x] 最小取文本链 `fetch_subtitle_text()`：429 短路并返回 `retry_after`
- [x] 测试：`tests/test_transcript_providers.py`（假 yt-dlp 隔离外部进程，5 项通过）

### P1：接入现有流程

- [ ] 在 `process_video()` 中用 `fetch_subtitle_text()` 替换 `download_subtitle()`
- [ ] 429 时把视频写回待处理集合（内存版即可），带 `next_attempt_at`
- [ ] 把 `retry_after` 打到 CLI 输出，便于观察
- [ ] 保留旧 `download_subtitle()` 作为兼容入口，标记 deprecated

验收：对一个已限流的视频重复运行，进程不再原地 sleep 重试，而是跳过并在到期后成功。

### P2：持久化

- [ ] `libs/transcript/jobs.py`：SQLite 初始化、`enqueue()`、`claim_due()`、`mark_*()`
- [ ] 数据库路径可配置，默认 `~/.cache/youtumd/jobs.sqlite`
- [ ] 幂等：同一 `video_id` 只有一条记录
- [ ] 进程崩溃后重启可继续

验收：中途 Ctrl-C 后重跑，已完成视频不重复下载，未完成视频继续。

### P3：更多 provider

- [ ] `get_transcript`（innertube）路线
- [ ] PO token 支持（`bgutil` 或浏览器扩展）
- [ ] ASR provider（本地 faster-whisper），按频道开关
- [ ] provider 选择写进配置

验收：429 状态下，若 `get_transcript` 可用则仍能拿到文本。

### P4：摘要

- [ ] `services/summary.py` 只读 `text_ready` 的本地文件
- [ ] 长文本分块 + 合并
- [ ] 摘要模型可配置、可重跑
- [ ] 保存原文与摘要两个文件

验收：只改摘要模型重跑，原文不变、摘要更新。

### P5：观测与配置

- [ ] 每个视频记录尝试历史（provider、状态、耗时）
- [ ] 按频道输出成功率、429 次数
- [ ] 频道配置项（语言优先序、allow_asr、providers、summary_model）
- [ ] 文档：如何在 `channels.yaml` 配置

## 11. 待定问题

- `egress_key` 如何自动获取出口 IP（需要一次外部请求）；暂时由环境变量指定。
- `get_transcript` 的稳定性与是否需要 cookies。
- ASR 默认模型与最长时长限制。
- 第三方镜像的合规与可靠性。

## 12. 参考

- yt-dlp issue #11059：`--sleep-subtitles`
- yt-dlp issue #13831：429 主要影响自动翻译字幕；`--sleep-subtitles 60` 或新鲜 cookies
- yt-dlp PR #13786：字幕下载启用 impersonation
- PO Token 指南：https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide
