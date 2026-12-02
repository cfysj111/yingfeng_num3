# 词表数据说明

本目录下的数据文件由 `program/scripts/build_wordlists.py` 生成，
供程序内部加载，请勿手工编辑。

## 数据来源

基础地址：<https://raw.githubusercontent.com/mahavivo/english-wordlists/master/>

| 文件 | 用途 | 下载地址 |
| --- | --- | --- |
| `COCA_with_translation.txt` | 词频表 + 中文释义（按词频顺序） | <https://raw.githubusercontent.com/mahavivo/english-wordlists/master/COCA_with_translation.txt> |
| `Highschool_edited.txt` | 高考词表 | <https://raw.githubusercontent.com/mahavivo/english-wordlists/master/Highschool_edited.txt> |
| `CET4_edited.txt` | 四级词表 | <https://raw.githubusercontent.com/mahavivo/english-wordlists/master/CET4_edited.txt> |
| `CET6_edited.txt` | 六级词表 | <https://raw.githubusercontent.com/mahavivo/english-wordlists/master/CET6_edited.txt> |
| `NPEE_Wordlist.txt` | 考研词表 | <https://raw.githubusercontent.com/mahavivo/english-wordlists/master/NPEE_Wordlist.txt> |

## 抓取时间

- 本次构建时间：`2026-11-27T19:35:52`
- `COCA_with_translation.txt` 抓取时间：`2026-11-27T19:35:14`
- `Highschool_edited.txt` 抓取时间：`2026-11-27T18:39:26`
- `CET4_edited.txt` 抓取时间：`2026-11-27T18:39:28`
- `CET6_edited.txt` 抓取时间：`2026-11-27T18:39:29`
- `NPEE_Wordlist.txt` 抓取时间：`2026-11-27T18:39:30`

原始文件缓存在 `_cache/` 目录，已存在时不会重复下载。

## 各表词数

| 词表 | key | 解析条目数 | 去重后 |
| --- | --- | --- | --- |
| 高考 | `gaokao` | 3458 | 3438 |
| 四级 | `cet4` | 4597 | 4529 |
| 六级 | `cet6` | 2165 | 2163 |
| 考研 | `kaoyan` | 5370 | 5364 |

- 四表合并去重：**6432** 词，其中 **6197** 词能在词频表中找到。
- `freq_rank.json`：解析 20108 条，去重后 **17547** 词（同一单词重复出现时保留首次、最小名次）。

## 字段说明

- `freq_rank.json`：`ranks` 为 `单词 -> 名次`，名次从 1 开始，越小越常见；
  `_meta.count` 是解析到的条目数（含重复词），`ranks` 是去重后的结果。
- `wordlists.json`：`lists.<key>.entries` 为 `单词 -> 中文释义`，
  无释义（高考表）为空字符串；`count` 同样是解析到的条目数。

## 许可说明

以上词表整理自公开的 GitHub 仓库 `mahavivo/english-wordlists`，
原始数据（COCA 词频、高考/四六级/考研大纲词汇）版权归各自权利人所有。
**本项目数据仅用于个人学习用途**，不得用于商业用途或再次分发。
