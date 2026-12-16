# 迎风三号 · 语境单词记忆

把你在读的英文文章变成你的词表：标注过的词进队列，系统再用新的文章把它们"喂"回来，
并根据明确的理解反馈安排后续复习。

- 设计文档（开发方案、改动日志、学习逻辑、初步计划）保存在项目本地目录，未包含在本代码仓库中。
- 参考项目：Flask + 原生 JS 的老版本「单词记忆助手」（本地，未随本仓库发布）。

**当前状态：v2.6（2026-12-13）· 本机可用、线上有免登录演示实例。**
v2.5 重做了界面骨架：封面一级菜单（阅读 / 单词 / 收藏 / 设置）+ 底部四个 tab + 右上角统一返回封面；
「待学」与「单词库」合并为「单词」页，内部两栏；阅读页改成和设置页同款双栏，并默认打开最近一篇未读完的文章。
v2.6 让阅读页的操作行和模式条滚到顶栏下面时吸住，并把宽屏布局改成「左栏贴左、右侧留等宽空白轨道」，文章正好落在屏幕中线。
后端接口、数据库与学习规则未改。真实模型生成质量、实际学习效果仍待验证。

---

## 一分钟跑起来

```bat
cd program
pip install -r requirements.txt
python app.py
```

或者直接双击 `start.bat`（桌面上也放了快捷方式「迎风三号 · 语境单词记忆」）——推荐这种方式，它固定用 `E:\Python3.14.7` 的解释器，并把 `program\.deps` 放进 `PYTHONPATH`。
它会先探测 5175 端口：已经在跑就直接把 <http://127.0.0.1:5175> 打开到浏览器，
没跑才起服务；想换端口用 `start.bat 8000`。

### 账号模式（可选）

`start.bat` 默认是**免登录单用户模式**（`YINGFENG_AUTH_ENABLED=0`），打开即用。要验收账号功能，自己先 `set YINGFENG_AUTH_ENABLED=1` 再启动：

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
- 想回到纯单用户模式：`set YINGFENG_AUTH_ENABLED=0`（这是默认值）。
- 同一个端口只允许一个实例。第二个实例会直接报"端口已被占用"并退出——
  以前两个进程能同时绑 5175，浏览器一会儿连这个一会儿连那个，登录表单就会莫名"已过期"。

> **`start.bat` 必须保持纯 ASCII + CRLF 换行，别在里面写中文。**
> cmd.exe 解析含 UTF-8 中文的 .bat 会错位，之前那样写会在自己的 echo 行就报错、
> 根本执行不到 `python app.py`，双击后的表现就是"没反应"。

首次进来先看到**封面**：正中标题，下面四张方形卡片入口——阅读 / 单词 / 收藏 / 设置。进「阅读」点左栏「示例」，就能看到一篇示例文章，直接体验标注和查词。

---

## 现在能做什么

| 功能 | 说明 |
|---|---|
| 封面（`/`） | 一级菜单：标题 + 四张方形卡片（阅读 / 单词 / 收藏 / 设置）；封面不显示底部导航，也没有返回键 |
| 导航 | 底部四个常驻 tab（阅读 / 单词 / 收藏 / 设置）；左上角标识 + 深浅色切换；右上角「返回」直接回封面（只有封面 / 功能页两级） |
| 吸顶工具条 | 阅读页的「读完了 / 编辑文章 / 删除」和模式条（选一个 / 选多个 / 手写）滚到顶栏下方即吸住，长文里不用滚回开头换模式 |
| 文章 | 粘贴、TXT/Markdown 导入、版本化编辑、恢复阅读位置、AI 生成（需 key）；切回阅读页自动续读，没有未读完的就打开第一篇未读 |
| 读 | 分词渲染成可点击的 `<span>`，保留原文排版 |
| 选词 | 模式三选一「选一个 / 选多个 / 手写」；拖选或点词 → 查词 · 标记生词 · 收藏 |
| 手写批注 | 在正文上直接写：笔 / 橡皮图标切换，粗细与橡皮大小各分小点 / 中点 / 大点三档，五色墨竖排、撤销/清空可恢复、笔迹淡/显/藏三态、存成 PNG、按打印样式出带批注的稿；笔迹只存本机 `localStorage` |
| 查词 | dictionaryapi.dev 音标与英文释义 + 词表中文释义 + 缓存 30 天 |
| 句中意思 | 选中后点一下，让模型解释“这个词在这句话里”的意思（需 key） |
| 待学单词 | 「单词」页左栏之一：按状态分组（未开始 / 待复习 / 巩固中 / 软掌握 / 当前掌握），可「已掌握」或移出；下方是短语与句子区块 |
| 单词库 | 「单词」页左栏之一：已掌握 / 未掌握 / 全部单词三视图，范围按所选词表，支持搜索与「标记」进待学 |
| 收藏 | 收藏的词、短语与句子，按类型标出，不参与复习调度 |
| 读完 | 手动标记、记录阅读时长和位置；生成文章可做目标词自检 |
| 复习 | 明确反馈“这次能理解/仍不确定”后安排下次复习；单纯曝光不会判为掌握 |
| 句子分析 | 模型返回主干、从句和简要中文说明（需 key） |
| 导出导入 | 一键导出 JSON 备份，可导入合并（不含手写笔迹） |
| 词表 | 高考 / 四级 / 六级 / 考研，可多选，从词频 2000–10000 层抽词 |
| 生成选词 | 弹窗里直接从待学单词点选目标词，或切「随机抽取」；选定后按词列出所有可能含义，可多选义项 |

**单词库规则**：读完一篇文章时，属于所选范围且未被标记的词自动记为已掌握；「待学单词」里点「已掌握」也写入该集合（允许收录范围外的词）；「未掌握」= 范围内全部词 − 已掌握。在单词库点「标记」会把词放进待学单词，并把它从已掌握中移出。

---

## 配置模型（可选，但生成和"句中意思"要用）

三样东西：**接口地址** + **模型名** + **API Key**。

最快的方式：去 <https://platform.deepseek.com> 注册 → 充值 10 元 → 创建 API Key，
然后在网页「设置」页填进去点保存 + 测试连接。

- Key 只存在你**这个浏览器**的 localStorage（单用户模式键名 `yf.apiKey`，账号模式是 `yf.u<用户id>.apiKey`），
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
├─ app.py                  Flask 入口（8 个页面路由 + 37 个 /api 路由 + 2 个健康检查）
├─ cloud_app.py            WorkBuddy 云端入口（免登录、单库）
├─ serve.py                Waitress 正式服务入口（平台模式）
├─ yingfeng/               核心库：分词、词形、校验、生成、状态机、数据层
├─ scripts/                build_wordlists.py · experiment.py · migrate_sqlite.py · ops.py · admin.py
├─ tests/                  pytest 用例（test_core / test_release / verify_v24.py 等，共 65 项）
├─ data/                   wordlists.json · freq_rank.json · sample_article.txt
├─ templates/              base / home / reader / words / favorites / settings / login（+ 弃用的 queue、wordbank）
├─ static/                 app.css · js/*
├─ experiments/            实验报告（自动生成）
└─ yingfeng.db             你的学习数据（gitignore）
```

---

## 主要 API

页面路由：`/`（封面）、`/read`、`/words`（`?pane=queue|wordbank`）、`/favorites`、`/settings`、`/login`；`/queue` 与 `/wordbank` 是 302 跳转到 `/words?pane=…` 的兼容地址。

下表是主干接口，完整 37 个 `/api` 路由（含账号、用量、任务）见 `app.py` 的 `@app.route`。

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/bootstrap` | 页面初始化：设置、词表、统计、当前版本 |
| GET/POST | `/api/settings` | 读取 / 保存设置（词表、难度等） |
| GET/POST | `/api/articles` | 列表 / 新增（正文 hash 去重） |
| GET/PUT/DELETE | `/api/articles/<id>` | 详情、版本化编辑 / 删除 |
| POST | `/api/articles/<id>/finish` | 标记读完 + 阅读秒数 |
| POST | `/api/articles/<id>/reopen` | 改回未读 |
| POST | `/api/annotate` | `unknown / unmark / favorite / unfavorite` |
| POST | `/api/sample` | 插入示例文章 |
| GET | `/api/favorites` | 收藏列表 |
| POST | `/api/favorites/add` · `/api/favorites/remove` | 收藏 / 取消收藏（单词、短语、句子） |
| GET/POST | `/api/phrases` | 待学短语清单 / 新增与移出 |
| GET | `/api/queue` | 待学单词 + 分组计数 |
| GET | `/api/wordbank` | 单词库三视图（范围 / 搜索 / 分页） |
| POST | `/api/wordbank/master` | 待学里点「已掌握」：写入已掌握并移出待学 |
| POST | `/api/wordbank/mark` | 单词库里点「标记」：进待学并从已掌握移除 |
| POST | `/api/wordbank/action` | 单词库卡片三操作：`master` 掌握 / `unmaster` 未掌握 / `mark` 标记 |
| GET | `/api/lookup?word=` | 查词（带缓存） |
| GET | `/api/senses?words=a,b` | 批量取词表里的所有可能含义（生成弹窗选义项用） |
| POST | `/api/explain` | 模型解释句中意思 |
| POST | `/api/analyze` | 模型分析主干与从句 |
| POST | `/api/review` | 记录本次理解自评 |
| POST | `/api/articles/<id>/progress` | 保存阅读位置 |
| GET | `/api/articles/<id>/revisions` | 历史版本列表 |
| GET | `/api/articles/<id>/revisions/<version>` | 历史正文和标注快照 |
| POST | `/api/generate` | 生成文章（选词或随机抽取 → 校验 → 重写） |
| POST | `/api/test-llm` | 测试模型配置 |
| GET | `/api/export` | 导出全部数据 |
| POST | `/api/import` | 导入备份 |
| GET/POST | `/api/auth/*` | 账号注册、登录、校验、恢复、删除（仅账号模式） |
| GET | `/api/usage` · `/api/tasks/<id>` | 平台模式下的额度与异步任务状态 |
| GET | `/health/live` · `/health/ready` | 存活 / 就绪检查 |

---

## 测试

当前回归共 **65 项**，包括词形、严格命中/词族提示、超纲词判定（专名与缩写不计）、义项解析、曝光不升级、跨日复习、文章修订、旧库迁移、备份加密/恢复、Mock 生成、双账号隔离、限流、账号删除/恢复、AI 幂等和用量隔离。测试使用隔离数据库。

```bat
python -m pytest tests -q
```

另有 `tests/verify_v24.py`：对着一个已启动的实例跑真实 HTTP 端到端检查（封面、阅读、单词两分栏、旧地址跳转、版本号等，共 47 项），需先起服务再运行。

> Windows 上如果测试在 `setUp` 就报 `unable to open database file`，多半是临时目录的文件权限问题
> （Python 3.14 给 `mkdtemp` 建的目录只给属主权限，沙箱/受限账户下建不了库），不是代码问题。

---

## 已知限制

1. 尚未进行真实模型生成抽样；Mock 仅检查程序流程，不证明文章自然或目标义项准确。
2. 本地复习间隔是第一版启发式规则，尚未通过学习效果实验验证。
3. 本地账号模式使用各自 SQLite 文件；托管模式已实现 PostgreSQL 和平台 AI 接口，但真实数据库、托管环境和跨设备验收尚未运行。
4. TXT/Markdown 按原文文本读取，Markdown 标记会作为文本显示。
5. 现有词表的授权限制见 `data/README.md`；公开服务前需核实或替换数据。
6. 线上 WorkBuddy 实例是**免登录公共实例**，所有拿到链接的访客共用同一个 `yingfeng.db`，彼此可见、可改；只适合演示，不能放私人内容。
7. 手写笔迹只存在当前浏览器（`yf.ink.<文章id>.<版本号>`），不进服务器、不进导出备份；换浏览器或清缓存就没了。存图在 Safari 上不稳定。

## 暂未启用的平台模式（v2 账号 / PostgreSQL / 托管）

这部分代码在仓库里，但**没有对外使用**，日常运行完全用不到。现在默认就是免登录单用户模式，只有一个 `yingfeng.db`。

- **本机账号模式（可选，已验证）**：`set YINGFENG_AUTH_ENABLED=1` 后启动，走邀请码注册，每个账号一个 `yingfeng.db.user-<id>` 文件，首个账号接管原库；密码至少 12 位，会话密钥在 `program/.session-secret`。本地已验收注册、隔离、限流、恢复码、注销。
- **正式托管模式（代码完成，未验收）**：`serve.py` 强制平台 AI（Key 只在后端）、Waitress + SQLAlchemy/psycopg + PostgreSQL；带每日额度、幂等任务、加密备份与健康检查。当前没有真实 PostgreSQL 和 HTTPS 环境，迁移、恢复演练、跨设备验收都没跑过，所以不开放。
- **运维脚本**：`scripts/migrate_sqlite.py`（只读预检 / `--apply` 迁移）、`scripts/ops.py`（`backup` / `restore` / `check` / `backup-loop`）、`scripts/admin.py issue-recovery`。迁移只输出行数和摘要，不打印正文；备份用 Fernet 加密。
- **为什么先不做**：现有词表的许可只覆盖个人学习，公开分发前要么核实授权、要么换数据源。

需要动这套东西时再看 [`开发方案.md`](../开发方案.md) 的 v2.0 验收段和 [`改动日志.md`](../改动日志.md) 对应条目，这里不重复长步骤。

## WorkBuddy 云端更新

云端入口为 `python cloud_app.py`，使用免登录的单用户 SQLite 实例。**重新发布前必须把本机 `yingfeng.db` 及同名 `-wal` / `-shm` 文件移出 `program/` 发布目录**（先备份到项目内其他目录），发布完成后立即移回。发布工具会打包目录内文件；把本机数据库留在目录内会覆盖云端学习数据。

2026-12-03 已验证：排除数据库重新发布后，云端文章、标注、事件、状态、收藏、已掌握和设置数据均完整保留。云端入口在数据库文件缺失时默认拒绝启动，只有明确初始化空实例时才设置 `YINGFENG_ALLOW_EMPTY_DB=1`，避免静默丢库。

## 发布边界

能对外说的是「本机可用的单用户应用 + 一个公共演示实例」。要变成正式多用户服务，还得在真实 PostgreSQL 上完成迁移、跨账号与回滚演练，配 HTTPS、持久化加密备份和告警，并从不同网络与设备验收；在那之前都算开发版。
