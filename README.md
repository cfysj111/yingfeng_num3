# 迎风三号 · 语境单词记忆

把你在读的英文文章变成你的词表：标注过的词进队列，系统再用新的文章把它们"喂"回来，
并根据明确的理解反馈安排后续复习。

- 设计文档（开发方案、改动日志、学习逻辑、初步计划）保存在项目本地目录，未包含在本代码仓库中。
- 参考项目：Flask + 原生 JS 的老版本「单词记忆助手」（本地，未随本仓库发布）。

**当前状态：v2.0-dev3（本地账号与平台托管代码已实现；真实 PostgreSQL/托管验收待环境）。**
本地有双账号隔离、账号生命周期和 BYOK；平台模式代码使用 PostgreSQL、后端模型密钥、额度/幂等账目和加密备份。未配置真实 PostgreSQL 与 HTTPS 托管环境前不可对外开放。
真实模型质量、实际学习效果和手机实机体验仍待验证。

---

## 一分钟跑起来

```bat
cd program
pip install -r requirements.txt
python app.py
```

或者直接双击 `start.bat`（桌面上也放了快捷方式「迎风三号 · 语境单词记忆」）。
它会先探测 5175 端口：已经在跑就直接把 <http://127.0.0.1:5175> 打开到浏览器，
没跑才起服务；想换端口用 `start.bat 8000`。

### 账号模式（v2.0）

`start.bat` 默认以账号模式启动（`YINGFENG_AUTH_ENABLED=1`）：

1. 打开 <http://127.0.0.1:5175>，会跳到登录页；
2. 点「邀请码注册」，填用户名（小写字母/数字/下划线，3–32 位）、
   **至少 12 位**的密码、邀请码 `YF-LOCAL-2026`；
3. **第一个注册的账号会自动接管现有本地数据**（每个账号一个 `yingfeng.db.user-<id>` 文件）；
4. 之后再用同一用户名密码「登录」。

注意：

- 邀请码可用 `set YINGFENG_INVITE_CODE=你的码` 覆盖；正式部署前必须改，默认值只是本机开发用。
- **模型配置按账号隔离**：Key / 提供商 / 模型名 / 接口地址都存在浏览器里，但键名前缀是
  `yf.u<用户id>.`，切换账号不会串。旧版的全局键（`yf.apiKey`）会在第一次登录时自动迁到当前账号，
  之后再新建的账号就是默认状态。服务端的词表、难度等设置也各自独立（每个账号一个库文件）。
- 会话密钥存在 `program/.session-secret`（已 gitignore），**重启不会让已打开的登录页失效**。
- 登录表单的防伪 token 放在 `yf_csrf` cookie 里，与页面里的值比对；万一页面放太久对不上，
  页面会用新 token 自动重试一次，不用手动刷新。
- 想回到 v1.2 的单用户模式：先 `set YINGFENG_AUTH_ENABLED=0` 再运行。
- 同一个端口只允许一个实例。第二个实例会直接报"端口已被占用"并退出——
  以前两个进程能同时绑 5175，浏览器一会儿连这个一会儿连那个，登录表单就会莫名"已过期"。

> **`start.bat` 必须保持纯 ASCII + CRLF 换行，别在里面写中文。**
> cmd.exe 解析含 UTF-8 中文的 .bat 会错位，之前那样写会在自己的 echo 行就报错、
> 根本执行不到 `python app.py`，双击后的表现就是"没反应"。

首次进来点左侧「示例」就能看到一篇示例文章，直接体验标注和查词。

---

## 现在能做什么

| 功能 | 说明 |
|---|---|
| 文章 | 粘贴、TXT/Markdown 导入、版本化编辑、恢复阅读位置、AI 生成（需 key） |
| 读 | 分词渲染成可点击的 `<span>`，保留原文排版 |
| 选词 | 拖选/双击选词 → 查词 · 标记生词 · 收藏 |
| 查词 | dictionaryapi.dev 音标与英文释义 + 词表中文释义 + 缓存 30 天 |
| 句中意思 | 选中后点一下，让模型解释"这个词在这句话里"的意思（需 key） |
| 生词队列 | 按状态分组（待学 / 巩固中 / 软掌握…），可「已掌握」或移出 |
| 单词库 | 已掌握 / 未掌握 / 全部单词三视图，范围按所选词表，支持搜索与「标记」进队列 |
| 收藏 | 收藏的词与例句，不参与复习调度 |
| 读完 | 手动标记、记录阅读时长和位置；生成文章可做目标词自检 |
| 复习 | 明确反馈“这次能理解/仍不确定”后安排下次复习；单纯曝光不会判为掌握 |
| 句子分析 | 模型返回主干、从句和简要中文说明（需 key） |
| 导出导入 | 一键导出 JSON 备份，可导入合并 |
| 词表 | 高考 / 四级 / 六级 / 考研，可多选，从词频 2000–10000 层抽词 |
| 生成选词 | 弹窗里直接从生词队列点选目标词；选定后按词列出所有可能含义，可多选义项 |

**单词库规则**：读完一篇文章时，属于所选范围且未被标记的词自动记为已掌握；队列里点「已掌握」也写入该集合（允许收录范围外的词）；「未掌握」= 范围内全部词 − 已掌握。在单词库点「标记」会把词放进生词队列，并把它从已掌握中移出。

---

## 配置模型（可选，但生成和"句中意思"要用）

三样东西：**接口地址** + **模型名** + **API Key**。

最快的方式：去 <https://platform.deepseek.com> 注册 → 充值 10 元 → 创建 API Key，
然后在网页「设置」页填进去点保存 + 测试连接。

- Key 只存在你**这个浏览器**的 localStorage（键名 `yf.apiKey`），
  请求时代一转即弃，服务端不落库、不写日志。
- 换服务商只改两个字符串：base_url 和 model。DeepSeek / 通义 / Kimi / 硅基流动都兼容。
- 命令行实验也可以用环境变量或 `keys.json`（见下）。

| 服务商 | base_url | 常用模型名 |
|---|---|---|
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| 通义百炼 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` |
| 硅基流动 | `https://api.siliconflow.cn/v1` | `deepseek-ai/DeepSeek-V3` |

---

## 第 0 周实验台

验证"生成的文章到底含不含那批词"。不需要 key 也能先跑通链路：

```bat
python scripts/experiment.py --provider mock --runs 3 --n 10 --lists cet4,cet6
```

有 key 之后跑真实基线（**这件事还没做，是下一个决策点**）：

```bat
set DEEPSEEK_API_KEY=sk-xxxx
python scripts/experiment.py --provider deepseek --runs 5 --n 10 --lists cet4,cet6 --difficulty B1
```

只想检查一篇文章，不生成：

```bat
python scripts/experiment.py --article ..\some-article.txt --words abandon,resilient,scrutiny
```

报告写在 `experiments/exp-<时间>/report.md`（人看的）和 `report.json`（数据）。

评判标准：**一次通过率**、**重写后通过率**、**平均尝试次数**、**超纲词占比**。
若 3 轮重写后命中率仍 < 90%，说明纯生成路线不够，要转"检索 + 改编"（方案 5.7）。

---

## 词表数据

```bat
python scripts/build_wordlists.py
```

从公开仓库抓 COCA 词频 + 中文释义（17547 词）+ 高考/四级/六级/考研词表，
写到 `data/freq_rank.json`、`data/coca_defs.json`、`data/wordlists.json`。
已生成好的就在 `data/` 里，除非想更新不必重跑。原始文件缓存在 `data/_cache/`。
来源与许可见 `data/README.md`（仅个人学习用途）。

> **踩过的坑**：最早用的是 `COCA_20000.txt`（纯单词、无释义），但那个文件排到后半段
> 顺序是乱的——`said` 被排到 9000 名、`an` 根本不在表里，导致"超纲词检测"把
> 一篇正常文章误判成 35% 超纲。现在换成 `COCA_with_translation.txt`（带释义的块状
> 格式），并且 `rank_of()` 对屈折形式取"原词 / lemma"里更靠前的名次。修完之后
> 同一篇示例文章的超纲词占比从 3.28% 降到 1.43%，剩下的确实都是生僻词（bakery、anna）。

---

## 目录

```
program/
├─ app.py                  Flask 入口（5 个页面 + 18 个 API）
├─ yingfeng/               核心库：分词、词形、校验、生成、状态机、数据层
├─ scripts/                build_wordlists.py · experiment.py
├─ tests/                  test_core.py（20 个单测）
├─ data/                   wordlists.json · freq_rank.json · sample_article.txt
├─ templates/              base / reader / queue / favorites / settings
├─ static/                 app.css · js/*
├─ experiments/            实验报告（自动生成）
└─ yingfeng.db             你的学习数据（gitignore）
```

---

## 主要 API

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/bootstrap` | 页面初始化：设置、词表、统计 |
| GET/POST | `/api/articles` | 列表 / 新增（正文 hash 去重） |
| GET/PUT/DELETE | `/api/articles/<id>` | 详情、版本化编辑 / 删除 |
| POST | `/api/articles/<id>/finish` | 标记读完 + 阅读秒数 |
| POST | `/api/articles/<id>/reopen` | 改回未读 |
| POST | `/api/annotate` | `unknown / unmark / favorite / unfavorite` |
| GET | `/api/queue` | 生词队列 + 分组计数 |
| GET | `/api/wordbank` | 单词库三视图（范围 / 搜索 / 分页） |
| POST | `/api/wordbank/master` | 队列里点「已掌握」：写入已掌握并移出队列 |
| POST | `/api/wordbank/mark` | 单词库里点「标记」：进队列并从已掌握移除 |
| POST | `/api/wordbank/action` | 单词库卡片三操作：`master` 掌握 / `unmaster` 未掌握 / `mark` 标记 |
| GET | `/api/favorites` | 收藏 |
| GET | `/api/lookup?word=` | 查词（带缓存） |
| GET | `/api/senses?words=a,b` | 批量取词表里的所有可能含义（生成弹窗选义项用） |
| POST | `/api/explain` | 模型解释句中意思 |
| POST | `/api/analyze` | 模型分析主干与从句 |
| POST | `/api/review` | 记录本次理解自评 |
| POST | `/api/articles/<id>/progress` | 保存阅读位置 |
| GET | `/api/articles/<id>/revisions` | 历史版本列表 |
| GET | `/api/articles/<id>/revisions/<version>` | 历史正文和标注快照 |
| POST | `/api/generate` | 生成文章（选词 → 校验 → 重写） |
| POST | `/api/test-llm` | 测试模型配置 |
| GET | `/api/export` | 导出全部数据 |
| POST | `/api/import` | 导入备份 |

---

## 测试

当前回归共 65 项，包括账号隔离/恢复、平台 AI 幂等和额度、加密备份恢复；测试使用隔离数据库。

```bat
python -m unittest discover -s tests -v
```

64 项自动测试覆盖词形、严格命中/词族提示、超纲词判定（专名与缩写不计）、义项解析、曝光不升级、跨日复习、文章修订、旧库迁移、备份加密/恢复、Mock 生成、双账号隔离、限流、账号删除/恢复、AI 幂等和用量隔离。测试使用隔离数据库。

> Windows 上如果测试在 `setUp` 就报 `unable to open database file`，多半是临时目录的文件权限问题
> （Python 3.14 给 `mkdtemp` 建的目录只给属主权限，沙箱/受限账户下建不了库），不是代码问题。

---

## 已知限制

1. 尚未进行真实模型生成抽样；Mock 仅检查程序流程，不证明文章自然或目标义项准确。
2. 本地复习间隔是第一版启发式规则，尚未通过学习效果实验验证。
3. 本地账号模式使用各自 SQLite 文件；托管模式已实现 PostgreSQL 和平台 AI 接口，但真实数据库、托管环境和跨设备验收尚未运行。
4. TXT/Markdown 按原文文本读取，Markdown 标记会作为文本显示。
5. 现有词表的授权限制见 `data/README.md`；公开服务前需核实或替换数据。

## v2 账号隔离开发模式

运行模式：直接 `python app.py` 是单用户本机模式；`start.bat` 开启本地账号验收模式和账号隔离 BYOK；正式 `serve.py` 强制开启平台 AI，仅接受后端配置的模型密钥。

**当前模式说明：**`python app.py` 默认是单用户本地模式；`start.bat` 默认启用本机账号验收模式，账号内 AI Key 保存在该账号的浏览器空间。正式 `serve.py` 强制启用平台 AI，由后端环境配置 Key，浏览器请求不能覆盖服务商或 Key。

默认仍为本机单用户模式。仅在本地验收账号功能时设置 `YINGFENG_AUTH_ENABLED=1`、随机的 `YINGFENG_SESSION_SECRET` 和仅测试者持有的 `YINGFENG_INVITE_CODE` 后启动。账号模式使用邀请码注册、每账号独立 SQLite 数据库；首个受邀账号接管原本机数据库。测试密码至少 12 个字符。设置 `YINGFENG_HTTPS=1` 后会启用 Secure 会话 Cookie。

本地双账号隔离验收已覆盖注册、数据隔离、限流、一次性恢复码、删除和会话撤销。`start.bat` 的本地账号模式仍允许每个账号在自己的浏览器配置模型；正式 `serve.py` 会强制平台 AI 模式，使用 Waitress、SQLAlchemy/psycopg 和 PostgreSQL。账号控制表与每个账号 schema 都记录版本化迁移标记。托管模型端点只接受服务器配置，不接受浏览器传入密钥；每日按 UTC 统计任务、每次供应商尝试、失败和实际返回的 token。每个 AI 写请求需要 `Idempotency-Key`，重复提交返回同一结果；任务状态可通过 `/api/tasks/<task_id>` 查询。

### v2 预部署与迁移

1. 创建一个空 PostgreSQL 数据库，设置 `.env.example` 中的环境变量。密钥用操作系统/托管平台的 secret store 管理，不能提交 `.env`。`YINGFENG_ALLOWED_HOSTS` 填公开域名；Waitress 只绑定回环地址，必须放在可信 HTTPS 反向代理后。生产启动还要求 HTTPS Cookie、非默认邀请码及至少 32 字符的会话密钥。
2. 先停止本地写入，验证源数据库，再做离线加密备份：

```bat
python scripts\migrate_sqlite.py --source yingfeng.db
python scripts\ops.py backup --directory ops-backups
```

迁移清单仅输出表行数和 SHA-256，不输出文章或账号内容。迁移只读打开 SQLite，目标必须是空 PostgreSQL（含空 `public` schema），以单个事务创建各账号 schema、保留文章 ID/历史及关联，并逐表核对字段摘要；失败时事务回滚，源库不修改：

```bat
python scripts\migrate_sqlite.py --source yingfeng.db --apply
python scripts\serve.py
```

3. `serve.py` 会拒绝未配置后端模型 Key、加密备份目录或有效 Fernet 密钥的启动。`BACKUP_DIRECTORY` 必须挂到有访问控制和持久性的存储卷；不要把备份与临时应用容器放在同一易失盘。运行 `python scripts\ops.py backup-loop`。文件以 Fernet 加密，完整性摘要在解密后核验，并按 `BACKUP_RETENTION_DAYS` 清理。可设置只接收通用事件名的 `ALERT_WEBHOOK_URL`；失败也会输出不含用户内容的告警事件。`python scripts\ops.py restore <加密备份>` 可恢复到新的空 PostgreSQL；用 `--sqlite-target` 在隔离路径做本地恢复演练。要回滚应用版本，先停写并做一次 PostgreSQL 备份，再恢复到一个新的 SQLite 路径，核对恢复数据后再切换连接配置；不要直接覆盖源库。
4. 通过调度器周期调用 `python scripts\ops.py check --url https://你的域名`，检查 `/health/ready`；失败返回非零状态供监控告警。`/health/live` 只表示进程可响应。
5. `python scripts\admin.py issue-recovery <用户名>` 生成一次性 30 分钟恢复码。操作人员核实账号身份后私下交付。忘记备份密钥无法恢复备份；管理员重置密码会撤销旧会话。

当前测试覆盖 SQLite 模拟环境的 64 项行为，但此工作区没有 PostgreSQL 服务或托管 `DATABASE_URL`。因此 PostgreSQL 驱动、适配器、空库导入和正式服务已实现，**真实 PostgreSQL 迁移、托管恢复演练及 HTTPS 跨设备验收尚未执行**；不能据此宣称 v2.0 已具备上线验收结果。现有公开词表许可也仍未满足公开分发要求。

## WorkBuddy 云端更新

云端入口为 `python cloud_app.py`，使用免登录的单用户 SQLite 实例。**重新发布前必须把本机 `yingfeng.db` 及同名 `-wal` / `-shm` 文件移出 `program/` 发布目录**（先备份到项目内其他目录），发布完成后立即移回。发布工具会打包目录内文件；把本机数据库留在目录内会覆盖云端学习数据。

2026-12-03 已验证：排除数据库重新发布后，云端文章、标注、事件、状态、收藏、已掌握和设置数据均完整保留。云端入口在数据库文件缺失时默认拒绝启动，只有明确初始化空实例时才设置 `YINGFENG_ALLOW_EMPTY_DB=1`，避免静默丢库。

## 发布边界

本地可运行的双账号流程已覆盖。公开邀请测试前，必须在真实空 PostgreSQL 上完成迁移、跨账号/API 与回滚演练，配置 HTTPS 代理、持久化加密备份及告警，并从不同网络/设备验收；否则仍属于开发版。
