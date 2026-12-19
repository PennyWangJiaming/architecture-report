# 北京工程咨询项目周报（家庭自用版）

每周一次，从北京多个**公开**网站抓取最近 7 天的项目/招标信息，按关键词筛选、去重，然后给家里人发一封中文邮件。

- 不需要网页、后台、账号系统，也不用安装数据库。
- 不登录、不碰验证码/付费墙、不绕访问限制；只抓匿名公开列表页。
- 每站请求间隔 1 秒左右，串行抓取，不并发轰炸。
- 没抓到的类别会在邮件底部如实写明，不假装“信息很全”。
- 两种自动运行方式任选：本机 Windows 任务计划程序，或 GitHub Actions 云端定时（电脑不用开，见 4.1）。

> 详细来源清单、验证结果和未接入原因见 [`docs/sources.md`](docs/sources.md)。

---

## 1. 当前覆盖的来源（已实际验证）

| 来源 | 主要内容 | 状态 |
|---|---|---|
| 北京市公共资源交易服务平台 | 招标公告、招标计划、资格预审公告、政府采购公告 | ✅ 启用 |
| 北京市交通委员会 | 招投标信息（招标计划/公告/中标公示等） | ✅ 启用 |
| 北京市水务局 | 政府采购招标公告 | ✅ 启用 |
| 北京市发展和改革委员会 | 项目批复、行政许可公示 | ✅ 启用 |
| 北京市住房和城乡建设委员会 | 施工许可信息 | ✅ 启用 |
| 北京市规划和自然资源委员会 | 建设工程规划许可证、规划类公示 | ✅ 启用 |

**暂未接入：** 北京市政府采购网（当前网络访问超时）、京能电子商务平台（429 限流）、中国招标投标公共服务平台公告公示（验证码）、北京产权交易所（521）、海淀区公共资源交易信息网（列表由脚本动态渲染）、四库一平台（单页应用，未找到匿名接口）等。原因都记录在 `docs/sources.md`，以后网络或页面变化时可以再试。

**预期要放低的地方：**

- 发改委批复、住建委施工许可、规自委规划许可这类“审批公示”，标题通常不含“全过程工程咨询/项目管理/代建”，默认关键词过滤后可能长期是 0 条；它们的作用是证明这些站在检查范围内，并可在 `config.yaml` 给单个来源加 `extra_keywords` 放宽。
- 民营企业、个人自建房/装修/私人委托：大多数没有稳定的匿名公开列表，本工具只能“尽量覆盖”，不能保证全。
- 本工具只汇总公开信息，**不判断能不能投标、值不值得投**；请点原文链接自行核实。

---

## 2. 目录结构

```text
building_seller/
├─ weekly.py                 # 主流程：抓取 → 过滤 → 去重 → 拼邮件 → 发送
├─ .github/workflows/
│  └─ weekly.yml             # GitHub Actions 定时任务（可选，见 4.1）
├─ scripts/
│  └─ config_from_env.py     # Actions 里用仓库 Secrets 生成 config.yaml
├─ sources/
│  ├─ __init__.py            # 来源注册表
│  ├─ common.py              # 统一 Item、日期解析、HTTP、关键词过滤
│  ├─ bj_ggzy.py             # 北京市公共资源交易服务平台
│  ├─ bj_jtw.py              # 北京市交通委员会
│  ├─ bj_swj.py              # 北京市水务局
│  ├─ bj_fgw.py              # 北京市发展和改革委员会
│  ├─ bj_zjw.py              # 北京市住房和城乡建设委员会（施工许可）
│  └─ bj_ghzrzyw.py         # 北京市规划和自然资源委员会
├─ config.yaml               # 本机实际配置（不提交 Git；邮箱、来源开关、关键词）
├─ config.example.yaml       # 带注释的配置模板（Actions 方式下也以它为准）
├─ requirements.txt          # 运行依赖
├─ requirements-dev.txt      # 测试依赖
├─ run_weekly.bat            # Windows 双击运行
├─ .gitignore                # 排除 .venv、config.yaml、日志/预览等
├─ templates/
│  └─ weekly_email.html      # 邮件 HTML 模板
├─ data/                     # 运行时自动生成；默认不提交，只有下面两个例外
│  ├─ sent.json              # 已发送指纹（去重）；Actions 成功发送后自动提交
│  ├─ last_run.txt           # Actions 最近一次成功运行时间（心跳）；本地运行不写
│  ├─ weekly.log             # 运行日志
│  ├─ preview.html           # 试运行预览
│  └─ preview_sample.html    # 离线版式示例（用测试样本页面生成，仅演示排版）
├─ tests/
│  ├─ fixtures/              # 各来源真实页面样本（离线测试用）
│  ├─ test_sources.py
│  ├─ test_weekly.py
│  └─ test_github_actions.py # Actions 配置生成脚本与 workflow 检查
├─ docs/sources.md           # 来源登记表、验证结果、合规备注
├─ PLAN.md                   # 长期产品规划
└─ CODE_PLAN.md              # V0 代码规划
```

---

## 3. 第一次使用

### 3.1 Python 环境

这台电脑上项目里已经有 `.venv`（Python 3.12，依赖已装好），日常直接用即可。

如果以后把文件夹复制到另一台 Windows 电脑，需要先装 Python 3.12，然后在项目目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 不要改系统 Python 和 PATH；所有命令都用项目里的 `.venv\Scripts\python.exe`。`run_weekly.bat` 也是用这个虚拟环境。

### 3.2 填邮箱配置

打开 `config.yaml`，只改 `mail` 部分（如果打算只用 GitHub Actions 定时运行，见 4.1：邮箱配置填在仓库 Secrets 里，本地 `config.yaml` 仅影响本机手动运行/试运行）：

```yaml
mail:
  smtp_host: smtp.qq.com
  smtp_port: 465
  use_ssl: true
  username: 你的发件邮箱@qq.com
  password: "邮箱授权码，不是登录密码"
  from: 你的发件邮箱@qq.com
  to:
    - 你的收件邮箱@qq.com
  subject_prefix: "北京工程咨询项目周报"
  send_when_empty: true
```

**QQ 邮箱授权码怎么拿：**

1. 网页登录 QQ 邮箱 → 右上角“设置” → “账号”（或“账户”）；
2. 找到“POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV 服务”；
3. 开启“POP3/SMTP 服务”或“IMAP/SMTP 服务”，按提示验证；
4. 生成“授权码”，复制到 `password`。**不是** QQ 登录密码。

163 邮箱类似：设置 → POP3/SMTP/IMAP → 开启服务 → 获取授权码，`smtp_host` 填 `smtp.163.com`。

企业邮箱的服务器地址、端口、是否用 SSL 需要问单位管理员；587 端口通常把 `use_ssl` 改成 `false`（用 STARTTLS）。

> 第一次上线前，`to` 先只填自己的邮箱；确认收到、排版正常后，再加家里人的地址。
>
> `config.yaml` 里有授权码，不要发到群里，也不要上传到公开网盘/代码仓库。如果泄露了，去邮箱后台停用旧授权码、重新生成一个。

### 3.3 先试运行（不需要邮箱配置）

双击 `run_weekly.bat` 会直接正式运行；先看效果请用命令行：

```powershell
.\.venv\Scripts\python.exe weekly.py --dry-run
```

或者：

```powershell
.\run_weekly.bat --dry-run
```

运行完会生成 `data\preview.html`，双击用浏览器打开即可。试运行**不会发邮件，也不会写 `data\sent.json`**，可以反复跑。

预览里应该能看到：

- 本周新增条数、成功/失败来源数；
- 按来源分组的条目表：发布日期、标题（点开原文）、采购人/建设单位、截止时间；没有的字段显示“—”；
- 底部“本周来源覆盖说明”：每个来源抓了多少、匹配多少、新增多少，失败的来源和原因，以及暂未覆盖的类别。

> 运行耗时：6 个来源串行抓取，通常一共 4–6 分钟（公共资源交易平台公告量大、4 个栏目合计约 95 页，为防限流每页间隔 1.5 秒，约 4 分钟；其余来源几秒到十几秒；每个来源另有 600 秒硬上限兜底）。窗口里没有输出时先看 `data\weekly.log`。

### 3.4 正式发送一次

```powershell
.\.venv\Scripts\python.exe weekly.py
```

成功后：

- 收件人会收到邮件；
- 本次新条目的指纹写入 `data\sent.json`；
- 日志追加到 `data\weekly.log`。

**立刻再运行一次**做去重检查：同样的公告不应该再出现（如果 `send_when_empty: true`，可能会收到一封“新增 0 条”的邮件，这是正常的）。

---

## 4. 设置每周一自动运行（两种方式，二选一）

- **4.1 GitHub Actions**：跑在 GitHub 云端，自己电脑不用开、不用配任务计划；需要 GitHub 账号，并把代码放到一个仓库里。
- **4.2 Windows 任务计划程序**：跑在这台电脑上，已实际验证过；电脑周一要开着。

两种方式互不冲突，也可以先只设一种。

### 4.1 GitHub Actions（电脑不用开）

**可以。** 仓库里已经准备好两个文件：

- `.github/workflows/weekly.yml`：定时任务 + 手动按钮；
- `scripts/config_from_env.py`：在 Actions 运行时用仓库 Secrets 现场生成 `config.yaml`，授权码不写进代码，也不提交。

工作方式：

- 每周一**北京时间 08:30**（cron `30 0 * * 1`，UTC 周一 00:30）自动运行 `python weekly.py`；
- 邮箱授权码只放在仓库 **Secrets** 里（加密，日志不显示）；
- 正式发送成功后，自动把 `data/sent.json` 和 `data/last_run.txt` 提交回仓库，供下次去重；
- 每次运行都会把 `data/weekly.log`（试运行还含 `data/preview.html`）打包成 `weekly-debug` 附件，保留 14 天，方便排查；
- 手动运行时可以勾选“dry_run”：只试运行、不发邮件、不改 `sent.json`。

**一次性设置步骤**

1. **建一个私有仓库**
   - 登录 [github.com](https://github.com)（没有就注册一个）；
   - 右上角 `+` → `New repository`；
   - 仓库名例如 `bj-weekly-digest`，选 **Private（私有）**；不要勾选 Add README / .gitignore / license（保持空仓库，方便上传），点 `Create repository`。
2. **把项目上传到仓库**
   - 本机目前没装 Git，推荐装 **GitHub Desktop**（图形界面，自带 Git，官网 desktop.github.com）；熟悉命令行也可以装 Git for Windows；
   - GitHub Desktop：`File` → `Add local repository` → 选本项目文件夹（提示不是 Git 仓库时点 `create a repository`，不要勾选初始化 README）→ 左下角填一句提交说明 → `Commit to main` → `Publish repository` → 勾选 **Keep this code private**；
   - 命令行方式（装好 Git 后，在项目目录执行）：
     ```powershell
     git init
     git add .
     git commit -m "init weekly digest"
     git branch -M main
     git remote add origin https://github.com/<你的用户名>/<仓库名>.git
     git push -u origin main
     ```
   - 提交前确认 `git status` 里**没有** `config.yaml`、`.venv/`、`data/`（`.gitignore` 已排除它们），更不要把邮箱授权码写进任何要上传的文件；
   - 实在不想装 Git，也可以在仓库网页 `Add file` → `Upload files` 手动上传，但必须保留 `.github/workflows/`、`sources/`、`scripts/`、`templates/`、`tests/` 的目录结构，且不要上传 `config.yaml`、`.venv`、`data`；文件较多，还是推荐 GitHub Desktop。
3. **添加仓库 Secrets**
   - 仓库页 → `Settings` → `Secrets and variables` → `Actions` → `New repository secret`，按下面名字逐个添加（名字必须完全一致，大写+下划线）：

     | Secret 名称 | 填什么 | 必填 |
     |---|---|---|
     | `SMTP_HOST` | `smtp.qq.com`（163 邮箱填 `smtp.163.com`） | 是 |
     | `SMTP_PORT` | `465`（SSL）或 `587`（STARTTLS） | 是 |
     | `SMTP_USERNAME` | 发件邮箱完整地址 | 是 |
     | `SMTP_PASSWORD` | 邮箱**授权码**（不是登录密码，获取方法见 3.2） | 是 |
     | `SMTP_TO` | 收件邮箱；多个用英文逗号隔开，如 `a@qq.com,b@163.com` | 是 |
     | `SMTP_FROM` | 发件人地址；不填默认等于 `SMTP_USERNAME` | 否 |
     | `SMTP_USE_SSL` | `true` / `false`；不填时端口 465 用 SSL，其他端口用 STARTTLS | 否 |
     | `MAIL_SUBJECT_PREFIX` | 邮件标题前缀 | 否 |
     | `MAIL_SEND_WHEN_EMPTY` | 0 条新增时是否仍发信：`true` / `false` | 否 |

   - 第一次试运行（第 5 步）可以先不填 Secrets；正式运行（第 6 步）前必须填好 5 个必填项。
4. **允许工作流写仓库、启用 Actions**
   - `Settings` → `Actions` → `General` → `Workflow permissions` → 选 **Read and write permissions** → `Save`（否则发送成功后没法保存 `sent.json`）；
   - 如果 `main` 分支设了保护规则，需要允许 `github-actions[bot]` 直接推送，否则保存 `sent.json` 会失败（个人仓库默认没有保护，一般不用改）；
   - 如果 `Actions` 页面提示工作流被禁用，点启用；如出现允许 Actions 的提示，选允许。
5. **先手动试运行**
   - 仓库页 → `Actions` → 左侧点 `Weekly Beijing Project Digest` → 右侧 `Run workflow`；
   - `Branch` 选 `main`，`dry_run` 默认已勾选（保持勾选），点绿色 `Run workflow`；
   - 等约 5 分钟；点进这次运行，滚到页面底部 `Artifacts` 下载 `weekly-debug`，解压后打开 `preview.html` 看预览，`weekly.log` 看每个来源的抓取情况（来源失败原因也在这里）。
   - 试运行不发邮件、不改仓库里的 `sent.json`。
6. **正式运行一次**
   - 再点 `Run workflow`，这次**取消勾选 dry_run**（不勾选才是正式运行）；
   - 完成后收件箱应收到本周周报（默认 `send_when_empty: true`，新增 0 条也会收到“无新增”简报）；
   - 仓库首页会出现 `github-actions[bot]` 的提交 `chore: update weekly digest state (...)`，里面有 `data/sent.json` 和 `data/last_run.txt`；
   - 不勾选 dry_run 再跑一次做去重检查：同样的公告不应再出现，仓库里 `sent.json` 不变。
7. **之后不用管了**
   - 每周一北京时间 08:30 自动触发；GitHub 的定时任务可能延迟几分钟到几十分钟，属正常；
   - 定时任务只在**默认分支**（`main`）上运行，之后改配置记得推到 `main`；
   - 公开仓库如果 60 天完全没有任何仓库活动，GitHub 会暂停定时任务；本流程每次正式运行成功都会提交 `data/last_run.txt`，让仓库保持活跃。私有仓库不受这条限制，`last_run.txt` 同时当作“最近一次成功运行时间”的心跳记录。

**用 Actions 时怎么改关键词/来源开关**

Actions 里没有你本机的 `config.yaml`，它每次都按 **`config.example.yaml` + Secrets** 现场生成配置。所以要让 Actions 生效，请改 `config.example.yaml`（来源开关、`keywords`、`exclude_keywords`、`days`、`extra_keywords` 都在里面）并 commit、push；本地 `config.yaml` 只影响你本机运行。不要把授权码写进 `config.example.yaml`。

**如实说明的限制**

- 配置生成脚本、workflow 语法和离线测试都在本地验证过，但**还没有真正在 GitHub 上触发过**（本机没装 Git，也还没有 GitHub 仓库）；请务必按第 5 步先试运行、下载 `weekly-debug` 确认，再执行第 6 步。
- GitHub 的云端机器在境外：如果北京这些政府网站对境外访问限制或超时，`weekly.log` 会记录来源失败，极端情况下全部失败 → 不发邮件、本次运行失败。遇到这种情况改用 4.2 的 Windows 任务计划程序即可，代码不用改。
- 每次运行约 5–6 分钟；私有仓库在 GitHub Free 每月有 2000 分钟 Actions 额度，一周一次远远够用。公开仓库免费但代码所有人可见（授权码在 Secrets 里不会公开，仍建议用私有）。
- 如果“Run weekly digest”步骤成功（邮件已发）但最后保存 `sent.json` 失败，通常是第 4 步的 Workflow permissions 没开；修正后建议留意下一次运行是否重复（重叠窗口内个别公告可能重发）。

### 4.2 Windows 任务计划程序（本机运行）

推荐时间：**每周一 08:30**。电脑需要开着、联网；如果周一没开机，按下面的“错过补跑”设置，开机后会尽快运行。

1. 按 `Win + R`，输入 `taskschd.msc`，回车，打开“任务计划程序”。
2. 右侧点“创建任务…”（不要用“创建基本任务”）。
3. **常规**：
   - 名称：`北京工程咨询项目周报`
   - 选择“只在用户登录时运行”（最简单）；如果希望不登录也运行，选“不管用户是否登录都要运行”，需要输入 Windows 账户密码。
   - “使用最高权限运行”不需要勾。
4. **触发器** → 新建：
   - 开始任务：`按预定计划`
   - 设置：`每周`，星期一，08:30
   - 勾选“启用”
   - 如果界面里有“如果任务错过计划开始时间，请尽快运行任务”，勾上。
5. **操作** → 新建：
   - 操作：`启动程序`
   - 程序或脚本：`<项目目录>\.venv\Scripts\python.exe`
   - 添加参数：`weekly.py`
   - 起始于：`<项目目录>`（例如 `C:\Users\Jiaming\Documents\building_seller`）
6. **条件**：
   - 如果是笔记本，取消“只有在计算机使用交流电源时才启动此任务”（否则拔电时不跑）。
   - 其他保持默认即可。
7. **设置**：
   - 勾选“允许按需运行任务”；
   - 勾选“如果错过计划开始时间，请尽快运行任务”（不同 Windows 版本位置略有不同，可能在触发器的高级设置里）；
   - “如果此任务已经运行，以下规则适用”：选“不启动新实例”；
   - “如果任务失败，按以下频率重新启动”：可以不设，或设 1 次 / 10 分钟。
8. 点“确定”保存。右键任务 →“运行”，测试一次；然后看 `data\weekly.log` 和邮箱。

> 任务计划程序里的路径要用**绝对路径**，并且指向 `.venv\Scripts\python.exe`，不要用系统 `python`。`weekly.py` 内部按脚本所在目录找配置和数据，所以“起始于”填项目目录最稳妥。

---

## 5. 日常怎么改

> 下面写的是本机运行用的 `config.yaml`。如果你用 GitHub Actions 自动运行，这些配置项要改 `config.example.yaml` 并 commit、push 才生效（原因见 4.1）。

### 5.1 改关键词

编辑 `config.yaml`：

```yaml
filters:
  keywords:
    - 全过程工程咨询
    - 全过程咨询
    - 项目管理
    - 代建
  exclude_keywords: []      # 例如 ["食材", "保洁", "绿化养护"]
  days: 7
```

- 标题包含**任一**关键词才进入周报；
- 标题包含**任一**排除词就丢弃（排除优先）；
- 改完直接下次运行生效，不用改代码；
- `days: 7` 表示含今天共 7 天（例如 12/19 运行 → 12/13 至 12/19）。

### 5.2 开关来源

```yaml
sources:
  - code: bj_ggzy
    enabled: true
  - code: bj_jtw
    enabled: false      # 暂时不想看交通委，就改成 false
```

### 5.3 给单个来源放宽关键词（可选）

比如想让“施工许可/项目批复”多进来一些，可以只给该来源加额外关键词：

```yaml
sources:
  - code: bj_zjw
    enabled: true
    extra_keywords: ["学校", "医院", "老旧小区"]
```

这些词只对这个来源生效，不会影响其他来源。加得越宽，邮件条目越多，需要自己权衡。

### 5.4 单源调试

```powershell
.\.venv\Scripts\python.exe weekly.py --source bj_ggzy --dry-run
```

只跑一个来源并生成预览，适合某站改版后排查。可用 code：`bj_ggzy`、`bj_fgw`、`bj_ghzrzyw`、`bj_zjw`、`bj_jtw`、`bj_swj`。

### 5.5 数据文件

- `data\sent.json`：自动维护的已发送指纹。**不要手动改**；删掉它会导致下次把窗口内的公告重新发一遍（如果确实想重发，可以先备份再删）。用 Actions 时它保存在仓库里，每次成功发送后自动提交。
- `data\weekly.log`：每次运行追加日志。某来源失败时，这里会有错误原因。用 Actions 时可在 `Actions` 运行页底部 `weekly-debug` 附件里下载。
- `data\preview.html`：只有 `--dry-run` 会生成，正式发送不覆盖它。用 Actions 时在 `weekly-debug` 附件里下载。
- `data\last_run.txt`：只有 GitHub Actions 正式运行成功后写入并提交，记录最近一次运行时间与触发方式；本地运行不会写。
- `data\preview_sample.html`：离线版式示例（用 `tests\fixtures` 里的真实页面样本拼的排版示例，条目并非某一周的关键词筛选结果），仅用于预览样式，可删。

---

## 6. 出错时是什么行为

| 情况 | 行为 |
|---|---|
| 某个来源打不开/改版 | 该来源记失败，其他来源照常抓；邮件底部写明失败来源和原因 |
| 某个来源请求卡住 | 单次请求有超时；整个来源超过 600 秒按失败跳过，继续抓其他来源 |
| 所有来源都失败 | **不发邮件**（避免误报“本周无新增”），日志记错误，退出码 1 |
| SMTP 发送失败 | 不写 `sent.json`，下次运行会重试 |
| 本周 0 条新增 | 按 `send_when_empty`：`true` 发“新增 0 条”简短邮件；`false` 跳过 |
| 同一公告再次抓到 | 指纹相同，跳过 |
| 同一链接内容更正 | 指纹变化，作为“内容更新”再发一次 |
| `sent.json` 损坏 | 本次不运行并报错（避免误重发）；检查/备份后处理 |
| Actions 缺少 Secrets（正式运行） | 生成配置那步失败并列出缺的变量名，不发邮件 |
| Actions 保存 `sent.json` 失败（推送被拒） | 邮件可能已发出；在运行日志看原因，通常是没开 `Workflow permissions`（见 4.1 第 4 步） |

退出码：`0` 正常（含试运行成功）、`1` 运行/抓取/发送失败、`2` 配置错误（如缺少邮箱配置、来源 code 写错、Secrets 缺失）。

---

## 7. 常见问题

**Q：提示 `SMTPAuthenticationError` / `535 Authentication failed`？**  
A：`password` 填成了登录密码，或者没有开启 SMTP 服务/授权码已失效。按 3.2 重新生成授权码。企业邮箱还要确认 SMTP 地址和端口。

**Q：正式运行提示“邮件配置不完整”？**  
A：`config.yaml` 的 `username`、`password`、`from`、`to` 还有空值。试运行不需要这些；正式发送必须填。

**Q：收不到邮件？**  
A：先看垃圾邮件箱；确认 `to` 地址没写错；企业邮箱可能拦截外部发件人，先把发件地址加白名单。

**Q：某个来源总是失败？**  
A：看 `data\weekly.log` 的具体错误；政府网站可能改版、临时维护或限制访问。先关掉该来源（`enabled: false`），其他来源不受影响；有空再按 `docs/sources.md` 的方法检查页面结构。不要尝试用登录/验证码/代理池绕过限制。

**Q：为什么发改委、住建委、规自委的条目经常是 0 条？**  
A：这些是审批/许可公示，标题通常不含“全过程工程咨询/项目管理/代建”。默认关键词过滤后自然很少。需要的话按 5.3 给单个来源加 `extra_keywords`，但会增加噪声。

**Q：为什么没有北京市政府采购网？**  
A：当前网络访问 `www.ccgp-beijing.gov.cn` 多次超时，无法稳定验证和测试；没有把未验证的解析器塞进来。详见 `docs/sources.md`。如果以后网络恢复，可以按“新增来源”的步骤接入。

**Q：邮件样式想改？**  
A：改 `templates\weekly_email.html`。保留 `{{TITLE}}`、`{{PERIOD}}`、`{{OVERVIEW}}`、`{{SECTIONS}}`、`{{COVERAGE}}`、`{{GENERATED_AT}}`、`{{PREHEADER}}` 这些占位符即可；条目 HTML 由 `weekly.py` 生成。

**Q：能用 GitHub Actions 跑、不用开自己电脑吗？**  
A：可以，步骤见 4.1：建私有仓库 → 上传项目 → 加仓库 Secrets → 在 Actions 里保持勾选 `dry_run` 试运行 → 再取消勾选正式运行一次；之后每周一 08:30 自动跑。注意本机没有真正在 GitHub 上触发过，第一次务必先试运行并下载 `weekly-debug` 看 `weekly.log`，确认云端能正常访问这几个北京网站。

**Q：在 Actions 里改了关键词/来源开关，怎么没生效？**  
A：Actions 每次以 `config.example.yaml` + Secrets 现场生成配置，不读你本机的 `config.yaml`。改 `config.example.yaml` 并 commit、push 到 `main` 才生效。

**Q：Actions 里某个来源失败或全部失败？**  
A：下载那次运行的 `weekly-debug` 附件看 `weekly.log`。云端机器在境外，可能是某些政府网站对境外访问限制/超时；全部来源失败时不会发邮件。可以改用 4.2 的 Windows 任务计划程序（本机网络已实测 6/6 成功）。

**Q：GitHub 到点了怎么没跑？**  
A：定时任务常见延迟几分钟到几十分钟；再确认代码在默认分支 `main` 上、Actions 已启用、工作流没被禁用。公开仓库 60 天无活动会被 GitHub 暂停定时任务，正常每周成功运行会提交 `data/last_run.txt`，保持仓库活跃。

**Q：能不能抓需要登录/验证码的网站？**  
A：不能。本工具只访问匿名公开页面；遇到验证码、登录、付费墙就记录为“不适用”，不绕过。

---

## 8. 测试

离线测试只使用 `tests/fixtures/` 里的真实页面样本，不联网：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

覆盖：各来源解析、日期解析、关键词/排除词/日期窗口过滤、指纹稳定性、sent.json 去重与“内容更新”、邮件 HTML 转义、SMTP 配置校验、试运行不写 sent.json、正式发送成功后写 sent.json、发送失败不写 sent.json、全部来源失败不发信、GitHub Actions 配置生成（Secrets → config.yaml、缺失报错、不打印授权码）、workflow 步骤与 cron（对应北京时间周一 08:30）等。

如果网站改版，测试会先失败，提醒更新解析器和 fixture；这比等到周一才发现更好。

---

## 9. 加一个新来源（开发用）

1. 按 `docs/sources.md` 的准入检查验证：匿名可访问、robots/条款不禁止、能稳定拿到标题+链接+日期、低频请求；
2. 在 `sources/` 新建 `bj_xxx.py`，暴露：
   - `CODE`、`NAME`；
   - `parse_listing(...)`（可选，方便测试）；
   - `fetch(since: date) -> list[Item]`，用 `common.make_item()` 构造条目，翻页遇到早于 `since` 的日期就停；
3. 在 `sources/__init__.py` 的 `_MODULES` 里 import 并加入；
4. 在 `config.yaml` / `config.example.yaml` 加 `code` 开关；
5. 在 `docs/sources.md` 登记状态和字段；
6. 加一份真实页面到 `tests/fixtures/`，补解析测试；
7. 跑 `--source bj_xxx --dry-run` 验证。

主流程 `weekly.py` 不用动。

---

## 10. 安全与边界

- 只抓公开页面；不登录、不验证码、不付费、不绕限流。
- 每站串行、低频（约 1 秒/请求），只抓列表页，不下载附件。
- 邮件只包含公开公告的标题、链接和少量公开字段，不包含个人隐私。
- `config.yaml` 含 SMTP 授权码；不要外传。泄露后立即在邮箱后台停用/重置授权码。
- 用 GitHub Actions 时，授权码只放在仓库 Secrets 里（日志不会打印），不要写进 `config.example.yaml`、workflow 或代码；`config.yaml` 已被 `.gitignore` 排除，不要强制提交。建议用私有仓库。
- workflow 只用仓库自带的 `GITHUB_TOKEN`（`contents: write`）提交 `data/sent.json` 和 `data/last_run.txt`，不需要 Personal Access Token；不要把这个仓库的写权限随便给别人。
- 工具只做信息汇总，不构成投标建议；是否参与、是否符合资格，请以原文和招标文件为准。
