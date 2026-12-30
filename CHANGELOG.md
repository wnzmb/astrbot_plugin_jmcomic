# 更新日志

## v0.7.54 - 2026-12-30

### ⬆️ 适配 jmcomic 2.7.19

- 上游 `src/jmcomic` 有 4 个文件改动：**同 `sort` 章节不再丢章**（`distinct_episode()` 改按 `photo_id` 去重，#611）；章节序号 `Pindex`/`album_index`/`index` 由源站 `sort` 改为列表位置连续 `1..N`，`Psort`/`sort` 保留原值；`get_html_url()` 兼容永久网域多跳 301/302 链；同步 APK `2.1.17` 与运行时域名（`DOMAIN_API_LIST` 换新 4 个、`DOMAIN_IMAGE_LIST` 增补到 11 个）
- **无破坏性变更，插件逻辑代码未改**。契约 20 项、全量 297 项在 2.7.19 下均通过
- 逐项核对：插件目录规则 `Bd/JM{Aid}/P{Pid}_第{Palbum_index}话` 用唯一 `P{Pid}` + 展示序号，同 `sort` 章节不会撞名；`-c` 选章用 `list(album)` 位置枚举，与 `album_index` 一致；插件不调 `get_html_url`，只调 `get_html_domain_all()`；`DOMAIN_API_LIST` 动态读取
- 新增契约测试：`tests/test_upstream_contract.py:test_2_7_19_episode_index_is_sequential`
- 运行时两处 `jmcomic` 已升级到 2.7.19；`docs/jmcomic-CHANGELOG.md` 已替换为 2.7.19 原文快照（SHA256 一致）

## v0.7.53 - 2026-12-29

### ⬆️ 适配 jmcomic 2.7.18

- 上游 `src/jmcomic` 有 6 个文件改动：默认 `dir_rule.rule` 改为 `Bd / [JM{Pid}] {Ptitle}`（防多章同名覆盖）；目录规则支持 `AFIELD_ADVICE` / `PFIELD_ADVICE` 返回 `list`/`tuple` 动态多级展开；新增 `JmcomicText.clean_path_segment()`；`DetailEntity.title` 可写并与 `name` 双向别名；修复多章节下载空文件夹与 `save_path` 被清空（#611）
- **无破坏性变更，插件逻辑代码未改**。契约 19 项、全量 295 项在 2.7.18 下均通过
- 逐项核对：插件始终显式设置 `dir_rule.rule = Bd/JM{Aid}/P{Pid}_第{Palbum_index}话`，不继承上游默认；不注册 DIR advice，不受动态多级影响；只读写 `photo.name`/`album.name`（2.7.18 仍可用）；`before_photo` 钩子与进度统计在 #611 顺序调整后继续生效
- 新增回归：`tests/test_upstream_contract.py:test_2_7_18_dir_rule_fields_used_by_plugin`、`tests/test_config.py:test_dir_rule_stays_explicit_on_2_7_18`
- 运行时两处 `jmcomic` 已升级到 2.7.18；`docs/jmcomic-CHANGELOG.md` 已替换为 2.7.18 原文快照（SHA256 一致）

## v0.7.52 - 2026-12-26

### 🐛 修复：BUG-053 部分下载缺前页时页段按源页号标注

- 图片文件名的数字就是源页号（`00006.jpg` = 源第 6 页）。上游 CDN 失败缺前页时，现存 `00006~00019` 仍保留源页号，但插件把「第几张现存图片」当成了页号：`expand_page_units()` 恒从 `start=1` 起算、`clamp_unit_to_images()` 按现存张数夹取、`download_runner.py` 按位置切片 → 源 6–19 被标成 `JM43164_P031_p001-014.pdf` / 「第1-14页」
- 修复后：`services/cache.py` 新增 `image_page_number()` / `image_page_numbers()` / `chapter_image_numbers()`；`expand_page_units()`、`clamp_unit_to_pages()`、`normalize_selected_ranges()`、`slice_images_for_unit()` 全部按源页号工作 → 缺前页时文件名为 `_p006-019`、信息页为「第6-19页」
- `total` 仍取服务端真值（BUG-041/042 回归保持）；提示里的「只有 N 页」仍指现存张数（与 BUG-042 文案一致）；文件名不是数字序号（旧缓存/非上游命名）时退回按位置计数，行为与修前一致
- 新增 `tests/test_selection.py:MissingLeadingPagesTest`（6 条确定性回归）+ `tests/test_properties.py:test_bug_053_partial_units_use_source_page_numbers`（属性测试），`BUG_MATRIX` 扩到 BUG-053
- 全量 **295 项 unittest** 通过

## v0.7.51 - 2026-12-26

### ⚡ 性能

- **配额统计 84x**：`services/quota.py` 原来每发一个文件「全量读 + 全量写」`send_limits.json`，300 条记录时 39.3ms/文件、发 100 个文件累计 3.9s。改为内存为准、按「0.5 秒或累计 20 条」合并落盘，单次降到 0.47ms（发 100 个文件 47ms）
  - 权威计数在内存，退出前由 `terminate()` 调 `flush()` 刷盘；崩溃最多丢最后一小批，方向只会让额度略宽，不会误判超额
- **实测结论**：整体「快 100 倍」不可行——单命令纯计算只占 0.02%（0.301ms vs ~1500ms 的 HTTP 往返），计算清零的理论上限是 1.0002x。唯一随文件数线性增长的本地路径（配额）已优化，其余时间花在网络上

### 🧹 清理：删除 5 处死代码（约 25 行）

严格可达性审计（以 27 个 `@filter.command` + `@filter.regex` + `initialize`/`terminate` 为根追踪）后，确认**零调用**：

- `core/client.py` `invalidate()`（与 `refresh_client()` 重复）
- `services/download.py` `album_cached_pages()`
- `services/history.py` `save_async()`
- `services/text.py` `to_traditional()`
- `core/downloader.py` `ProgressDownloader._album_page_count()`（真实现在 `_ProgressHooks`）

### 🐛 修复：属性测试搜出的 4 个反例

| 编号 | 问题 |
|---|---|
| BUG-049 | `resume_expr()` 把「一张图都没下到」的章节（页段 `1..0`）静默丢掉，续传表达式漏章，用户照提示重跑也补不回来 |
| BUG-050 | `_domain_refresh_at = 0.0` 与 `time.monotonic()` 相减，机器刚重启时 `now - 0.0 < 1800`，**首次域名刷新被冷却期误挡** |
| BUG-051 | `safe_filename(name, max_len=4)` 在空名/全非法字符时返回 8 字符 `untitled`，突破 `max_len` |
| BUG-052 | 配额 `_last_flush = 0.0`（同 BUG-050 成因），第一次计数必然立即落盘，防抖形同虚设 |

### 🧪 属性测试

- 新增 `tests/test_properties.py`：**40 条 hypothesis 属性测试**，覆盖 BUG-001~052（`BUG_MATRIX` 登记每条的覆盖方式：property / deterministic，元测试反向校验矩阵不缺项）
- 核心不变量：页段合并有序且并集不变、选章不重复不缺话、展开页段不越界、`total` 语义（真实值不丢/兜底值不误用）、转图判定、`save_target_metadata` 不缩小页数、整本完整性不看 `album.page_count`、配额算术与 24h 裁剪
- 新增 `requirements-dev.txt`（`hypothesis>=6.0`）；未安装时属性测试自动跳过，不影响其余测试
- 全量 **288 项 unittest** 通过

## v0.7.50 - 2026-12-23

### ⬆️ 适配 jmcomic 2.7.17

- 上游 `src/jmcomic` 有 10 个文件改动，主体是**新增能力**：元数据导出（新模块 `jm_metadata.py`）、`download.cover` / `download.progress` / `dir_rule.replace` / `download.image.allowed_suffix` 四个快捷配置、CLI `--json`
- **无破坏性变更，插件逻辑代码未改**。契约测试 18 项、全量 242 项在 2.7.17 下均通过
- 逐项核对：下载器 5 个钩子签名未变；`download_album_async` / `download_photo_async` / `new_async_downloader` 签名未变；`JmProgressDownloader` 继承 2.7.17 基类可正常实例化；`option.auth` / `login_with_option_auth` 未变

### 🔍 兼容性核对（结论：不需要改代码）

| 风险点 | 结论 |
|---|---|
| `jm_metadata` 顶层 `import *`，且模块内无条件 `import yaml` | `requirements.txt` 已声明 `PyYAML>=6.0`；backend 与 `data\site-packages` 均为 6.0.3 |
| `JmOption.__init__` 新增 `check_plugins_dependencies()` | 有效插件列表为空 → 空转，不 pip 安装、不抛异常 |
| `_absorb_legacy_inline_plugins()` 可能 `pop('after_init')` | 插件从不配置 `replace_path_string` / `image_suffix_filter`，实测 key 保持为 `[]`；读取点本就在 `try/except` 内 |
| `_dispatch_feature()` 新增 `_require_feature_context()` | 有 `_feature_list == []` 前置守卫；插件不传 `extra`，永远早退 |
| `_dispatch_plugin()` 改用 `get_effective_plugins()` | 三个快捷项均为 `None`，隐式插件为空，行为与 2.7.16 等价 |
| `DirRule` 新增 `replace` 位置参数 | 插件只用字典传 `rule` / `base_dir` / `normalize_zh`，由 `construct` 深度合并 |
| `common.py` YAML 改模块级导入 + C 加速 | 插件不直接读写 yaml，无影响 |

### 📚 文档
- `docs/jmcomic-CHANGELOG.md` 快照更新到 2.7.17（SHA256 与上游一致）
- `docs/上游能力与插件选型.md` 耦合清单 14 → 18 项；新增 §4.2.2「2.7.17 新增能力评估」（元数据导出 / 封面 / 进度条 / 目录替换 / 后缀过滤 / CLI `--json` 均不接）
- `docs/版本与缺陷记录.md` 新增 §60（变更范围、逐项核对、结构性冒烟）

### 🧪 测试
- 契约测试 18 项、全量 **242 项 unittest** 通过（2.7.17；2.7.11 跳过 1 项契约）
- 结构性冒烟 12 项通过：下载器子类实例化、5 个钩子齐全、`_dispatch_feature` 空列表早退、无 task context + 非空 `extra` 正确报错
- `ruff` / `compileall` 通过

## v0.7.49 - 2026-12-15

### ⬆️ 适配 jmcomic 2.7.16

- 上游 `src/jmcomic` 8 个文件有实质改动：HTML 搜索/分类页解析重写、登录态加入 `jwt_token`、新增内容发现与账号互动接口、搜索支持 `year`/`month` 与 `old` 排序
- 契约测试 18 项在 2.7.16 下全部通过；`option.auth`、`login_with_option_auth`、`advanced_retry` 停止注入、`DOMAIN_HTML` 兜底、收藏夹写接口、签到响应构造均未变

### 🐛 修复
- **BUG-048（P1，2.7.16 引入）**：2.7.16 重写 `_parse_html_album_page()` 后，解析不到总数节点时把 `total` 兜底成「本页条目数」。插件沿用 BUG-036 的「`total=0` 即未知」判定，于是 80 条满页被当成只有 80 条结果，**第 9 页起误报「共80条，最多8页」**，真实搜索结果被截断
  - 修复：仅 HTML 客户端下，识别「`total` 恰好等于单页满页条目数」并退回「总数未知」分支
  - 三个约束：只对 HTML 生效（API 的 `total` 是真实值）、本页必须满 80 条、用单页计数比较（双搜会翻倍）

### 📚 文档
- `docs/jmcomic-CHANGELOG.md` 快照更新到 2.7.16（SHA256 与上游一致）
- `docs/上游能力与插件选型.md` 耦合清单增至 14 项；新增 §4.2.1「2.7.16 新增能力评估」（周榜/追更/点赞/删评/年月搜索均不接，`has_next_page` 列为观察项）；升级清单补 2 条 HTML 与签到相关检查
- `docs/版本与缺陷记录.md` 新增 §58（变更范围、BUG-048 复现与修复、9 项兼容性核对结论）
- `docs/测试流程.md` 新增 R55（HTML 搜索深页手工项）

### 🧪 测试
- 新增 4 项搜索测试；全量 **242 项 unittest** 通过（2.7.16；2.7.11 跳过 1 项契约）
- `ruff` / `compileall` 通过

## v0.7.48 - 2026-12-14

### 🐛 修复
- **BUG-046（P1，v0.7.42 引入的回归）**：页段下载/部分失败时 `save_target_metadata` 用「移除 `page_count`」表达「页数未知」，把旧 metadata 里正确的服务端页数一起删掉，导致 `chapter_complete` 把 10/44 的半成品判成完整缓存、整本下载跳过残缺话
  - 改为：本次拿不到可信页数时**沿用旧 metadata 里的 `page_count`**；旧值本身缺失才保持未知
  - 专辑 `chapters[]` 里的 `page_count` 不再 `pop`，保留 `existing_chapters` 里已有的服务端值
- **`jmfav add/del` 的 `ℹ️` 分支统一转图**：`ℹ️ JM123 已经在收藏夹里了` / `ℹ️ 本来就不在收藏夹里` 后面同样拼着收藏列表，此前因 `ℹ️` 前缀被判成文本，与 `✅` 分支形态不一致
  - 新增 `_info_carries_content()`：仅当命令是 `jmfav add/del` **且**文本是多行（含收藏列表）时放行转图
  - 单行 `ℹ️` 提示（列表刷新失败、`jmsub del` 未订阅、`jmfav rename` 名称未变化）仍保持文本

### 📝 文档
- **BUG-047 措辞修正**：v0.7.42 条目原本写前缀表含 `✅`，实际不含。改为「`✅` 有意不在前缀表里：成功回执按命令规则转图」，与实现一致

### 🧪 测试
- `tests/test_catalog.py`：`test_partial_download_keeps_previous_server_page_count`、`test_partial_download_without_previous_count_stays_unknown`
- `tests/test_messaging.py`：`ℹ️` 已收藏/未收藏转图、单行 `ℹ️` 保持文本、`jmfav rename` 仍文本
- 全量 **238 项 unittest** 通过（2.7.15；2.7.11 跳过 1 项契约）；`ruff` / `compileall` 通过

## v0.7.47 - 2026-12-14

### 🔧 配置项排序
- `_conf_schema.json` 按使用优先级重排 50 项，**内容、默认值、hint 一字未改**（已用 `json` 反序列化比对确认同值）：
  1. 连接与账号：`client_type` / `username` / `password` / `domain` / `use_proxy` / `proxy_url`
  2. 输出与内容安全：`output_image` / `output_image_font` / `sensitive_filter` / `custom_sensitive` / `convert_*`
  3. 权限：`allow_group` / `enabled_groups` / `owner_ids`
  4. 存储与产物：`storage_dir` / `cache_days` / `pdf_page_limit` / `zip_page_limit` / `zip_group_size` / `include_info_page` / `send_cover`
  5. 发送限额：`daily_file_limit` / `hourly_file_limit` / `max_batch_targets` / `send_interval`
  6. 订阅与历史：`subscribe_interval` / `subscription_push_limit` / `history_max`
  7. 列表与交互：`per_page` / `comment_count` / 翻页 / 二次确认 / `dual_search` / `numeric_search_as_album` / `tease_enabled`
  8. 网络与并发调优：`login_ttl_minutes` / 线程数 / 超时 / 重试 / 域名定时刷新
- 顺带修掉 `request_timeout` 前一处 `},  "request_timeout"` 的格式粘连
- 说明：AstrBot 的 `_conf_schema.json` 是平铺渲染、没有分组标题，分组只体现在顺序上

### 🧪 测试
- 全量 **234 项 unittest**、`ruff`、`compileall` 通过；schema 仍为合法 JSON、50 项

## v0.7.46 - 2026-12-14

### 📚 文档瘦身
- `docs/` 从 7 个文件、约 4700 行并为 **4 个文件**：
  - 保留 `测试流程.md`（发布验收）、`上游能力与插件选型.md`（升级查表）、`版本与缺陷记录.md`（BUG 索引 + 近期实测）、`jmcomic-CHANGELOG.md`（上游快照，未改动）
  - 删除 `功能对比与上游能力评估.md`：对比基线是 v0.7.10 vs 2.7.10，能力矩阵与配置对照已过期；其中**上游行为变更表（2.7.11→2.7.15）与升级检查清单**并入 `上游能力与插件选型.md` §2–§3
  - 删除 `维护备忘.md`：测试数据与已知环境坑并入 `测试流程.md` §0，低优先待办与已证伪结论并入 `版本与缺陷记录.md` §3
  - 删除 `对抗性审计.md`：一次性审计，可执行项早已落到 v0.7.20–v0.7.22，结论已在缺陷记录 §3.3「已证伪」保留
- `版本与缺陷记录.md` 从 3438 行 / 384KB 压到约 **500 行 / 38KB**：改为「BUG-001~045 索引 + 版本时间线 + 未修待办 + v0.7.41 起实测原文」；v0.7.40 及以前的逐条实测日志与 CHANGELOG 重复，原文留在 git 历史
- `上游能力与插件选型.md` 重排为一~六（耦合清单 → 升级顺序 → 上游行为变更 → 库插件接入 → 采用建议 → 待办/已否决），去掉 2026-10 的实施过程记录
- `README.md` 文档索引同步为 4 项

### 🧪 测试
- 文档改动不影响代码；全量 **234 项 unittest**、`ruff`、`compileall` 仍通过

## v0.7.45 - 2026-12-14

### 💬 文案优化
- 搜索类 `jma` / `jmt` / `jmr` / `jmw` 无参用法补齐 `[页码] [排序]` 和示例；`jms` 增加完整排序键说明
- `jmhis` 空历史区分「自己的」和「全部成员」，并提示下载后会自动记录；`jmhis` 全成员为空也改成更明确的文案
- `jmnow` / `jmstop` 无任务时提示「当前没有正在进行的下载」，并给出 `/jm <id>` 开始下载的下一步
- `jmc` 空评论改为「这本漫画还没有评论。」
- `jmrank` 越界不再只说「没有更多了」，改为带页码的提示
- `jmfav` 无效漫画/文件夹 ID 补充示例；找不到文件夹统一提示「先发 /jmfav 查看现有文件夹ID」
- `jmdomain` 提示增加 `/jmdomain refresh` 手动刷新入口

### 🧪 测试
- 全量 **234 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项契约）
- `ruff` / `compileall` 通过

## v0.7.44 - 2026-12-14

### ✨ 输出调整
- **`jmfav add/del` 成功回执转图**：确认 + 未分组列表一起渲染为 PNG；`jmfav mk/rename/rm/mv/export` 与纯 `jmfav` 仍保持文本
- **`jmsub <id>` / `jmsub del <id>` / `jmsub list` 转图**：订阅、取消、订阅列表的成功回执都走图片；`jmsub del` 单行成功也会转图
- **`jmsub` 无参数改为用法提示**：不再默认按 `list` 处理；`jmsub add <id>` 仍不是有效命令，回用法
- 错误、用法、权限、`ℹ️` 信息提示仍保持文本；图片渲染失败自动回退文本

### 🧪 测试
- 新增收藏/订阅写操作转图、`jmsub` 用法与无效 `add` 等用例；全量 **234 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项契约）
- `ruff` / `compileall` 通过

## v0.7.43 - 2026-12-14

### ⚡ 调整
- **输出转图只按「多行」判定**：去掉「≥80 字」条件；单行进度/状态即使关键词很长（如 `🔍 全站搜索…`）也保持文本，不再误转图片
- 白名单命令里只有真正的多行内容结果（搜索结果、详情、话列表、评论、榜单、历史、收藏/订阅列表）才转图

### 📝 说明
- `jmsub <id>` 是订阅/更新基线，`jmsub del <id>` 是取消；`jmsub add <id>` 目前**不是有效别名**，会回用法提示
- `jmsub <id>` 是写操作确认，保持文本（标题做敏感词替换）；只有 `jmsub list` 内容可转图

### 🧪 测试
- 新增超长单行进度保持文本的用例；全量 **226 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项契约）
- `ruff` / `compileall` 通过

## v0.7.42 - 2026-12-14

### 🐛 修复
- **BUG-041 页段失败污染 `metadata.page_count`**：`save_target_metadata` 只信任服务端 `page_arr` / `page_count`；页段下载或部分失败时不再用「当前落盘图片数」覆盖，未知时移除旧值，避免把 1390 页写成 48 页
- **BUG-042 页段文件名丢 `_p` 后缀**：BUG-041 修复后页段仍用服务端总页数计算 `partial`；失败提示改为「当前缓存只有 N 页（可能下载失败）」，不再把缺图说成「这一话只有 N 页」
- **BUG-043 `jmsub <id>` 被转图**：`jmsub` 除 `list` 外全部强制文本，订阅入口与 `add`/`del` 行为一致
- **BUG-044 错误/用法提示被转图**：新增提示前缀判定（`⚠️`/`❌`/`ℹ️`/`💡`/`⏹️`/`📊`/`用法：`/`当前` 等）与纯 `jmfav` 强制文本，只有内容型结果才转图（`✅` 有意**不**在前缀表里：成功回执按命令规则转图）
- **BUG-045 `jmfav` 跳过敏感词替换**：`jmfav` 移出 `ACCOUNT_COMMANDS`，收藏标题/夹名走 `mask_sensitive`；图片模式仍保留原文

### 🧪 测试
- 新增 metadata 页数保护、页段后缀、`jmsub` 分支、错误提示文本、`jmfav` 脱敏/纯命令文本等测试
- 全量 **225 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- 实测：`jmfav add` 文本显示 `juru`；`jmfav list 0` 图片；`jms 纯爱 0`/`jmv 275013`/`jmsub 43164`/纯 `jmfav` 均为文本
- `ruff` / `compileall` 通过

## v0.7.41 - 2026-12-14

### 🧪 测试与文档
- 新增 `tests/test_packaging.py`：PDF 实际产物、封面临时文件清理、ZIP 目录/信息文件、页段/多话命名
- 新增 `tests/test_access.py`：私聊/群开关/群白名单/管理员/号主判断
- `docs/测试流程.md` 重构为「自动化回归 + 手工回归」两段：R01–R49 中已由单测覆盖的只列清单，保留真实产物/平台/网络的手工项；去掉重复的 R01/R05/R11 配置项；全文从 235 行压到 195 行
- **结论**：单测不能替代测试流程；保留 `docs/测试流程.md` 作为发布验收清单，只减少已被自动化覆盖的重复手工项

### 📊 状态
- 全量 **213 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- `ruff` / `compileall` 通过

## v0.7.40 - 2026-12-14

### ⚡ 优化
- **文本图片内存缓存**：`TextImageRenderer` 增加内容寻址 LRU，相同文本第二次渲染直接命中，不再重复排版/绘制
- 缓存 key = 文本 + 宽度/字号/行高 + 字体路径/mtime + 渲染器版本；上游内容更新后文本变化自然 miss，不会显示旧结果
- 上限 64 条 / 64MB，按 LRU 淘汰；线程锁保护；进程重启即释放，不落盘、不产生磁盘垃圾

### 🧪 测试
- 新增缓存命中、LRU 淘汰、清空计数 3 项测试；全量 **198 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- 基准：10 条搜索结果首次渲染 113.6ms，第二次命中 0.06ms
- `ruff` / `compileall` 通过

## v0.7.39 - 2026-12-14

### ✨ 新增
- **输出转图片**（`output_image`，默认关闭）：开启后，搜索/详情/话列表/评论/排行/历史/收藏/订阅等**内容型命令**的较长结果渲染为 PNG 图片，图片内保留原文；短状态与进度仍用文本并做敏感词转拼音
- **转图规则**：命令白名单 + 长度阈值（≥80 字或 ≥2 行）；下载/进度/诊断/帮助等保持文本
- **字体配置** `output_image_font`：留空自动查找微软雅黑 / Noto CJK / 文泉驿；找不到字体或渲染失败自动回退文本
- **直发路径同步**：`/jmlist` 与订阅推送也走同一套「文本/图片」分派；`/jmlist` 图片被拦时回退一次文本

### 🛠 内部调整
- `TextService`：新增 `mask_sensitive()`；图片模式下 `safe_text()` 只做繁简转换、不做拼音替换，由发送层按文本/图片补做；`safe_filename()` 始终替换敏感词
- `MessagingService`：新增图片分派与 `build_chain()`，文件/图片组件不参与整段转图

### 🧪 测试
- 新增文本管线、消息分派、渲染器（PNG/换行/拆图/缺字体回退）、配置解析等 15 项测试
- 全量 **195 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- 实测：`jms 纯爱` 首条文本、结果图片（900px，中文正常）；`jms 巨乳` 短行显示 juru、结果图保留原文；`safe_filename` 仍输出拼音
- `ruff` / `compileall` 通过

### ⚠️ 风险
- 图片仍可能被平台图片审核/OCR 拦截，不保证 100% 绕过；如遇拦截可关闭 `output_image` 回退文本
- 图片内容不可复制；帮助/诊断类命令保持文本

## v0.7.38 - 2026-12-12

### 🐛 修复
- **`jmfav mv` 目标 FID 本地校验**：移动前先读 folder_list，未知 FID 直接回「找不到收藏夹」，不再多一次上游请求；夹名复用同一次列表，避免重复查询
- **`add`/`del` 尾随标题**：从「⭐ 当前收藏」改为「⭐ 未分组收藏 [ID:0]」，与 `list 0` 语义一致
- **HTML 越界页静默重复首页**：先用 HTML 的 total（全部收藏数）做页数上界，越界直接提示；页内再比对第 1 页 ID，整页相同视为上游 clamp，回「第 N 页没有更多了」

### 📝 说明
- HTML 非 0 文件夹的 total 可靠，仍显示「共N本，第N/M页」；只有 `folder=0` 用「本页 N 本」
- 切换 client_type 后未分组差集短暂漏本属上游多节点视图不同步，未改；`mv → del → add` 可修复

### 🧪 测试
- 新增 HTML 页数上界/clamp、`mv` 未知 FID、`add` 标题等 4 项；全量 **177 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- HTML 实测 `list 0 2` 回「第2页没有更多了（全部收藏共5本，最多1页）」；API 实测 `mv` 未知 FID 本地拦截
- `ruff` / `compileall` 通过

## v0.7.37 - 2026-12-12

### 💥 收藏夹命令模型调整
- `/jmfav`：一次列出全部收藏夹（FID + 名字），不再显示分组概览、不再分页（上游夹上限 10 个）
- `/jmfav list <文件夹id> [页码]`：查看某个夹的收藏；`0` = 未分组；只认数字 FID，未知 FID 本地拦截
- 旧 `/jmfav <文件夹id>` 与 `/jmfav 0` 改为提示「请用 /jmfav list ...」，不再直接查内容
- 移除 `/jmfav list [页码]` 的文件夹列表分页和「全部收藏」直览入口

### 🐛 修复
- **BUG-039 页码分支不可达**：外层旧护栏把 `jmfav <id> <页码>` 当非法参数拦截；新模型下 `/jmfav list <id> <页码>` 正常分页，>20 本有出口
- **BUG-040 HTML 未分组总数偏差**：HTML 的 `folder=0` 页面 `total` 仍是全部收藏数；现在不显示「共X本/第N/M页」，只写「本页 N 本」，用本页是否满 20 本推断下一页
- **API 未分组**：`folder_id=0` 返回全部，现在按「全部 − 各文件夹」做差集；全部与每个夹都会翻完页，结果缓存 60 秒，写操作后立即失效

### 🧪 测试
- 新增 API 差集/缓存失效、HTML 未分组无总数、命令分派（`list` 页码可达、未知 FID、旧命令提示）等测试
- 全量 **173 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- 真实账号：API 把 1 本移入夹后 `list 0` 得到 4 本（全部 5 − 夹内 1）；HTML `list 0` 显示「本页 N 本」；账号已复原 5 本、无夹
- `ruff` / `compileall` 通过

## v0.7.36 - 2026-12-12

### ✨ 新增 / 改进
- **收藏夹内容分页**：`/jmfav <文件夹id> [页码]` 每页 20 本，序号跨页连续，非末页显示「下一页：/jmfav <id> N+1」，越界提示「没有更多了」
- **文件夹列表分页**：`/jmfav list [页码]` 每页 10 个夹，夹很多时不必挤在分组摘要里；`/jmfav` 摘要只列前 8 个并提示用 `list` 查看全部
- **改名回复合并 + 本地校验**：`rename` 现在只回一条「✅ 已重命名 + 文件夹列表」；改名前后同名回「名称未变化」，与其他夹重名回「已存在同名收藏夹 [ID:x]」，FID 不存在回「找不到收藏夹」
- **`mv` 标题带夹名**：移动后显示「⭐ 收藏夹 [ID:x] 夹名（共N本…）」，不再是纯 FID
- **写操作回复合并**：`mk`/`rm`/`mv`/`add`/`del` 的确认与列表/内容合成一条，减少「正在…」+「已…」的重复刷屏

### 🐛 修复
- `_render_folders()` 提示在 HTML 下仍写「/jmfav 0 查看全部收藏」，与「0=未分组」冲突；现按客户端显示「查看未分组 / 查看全部收藏」

### 🧪 测试
- 新增分页（内容/文件夹列表/越界）、改名校验（同名/重名/不存在）、夹名回显等 10 项测试
- 全量 **171 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- HTML 实测：改名只回 1 条、提示为「查看未分组」；`jmfav list` 正常；`jmfav 0 2` 越界提示正确
- `ruff` / `compileall` 通过

## v0.7.35 - 2026-12-12

### ✨ 新增 / 改进
- **`/jmfav` 按来源分组展示**：`[ID:0]` 分组 + 每个自定义文件夹，每组显示总数和前几本；`ID:0` 的语义按客户端标注——HTML 是「未分组（默认夹）」，API 是「全部收藏」（API 的文件夹内容是其子集，提示会说明重叠）
- **`/jmfav 0` 文案按端区分**：HTML 标「未分组收藏」，API 标「全部收藏」，并附一句语义说明，避免把 API 的「全部」误读成「0 号分组」
- **`jmfav mv` 完成后直接显示目标文件夹内容**（最多 20 本），不用再手动发一次 `/jmfav <id>`
- 分组列表每组默认显示：`ID:0` 前 5 本、各文件夹前 3 本，超出提示 `/jmfav <id>`；最多列出 8 个文件夹

### 🧪 测试
- 新增分组摘要（总数/截断/空分组）与 HTML/API 标签、去重用例；全量 **161 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- HTML 与 API 均做只读实测：`/jmfav` 输出「未分组」/「全部」分组，`/jmfav 0` 标题与说明正确
- `ruff` / `compileall` 通过

### 📝 说明
- 没有强行把 API 的 `0` 改造成「未分组」：API 原生 `0=全部`，要算未分组需要「全部 − 各文件夹」的全量扫描，成本随收藏数线性增长，不适合放进展示命令
- `jmfav mv` 的真实账号流程仍未执行（会改动收藏组织），展示逻辑由单测覆盖

## v0.7.34 - 2026-12-12

### 🐛 修复
- **`/jmfav` 列表看不到「全部收藏」入口**：有自定义收藏夹时，列表提示首行补充 `/jmfav 0 查看全部收藏`；`fid=0` 仍不作为真实文件夹展示，避免镜像站重复项

### 🧪 测试
- 新增 `_render_folders()` 回归测试：过滤 `[ID:0]`、保留真实文件夹、提示包含 `/jmfav 0`
- 坏域名响应异常补整本下载分支测试（整本 + 单章两条路径均覆盖）
- 全量 157 项 unittest 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- `ruff` / `compileall` 通过

## v0.7.33 - 2026-12-11

### 🐛 修复
- **自定义坏域名不再直接报错**：下载过程中 `ResponseUnexpectedException`（如 404 节点）原先不触发域名切换，现在整本/单章下载都会捕获并按节点失败切换域名重试（§28.8 / §30.4）
- **HTML 空 `domain` 首次启动自愈**：`get_client()` 发现 HTML 域名列表为空时，先从发布页刷新并探活一次（受 30 分钟冷却），不再必须手动 `/jmdomain refresh`；探活失败会重试一次，降低 CDN 偶发超时导致的误判

### ✨ 新增
- **批量逐本 `-c` / `-latest`**：`-c` / `-latest` 绑定到它前面的目标组，逗号组共享一个选项；例如 `/jm 111 -c 1 222 -c 5:1-10`。去重键改为 `(目标, 表达式)`，同一本书的两个不同页段不会被误去重
- **`/jmfav` 收藏夹管理**（jmcomic 2.7.15+）：`mk <名称>` 新建、`rename <id> <新名称>` 重命名、`rm <id>` 删除空收藏夹（二次确认）、`mv <漫画id> <文件夹id>` 移动已收藏本子

### 🧪 测试
- 新增坏域名切换、空域名启动刷新、逐目标参数、收藏夹写入等测试；全量 **155 项 unittest** 通过（2.7.15 + 2.7.11；2.7.11 跳过 1 项收藏夹管理契约）
- 真实 HTML 环境（`comic18j-bubu.com`）：新建 → 列表出现新文件夹 → 重命名 → 删除，全部成功；HTML 空 `domain` 首次 `get_client()` 自动补到该域名
- `ruff` / `compileall` 通过

### 📝 说明
- `jmfav mv` 未在真实账号上执行（会改动现有收藏组织），仅做方法与参数转发单测
- 逐目标 `-c` 的解析与目标去重已单测覆盖，WebUI 端到端下载待实测

## v0.7.32 - 2026-12-11

### ✨ 新增
- **定时域名刷新**：新增 `domain_auto_refresh`（默认关闭）与 `domain_refresh_interval`（默认 21600 秒，范围 1800–86400），开启后按间隔从上游刷新域名并探活；关闭时仅保留候选耗尽后的兜底刷新
- `main.py` 按开关挂载/取消 `state.domain_refresh_task`，插件重载不会留下孤儿任务
- `jmdomain` / `jmtest` 状态行增加「定时刷新：关闭 / 每 N 小时」

### 🧪 测试
- 新增定时循环（到点触发、开关关闭退出）、状态展示、间隔下限、配置解析夹取等 5 项测试
- 全量 146 项 unittest 通过（2.7.15 + 2.7.11）；`ruff` / `compileall` 通过
- 真实环境（HTML 空域名，临时 1 秒间隔）：10.1 秒后触发 `timer` 刷新，`option.client.domain.html` 变为 `comic18j-bubu.com`

### 📝 说明
- 配置了 `domain` 时定时与兜底刷新都会跳过；刷新失败保持旧列表
- `/jmdomain refresh` 手动刷新自 v0.7.31 起可用，本次不变

## v0.7.31 - 2026-12-11

### ✨ 新增
- **域名兜底刷新**：候选域名全部失败（或只剩 1 个候选）时，自动从上游重新获取并探活域名，不必重启进程。API 走域名服务器，HTML 走发布页（过滤 App 下载项）
- 新域名先探活、旧列表追加在后，绝不收窄；只改 `option.client.domain` 并丢弃缓存客户端，登录域名固定（BUG-035）不受影响
- `/jmdomain refresh`：管理员/号主手动刷新；`/jmdomain` 与 `/jmtest` 显示上次刷新时间、触发来源、可用数与探活失败数
- 单飞锁 + 30 分钟冷却，失败风暴不会反复请求上游
- 下载进行中定时/手动刷新只挂起，`get_client()` 在下载结束后应用；候选耗尽触发的刷新立即生效

### 🧪 测试
- 新增 `tests/test_client_refresh.py` 10 项；契约测试新增域名刷新符号断言
- 全量 141 项 unittest 通过（2.7.15 + 2.7.11）；`ruff` / `compileall` 通过
- 真实环境：API 空域名取到 4 条上游域名、2 条探活通过；HTML 空域名取到并启用 `comic18j-bubu.com`

### 📝 说明
- 定时刷新开关（`domain_auto_refresh` + `domain_refresh_interval`）已在 v0.7.32 实现；默认关闭，等价于「仅兜底刷新」

## v0.7.30 - 2026-12-11

### 🐛 修复
- **BUG-036 HTML 模式搜索误报「没有找到」**：镜像搜索页不暴露总数（`JmSearchPage.total` 恒为 0），原逻辑据此直接判空，丢弃了已取回的 80 条。现在 `total <= 0` 视为「总数未知」，改以条目是否为空判空；总数未知时不输出「共 N 条」，下一页提示与越界提示按本页是否取满推断
- **BUG-037 `jmtest` 误报登录态异常**：HTML 客户端登录只写 cookie、不写 `_user_id`。新增 `_login_state_line()`，uid 缺失时回退调用 `get_daily()`，成功即显示「✅ 正常（HTML 客户端不返回 uid）」

### 🧪 测试
- 新增 `tests/test_search.py`（6 项）与登录态回归（3 项）；全量 130 项 unittest 通过（2.7.15 + 2.7.11）
- 真实 HTML 模式（`comic18j-bubu.com`）：`jms 纯爱` / `jma 甘诘留太` / `jmt 純愛` 均返回结果，第 2 页正常；API 模式仍显示总数
- `ruff` / `compileall` 通过

## v0.7.29 - 2026-12-11

### 🐛 修复
- **BUG-035 收藏夹鉴权**：多域名客户端登录后，收藏夹请求可能命中不认当前 cookies 的节点并抛 `AuthExpiredException`。`JmClientManager._login()` 现在从登录响应 URL 提取实际登录域名，把缓存客户端固定到该域名；下载仍使用完整的 `option.client.domain`
- `FavoritesService` 遇到鉴权失败时先刷新登录态，仍失败再切换域名重试；`/jmme` 收藏计数改走 `call_with_auth_retry()`
- `favorite_folder` / `favorite_folder_gen` 调用补齐 `username`，兼容 HTML 客户端（API 客户端忽略该参数）
- 复核结论：BUG-035 的“缺少 username”根因不准确，实际是登录会话与多域名的匹配问题；详见缺陷记录 §31.7

### 🧪 测试
- 新增登录域名固定测试；全量 121 项 unittest 通过（2.7.15 + 2.7.11）
- 真实配置：固定到登录域名 `www.cdngwc.net` 后连续 3 次收藏夹读取成功（total=5）
- `ruff` / `compileall` 通过

## v0.7.28 - 2026-12-11

### 🔧 适配 jmcomic 2.7.15
- **登录过期自动续登**：2.7.15 起登录失效抛 `AuthExpiredException`，不再反复切域名空重试。整本/单章下载捕获该异常后 `refresh_client()` 刷新 `option.auth` 再重试，避免长下载因 cookies 过期直接失败
- 收藏夹新建/重命名/删除/移动、移动端发表/回复评论均为新增能力，现有 `favorite_folder` / `add_favorite_album` / `delete_favorite_album` / `album_pagination` 签名未变；插件暂不接入新写操作（避免内容审核风险）
- `decide_image_save_dir(ensure_exists=False)` 与 `{}` 组合目录规则在真实下载中验证路径仍为 `JM{id}/P{id}_第N话`
- 移除旧 `requests` 后端不影响插件（`/jmtest` 的 requests 探测是插件自身依赖，jmcomic 默认 curl_cffi）
- `docs/jmcomic-CHANGELOG.md` 快照更新到 2.7.15；运行环境 backend 与 `data\site-packages` 升级到 2.7.15

### 🧪 测试
- 新增 `AuthExpiredException` 刷新重试用例；全量 120 项 unittest 通过（2.7.15 安装版 + 2.7.11 源码）
- 真实 API 2.7.15：`1484418` 详情与 `max_page=1` 下载路径/落盘正常
- 契约 16 项、`ruff`、`compileall` 通过

## v0.7.27 - 2026-12-05

### 🔧 适配 jmcomic 2.7.13 / 2.7.14
- 2.7.13：`/chapter` 返回空 `images` 时客户端自动切域名重试；插件 v0.7.25 的 failover / CacheRegistry 清理保留为 ≤2.7.12 兼容层，2.7.13+ 形成双层保护
- 2.7.14：内置 API 域名更新（`cdnutc.club` / `cdnutc.cc` 替代 `cdnhjk.net` / `cdngwc.cc`），插件“自定义域名优先 + 内置静态兜底”自动跟随
- `download_progress` 的 `log_dir` / `enable_log_file` 与 CLI 工作目录回落不影响插件（插件不使用该插件，且显式设置 `dir_rule.base_dir`）
- `docs/jmcomic-CHANGELOG.md` 快照更新到 2.7.14（SHA256 与上游一致）；运行环境 backend 与 `data\site-packages` 均升级到 2.7.14

### 🧪 验证
- 契约 16 项、全量 119 项 unittest 通过（2.7.14 安装版 + 2.7.11 源码）；`ruff` / `compileall` 通过
- 真实 API 2.7.14：`1484418` 详情与 `max_page=1` 下载正常

## v0.7.26 - 2026-11-30

### 🐛 修复
- **BUG-034：整本/ZIP 完整下载仍提示“仍有话缺失”**。上游 `album.page_count` 可能大于各话 `page_arr` 之和（实测 JM1228973：185 vs 175），旧代码用它对账必然误报，并让完整缓存重复走下载检查
- `album_cache_ready()` 改为只按逐章 `chapter_complete()` 判定；`album.page_count` 仅保留用于进度分母，不再参与完整性判断。首页/漫画信息页不读取该字段，文案与话序号不受影响

### 🧪 测试
- 新增专辑页数虚高但逐章完整、任一章不完整两项单测；全量 119 项 unittest 通过（jmcomic 2.7.12 + 2.7.11 源码）
- 真实缓存验证：JM1228973 缓存 175 张、专辑 `page_count=185`，新 `album_cache_ready=True`
- `ruff check .`、`compileall` 通过

## v0.7.25 - 2026-11-30

### 🐛 修复
- **BUG-033：域名切换后仍 0 图**。`failover_domain()` 切换域名时同步清理上游 `CacheRegistry.REGISTRY[option]`，避免 `check_photo` 复用坏节点写下的 `page_arr=[]`
- **域名不再被永久收窄**：切换时保留 `candidates[cursor:]`，候选耗尽恢复完整列表；不再把 `option.client.domain` 固定成单域名
- **`_album_dirs` 按存储根目录隔离**：key 改为 `<storage_root>|<album_id>`，切换 `storage_dir` / 隔离测试时不会命中旧目录；旧 `album_id` key 仍兼容读取

### 🧪 测试
- 新增 CacheRegistry 清理（切换/耗尽）、候选剩余列表、storage 目录隔离测试；全量 117 项 unittest 通过（jmcomic 2.7.12 安装版 + 2.7.11 源码）
- `ruff check .`、`compileall` 通过

## v0.7.24 - 2026-11-30

### 🐛 修复
- **空图片节点自动切换域名**：云端命中返回 HTTP 200 但 `page_arr=[]` 的坏 API 节点时，整本/单章下载不再静默生成 0 图目录并报「找不到漫画目录」。检测到 0 图后按候选域名切换并重试；全部失败时明确提示更换 `domain`
- **自定义域名优先级真正生效**：配置了 `domain` 时 API 优先使用用户列表，末尾追加内置静态域名作为兜底；同时设置 `JmModuleConfig.FLAG_API_CLIENT_AUTO_UPDATE_DOMAIN = False`，避免用户列表恰好等于内置列表时仍被上游自动更新覆盖
- `JmClientManager` 新增 `failover_domain()`：按当前 client 实际域名顺序轮换，写回 `option.client.domain` 并清空缓存客户端

### 🧪 测试
- 新增自定义域名不混内置、自动更新开关、多域名轮换、单章/整本 0 图重试等用例；全量 115 项 unittest 通过（jmcomic 2.7.12，另用 2.7.11 源码复测）
- `ruff check .`、`compileall` 通过

## v0.7.23 - 2026-11-12

### 🔧 适配 jmcomic 2.7.12
- 2.7.12 起客户端内置主站/图床域名失败计数与切换，`advanced_retry` 插件变为 deprecated no-op；`_build_option()` 按 `version_at_least("2.7.12")` 停止注入，2.7.11 及以前保持原行为
- 2.7.12 移除 `JmModuleConfig.DOMAIN_HTML`：`/jmdomain`、`/jmtest` 的 HTML 兜底改用 `getattr`，同时兼容 2.7.11 的 `DOMAIN_HTML` 字符串
- `core/jmcompat.py` 新增 `version()` / `version_at_least()`，后续可安全做上游版本分支
- 上游 `docs/jmcomic-CHANGELOG.md` 快照更新到 2.7.12（与上游文件 SHA256 一致）

### 🧪 验证
- 契约测试新增 2.7.12 断言：`DOMAIN_HTML` 与 `get_html_domain_all_via_github` 已移除
- 2.7.12 真实环境：API `43164` 详情 172 话、第 1 话限 2 页下载成功；HTML `18comic.ink` 的 `1484418` 限 1 页下载成功
- 全量 108 项 unittest 通过（jmcomic 2.7.10 / 2.7.12 各跑一遍），`ruff` / `compileall` 通过

## v0.7.22 - 2026-11-04

### ✨ 新增
- 新增 `storage_dir`：下载图片与 ZIP 可放到独立磁盘（如 `D:\JM`），留空使用默认 plugin_data 目录；历史/订阅等状态文件仍留在默认目录，旧配置不填时行为不变

### 📝 文档与配置
- 修正 README 与 `_conf_schema.json` 中“html 支持分类筛选”的错误描述：插件从未接入 `categories_filter`，两种客户端都没有分类浏览命令
- 重新排列 `_conf_schema.json` 的 46 项配置顺序：连接/下载/打包/访问/交互/文本/搜索/订阅
- 对抗性审计的待办与证伪结论合并到 `docs/维护备忘.md` §十一；审计文档保留为过程记录
- README 修正 `history_max` 默认值（0 → 200）

### 🧪 测试
- 新增 `storage_dir` 覆盖、默认目录与目录创建测试；全量 101 项 unittest 通过（jmcomic 2.7.10 / 2.7.11 各跑一遍），`ruff` / `compileall` 通过

## v0.7.21 - 2026-11-04

### 🚀 优化
- **登录不再阻塞事件循环**：`JmClientManager` 增加 `get_client_async()`，16 处直接在协程里调用的 `get_client()` 全部改为 `await ...`；并修复 `services/download.py` 里 `to_thread(self.client.get_client().get_photo_detail, ...)` 在进线程前就同步登录的求值顺序问题。登录 TTL 到期后，最坏 `request_timeout × client_retry_times` 的阻塞不再冻结整个 bot
- **quota I/O 转线程**：`FileQuotaService` 增加 `file_quota_async` / `record_file_send_async` / `status_text_async`，下载收尾与收藏导出不再同步读写 `send_limits.json`
- **`/jmhis clear` 原子化**：新增 `HistoryService.clear_user()` / `clear_user_async()`，load + del + save 在同一把 `RLock` 内完成，避免与 `add_user_async` 并发时丢失一条历史

### 🧪 测试
- 新增 `tests/test_client_async.py`，并补充 history 清理与 quota 异步包装用例；全量 98 项 unittest 通过（jmcomic 2.7.10 / 2.7.11 各跑一遍），`ruff` / `compileall` 通过

## v0.7.20 - 2026-11-04

### 🐛 修复（审计复核后的 P1 项，详见 `docs/对抗性审计.md`）
- **refresh_option 必然失败**：`PluginSettings` 是 `frozen=True` dataclass，`self.option = ...` 会抛 `FrozenInstanceError`，并被 `core/client.py` 的 try/except 吞掉，导致 jmcomic 换代后 option 实际从未重建。改用 `object.__setattr__` 定向写入，保留其余字段只读
- **history 全量同步读写**：`load` / `save` / `get_user` / `add_user` 增加 `asyncio.to_thread` 包装，`/jmhis` 与下载收尾不再阻塞事件循环；`history_max` 默认从 0（不限）改为 200，避免默认安装下文件无限增长（0 仍表示保留全部）
- **订阅失败无退避**：订阅记录增加 `fails` / `next_check_at`，失败按 `interval × 2^min(fails,4)` 退避、上限 24 小时；成功取到详情后自动清零，避免失效 ID 每周期刷请求和 warning

### 🧪 测试
- 新增 `tests/test_history.py` 3 项、`tests/test_subscriptions.py` 3 项；`tests/test_config.py` 增加真实 `PluginSettings.refresh_option()` 与 `history_max` 默认值断言
- 全量 94 项 unittest 通过（jmcomic 2.7.10 / 2.7.11 各跑一遍），`ruff check .` / `compileall` 通过

## v0.7.19 - 2026-11-04

### 🐛 修复
- 页段文件名第二次修复：v0.7.18 让 `PageUnit.total` 使用服务端总页数，但打包前 `download_runner` 仍按实际图片数执行 `unit._replace(..., total=len(images))`，把 10 又改回缓存页数，`partial` 再次为假，文件名依旧缺少 `_p001-010`
- 新增 `SelectionService.clamp_unit_to_images()`：夹取 `start/end` 时保留 `total = max(unit.total, len(images))`，`download_runner` 改用它
- 实测组合 `plan_pdf_groups → clamp_unit_to_images → file_stem_for_entries` 输出 `JM43164_P001_p001-010`

### 🧪 测试
- `PageUnitTotalTest` 扩到 5 项（新增夹取保留 total、无服务端页数场景）；全量 86 项通过

## v0.7.18 - 2026-11-04

### 🐛 修复
- 修复页段下载的 PDF 命名：`/jm 43164 -c 1:1-10` 之前生成 `JM43164_P001.pdf`，页段范围没体现在文件名里。根因是 `PageUnit.total` 取自「缓存图片数」，页段限流只缓存 1..10，导致 `partial = end < total` 恒为假
- 新增 `SelectionService.photo_page_total()`：优先用服务端 `page_arr` / `page_count` 作为总页数，未知时才退回缓存页数；`expand_page_units()` 的 `total` 改用它，`start/end` 仍按缓存页数夹取避免越界
- 效果：页段请求生成 `JM43164_P001_p001-010.pdf`；整话请求仍为 `JM43164_P001.pdf`；ZIP 内目录名同步带 `_p` 后缀

### 🧪 测试
- `tests/test_selection.py` 新增 `PageUnitTotalTest` 3 项（服务端页数、整话不误标、回退缓存页数）；全量 84 项通过

## v0.7.17 - 2026-11-04

### 🐛 修复
- BUG-030 二次修复：v0.7.16 的 `page_limit` 没有生效，因为 `ensure_photo_downloaded()` 调用 `download_photo_async` 时未传 `downloader=`，库用了默认 `JmAsyncDownloader`，插件的 `before_image` 钩子不参与。现补传 `downloader=ProgressDownloader.current_impl()`
- 新增回归测试 `test_ensure_photo_downloaded_uses_custom_downloader_and_limit`：断言传入自定义 downloader、`control`，且调用时 `_PAGE_LIMIT` 为 `max_page`（旧代码会失败）
- 实测走插件方法限制 3 页下载 `43164` 第 1 话（1390 页），只落盘 `00001~00003`

## v0.7.16 - 2026-11-04

### 🐛 修复
- 修复 BUG-030：`/jm 43164 -c 1:1-50` 等页段请求会拉整话（1390 页）且 `/jmnow` 长时间显示 0/N。新增 `page_limit`（ContextVar）与 `before_image` 跳过逻辑，只下载 1..N 的连续前缀；`ensure_photo_downloaded`/`is_photo_complete` 支持 `max_page`，缓存完整性按上限判定；`download_runner` 按选中页段计算每章最大页（多页段取最大结束页，整话不限）。实测 1390 页章节限制 3 页时只落盘 `00001~00003`
- 修复 BUG-031：`/jmclean` 把历史上写过的目录永久当成活动目录，导致下载过的本子永远被跳过。`_active_album_ids()` 改为只读 `state.active_downloads`（正在下载/打包的任务），`_album_dirs` 仅用于定位缓存目录

### 📝 文档
- `docs/版本与缺陷记录.md`：BUG-030/031 补齐核查结论、修复与验证；新增 §十九
- `docs/测试流程.md`：新增 R21（页段限流、补页、jmclean 活动目录）
- 「上游耦合清单」第 1 条补充 `before_image` 钩子与 `image.skip` 依赖

### 🧪 测试
- `tests/test_download.py` 新增前缀完整性判定与 `_should_skip_image` 边界；`tests/test_maintenance.py` 新增活动目录判定 2 项；全量 80 项通过

## v0.7.15 - 2026-11-04

### 🔧 变更
- 适配 jmcomic 2.7.11：登录态迁移到顶层 `auth`。`_build_option()` 只写账号密码、不再注入 `login` 插件；`JmClientManager` 首次使用与 TTL 到期时调用 `option.login_with_option_auth(force=True)`，把 cookies/user_id 写回 `auth` 后再从 option 重建客户端，避免下载器等新建客户端长时间运行后仍带初始化阶段的旧 cookies
- 2.7.10 及以前自动回退：`JmOption` 没有 `auth` 参数时继续注入 `login` 插件并使用 `client.login()`
- `configured_username()`、`/jmme`、`/jmfav` 改读 `option.auth.username`（缺失时回退旧版 login 插件配置）
- `jmcomic` 最低版本提升到 **2.7.11**；README、帮助文案、requirements 同步

### 📝 文档
- `docs/jmcomic-CHANGELOG.md` 快照更新到 2.7.11
- 「上游耦合清单」新增第 8 条：`option.auth` 与 `login_with_option_auth()`
- `docs/功能对比与上游能力评估.md` 新增 §5.6「2.7.11 的行为变化：登录态写回与 `async_html`」
- `docs/测试流程.md` 新增 R20（登录态写回、TTL 重登、html 模式下载）

### 🧪 测试
- 新增 `tests/test_client_login.py`（7 项）：auth 写回、登录后重建客户端、旧版回退、无凭据跳过、失败提示、`configured_username` 优先级
- 契约测试新增 3 项（`option.auth`、`async_api` 注册、`async_html` 注册）；全量 76 项通过

## v0.7.14 - 2026-10-30

### 🐛 修复
- 修复 BUG-029：`/jm`、`/jmzip` 的批量目标不支持中文全角逗号，`/jm 275013，1484418` 只下载第一个目标且汇总显示 1/1。新增 `core/parsing.split_targets()`，用 `re.split(r"[,，]")` 同时识别中英文逗号并过滤空白项；`download_runner` 与 `SelectionService` 共用同一实现

### 📝 文档
- `docs/功能对比与上游能力评估.md` §9 拆出「9.1 升级操作顺序（照做）」五步法：契约测试 → CHANGELOG 对比 → 耦合清单核对 → R16–R19 回归 → 覆盖快照
- `docs/上游能力与插件选型.md` §11.1 改为指向上述顺序，避免两处内容漂移
- `docs/版本与缺陷记录.md` 补齐 BUG-029 核查结论与修复记录（§十七）

### 🧪 测试
- `tests/test_selection.py` 新增中文逗号拆分用例（含重复逗号、前后空格、`a1/p2/JM3` 前缀、空串）；全量 66 项通过

## v0.7.13 - 2026-10-30

### ✨ 新增
- 新增 `tests/test_upstream_contract.py` 契约测试（13 项）：覆盖 `get_album_detail(allow_redirect=)`、`JmAlbumDetail.series_id/is_favorite/liked`、`DownloadControl`、`download_album_async(control=)`、`JmAsyncDownloader` 四个钩子、签到内部接口、`JmOption.construct()` 合并语义、`JmModuleConfig` 域名属性等。升级 jmcomic 时先跑它，能提前发现断点

### 🔧 变更
- `option` 构建改为「只覆盖必要字段」：依赖 `JmOption.construct()` 与上游默认配置深度合并，删掉照抄默认值的行与 `yaml.dump → create_option_by_str` 序列化往返，`dir_rule.base_dir` 直接写进配置
- `/jmcheckin` 改为优先调用库 `daily_checkin()`，仅在库对空 `data` 解码失败时回退到兼容解析；上游修好后自动受益
- 下载进度钩子加保护：上游钩子改名或改签名时只记警告并跳过，不再让整本下载失败
- 移除未使用的耗时字段：`holder["duration"]`、`ensure_photo_downloaded` 的耗时返回值、`DownloadResult.duration` 读取全部删除；README 同步删除「下载耗时统计」说明

### 📝 文档
- `docs/上游能力与插件选型.md` 新增「十一、上游耦合清单（升级必查）」，列出 7 处上游内部依赖、断点表现与升级操作顺序
- `docs/功能对比与上游能力评估.md` 升级清单加入契约测试步骤
- `docs/测试流程.md` 新增 R18（签到库优先、option 等价、钩子降级）

### 🧪 测试
- 新增契约测试 13 项、签到「库优先 + 兜底 + 登录错误不回退」3 项；全量 65 项通过，`ruff check .` 通过

## v0.7.12 - 2026-10-30

### 🐛 修复
- 修复 BUG-027：升级 jmcomic 2.7.10 后 `/jmv`、`/jmlist`、`/jmc`、`/jm` 等全部报 `不支持的类型: JmAlbumDetail`。根因是 AstrBot 桌面版加载插件依赖时会重新执行 `data/site-packages/jmcomic`，使同一进程存在两代 jmcomic，插件持有的旧代 client 与库内部延迟导入解析到的新代类 `issubclass` 判假
- 新增 `core/jmcompat.py` 运行时兼容层：`module()` / `generation()` / `attr()` / `exceptions()` / `is_exception()` 一律在调用时取当前代 jmcomic 模块与类
- `JmClientManager` 检测到 `jmcomic` 模块换代后自动重建 option 与客户端；新增 `current_option()` 供下载链路取当前代配置
- `ProgressDownloader` 改为按代生成 `JmAsyncDownloader` 子类（`current_impl()`），避免下载器基类跨代
- `services/download.py`、`services/selection.py`、`services/checkin.py`、`handlers/system.py`、`core/config.py` 全部改为调用时取当前代模块/类，异常判定不再跨代漏判

### 🧪 测试
- 新增 `tests/test_jmcompat.py`（6 项）：换代检测、当前代属性读取、异常类元组、跨代 `is_exception` 行为
- 新增 `tests/test_client_generation.py`（4 项）：换代前不重建、换代后重建一次、跨代异常识别；全量 50 项通过

## v0.7.11 - 2026-10-30

### 🐛 修复
- 适配 jmcomic 2.7.10 的 `get_album_detail` 自动重定向：新增 `get_album_detail_compat()`，`/jmv`、`/jmlist`、`/jmc`、`/jmsub` 与下载目标识别统一传 `allow_redirect=False`，恢复「输入章节 ID 时提示所属漫画」的行为，不再静默展示父本
- `/jmstop` 改用 `DownloadControl` 协作式取消：先置位取消信号再取消 asyncio 任务，整本与单章下载都能尽快停止，减少无效流量和半成品文件
- `/jmv` 展示收藏/点赞状态（仅在为真时显示，避免 HTML 客户端把未知误报成未收藏）

### 🔧 变更
- 章节 ID 识别优先使用 jmcomic 2.7.10 新增的 `series_id`，`authors/tags == filename` 与首项 `photo_id` 降级为兜底判断
- 文档整理：`REFACTOR_PLAN.md`（已完成的重构计划）删除；`开发文档与修复日志.md` 拆分为 `上游能力与插件选型.md`、`版本与缺陷记录.md`、`维护备忘.md`；`精读分析与优化建议.md` 的遗留结论并入选型文档后删除
- 新增 `docs/功能对比与上游能力评估.md`，记录插件与 jmcomic 2.7.10 的能力矩阵与升级检查清单

### 🧪 测试
- 新增 `tests/test_catalog.py`：覆盖 `allow_redirect=False` 传参、旧版/HTML 客户端回退、`series_id` 章节判定与父本提取

## v0.7.10 - 2026-10-30

### 🔧 变更
- `jmcomic` 最低版本提升到 2.7.10：该版本修复了移动端简体中文“今天已经签到过了”和网页端 `{"error": "finished"}` 未识别为重复签到的问题
- 帮助、README、测试流程中的依赖版本说明同步为 2.7.10
- `send_interval` 默认值 1.5 → 5 秒
- `pdf_page_limit` 默认值 200 → 100，配置上限 2000 → 500
- `zip_page_limit` 默认值 300 → 200，配置上限 2000 → 500

### 🐛 修复
- 修复 `/jmcheckin` 在服务端返回 `{"code": 200, "data": []}` 时误报“签到失败”的问题；空 data 且无 errorMsg 时按“今日已签到”处理
- `/jmcheckin` 在签到日历已显示今天签到时直接返回已签到结果，不再重复请求签到接口
- 签到判重关键字兼容 jmcomic 2.7.10 的 `DAILY_ALREADY_CHECKED_IN_KEYWORDS` 类字段

## v0.7.9 - 2026-10-24

### ✨ 新增
- 新增 11 个配置项：`request_timeout`（请求超时）、`client_retry_times`（请求重试）、`download_retry_times`（下载重试次数）、`download_retry_interval`（下载重试间隔）、`login_ttl_minutes`（登录态缓存）、`max_batch_targets`（单次批量目标上限）、`send_cover`（详情默认发送封面）、`confirm_timeout`（危险操作确认有效期）、`subscription_push_limit`（订阅推送话数上限）、`page_turn_keyword_enabled`（文字“下一页”开关）、`include_info_page`（PDF 信息页 / ZIP 漫画信息.txt）
- `max_batch_targets` 默认 0 表示不限制；超限时直接拒绝批量命令，不开始下载
- `send_cover=false` 时 `/jmv` 全局不发送封面，单次 `-pic` 选项仍然有效
- `include_info_page=false` 时 PDF 不加信息首页、ZIP 不附 `漫画信息.txt`，PDF 文档标题属性仍保留

### 🔧 变更
- `/jmclean` 与 `/jmfav export` 的二次确认时长改由 `confirm_timeout` 控制，默认仍为 30 秒
- 登录态、请求超时/重试、下载重试和订阅推送条数不再硬编码，均可在配置页调整
- `page_turn_keyword_enabled=false` 只关闭纯文本“下一页/下页”，`/jmnext` 始终可用

## v0.7.8 - 2026-10-22

### ✨ 新增
- 群白名单 `enabled_groups`：按群号限制插件使用；`allow_group=false` 时所有群禁用，否则再按白名单过滤，私聊不受影响
- `jms` 纯数字查详情：`numeric_search_as_album` 开启后，`/jms <纯数字>` 直接显示漫画详情，默认开启
- 收藏夹 CSV 导出：`/jmfav export [文件夹id]`，仅号主可用，无加密/无密码；首次输入提示，30 秒内再次输入相同命令才执行
- 订阅更新推送：唯一入口 `/jmsub`，支持 `/jmsub <漫画id>`、`/jmsub list`、`/jmsub del <漫画id>`；默认每 3600 秒检查一次，用 `photo_id` 快照对比新增话并推送到订阅会话
- `/jmhis -all [页码]`：管理员可按页查看全部成员下载历史，每个用户每页固定 10 条，页码与 `-all` 可任意顺序
- `/jmnow`：查询自己当前下载的 JMID、已完成/总页数和未完成页数；没有下载时返回“当前还没有下载”
- `/jmnow -all`、`/jmstop -all`：AstrBot 管理员查看/停止所有用户正在进行的下载，管理员校验与 `/jmhis -all` 一致（`all` 不带横线也可）；非管理员使用返回“只有管理员可以使用”
- `/jmnext` 与“下一页/下页”：列表、搜索、评论、历史、排行榜发出后，可在 `page_turn_timeout` 秒内自动翻页；没有会话时静默或提示超时
- `jmv` / `jmlist` 话列表页数：只对当前可见话（`jmv` 前 10 话、`jmlist` 当前页 10 话）请求 `/chapter` 详情补页数，结果写入 album `metadata.json`，后续查看不再重复请求
- 话页数后台预取 `page_prefetch_pages`：默认 2 页、范围 0-5；当前页返回后后台继续预取之后 N 页，`0` 关闭；同一漫画只跑一个后台任务，前台/后台共享同一话的 inflight 请求
- `/jm <id> -latest N`、`/jmzip <id> -latest N`：只下载最新 N 话，N 超过总话数时自动夹取；仅支持漫画 ID，与 `-c` 互斥
- `/jmdisk`：查看下载缓存、ZIP/CSV 临时目录占用（管理员/号主）
- `/jmclean [天数|all]`：清理图片缓存，保留 `metadata.json`（话页数缓存仍可用），30 秒内二次确认；活动下载目录自动跳过
- `/jmtest`：诊断配置域名、代理和登录态（管理员/号主）
- 最小单元测试 `tests/`：覆盖 parsing、selection、text、quota、pagination、maintenance，使用标准库 `unittest`
- `page_turn_timeout` 配置：默认 60 秒，0 表示关闭自动翻页会话

### 🐛 修复
- 修复 `jms` 多空格关键词被拆成“关键词 + 非法参数”的问题；`_parse_search_args` 改为从末尾识别页码/排序，其余片段合并为完整关键词
- 修复 PDF 分册只有第一册带漫画信息页的问题；现在每个分册都会生成信息页（不计入页数上限）
- 修复 `jmhis -all` 没有分页、会截断消息的问题；现在按用户分页，少于一页的用户明确显示“本页 0 条”
- 修复 `-c`/`-latest` 下载时 `/jmnow` 进度恒为 0 的问题；下载前补齐选中话真实页数，`selected_total` 与逐章 `done_pages` 正常累加
- 修复 `jmv` 封面被 QQ 官方图片审核判定为“消息内容违规”的问题；封面先转为 PDF 再走文件通道，文件名为 `JM{漫画id}_封面.pdf`，`-pic` 仍然不发封面（本次只改封面，标题文本不变）

### 🔧 变更
- BUG-013 A 版消息压缩：`/jm`、`/jmzip` 移除逐章下载、缓存命中、开始打包、打包完成和重复进度消息，只保留开始状态、文件消息及必要的失败/限额提示；收尾汇总在预算允许时合并为一条，QQ 官方被动消息预算不足时省略
- 移除可见进度条和 `progress_step` 配置；内部 `ProgressDownloader` 状态保留，供 `/jmnow` 查询
- `jmv` / `jmlist` 章节行改为 `第n话 [JM章节id] 原标题（N页）`，接口不返回页数时省略后缀；话列表按当前可见页补齐页数并缓存
- 分页会话按用户 + 会话隔离，每次翻页后重新计时；`page_turn_timeout=0` 时关闭
- 文档同步说明 `/jmnext` 仅做翻页，不实现消息队列或自动补发
- 所有命令入口统一接入群权限检查，修复此前 `allow_group` 只覆盖部分命令的问题
- 下载文件命名统一为 `JM{漫画id}_P{话序号}`：多话连续用 `P031-P035`，非连续用 `P031,P035,P040`，页段后缀改为小写 `_p001-010`
- 缓存目录改为 `JM{漫画id}/P{章节id}_第N话/图片`；旧版 `P{章节id}` 目录在读取时自动迁移
- ZIP 内每个话目录统一为 `P{章节id}_第N话`，单话 ZIP 也包一层目录；页段目录追加 `_p起始-结束`
- `jmv` / `jmlist` 章节列表统一为 `第n话 [JM章节id] 原标题（N页）`，并增加“网站话序号 vs 漫画原标题”的说明
- `jmlist` / `jmhis` 分页统一使用 `per_page` 配置；`jmhis -all` 例外，每用户每页固定 10 条
- 用户可见文案统一将计数用“章”改为“话”（命令参数、章节 ID 等术语保留）
- 新增 `subscribe_interval` 配置（0=关闭后台检查）
- 内部结构重构：`main.py` 从 5103 行拆为 `core/`（配置/客户端/状态/下载器/模型）、`services/`（业务能力）、`handlers/`（命令域）、`ui/`（帮助文案），`main.py` 只保留注册、组装与命令包装；命令名、别名、配置、缓存目录、输出文件名与消息策略均未变
- 版本保持 `0.7.8`，同步帮助、`metadata.yaml`、README、测试流程和开发文档
- 配置默认值调整：`pdf_page_limit` 100→200、`numeric_search_as_album` false→true，配置页 hint 同步
- 敏感词表整理：修正 `肉便器`/`潮吹`/`幼女`/`猿系` 等拼音，日文假名统一改为对应中文拼音，长词优先匹配，补充高风险词并移除低风险词（共 106 条）
- 依赖补充 `PyYAML`；移除误提交的 AstrBot 运行残留 `data/`，`.ruff_cache/` 等加入 `.gitignore`
- 并发稳定性：`JmClientManager` 的缓存检查、登录、TTL 刷新和失效清理统一加线程锁，避免订阅线程与命令协程重复登录
- 状态文件可靠性：`history.json`、`send_limits.json` 改为进程内锁 + `tmp + os.replace` 原子写
- PDF 打包：`img2pdf` 改用 `outputstream` 流式写入，避免整个 PDF 以 bytes 常驻内存；旧版不支持时自动回退

### ✅ 验证
- `py_compile main.py`、`_conf_schema.json` JSON 校验通过
- 既有 v0.7.3 / v0.7.5 / v0.7.6 / v0.7.7 回归测试通过
- 新增测试覆盖群白名单、CSV 导出与去重、订阅快照读写、`jms` 纯数字分支、`jms` 多空格关键词解析、收藏夹导出二次确认、`/jmsub` 订阅/列表/取消
- 新增 BUG-006～012 测试：每个 PDF 分册信息页、统一命名、`jmv`/`jmlist` 格式、`jmhis -all` 分页与 0 条显示、缓存目录迁移、ZIP 单话目录、`per_page` 分页
- 新增 BUG-014 封面回归测试：`jmv` 封面转为 PDF 后使用 `Comp.File`，文件名为 `JM{id}_封面.pdf`，发送后临时文件清理
- 新增 BUG-013 测试：章节行页数/页数未知、`/jmnow` 无任务与进度、`/jmnext` 翻页会话与超时、`progress_step` 已移除、消息压缩后不再发送逐章/打包/收尾冗余消息
- 新增 `/jmnow -all`、`/jmstop -all` 管理员分支测试：非管理员拦截、全部任务汇总、最多展示 20 个用户
- 新增敏感词测试：长词优先、繁简双写、日文假名转拼音、自定义词表增删；`ruff check` 与 `compileall` 通过

## v0.7.7 - 2026-10-21

### 🐛 修复
- 修复整本下载进度推送从未生效：`before_album` 改用 `album.page_count` 作为总页数，不再依赖此时尚未拉取的章节 `page_arr`
- 进度改为默认每约 10% 推送一次，并增加 60 秒慢速心跳；消息带 10 格进度条和章节粒度（如 `第3/4章`）
- 新增 `progress_step` 配置（0=关闭，默认 10），避免快下载刷屏，也避免慢下载长时间无消息

### ✨ 新增
- 请求级域名重试：接入 jmcomic 内置 `advanced_retry`，同步请求按历史失败次数排序域名并轮询切换；整本下载保留原有 3 次外层任务重试，已下载图片继续复用缓存
- HTTP/SOCKS5 代理：新增 `use_proxy` / `proxy_url`，映射到 jmcomic 的 `client.postman.meta_data.proxies`；关闭时显式传空代理，避免系统代理环境变量干扰
- 补充 `PySocks` 依赖

### 🔧 变更
- 版本升级到 `0.7.7`，同步帮助、`metadata.yaml`、README、测试流程和修复日志
- 新增进度、请求级重试、代理相关测试项与回归验证

## v0.7.6 - 2026-10-21

### 🐛 修复
- 修复 `jmv` / `jmlist` / `jmc` 输入章节ID时提示不含父漫画ID的问题；优先从畸形 album 首项提取，失败时用章节详情兜底，提示会直接给出 `/jmv 父漫画ID`
- 修复同一章节多个不连续页段被 `min/max` 合并成连续范围的问题；仅合并重叠或相邻页段，保留 `1-5`、`10-15` 这类独立页段
- 修复限额中断后的续传表达式同样合并不连续页段的问题；`-c 31:1-5,31:10-15` 中断后可准确续传剩余页段
- 同一章节多个页段打包时继续使用 `JM章节ID_章节标题` 文件名，每个页段单独追加 `_P起始-结束`，不会退化成漫画ID文件名
- 下载时按章节去重，同一章节多个页段只下载一次，避免重复请求和“刚下载却提示已有缓存”

### 🔧 变更
- 补充章节ID父漫画识别：除 `authors/tags=['filename']` 外，畸形 album 首项 `photo_id` 与输入ID不同也判定为章节ID
- 版本升级到 `0.7.6`，同步帮助、`metadata.yaml`、README、测试流程和修复日志

## v0.7.5 - 2026-10-21

### ✨ 新增
- 缓存元数据：每本漫画根目录和每个章节目录新增 `metadata.json`，保存原始标题、转换后标题、作者、标签、章节号、页数和更新时间；写入失败不会影响下载
- ZIP 根目录新增 `漫画信息.txt`，包含漫画标题/ID/作者/标签和本次打包的章节列表
- PDF 写入标题、作者、主题、关键词等文档属性，并在每个下载目标的第一册前生成一张标题封面
- 标题封面不计入 `pdf_page_limit`；找不到中文字体时跳过封面，但保留 PDF 文档属性

### 🔧 变更
- 缓存目录改为纯 ID：`JM{漫画id}/P{章节id}/图片`，标题不再参与目录名，从根源避免 Windows MAX_PATH 超限
- 移除 `SafeDirRule` 长路径截断逻辑；旧版标题目录仍可兜底查找，但新下载写入纯 ID 目录，不再新建标题目录
- ZIP 内多章目录仍为 `章节标题_第XXX章`，标题优先从章节元数据读取
- 版本升级到 `0.7.5`，同步帮助、`metadata.yaml`、README、测试流程和修复日志

## v0.7.4 - 2026-10-21

### 🐛 修复
- 修复搜索第 9 页起“第X-Y条”范围显示错误，以及超大页码被上游夹到末页后仍展示旧数据的问题
- 修复 `jmv` / `jmlist` 传入章节 ID 时展示父漫画错乱字段的问题，改为明确提示“这是章节ID，请用 /jm 下载”
- 修复 `jmc` 对无效 ID 显示“评论共0页”的问题；0 评论漫画改为显示“还没有评论”
- 修复 `jmv` 更新日期始终显示“未知”：无更新日期时回退发布日期，两者都没有则省略该行
- 修复长标题导致 Windows MAX_PATH 超限、章节无法下载的问题：缓存目录按 ID 前缀限长，仍可精确查找
- 修复 CDN 瞬时 502 导致整本下载整批作废的问题：自动重试，仍失败时发送已完成章节并保留缓存
- 修复批量下载中漫画与其章节同时出现时重复发送同一文件的问题
- 修复专辑目录存在但章节不全时被误判为完整缓存、产出残缺 PDF 的问题
- 修复章节名含 `.zip`/`.pdf` 时生成 `.zip.zip` / `.zip.pdf` 双扩展名的问题
- 修复非连续章节 `-c 31,35,40` 文件名误标为 `031-040` 的问题，改为 `031,035,040`

### 🔧 变更
- 输出文件名不再拼接漫画标题：单章为 `JM{章节id}_{章节标题}`，多章为 `JM{漫画id}_{章节号列表}`；缓存目录仍保留漫画标题
- 配置默认值同步为 `pdf_page_limit=100`、`history_max=0`、`daily_file_limit=0`、`hourly_file_limit=0`，并修正配置页 hint 中的旧默认值
- 搜索无结果时统一提示“没有找到与「关键词」相关的漫画，请换个关键词试试”
- 版本升级到 `0.7.4`，同步帮助、`metadata.yaml`、README、测试流程和修复日志

## v0.7.3 - 2026-10-21

### ✨ 新增
- PDF 单章超页自动切分：单章超过 `pdf_page_limit` 时按页切成多册，不再生成一个超大 PDF（例如 500 页 → 200+200+100）
- ZIP 页数上限 `zip_page_limit`：默认 300 页；单章超限按页切分，多章 ZIP 同时受章数和页数约束
- 页段续传：`-c 5:201-` / `-c 5:201-400`，限额中断后只补发剩余页段，不重发已发送的册；章节 ID 目标用 `-c 1:201-`
- 历史保留条数支持 `0`：保留所有历史
- 每日/每小时文件上限支持 `0`：不限制

### 🔧 变更
- PDF 改为“整章优先，仅超限单章按页切分”，超限章最后一段页段可与后续小章节合装
- ZIP 分组改为“最多 `zip_group_size` 章，且不超过 `zip_page_limit` 页”
- 单章/多章页段文件名带 `_P起始-结束`，ZIP 内页段目录名同步标注
- 下载次数调侃默认关闭（`tease_enabled` 默认 `false`）
- 限额提示与 `/jm help` 显示“不限”，`/jmhis` 与帮助同步页段续传说明
- 版本升级到 `0.7.3`，同步 `metadata.yaml`、README、配置说明和修复日志

### 🐛 修复
- 修复只有一章但该章页数远超上限时 `pdf_page_limit` 不生效的问题
- 修复限额中断提示只给章节范围、导致续传重发整章前几册的问题
- 修复 `history_max`、`daily_file_limit`、`hourly_file_limit` 无法设为 0 的问题

## v0.7.2 - 2026-10-21

### ✨ 新增
- `/jmstop`：停止当前用户正在进行的下载，不影响其他用户
- `/jmhis [页码]`：下载历史分页，每页 20 条
- PDF 与 ZIP 合并规则分开：`pdf_page_limit` 按页数分册，`zip_group_size` 按章数合并
- 多章 ZIP 内目录名改为 `章节标题_第031章`，章节号放在最后

### 🔧 变更
- 打包完成提示改为显示文件大小和预计发送耗时，不再只写“准备发送”
- 所有下载（整本/选章/批量/单章）都会检查图片缓存，命中时输出提示
- PDF 合成优先使用 img2pdf，并增加 reportlab 逐页回退（两者均写入 requirements），降低大 PDF 内存崩溃概率
- 版本升级到 `0.7.2`，同步帮助、配置说明和文档

### 🐛 修复
- 搜索命令的页码/排序参数严格校验：`0`、负数、字母、特殊符号不再静默回退或崩溃
- `/jmlist`、`/jmc`、`/jmrank` 的非法页码改为明确中文提示
- `/jmv` 非法选项和非法漫画 ID 改为明确提示；分隔线缩短为 15 格并补充下载提示
- `/jm`、`/jmzip` 的倒置范围和非法章节符号不再崩溃，倒置范围自动纠正并提示
- `/jmfav` 负数/非法文件夹 ID、缺少 `add/del` 漫画 ID 时给出提示
- `/jmrand` 日榜为空时自动尝试周榜/月榜，关键词无结果时给出明确提示

## v0.7.1 - 2026-10-20

### 🔧 变更
- `/jmzip` 改为与 `/jm` 相同的分组逻辑：整本、批量和 `-c` 选章都按 `pdf_group_size` 合并 ZIP（默认每 5 章一个），多章 ZIP 内按章节目录保存
- `/jmphoto` 改为 `/jm` 的兼容别名，`/jmphoto <id>` 与 `/jm <id>` 同级同功能
- `/jmv` 去掉简介和相关推荐，改为分隔线卡片布局；章节列表最多显示前 10 章
- `/jmv` 选项精简为 `-author`、`-work`、`-role`、`-tag`、`-pic`，移除 `-desc`、`-related`
- 下载提示统一：每个目标先提示开始下载和输出格式，缓存命中后同样提示，生成文件前提示“开始打包，共 N 页，准备发送”
- 帮助文本的 QQ 文件限额改为读取实际配置值，排行榜补充页码说明

### 🐛 修复
- 全局输出敏感词过滤：除 `/jmcheckin`、`/jmme`、`/jmfav`、`/jmwhoami` 外，所有命令文本都会先做繁简/敏感词转换，避免查询词和提示语触发 QQ 违规
- `/jms`、`/jma`、`/jmt`、`/jmr`、`/jmw` 的下一页提示改为对应命令，并保留排序参数
- `/jmv` 指定选项时，查询提示会显示“（不带角色）”等说明
- 修复 `/jmcheckin`、`/jmme` 因缺少本机签到状态方法而报 `savecheckin_state/loadcheckin_state` 不存在
- `/jmhis -all` 不再每人只显示 5 条，改为显示全部记录（超长时才截断）
- `/jmupdate` 只输出最新版本更新日志

### 📝 文档
- `README.md`、`_conf_schema.json`、`metadata.yaml`、`/jm help` 同步到 v0.7.1
- README 修正分页条数、数据/配置目录和 QQ 限额说明
- README 和帮助明确 `/jmwhoami` 所有人可用，只有签到/用户信息/收藏夹需要号主权限

## v0.7.0 - 2026-10-20

### ✨ 新增
- 下载体系重做：
  - `/jm <漫画id>` 下载整本，所有多章漫画按后台 `pdf_group_size` 合并 PDF（默认每 5 章一个）
  - `/jm <章节id>` 自动识别为单章，不必再区分漫画/章节 ID
  - `/jm <id> -c 31`、`-c 31-40`、`-c 31,35,40` 选择章节，选中的多章也按后台设置合并
  - `/jmzip` 替代 `/jmpdf`，整本下载时每章一个 ZIP（方案 Z2），支持章节选择和批量
  - `/jmphoto` 支持 `id1,id2,id3` 批量单章 PDF；误传漫画 ID 时会提示查看章节
  - 支持 `a123` / `p123` 前缀强制按漫画/章节解析
- 号主权限（方案 B）：`owner_ids` 配置号主 ID，`/jmcheckin`、`/jmme`、`/jmfav` 仅号主可用；`/jmhis -all` 仍仅 AstrBot 管理员可用
- `/jmwhoami`：查看自己的发送者 ID、是否管理员、是否号主，方便配置 `owner_ids`
- QQ 文件限额：默认每日 100 个、每小时 50 个，本地持久化计数；超限时停止发送，提示剩余数量并给出 `-c` 继续命令
- 下载文件名：
  - 单章：`JM{章节id}_{漫画标题}_{章节标题}.pdf/.zip`（标题相同自动去重）
  - 多章合并：`JM{漫画id}_{漫画标题}_{起始章}-{结束章}.pdf`

### 🔧 变更
- 优化插件配置页：长说明拆成“短标题 + `hint` 详细说明”，数值项增加滑杆，客户端类型改为下拉选择，避免设置项文字被遮挡
- 取消 `/jm` 的 `-g` 参数，PDF 合并章数统一由配置项 `pdf_group_size` 控制，默认 5；所有多章漫画（含 `-c` 选章）都按该设置合并
- 下载目录改为 `JM{漫画id}_{漫画标题}/P{章节id}_{章节标题}/`，空章节名也不会和其他章节撞目录
- 删除 `/jmlong`：PNG 长图体积远大于 PDF/ZIP，AstrBot 开启图片压缩时还会压糊/损坏，需要的用户请用 `/jm <章节id>`
- 删除 `/jmpdf`，统一由 `/jm`（PDF）和 `/jmzip`（ZIP）承担
- 发送 PDF/ZIP 后增加可配置间隔（默认 1.5 秒），降低触发平台频率限制的概率

### 🐛 修复
- 章节列表里章节名为空时，单章/整本下载不再把多个章节写进同一个目录
- 整本下载失败时给出明确错误，不再只提示“找不到目录”

## v0.6.4 - 2026-10-20

### ✨ 新增
- `/jmlist <漫画id> [页码]`：单独查看漫画全部章节，每页 20 章，显示章节 ID，方便 `/jmphoto` 单章下载
- `/jmv` 新增 `-pic` 选项：不发送封面（默认发送；与 `-role` 等“去掉某字段”语义一致）
- `/jmlist` 增加 QQ 消息违规检测：
  - 直接发送时捕获平台 `消息内容违规` 异常并提示
  - 兜底读取 `backend.log` 新增内容，检测平台静默拦截
  - 章节标题统一做敏感词转拼音

### 🐛 修复
- `/jmlist` 章节名为空时显示“第N章”，避免出现空标题

## v0.6.3 - 2026-10-20

### ✨ 新增
- `/jms`、`/jma`、`/jmt`、`/jmr`、`/jmw` 搜索结果显示总结果数
- `/jmhis -all`：管理员查看全部成员的下载历史（每人显示最近5条）
- 敏感词转拼音覆盖所有动态输出：标题、作者、原作、角色、标签、简介、相关推荐、章节名、文件夹名、评论昵称/内容、下载历史、PDF/ZIP 文件名
- `/jmdomain` 同时显示 API 与 HTML 两套域名，并移除代码内硬编码的备用域名

### 🐛 修复
- `/jmcheckin`、`/jmme` 连续签到显示“获取失败”：jmcomic 的 `AdvancedDict` 不是 `dict` 子类，改为读取 `src_dict`；实测今日已签、昨日漏签时正确显示 1 天
- 连续签到跨月时用本地 `checkin_state.json` 续算，避免 API 只返回当月日历导致断档
- `/jmfav del` 未收藏的漫画被自动收藏：操作前先查 `album.is_favorite`，未收藏直接提示；`add` 已收藏时也不会反向移除
- `/jmfav add/del` 操作后自动显示当前收藏夹内容
- `/jmc` 回复格式优化：回复用 `↳` 标记并显示“回复 @对象”，限制单条消息长度，避免刷屏
- 评论昵称、文件夹名等此前遗漏的敏感词转换

### 🔧 变更
- 移除自定义调侃语录配置 `custom_teases`，保留内置语录

## v0.6.2 - 2026-10-20

### 🐛 修复
- 修复 `/jm`、`/jmpdf`、`/jmlong`、批量下载「下载完成但找不到漫画目录」：`dir_rule` 显式设为 `Bd/JM{Aid}_{Atitle}/Pname`，目录名带漫画ID，不再依赖默认 `Bd_Pname`（只有标题）导致按ID找不到目录
- 下载过程记录图片实际保存的漫画根目录，`_find_album_dir` 优先使用该目录，并校验目录内确有图片，避免把空目录/半成品当成已下载
- 修复批量下载实际成功却提示「下载失败」：目录查找失败不再误判（同一根因）
- 修复 `/jmc` 超页判断：拿到总页数后立即拦截 `page > page_count`，上游重复返回第一页内容时直接提示「已到最后一页」；页码超过总页数时不再渲染重复评论
- 修复 `/jmcheckin`、`/jmme` 签到状态：API 客户端没有 `oldStep`/`error` 字段，连续签到天数改为从 `record` 签到日历逐日反推；今日是否已签按当天日期判断；签到成功后重新拉取一次状态
- `/jmme` 额外显示签到活动进度（`currentProgress`）

### 📝 文档
- README 补充缓存目录、签到状态、评论超页说明
- `docs/开发文档与修复日志.md` 新增 v0.6.2 根因、修复与验证记录
- `/jm help` 版本号与命令说明同步更新

### 📦 依赖
- `requirements.txt`：jmcomic 最低版本由 2.7.0 提升到 2.7.9（插件实际依赖 `DownloadResult.duration`、`album_pagination` 和签到接口，旧版本会运行失败）
- 帮助/README 版本说明修正：评论翻页需 2.7.3+，下载耗时需 2.7.4+，删除收藏需 2.7.6+，每日签到需 2.7.7+
- `metadata.yaml`：简介与标签补全（搜索、评论、长图、签到、收藏等）

## v0.6.1 - 2026-10-20

### 🐛 修复
- 修复下载失败：`ProgressDownloader` 改为继承 `JmAsyncDownloader`（适配 jmcomic 2.7.9+ 异步下载器架构），钩子方法异步化，`/jm`、`/jmpdf`、批量下载恢复正常，不再报 "object does not support the asynchronous context manager protocol"
- 修复签到失败：新增 `_new_logged_client()`，签到/用户面板/收藏夹/搜索命令创建客户端时主动 login，解决 "签到需要传入 user_id 参数，或者先调用 login 方法"
- 修复收藏夹 401 未登录：登录态在每次命令调用时主动刷新，登录失败给出明确提示（检查账号密码/镜像域名），不再静默
- 搜索未登录/镜像异常时提示更明确，不再出现模糊的 `KeyError: 'code'`

## v0.6.0 - 2026-10-19

### 🔥 架构升级
- 客户端从 HTML 切换为 API（移动端接口），解锁收藏添加、评论翻页、签到等此前因 HTML 客户端限制而做不通的功能
- 新增「客户端类型」可配置项：api（默认，功能全）/ html（支持分类筛选），在插件配置页自由切换
- 异常处理细化：区分「查无此本」「网络失败」「部分下载失败」「下载取消」等场景，用户提示更友好
- HTML 客户端下，收藏增删、评论翻页等 API 专属功能会自动提示降级

### ✨ 新增功能
- 下载进度实时推送：大文件下载时每3秒反馈进度百分比
- 批量下载：`/jm id1,id2,id3` 一次下载多本，失败单独提示
- 单章节下载：`/jmphoto <章节id>` 下载单个章节，详情页新增章节列表
- 长图导出：`/jmlong <id>` 下载并合并为长图 PNG，手机直接看图
- 每日签到：`/jmcheckin` 签到领金币经验，显示连续签到天数
- 用户面板：`/jmme` 显示用户名、签到状态、收藏数
- 评论翻页：`/jmc <id> [页码]` 支持翻页，展示回复楼、剧透标记、点赞数、时间
- 收藏夹文件夹分类：`/jmfav` 列出文件夹，`/jmfav <id>` 查看内容
- 添加/删除收藏：`/jmfav add <id>` / `/jmfav del <id>`（API 客户端支持）
- 详情页增强：新增简介、发布日期、喜欢数、观看数、相关推荐

### ⚡ 优化
- `/jmdomain` 改用 API 客户端域名列表，自动更新
- 帮助文本全面更新，包含所有新命令，底部显示当前客户端类型
- 版本号统一升级至 v0.6.0
- jmcomic 版本兼容：DownloadCancelledException 用 try/except 导入，签到/删除收藏用 hasattr 检测，低版本友好提示而非崩溃
- 推荐 jmcomic >= 2.7.9（签到/删除收藏需要）

## v0.5.2 - 2026-10-19

### ⚡ 优化
- 新增「简繁双搜索」配置项，默认开启，自动同时用简/繁体关键词搜索，避免漏结果

## v0.5.1 - 2026-10-19

### ⚡ 优化
- 搜索同时匹配简繁关键词，合并去重结果
- 帮助里加搜索提示：建议打前几个关键词，打全容易因简繁差异漏结果

## v0.5.0 - 2026-10-17

### ✨ 新增功能
- 新增 `/jmw <原作名>` 按原作搜索
- 新增 `/jmpdf <id>` 下载漫画并自动生成 PDF 发送
- 新增 `/jmc <id>` 查看漫画评论
- 新增 `/jmdomain` 命令，一键查看最新可用镜像站域名
- 新增 `/jmupdate` 命令，查看插件更新日志
- 新增 `-tag` 参数，`/jmv <id> -tag` 可隐藏标签
- 插件配置支持填写多个镜像站域名（逗号分隔），自动切换可用节点
- 新增繁体自动转简体：下载的文件夹名自动从繁体转成简体中文
- 开启客户端缓存：重复请求搜索/详情直接返回缓存，速度更快

### 🐛 修复
- 修复收藏夹列表解析错误（之前错误地把漫画列表当成文件夹显示）
- 修复 jmhis 命令别名不生效问题
- 优化敏感词过滤，色情相关标签自动转拼音

### ⚡ 优化
- 精简收藏功能，去掉收藏操作（HTML客户端接口不兼容），只保留收藏列表查看
- 下载历史命令简化为 `/jmhis`
- 收藏夹内容显示带标签
- 所有数据存储迁移到合规目录 `data/plugin_data/`
- 添加插件logo图标
- 修复版本号不一致问题
- 补充Pillow依赖
- 清理冗余死代码
- PDF文件现在保留在zips目录做缓存，重复下载直接发送
- PDF下载现在也会写入下载历史
- 新增敏感词
- 下载历史现在按用户ID区分，每人只能看自己的记录，支持 `/jmhis clear` 清空自己的历史
- 新增下载调侃提示：累计下载到3/5/7/10/15/20/30/50本自动发送搞笑提醒
- 默认并发数降低为章节2、图片5，更稳定
- 评论内容也自动敏感词转拼音，避免被QQ屏蔽
- 修复删除文件时可能误删downloads根目录的bug
- 自动创建占位文件防止系统清空目录
- 支持繁简转换，可分别配置是否转换标题/标签/作者/评论
- 支持自定义敏感词规则、自定义下载调侃语录
- 新增缓存自动清理，可配置保留天数
- 敏感词规则全部可在配置页直接修改
- 简化metadata描述
- 新增可配置项：评论显示条数、下载历史保留条数
- 修复群聊权限开关不生效的问题
- 简繁转换覆盖搜索/详情/排行榜/收藏夹所有场景

---

## v0.4.0 - 2026-10-15

### ✨ 新增功能
- 搜索结果支持标签显示，敏感词自动转拼音
- `/jmv` 详情支持 `-author` `-work` `-role` 动态精简内容
- 新增 `/jmrank` 日榜/周榜/月榜排行榜
- 新增 `/jmfav` 收藏夹查看
- 新增 `/jmrand [关键词]` 随机抽漫画
- 新增下载缓存：已下载过的 ZIP 直接复用，不重复下载
- 下载完成自动清理原始图片，节省磁盘空间
- 新增下载历史记录 `/jmhistory`
- 支持封面图下载发送
- 插件配置化：账号密码、并发数、每页条数都可在 WebUI 修改

---

## v0.3.0 - 2026-10-14

### ✨ 新增功能
- 基础搜索：`/jms` 全站搜索，支持分页和排序
- 分类搜索：`/jma` 作者搜索、`/jmt` 标签搜索、`/jmr` 角色搜索
- 详情查看：`/jmv <id>` 显示标题、作者、章节、页数
- 下载功能：`/jm <id>` 下载整本自动打包 ZIP 发送
- 敏感词自动过滤，避免 QQ 审核拦截

---

## v0.1.0 - 2026-10-13

🎉 初始版本，基础功能跑通