# 处理规则和高级配置

> 日常使用请看 [README](../README.md)，用网页界面即可。这份文档记录各阶段的处理规则、网页里没有的配置项，以及怎样单独运行某个阶段。

`bmguangya` 将 Bangumi 收藏状态、Mikan RSS、光鸭离线任务、AList 文件树与 Jellyfin STRM 媒体库连接成一条可重复运行的本地自动化流程。整理、匹配和重复处理由仓库内的确定性 Python 规则完成，运行时不需要 AI，也不需要逐个文件手工编排。规则无法唯一确认的内容会留在原处并写入报告，供管理员调整配置或审核；它不会承诺自动识别所有资源。

处理链路如下：

1. 从 Bangumi 读取收藏状态和集数元数据，从已挂载光鸭的 AList 文件树读取当前目录。只有完整扫描才会替换最近一次成功库存；失败时保留旧库存并写入失败记录。可在 `inventory.cloud_source` 选择 `alist` 文件 API 或 `guangya_direct` 光鸭目录 API。
2. 根据新鲜完整库存计算可确认的缺集，并按 Bangumi 收藏状态优先级从 Mikan RSS 匹配简体中文发布；没有条目或仍缺集时，再搜动漫花园、ACG.RIP 和整个 Mikan（`search_more_sites`）。搜索结果要带有该番在 Bangumi 上的名字或别名，季度一致，发布时间不早于开播；有同名同季的另一部番时不自动下载。已播完的番在各站都没有合适的简体资源时，依次改用简体外挂、繁体、繁体外挂（`subtitle_fallback`）；外挂字幕须与视频同名（可带 `.sc`、`.tc` 等语言后缀），随视频一起下载。默认跟踪全部收藏类型，默认下载顺序为“在看、想看、看过”；可通过配置缩小范围。
3. 只对已确认缺集提交光鸭任务。单集选择和合集拆分必须能把种子内视频逐一准确映射到已知缺集；无法确认的候选会跳过。合集拆分配置为 `max_batch_episode_span`，没有 `allow_batch_torrent_splitting` 这个配置键。带外挂字幕的多文件种子只在每个视频都有对应字幕时提交。
4. 先按实际类型处理视频名包装目录：例如真实目录 `EP01.mkv` 会改为 `EP01.mkv [资源包]`，为真正的视频文件释放规范文件名；普通视频文件不受这一步影响。随后按 Bangumi 分类整理已匹配目录，根据完整库存和唯一集号证据归位、规范视频文件名并保留实际视频扩展名。字幕优先按同目录严格同主名配对；没有严格匹配时，只接受一层明确语言标签且仍唯一对应视频，并在目标名保留标签。文件名带有发布标题时，只有能确认是本程序为该条目下载的（父目录是下载记录中的目标名或 `BATCH-EPxx-EPyy` 合集目录），或标题正好等于该番剧名，才会改名；其余以 `release_title_unconfirmed` 留在原处，因为原标题是发现放错季度的唯一线索。带 Special/特别篇 标记的文件不会改成正片集号。未配对字幕、冲突、未知集号、重复映射和无法匹配的文件会保留并写入报告。不会删除光鸭文件或目录，也不会覆盖现有目标。
5. 从唯一匹配的真实视频生成 `EPxx.strm`，并为唯一 Bangumi 匹配写入带 Bangumi ID 的 `tvshow.nfo`。默认排除 `未标记/待核对-*` 隔离目录及其所有后代；apply 时旧的本机 STRM/本程序 Bangumi NFO 会归档，避免重复包进入 Jellyfin。网页里仍能看到这些真实云端内容。普通未匹配目录仍可以生成播放索引，但不会附加虚构的 Bangumi ID。未知集号不会被猜成普通集；Bangumi 已知 12 集而文件名是 `EP22` 时，不会把它伪装成该条目的普通第 22 集。OVA/SP 等可确认的特殊集单独保留。
6. 向 Jellyfin 发送媒体库刷新请求。Jellyfin 需要由管理员安装、配置兼容当前 Jellyfin 版本的 Bangumi 元数据插件；HTTP 2xx 只表示刷新请求已接受，不代表插件已完成刮削。
7. 在 VidHub 中手动添加 Jellyfin 服务器并使用 Jellyfin 账号登录。VidHub 是播放客户端，不由本程序配置；客户端能否播放还取决于 Jellyfin 与 AList WebDAV 地址对客户端可达。

自动化面向可由规则确认的常见场景，不替代人工审核。新下载候选按发布版本和候选评分选择；已有文件只有在同一条目、同一集的 GCID 与正文件大小完全一致时才收纳多余副本。若同集存在不同内容，每种内容各保留一份，并记录版本差异，不自动判断哪种画质更好。目标冲突、重复集号、未知集、覆盖范围不可靠或云端证据不一致时会阻止对应操作。`reconcile.organize_unassigned` 默认关闭；启用全树整理前应先生成并审阅 dry-run 报告。

Bangumi 的 [`ep` 与 `sort`](https://raw.githubusercontent.com/bangumi/api/master/open-api/v0.yaml) 可以不同：例如本条目第 1 集的 `ep=1`，跨季排序为 `sort=13`。库存使用完整、唯一且连续的元数据建立双编号映射，保留文件原始集号及对应 Bangumi episode ID；明确使用季内编号的目录会对应到规范的 `sort` 集号。编号域重叠、混用或元数据不可靠时标为覆盖未知，停止该条目的自动补缺。单集来源选择和提交前查重使用同一映射；需要转换编号的合集目前会保守跳过并记录原因，普通同编号合集仍可按缺集拆分。

标记变化引起的作品目录移动、改名会在状态文件的 `subject_sync.journal` 中先记录 pending，再提交一次请求，并按目录 ID 读回确认。每项确认后立即保存位置；中断后先恢复 pending，未知结果不会重发，即使暂时仍看到原目录。超过 6 小时仍无法确认的 pending 会放弃等待，按重新读取到的实际目录继续；在那之前会阻止后续自动写入。展示标题与文件路径分别处理，含 `/` 的 Bangumi 标题保留在 NFO 中，本地索引目录使用已验证的真实云目录名。

光鸭在请求过快时返回业务码 127（操作过于频繁）。所有光鸭请求之间默认至少间隔 0.1 秒（`guangya.min_request_interval_seconds`），遇到 127 会按 1.5、3、6、12 秒等待后重试；这个响应表示请求未执行，所以写请求也可以重试。移动和改名确认后，光鸭可能稍后才生效，读回核对会在约 15 秒内重复查看，不会重发写请求。

整理器读取 AList 目录页时，暂时性网络故障、HTTP 429/5xx 或明确的上游超时最多尝试 3 次，每次沿用 `alist.timeout_seconds`。认证、权限、响应结构及分页一致性错误会停止对应动作；移动、改名和建目录请求仍只提交一次，结果不明时由操作日志和读回核对恢复。

## 高级配置

网页里的设置保存在数据文件夹的 `config.json` 里，下面这些也写在同一个文件。先停止程序再改，改完重新启动。完整结构见 [config/runtime.example.json](../config/runtime.example.json)。

| 配置项 | 部署者需要填写/核对 |
| --- | --- |
| `bangumi.username`, `bangumi.access_token` | Bangumi 用户名和 access token。 |
| `alist.api_base`, `alist.base_url` | AList API 地址。若服务同机，优先使用 loopback，例如 `http://127.0.0.1:5244`。 |
| `alist.public_url` | Jellyfin 和播放客户端能够访问的 AList WebDAV/公开入口；优先使用 HTTPS，例如 `https://alist.example.com`。它会写入 STRM 内容。 |
| `alist.root`, `alist.stream_mount` | AList 中实际挂载路径和其 WebDAV URL 路径。`root` 应指向光鸭里要管理的媒体目录；`stream_mount` 必须对应 AList 的挂载名。将示例中的 `/guangya/Anime`、`guangya` 替换为自己的挂载与目录。 |
| `alist.token` | AList 管理/API token，用于目录扫描、云端整理及让 AList 刷新光鸭挂载。若配置 `alist.database_path`，过期的光鸭 access token 会通过 AList 刷新；没有该 token 时，失效的光鸭 token 无法自动恢复。 |
| `alist.username`, `alist.password` | 专用于 STRM WebDAV 读取的 AList 账号。建议使用只读且仅能访问目标媒体路径的账号。STRM URL 中包含该账号凭据；限制媒体目录与生成文件的读取权限，不要公开分享 STRM 文件。 |
| `alist.database_path`, `alist.guangya_mount_path` | 推荐的光鸭凭据来源：指向 AList SQLite 数据库和数据库中配置的光鸭挂载点。程序以 SQLite `mode=ro` 读取存储凭据；数据库路径因安装方式而异，需现场确认并确保服务进程可读。刷新仍通过 AList API 完成。 |
| `guangya.config_path` | 可选的静态凭据 JSON 路径，格式为 `{"guangya":{"access_token":"…","device_id":"…"}}`。程序只读取该文件，不会续期或改写；过期时须由管理员更新。生产部署优先使用 AList 数据库只读路径。 |
| `guangya.readonly_request_timeout_seconds` | 光鸭只读 API 请求的读取超时，默认 45 秒，范围 1–120 秒；连接超时最多 10 秒。遇到连接错误、408/429/5xx 等暂时错误可按 `readonly_max_attempts` 有界重试。 |
| `guangya.readonly_max_attempts` | 只读请求最大尝试次数，默认 2，范围 1–4。创建、移动、重命名等写请求始终只尝试一次，避免超时后重复产生云端副作用。 |
| `guangya.cloud_task_scan_timeout_seconds` | 全量扫描光鸭任务列表的总时限，默认 900 秒，范围 1–3600；超时会拒绝使用部分游标结果。进度日志只记录聚合页数、数量和耗时，不记录 URL 或游标。 |
| `mikan.subject_overrides` | 可选的手工别名映射，只配置确实需要覆盖的 Bangumi subject ID，例如 `{"123456":{"bangumi_id":"7890","title":"Mikan 上的精确标题"}}`。程序会用 Mikan 搜索结果核对 ID 与标题，并继续执行季/格式冲突检查；不匹配时跳过该条目。 |
| `max_new_cloud_tasks_per_run`, `daily_cloud_task_quota` | 分别限制每轮新建任务数和每日任务数；每日值的代码硬上限为 1000。计数单位是云端任务，合集任务占一个额度。 |
| `max_batch_episode_span` | 合集拆分允许的集数跨度上限；设为 `0` 关闭。代码只提交能逐个对应已知缺集的批量任务。 |
| `strm.include_review_directories` | 默认 `false`，不为 `未标记/待核对-*` 及后代创建 STRM/NFO；apply 时把旧的本地生成索引归档。仅在明确希望这些隔离目录也进入 Jellyfin 时设为 `true`。 |
| `media_root`, `archive_root` | Jellyfin 实际扫描的 STRM 媒体目录和本地旧索引归档目录。二者必须分离；`media_root` 要让 Jellyfin 能读取。 |
| `jellyfin.base_url`, `jellyfin.token` | Jellyfin API 地址及专用 API token。建议创建权限最小的专用 token。若 token 留空，代码可以从 `jellyfin.db_path` 以只读方式读取 `jellyfin.username` 最近活动会话的 token。 |
| `inventory.cloud_source` | `guangya_direct` 直接分页扫描光鸭目录，或 `alist` 通过 AList 文件 API 扫描。AList 挂载仍是凭据刷新和 STRM 播放所需依赖。 |
| `reconcile.organize_unassigned` | 示例默认 `false`，先保守运行。用户已授权完整整理时可以设为 `true`，把可安全识别的未归类内容移动至“未标记/待核对”；不确定内容仍会留在原位。务必先看 dry-run 报告。 |
| `reconcile.normalize_video_named_directories` | 默认 `true`。仅对唯一匹配番剧下、实际类型为目录且名称以视频扩展名结尾的直接子目录追加 `[资源包]`，可带 `(N)` 后缀；改名前核对完整子树，普通视频不改名。同名文件与目录造成路径歧义时跳过。已确认的目录重命名会更新中间库存路径，保留原始扫描时间戳，不把路径维护伪装成新的全盘扫描。 |
| `reconcile.collapse_verified_duplicate_directories` | 默认 `false`，且需要 `organize_unassigned=true`。当一个子目录中的全部视频均为已证明相同内容的重复件、保留件全在目录外时，可整包收纳。编号副本包若还有 Bonus、扫描图等内容，必须进一步证明同级保留包的全部相对路径、类型、每个文件的 GCID 和正大小均完全一致；移动前分别递归核对源包和保留包。任何新增、缺失或变化都会阻止整包移动。 |

### 手工处理少数 Mikan 别名

通常使用 Bangumi 与 Mikan 的标题/搜索结果自动匹配。确有个别作品别名无法匹配时，可在 `mikan.subject_overrides` 为对应 Bangumi subject ID 提供已核实的 Mikan 结果，例如：

```json
"subject_overrides": {
  "123456": {
    "bangumi_id": "7890",
    "title": "与 Mikan 搜索结果完全一致的标题"
  }
}
```

只配置需要覆盖的条目。subject ID 和 Mikan ID 必须为正整数（或无前导零的正整数字符串），条目只接受 `bangumi_id` 和 `title` 两个字段；标题去除首尾空白后不能为空。程序只读核对 Mikan 官方搜索结果，要求 ID 相同且标题按 Unicode/标点归一化后完全一致，再执行季/格式冲突检查。搜索不可用或无法核实时会跳过该条目，不会退回缓存猜测；无需 AI，也不需要为普通条目逐个填写映射。

### 单独运行某个阶段

排查问题时可以只运行一个阶段。先停止网页程序，避免两边同时写入。下面的命令在项目文件夹里运行，都只读取和写报告，不改动云盘和媒体库；把 `--dry-run` 换成 `--apply` 才会真正执行。后几个阶段要求库存是 15 分钟内扫描的，所以先运行第一条；路径要写完整。

```bash
D="$PWD/data"
.venv/bin/python scripts/library_inventory.py --config "$D/config.json" --output "$D/library.json"
.venv/bin/python scripts/bangumi_cloud_download.py --config "$D/config.json" --dry-run
.venv/bin/python scripts/normalize_cloud_wrappers.py --config "$D/config.json" --inventory "$D/library.json" --report "$D/wrappers-report.json" --dry-run
.venv/bin/python scripts/reconcile_cloud_library.py --config "$D/config.json" --inventory "$D/library.json" --report "$D/reconcile-report.json" --dry-run
.venv/bin/python scripts/sync_library_strm.py --config "$D/config.json" --inventory "$D/library.json" --report "$D/strm-report.json" --dry-run
```

库存扫描会保留同轮成功的目录，只在末尾重试失败目录；`inventory.directory_max_attempts` 默认 3，耗尽后仍拒绝发布不完整库存。单次扫描的时限由 `inventory.max_runtime_seconds` 控制，默认 45 分钟。

## Jellyfin 与 VidHub

对 `.ass`、`.srt`、`.ssa`、`.vtt`，字幕规划复用云端整理的配对规则：同目录严格同主名优先，没有严格匹配时才允许剥离一层明确语言标签 `scjp/tcjp/sc/tc/zh-cn/chs/cht`。歧义、其他标签和多层语言标签会留在报告中，不按集号猜配。

apply 会核对字幕的真实目录、文件 ID、名称和正文件大小，再通过 AList WebDAV 下载到对应 STRM 旁；单文件最多 10 MiB，按实际读取的解压后字节数核验，重定向最多 5 次且不向其他主机携带 AList 凭据。标签字幕会生成如 `EP01.zh.scjp.ass`、`EP01.zh.tcjp.ass` 的独立文件；严格同主名字幕保留原扩展名。相同本地内容保持不变，不同内容拒绝覆盖。若 STRM 已生成但字幕失败，报告明确标记 `partial`，下一轮可重试读取。Jellyfin 的外置字幕命名约定见[官方说明](https://jellyfin.org/docs/general/server/media/movies/#external-subtitles-and-audio-tracks)；设备端能否正确显示仍需实际播放验证。

同步前会用完整原始库存核对旧 STRM。受管 AList 地址中已不存在的云端路径，以及指向本轮新索引同一云文件的旧索引，会先校验并归档到媒体目录外；dry-run 列出候选和原因。其他来源、仍有效的独立资源、字幕和无法确认的链接会保留。

1. 在 Jellyfin 建立一个媒体库，路径设为 `media_root`，使 Jellyfin 服务可以读取生成的 `.strm` 与 `tvshow.nfo`。STRM URL 使用配置中的 AList `public_url` 和 WebDAV 用户，所以 Jellyfin 服务及 VidHub 客户端都必须能够解析并访问该 URL。
2. 在 Jellyfin 插件目录安装与你的 Jellyfin 版本兼容的 Bangumi 元数据插件，重启 Jellyfin，并按该插件当前文档配置 Bangumi 数据源/识别设置。生成的 NFO 包含 `uniqueid type="bangumi"` 和 Bangumi 条目 ID。插件是否识别该字段取决于插件版本与设置；检查实际刮削结果，不能仅凭 API 刷新成功判断刮削已完成。
3. 在 VidHub 中添加 Jellyfin 服务器，填写 Jellyfin 的 LAN/VPN/HTTPS 地址并用 Jellyfin 账号登录。确认播放器设备能访问同一 AList WebDAV 地址；如果 STRM 里的地址只在服务器本机可达，VidHub 端会无法播放。

## 数据文件夹

默认是项目里的 `data`，可以用 `--data` 换到别处。

| 文件 | 用途 |
| --- | --- |
| `config.json` | 设置，包含令牌和密码，不要分享。 |
| `library.json` | 最近一次完整扫描的结果；扫描失败时保留旧的。 |
| `library.progress.json`、`sync-progress.json` | 扫描和下载的进度。 |
| `state.json` | 下载任务、去重和番剧文件夹位置。 |
| `wrappers-report.json`、`reconcile-report.json` | 整理的动作、冲突和核对结果。预览的报告以 `.preview.json` 结尾。 |
| `strm-report.json` | 播放文件的计划、未解析项和 Jellyfin 刷新结果。 |
| `app-state.json`、`sessions.json` | 运行记录和登录状态。 |
| `archive/` | 换下来的旧播放文件和本程序生成的 NFO，不在媒体库里。 |

若要在整理前后保留完整云盘目录树报告，可运行 `scripts/export_library_tree.py`。它只读取指定库存快照并输出 Markdown，不加载凭据、不访问网络，也不会把差集伪造成云端文件：

```bash
.venv/bin/python scripts/export_library_tree.py --inventory data/library.json --output cloud-tree-before.md
```

整理和重新扫描后将输出文件名改为 `cloud-tree-after.md`，保留两份快照供比较。

## 测试与 CI

本地运行完整离线测试：

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m compileall -q bmguangya.py webui scripts tests
```

GitHub Actions 在 Ubuntu 上使用 Python 3.11 到 3.13 安装运行依赖并执行上述测试和编译检查。CI 不配置生产 secret，不连接真实业务 API；测试中使用模拟响应和本机临时 HTTP 服务。仓库采用 MIT License，详见 [LICENSE](../LICENSE)。
