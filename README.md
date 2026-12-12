# 自选股雷达 · stock-radar

把你关注的 A 股 / 港股公司的**公告、资讯、研报**收进一个页面，重点公告自动标红，可选让 AI 写一句话解读。

不需要服务器，不需要数据库：一个 Python 采集脚本 + 一个纯静态前端，跑在 GitHub Actions 和 GitHub Pages 上，**电脑关机也会每天更新**，手机在外面随时打开。

> 部署示例：<https://shuobaba1.github.io/stock-radar/>（每小时更新一次）

![看板](docs/screenshot.png)

---

## 特性

- **三个源**：巨潮资讯（A 股公告，带 PDF 直链）、东方财富（港股公告 / 个股资讯 / 研报）、腾讯行情
- **重要度分级**：按标题关键词命中 21 个类目，红★重点 / 黄点关注 / 常规；规则表可自己改
- **AI 解读（可选）**：给重点公告生成「利好/利空 + 不超过 40 字要点」，按条目缓存，不重复计费
- **两种形态**：本地跑可增删自选、读写数据库；部署到 Pages 是只读快照，已读状态存浏览器
- **零依赖**：只用 Python 标准库，不用 pip install 任何东西

---

## 一、本地跑（能加股票）

双击 `启动看板.bat`，或：

```bash
python server.py
```

浏览器会打开 `http://127.0.0.1:8765`。左上角输入股票名称或代码即可添加。

## 二、部署到 GitHub Pages（手机随时看）

1. 把仓库推到 GitHub，默认分支设为 `main`
2. **Settings → Pages → Source** 选 **GitHub Actions**
3. **Settings → Secrets and variables → Actions** 加两个 Secret（都可选）：
   - `WATCHLIST`：自选股 JSON，覆盖仓库里的 `config/watchlist.json`
   - `DEEPSEEK_API_KEY`：填了才会生成 AI 解读
4. **Actions → Collect feed → Run workflow** 手动跑一次，生成 `web/data/feed.json`
5. 打开 `https://<你的用户名>.github.io/<仓库名>/`

之后每小时的第 17 分钟自动采集一次，结果提交回仓库，Pages 自动重新发布。

> 为什么自选股要放 Secret？因为仓库是公开的，而你持有什么不必公开。`WATCHLIST` 的格式：
>
> ```json
> [{"code":"600519","name":"贵州茅台","market":"A"},
>  {"code":"00700","name":"腾讯控股","market":"HK"}]
> ```

---

## 三、配置

### 自选股

编辑 `config/watchlist.json`：

```json
[
  { "code": "600519", "name": "贵州茅台", "market": "A" },
  { "code": "00700", "name": "腾讯控股", "market": "HK" }
]
```

`market` 为 `A` 或 `HK`；`name` 可以不填，脚本会用东财检索自动补全。

### 重要度规则

`core/rules.py` 里两张表：

- `RULES`：类目 → 关键词。命中即打标签，顺序靠前的优先作为主类目
- `LEVEL_2_TAGS`：命中这些类目算「重点」，页面标红

改完下次采集生效，不用改代码逻辑。

### AI 解读

采集脚本只对**近 72 小时内的重点公告**调用 DeepSeek，单次最多 20 条，结果缓存在 `web/data/summaries.json`。不想花钱就把 `DEEPSEEK_API_KEY` 留空，其余功能照常。

---

## 四、它是怎么跑的

```
GitHub Actions（每小时）
  └─ collector.py
       抓巨潮/东财 → 按规则分级 → （可选）DeepSeek 写解读
       → 写出 web/data/feed.json → 提交回仓库
                    │
GitHub Pages ───────┴─→ web/ 静态页读取 feed.json 渲染
                         已读状态存 localStorage
```

本地模式则是 `server.py` 直接提供 `/api/*`，数据落在 SQLite（`data/watch.db`），可以增删自选。

---

## 五、数据源

| 内容 | 来源 |
|---|---|
| A 股公告 | 巨潮资讯（官方披露，PDF 直链） |
| 港股公告 | 东方财富（港交所镜像） |
| 个股资讯 | 东方财富全文检索（按标题相关性过滤） |
| 研报 | 东方财富研报中心（仅 A 股） |
| 行情 | 腾讯行情 |

全部是公开接口，不需要申请 key。

---

## 六、项目结构

```
stock-radar/
├── collector.py              # 静态采集：抓取 → feed.json（Actions 里跑）
├── server.py                 # 本地服务：静态页 + JSON API + SQLite
├── digest.py                 # 命令行摘要（Markdown）
├── config/watchlist.json     # 自选股（可被 WATCHLIST Secret 覆盖）
├── core/
│   ├── sources.py            # 数据源封装
│   ├── rules.py              # 重要度规则表
│   ├── db.py                 # SQLite（仅本地模式）
│   └── service.py            # 抓取编排 / 看板数据
├── web/                      # 前端（纯原生，无构建）
│   └── data/feed.json        # 采集产物，由 Actions 提交
└── .github/workflows/
    ├── collect.yml           # 每小时采集并提交
    └── pages.yml             # 发布静态站
```

---

## 七、已知限制

- 公告/资讯的抓取窗口是 30 天 / 14 天，更早的要去源站翻
- 资讯靠标题匹配公司名，偶尔会把「提到该公司但主角是别家」的新闻算进来
- A+H 两地上市的公司，H 股披露也会出现在 A 股公告列表里（巨潮本身如此）
- Actions 的定时任务会延迟 10–30 分钟，不是实时
- 仓库 60 天没有任何提交，GitHub 会自动停掉定时任务，点一次 `Run workflow` 恢复

---

## 免责声明

本项目只抓取公开披露的标题与链接，不存储、不再分发新闻正文。数据版权归原站点所有，仅供个人学习研究，不构成任何投资建议。

## License

MIT
