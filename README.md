# 中国政府采购公告采集 Skill

[MIT + NO CLAUDE License（MITNC-1.0）](LICENSE) · Copyright (c) 2026 NERONEEO

从[中国政府采购网](https://www.ccgp.gov.cn/cggg/)采集公开公告。可通过 Codex 调用，也可在命令行独立运行。支持标题检索、公告筛选、按原文链接去重、详情提取和 JSON 导出。无需配置模型密钥或数据库。

> **在线采集要求公网出口 IP 位于中国大陆境内。** 请确认运行脚本的机器访问中国政府采购网时使用的实际出口。启用 VPN、代理或云端运行环境后，出口可能与设备所在地不同。`--confirm-mainland-ip` 表示使用者已确认，脚本不会查询第三方定位服务或更改网络设置。离线演示和本地网页解析无需中国大陆 IP。

## 快速开始

使用 Python 3.10 或更高版本。以下命令适用于 macOS 和 Linux。

```bash
git clone https://github.com/NERONEEO/cn-procurement-crawler-skill.git
cd cn-procurement-crawler-skill
python3 -m venv .venv
source .venv/bin/activate
SKILL=skills/cn-procurement-crawler
python -m pip install -r "$SKILL/requirements.txt"
python "$SKILL/scripts/crawl.py" --mode mock --keyword 网络设备
```

首次运行使用合成数据。预期返回 `"mode": "mock"`、`"count": 1` 和结果文件路径。示例公告的预算为 125000 元，最高限价为 120000 元。所有示例链接均使用 `example.invalid`。

## 在 Codex 中使用

将仓库内的 [skills/cn-procurement-crawler](skills/cn-procurement-crawler) 整个目录安装到 Codex 技能目录。可以在 Codex 中发送下面的安装请求。

> 请用 $skill-installer 安装 https://github.com/NERONEEO/cn-procurement-crawler-skill/tree/main/skills/cn-procurement-crawler

安装完成后，在能使用上述 Python 环境的新会话中试用。

> 用 $cn-procurement-crawler 离线演示筛选网络设备采购公告，列出采购人、预算、截止时间和 JSON 文件路径。

确认出口 IP 后，可以尝试在线检索。

> 已确认访问中国政府采购网的公网出口 IP 在中国大陆境内。用 $cn-procurement-crawler 在线检索标题含“网络设备”的公开招标公告，最多查两页，提取前三条的预算和投标截止时间，附原文链接。

## 在线采集

以下命令沿用快速开始中的环境和 `SKILL` 变量。确认出口后再运行。

```bash
# 在中国政府采购网检索标题，最多两页，排除标题中含“更正”的记录
python "$SKILL/scripts/crawl.py" --mode live --confirm-mainland-ip \
  --source search --keyword 网络设备 --exclude 更正 \
  --type 公开招标公告 --pages 2 --limit 20 --details 3

# 只读中国政府采购网采购公告首页，不请求详情
python "$SKILL/scripts/crawl.py" --mode live --confirm-mainland-ip \
  --source ccgp --details 0
```

| 选项 | 用法 |
| --- | --- |
| `--source search` | 中国政府采购网标题检索。在线时每次传入一个 `--keyword`，检索词会发送给该站。 |
| `--source ccgp` | 默认入口。只解析采购公告首页，按标题在本地筛选。 |
| `--start`、`--end` | 按发布日期筛选，格式为 YYYY-MM-DD，含首尾两天。在线标题检索时成对传入。 |
| `--region`、`--type` | 精确匹配全国站的地域字段和公告类型，例如 `--region 北京 --type 公开招标公告`。不会请求区域交易平台。 |
| `--keyword`、`--exclude` | 标题包含或排除指定词。除在线检索词外可重复指定，同一条件匹配任一值。 |
| `--pages`、`--limit`、`--details` | 默认 1 页、30 条、前 3 条详情。上限分别为 5 页、100 条、10 条。仅在线标题检索可翻页。 |
| `--output-dir` | 结果写入新目录，默认 `runs/时间戳/`。指定目录已存在时停止，保留已有文件。 |

只访问 `www.ccgp.gov.cn` 和 `search.ccgp.gov.cn` 的公开 HTTPS 页面。读取 robots.txt，每次请求至少间隔 2 秒，网络超时设置为 15 秒，临时连接故障最多重试一次。遇到验证、拒绝或限流即停止。仅记录同站附件链接，不下载附件。

## 解析已保存的网页

将中国政府采购网的采购公告首页或标题检索结果页保存为 UTF-8 HTML，单个文件不超过 4 MiB。此模式不联网，不补抓详情。

```bash
python "$SKILL/scripts/crawl.py" --mode html --html ./list.html --keyword 设备
```

## 结果与限制

- `announcement_raw.jsonl` 逐页记录原始 HTML、来源、模式和采集时间，先于结构化提取写入。检索词和公开联系方式可能出现在原始页面中，发布或转发前请检查。
- `announcements.json` 含本次状态、筛选条件、数量、错误及 `items`。用 `list_raw_id` 和 `detail_raw_id` 在原始文件中核对来源。预算和最高限价以人民币元表示。未提取字段为 `null`，详情状态区分已解析、未请求和失败。
- `ok` 表示本次处理成功，结果可以为零。`partial` 表示保留了部分结果且有错误，`failed` 表示采集失败。成功退出码为 0，失败或部分成功为 1，参数错误为 2。在线失败不会混入演示数据。
- 结果仅覆盖所读页面。公告原文可能需要动态加载，页面结构变化也可能导致字段缺失。请以公告原文和后续更正公告为准。
- 当前版本通过合成网页与模拟 HTTP 响应验证。尚未在已确认中国大陆出口的环境中完成在线端到端验证。

## 测试

在仓库根目录运行 `python -m unittest discover -s tests -v`。测试不会向采购网站发起请求。

## 许可

本项目采用 [MITNC-1.0](LICENSE)（`LicenseRef-MITNC-1.0`），属于源码可用许可。由于对特定主体设有限制，它不符合 [OSI 开源定义第 5 条](https://opensource.org/osd)。符合许可条件的用户可以修改、分发和商用，分发时须保留版权及许可声明，并将第 2 条的排除条件延续到衍生作品中。

第 2 条排除 Anthropic、其关联方及条款列明的其他主体，包括为 Anthropic 或其关联方利益运行的 Claude Code。独立用户可以为自身与 Anthropic 无关的目的使用自己选择的工具，包括 Claude Code。这不会授予 Anthropic 留存本项目内容或将其用于训练、评估等用途的权利。

许可范围以[完整条款](LICENSE)为准。单独安装的 Skill 也附带[许可副本](skills/cn-procurement-crawler/LICENSE)。第三方依赖和采集到的公告内容各自适用其原有的许可或使用条件。
