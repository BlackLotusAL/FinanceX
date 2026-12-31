# FinanceX v2.0

零第三方依赖、100% 纯本机离线的个人收支记账与月度净资产记录工具。
全部数据仅存在本机单文件 `data/finance.db`，只监听 `127.0.0.1`。

## 核心特性

- **零依赖、零外网请求**：100% 基于 Python 3.12+ 标准库与原生前端（HTML / CSS / ES Modules / SVG），无需 `.venv` 或 `pip install`。
- **3 个平级主页面**：
  - **总览**：净资产走势图（缺月留空不插值）、最近 12 个月数字条、任意月账户明细占比 + 内嵌「记余额」抽屉；
  - **账单**：月度收支 KPI、扁平单级分类、行内一键下拉改分类、原生「未分类」筛选 + 内嵌「固定收支」模板抽屉；
  - **利润表**：年度按月收支与储蓄率矩阵，点击任意单月数字直跳账单页对应分类查账改账。
- **双渠道账单导入**：支持支付宝 CSV（UTF-8 / GBK）与微信 xlsx，非收支内部转账/提现默认跳过，订单号精确去重，按商户自动预填分类，未分类条目置顶且允许先入账后补全。
- **单人民币极简盘点**：所有券商与投资软件合并为一个「交易账户」，每月手填一次折合人民币总余额即可（负债填负数）。

## 启动

需要 Windows 10/11 + Python 3.12 及以上版本。

- **双击 `start.bat`**：直接启动并自动打开浏览器 <http://127.0.0.1:8730/>，关闭命令行窗口即退出。
- 或手动运行：

```bash
python -m app --port 8730
```

## 备份与迁移

- **自动备份**：每日首次启动最多自动备 1 份 + 每次账单导入前 + 每次覆盖已有余额快照前，使用 SQLite 在线备份 API 保存至 `data/backups/`，全局保留最近 10 份。
- **回滚恢复**：关闭程序窗口后，将 `data/backups/` 下对应时间点的 `.db` 文件复制覆盖 `data/finance.db` 即可。
- **导出与迁移**：在「分类与备份」页可一键导出全部流水 CSV（UTF-8 带 BOM）；整机迁移只需拷贝 `data/finance.db` 单文件。

## 代码目录结构

```text
FinanceX/
├── .python-version                 # 固定 Python 3.12
├── pyproject.toml                  # 项目元数据（requires-python >= 3.12）
├── docs/
│   └── PRD.md                      # v2.0 极简定稿产品需求文档
├── app/
│   ├── __init__.py                 # 版本信息
│   ├── __main__.py                 # CLI 启动入口与 3.12 版本校验
│   ├── config.py                   # 路径与端口配置
│   ├── storage/                    # 持久化与备份层
│   │   ├── db.py                   # SQLite 7 张表 Schema、默认分类与旧库自动迁移
│   │   └── backup.py               # 统一自动备份（全局保留 10 份）
│   ├── services/                   # 领域业务逻辑层
│   │   ├── ledger.py               # 月度流水、扁平分类与储蓄率统计
│   │   ├── parsers.py              # 支付宝 CSV + 微信 xlsx 解析
│   │   ├── importer.py             # 导入预览（非收支跳过、去重、预填）与入账
│   │   ├── templates.py            # 每月固定收支模板与一键生成
│   │   ├── stocktake.py            # 账户管理、月度余额快照与总览数据
│   │   └── reports.py              # 年度利润表与 CSV 导出
│   ├── web/                        # HTTP 服务与路由层
│   │   ├── http.py                 # 本机 HTTP 服务与安全护栏（Host/Origin/CSRF）
│   │   └── routes.py               # 24 个 JSON API 路由
│   └── static/                     # 零依赖原生前端
│       ├── index.html
│       ├── css/app.css
│       └── js/
│           ├── app.js              # 5 路由 SPA 调度
│           ├── api.js              # HTTP 封装与防重提交
│           ├── fmt.js              # 数字、日期与符号格式化
│           ├── ui.js               # 公共报头、分类下拉、Toast 与弹窗
│           └── pages/
│               ├── overview.js     # 总览 + 内嵌「记余额」抽屉
│               ├── bills.js        # 账单 + 内嵌「固定收支」抽屉
│               ├── import.js       # 全宽导入账单（3 Tab）
│               ├── is.js           # 年度利润表（单月格直跳账单）
│               └── settings.js     # 扁平分类管理、只读备份清单与 CSV 导出
└── tests/                          # 分域单元测试与端到端 HTTP 测试
```

## 运行测试

```bash
python -m unittest discover tests
```
