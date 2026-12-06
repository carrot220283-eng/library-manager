# zlib-manager —— 私人图书资源库管理器

把散落的电子书收成一个可检索的资源库：书名、作者、分类、已读、已有与「想要但没找到」都在一份清单里；Z-Library 只是「获取」渠道之一，用来补库。
界面是浅色暖纸风格，跑在 `127.0.0.1:8765`，数据全部在 `data/` 里，便携。

## 现在能做什么

| 能力 | 说明 |
|---|---|
| 清单管理 | 2,781 本；按状态/分类/关键词筛选，多选批量操作（打标签、自动分类、下载、放回、标记已有/已读/未找到、删除）；作者可直接在详情抽屉里改 |
| 已有 | 「已完成」和「本地已有」合并成一种状态：本地书库精确同名命中会自动标「已有」，自己下好的也标「已有」；列表只保留一栏「已有」，不再重复 |
| 已读 | 「＋ 已读」登记读过的书：单本手填（书名、作者必填，年份/备注可选）或批量粘贴/选 txt·csv 导入；已读的书不会再进下载队列 |
| 未找到 | 「想要但没找到」单独一种状态：可单条标、批量标，或「加书 → 书名列表」里搜不到时自动登记（书名可留作者空着，之后补）；只占位，不进下载队列 |
| 分类/文件夹 | 两级标签 `组/类`（如 `领域/纸牌`、`人物/Ed Marlo`），可筛选、可在界面里增删分类；新下载按第一条分类落到 `<下载目录>/<组>/<类>/`，没有分类落 `未分类/` |
| 本地书库 | 扫描本地书库目录（默认下载目录及其上一级）里的 PDF/EPUB 生成 `data/library.json`；规范化标题完全一致时直接把条目转成「已有」并默认跳过获取 |
| 直链 | 清单每本都有可点的「书籍页」（没有 hash 时指向 Z-Library 搜索页）；已知 hash 的还带「直接下载」直链，行内 `↗`/抽屉里可复制，可一键导出 `下载链接.csv` |
| 并发下载 | 线程池同时下多本（默认 3，可设 1–8），每本独立进度条，随时「停止」 |
| 加书 | 搜索书名、粘贴书名列表、粘贴书单链接、粘贴书籍链接四种方式，加入时可顺手打分类 |
| 导出 | `清单.csv`（含分类/书籍页/本地已有列）、`下载记录.csv`、`下载链接.csv` |
| 统计 | 额度、账号、清单统计、分类树计数、本地书库概况 |

## 快速开始

双击 **`打开界面.cmd`** → 浏览器打开 `http://127.0.0.1:8765/`。

- 那个黑窗口就是服务进程，关掉 = 停服务（数据不受影响）。
- 想常驻：双击 `设置开机自启.cmd`（登录后自动起服务）；不要了双击 `取消开机自启.cmd`。
- 只想跑命令行：双击 `每日下载.cmd`，等价 `python zlibbook.py run`。

依赖：Python 3（用到 `fitz`/PyMuPDF 校验 PDF），Z-Library 官方 CLI `zlib.exe`（`find_zlib()` 会自动探测：环境变量 `ZLIB_EXE` → PATH → winget 包目录）。

## 界面概览

- 顶栏：搜索框（按 `/` 聚焦）、额度进度、＋ 已读、扫描书库、加书、设置。
- 左栏：状态（全部/待获取/已有/已读/未找到）+ 分类树（点「管理」增删分类）。
- 主区：列表 / 分组视图；点书名开详情抽屉（分类、书目信息改书名/作者、书籍页、直接下载、打开文件夹、标记已有/已读/未找到、删除）。
- 底部获取台：任务队列（每本进度）、开始获取（按额度批量）、停止、运行日志。

## 命令行

```bat
python zlibbook.py status                         :: 额度 + 队列概况
python zlibbook.py add --search "Marlo in Spades" :: 搜索并加入最匹配的一本
python zlibbook.py add --search "..." --pick 2    :: 选第 2 个候选
python zlibbook.py add --id 5234170:345920 --title "Marlo in Spades"
python zlibbook.py add --booklist https://zlib.bz/booklist/...
python zlibbook.py list [--all]
python zlibbook.py read --add "Marlo in Spades | Ed Marlo"   :: 登记一本已读
python zlibbook.py read --file 已读.csv                        :: 批量导入（书名,作者[,年份]）
python zlibbook.py read --list                                 :: 看已读清单
python zlibbook.py edit <key> --title "..." --author "..."    :: 改书名/作者/年份/备注
python zlibbook.py mark-read <key>                             :: 标为已读
python zlibbook.py missing --add "找不到的书 | 作者可空"          :: 登记「想要但没找到」
python zlibbook.py missing --file 想找.csv                        :: 批量导入（书名[,作者]）
python zlibbook.py missing --list                                 :: 看未找到清单
python zlibbook.py mark-missing <key>                             :: 把某条标为未找到
python zlibbook.py remove <id:hash>
python zlibbook.py done <id:hash> --path "E:\...pdf"
python zlibbook.py run [--max 10] [--order size|added] [--workers 3] [--force]
python zlibbook.py cat --auto [--uncat]           :: 按关键词自动打分类
python zlibbook.py scan                           :: 扫描本地书库并标记已有
python zlibbook.py links [--csv]                  :: 查看/导出书籍页与直链
python zlibbook.py organize [--apply]             :: 把已下载文件按分类移进子文件夹（先预览）
python zlibbook.py csv
```

## 数据文件（`data/`）

| 文件 | 作用 |
|---|---|
| `wishlist.json` | 清单真源：`{"items":[{key,id,hash,title,author,year,size,pages,status,added,downloaded,path,note,cats,url,dl,ext,lang,have_path,have_kind,last_error}]}`；`status` 为 `pending`（待获取）/ `done`（已有）/ `read`（已读）/ `missing`（未找到） |
| `categories.json` | 分类定义：`{"groups":[{name,color,rules:[tag],cats:[tag]}], "rules":{tag:[关键词]}}` |
| `library.json` | 本地书库索引（路径/规范化文件名/大小/时间），供去重 |
| `config.json` | `download_dir` / `library_dirs` / `workers` / `domain` / `organize` / `skip_existing` / `validate_pdf` |
| `history.jsonl` | 下载记账，每行一条 |
| `清单.csv` / `下载记录.csv` / `下载链接.csv` | 给人看的导出（utf-8-sig，Excel 直开） |
| `logs/YYYY-MM-DD.log` | 界面与命令行的运行日志 |
| `书单.txt` | 批量加书用，一行一个书名 |

## 工作方式

- **加书**：`zlib search` 拿候选，按书名打分选最匹配；只写 `id`，下载前再反查 6 位 `hash`。
- **下载**：`zlib download <id>:<hash> -d <目录> --json`；解析 stderr 的百分比给界面；文件路径以磁盘实际结果为准备（CLI 返回的路径可能是乱码）。
- **分类落盘**：第一条 `组/类` 决定目录；没有分类进 `未分类/`（可在设置里关掉「新文件按分类建子文件夹」）。
- **去重**：`id`、`hash`、书名+作者三重判重。书名需规范化后完全一致（忽略大小写、音标、标点）；作者都有值时按「姓相同 + 名首字母相同」判同一人（`Ed Marlo` = `Edward Marlo`），任一方缺作者时退回按书名判重。本地书库只对「规范化标题完全一致」标已有并跳过，包含关系只提示，避免把 MINT V 认成 MINT VI。
- **已有**：内部仍用 `status='done'`（获取队列、整理目录都依赖它），界面统一显示「已有」；本地书库精确命中的待获取条目会被直接转成「已有」，但不会写 `path`，所以「按分类整理」不会去移动用户原有文件；重扫时文件不在了会自动放回待获取。
- **已读**：和待获取存在同一份清单里（`status='read'`），key 形如 `read:<md5>`，不占 `id/hash`；导入已读时如果书名+作者已命中待获取条目，会直接把那条转为已读并补上空缺的作者，不会再获取。
- **未找到**：`status='missing'`，key 形如 `miss:<md5>`，书名必填、作者可空；只占位和提醒，不参与获取与额度；「加书 → 书名列表」里搜不到的书会自动记进来（备注「批量搜书未找到」）。
- **额度**：每次批量前读 `zlib profile --json` 的 `daily_remaining`，到 0 即停。
- **并发**：`workers` 个线程从队列取任务，共享停止信号；写 `wishlist.json` 时带重试，避免并发读撞上 `os.replace`。

## 目录

```
zlib-manager\
  zlibbook.py      数据层 + 命令行（约 1,660 行）
  zlibui.py        本地 Web 服务（127.0.0.1:8765，仅本机，约 680 行）
  ui\              前端：index.html / style.css / app.js（纯静态，无 CDN）
  data\            清单、分类、书库索引、记录、配置、日志（不入库）
  docs\            界面截图（新版浅色）
  打开界面.cmd / 每日下载.cmd / 设置开机自启.cmd / 取消开机自启.cmd
  README.md
```

## 已知问题

- 清单里 2,700+ 条大多只有 `id`，首次下载要逐本搜索反查 `hash`（约 2 秒/本）。
- 书单导入仍是逐页串行。
- 获取失败不会改状态：条目留在「待获取」，`last_error` 记录最近一次错误，可稍后重试。
- `organize` 会把没有分类的已下载文件移进 `未分类/`，移动前一定先不带 `--apply` 预览。
