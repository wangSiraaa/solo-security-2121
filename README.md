# 维护分支修正移植与复核台

这是一个完全虚构、离线运行的校词软件演练场。它用真实 Git 分支、可解压交付包、虚构教室、本地模拟接收柜和签名背书，回答一个问题：

> 主线已审过的修正，维护分支能沿用哪一张发布背书？

答案不是“同名补丁即可沿用”，而是：

1. **只有背书明确覆盖、且实际调用入口的模块/词表/契约哈希完全一致的对象，才能沿用原背书。**
2. 原生重写即使本地输出相同，也不能照签主线背书；必须按该分支的真实入口、依赖和观察行为重验，并签发只覆盖该分支/提交的声明。
3. 原样封存主线组件和词表时，原背书只覆盖哈希一致的原样部分；旧词号兼容层、打包组合和教室行为必须单独复核。兼容层或词表一改版，组合背书须重审。
4. 来源真实只证明包的来历，不证明目标教室所需词表仍在、离线零外传或承诺覆盖完整。

## 一条命令重建全部演练

```sh
python3 -m reviewdesk.cli demo
```

该命令会：

- 从 `main` 创建两个真实维护分支及同名修正/合并记录：
  - `maint/qianzi-native`：千字社，原生实现 + 四位旧词号；
  - `maint/bihe-sealed-component`：碧荷社，原样封存主线 resolver/词表 + 旧词号边界；
  - `trial/swapped-called-impl`：反向演练分支，补丁/合并名相同，但实际入口是未背书的 `mojiao.other_native:resolve`。
- 记录实际入口、函数/模块哈希、全部 `mojiao/**/*.py` 哈希、词表 `list_id/version/hash`、调用方契约和观察行为到哈希链账本 `review-desk/ledger.jsonl`。
- 签发 Ed25519 虚构发布背书到 `review-desk/endorsements/`。
- 构建并签名学校包 `dist/qianzi-school-1.0.0.tar.gz`，安装到 `classrooms/xian-ge-room-01/`。
- 独立把新版词表 `school-promised-modern-2.2.0.json` 加入已安装教室。
- 启动又断开模拟接收柜，完成旧词号离线验收。
- 演练三个反向案例：偷换实际入口、恢复实现后撤走目标词表、本地答案正确但兼容层外传待查词。
- 输出机器报告 `review-desk/reports/final-report.json` 和人读报告 `review-desk/reports/final-report.md`。

学校实际安装的是千字社包；碧荷社路线也会生成 `dist/bihe-sealed-review-1.0.0.tar.gz`，供复核“原样组件背书可继承到哪一个哈希边界”。

## 复核者怎么用发到手里的包

```sh
tar -xzf dist/qianzi-school-1.0.0.tar.gz -C /tmp/review
cd /tmp/review/qianzi-school-1.0.0

python3 verify.py --human
./ww lookup 1001 --human
./ww lookup 1002 --human
```

`verify.py` 会校验：

- `MANIFEST.json` 的 Ed25519 签名；
- 清单内全部文件哈希；
- 包内背书签名。

独立词表更新后，在已安装教室可看到：

```sh
cd classrooms/xian-ge-room-01
./ww wordlists
./ww lookup 1001 --human       # 旧承诺词号仍离线可用
./ww lookup 1004 --human       # 2.2.0 新增且带旧词号
./ww lookup W-NEW-017 --mode old-id
# status=contract_error：新版专用号不在旧词号调用契约内
```

## 查询模拟接收柜

```sh
# 查询登记在内的所有柜
python3 -m reviewdesk.cli cabinet query --all

# 只查某个词是否曾被任何柜收到；有命中时配合 --exit-code-on-hit 返回 1
python3 -m reviewdesk.cli cabinet query --all --word 1002 --exit-code-on-hit

# 直接查询单个柜文件
python3 -m reviewdesk.cli cabinet query --state review-desk/cabinets/leaky-drill.jsonl

# 手动启动一个 HTTP 接收柜
python3 -m reviewdesk.cli cabinet serve \
  --state review-desk/cabinets/manual.jsonl \
  --cabinet-id manual \
  --port 8765
```

## 关键背书

- `END-MAIN-1396`：主线已审 resolver + 指定 2.1.0 词表/契约。
- `CARRY-BIHE-VERBATIM-1396`：仅确认碧荷分支中哈希一致的原样组件/词表可继承主线背书。
- `END-BIHE-COMPOSITION-1396`：只覆盖碧荷分支指定提交上的旧词号边界与组合；`compat_oldid.py`、契约或词表哈希变化即须重审。
- `END-QIANZI-BRANCH-1396`：只覆盖千字社原生分支指定提交、旧词号契约和记录的依赖树；不覆盖其他分支，也不自动覆盖未来词表内容。
- `DELIVERY-XIANGE-1396`：弦歌小学教室的离线覆盖/零接收柜事件验收收据。

## 巡讲台：同一修正送给两个阅览室，馆员签哪张许可才能现场演示

复核台解决“分支修正/旧号合同/原样继承背书”是否成立；`tourdesk/` 巡讲台解决下一步：
驻馆馆员凭哪张许可、在哪台读机、对哪一批词号，才能现场开一场可跑的课。

隐喻到工程概念的对应：

| 演练词汇 | 工程含义 |
| --- | --- |
| 阅览室 / 读机 | 一台安装了某个分支交付包的设备（隔离存档位一次只能承载一场） |
| 准备席 | 在真实分支入口与实际装包上探查可演示词号、所需本地词表与批准调用范围，签适用清单 |
| 驻馆台 | 持实际读机、馆员演示权限与互不重叠场次的现场执行方 |
| 发行席 | 具名许可的在线签发方，按“拍”模拟可达性 |
| 适用清单 | 准备席 Ed25519 封印的具名清单（入口/词表哈希/范围/核准词号） |
| 开课联 | 真实离线跑完后封印的收据，报名人可凭预约号查询 |
| 公开练习词条 / 整场离线 | 两档授权：`public-read`（仅公开练习词号 1001）与 `full-offline`（全部承诺旧号） |

核心纪律：

1. **离线验收通过不等于驻馆员有权出整场**：仍须适用清单 + 具名许可 + 馆员权限 + 空场同时满足。
2. **本地备份表不能扩大范围**：词号集合取“本地存在 ∩ 词表被有效背书覆盖 ∩ 调用合同承诺”的交集；词表哈希一改，整张表失去背书覆盖。
3. **入口必须哈希佐证**：只同名不构成覆盖，偷换实际调用模块（哈希变化）会被准备席挡下。
4. **占位不是已演示**：守卫拒绝的场次落成 `placeholder`，改派有权限的馆员重办后才出 `completed` 开课联，原记录仍可查。

两种取材方案：

- `prestage-basket`（课前预封演示篮）：旧读机只有一个隔离存档位，留篮前**必须先结束仍在进行的自由阅览**。
- `named-list-on-demand`（开课时取具名清单，本演练选定）：读机可继续自由阅览用到最后；但发行席当拍不可达时本次巡讲必须改期等待。

### 一条命令重放巡讲演练

```sh
python3 -m tourdesk.cli demo
```

该命令会在 `tour-desk/` 下复制 `dist/` 的两个真实分支装包作为两台读机，并演练：

- **正向时序**：自由阅览承诺留到第三拍、巡讲第三拍开场；发行席第三拍不可达、第四拍恢复。
  柜员在第三拍交代改期并签改期凭件，第四拍取回具名清单后真实离线跑完，开课联可查。
- **预封方案**：先证明自由阅览未结束时无法留篮，结束后才在碧荷读机隔离存档并开课。
- **反向一·缺练习词号**：只把实际词表改成缺 1002，准备席签不出整场（词表哈希失保、所有词号进 `refused`），发行席拒绝发空许可。
- **反向二·仅公开单读授权**：恢复词表但把授权调成 `public-read`，新馆员不得一并播放全场；同一张许可只能演示 1001。
- **反向三·改班次重办**：无权整场的新馆员先留下占位，改派有权限的馆员重办成功；占位不被当成已演示，开课联可按预约号查到。

### 查询与校验

```sh
# 报名人凭预约号查开课联（改期后的新场次可查；被改期的原场次不会被冒领成已开课）
python3 -m tourdesk.cli receipt --reservation-id RSV-ROADSHOW-01-R4

# 校验发行席具名许可与准备席适用清单的 Ed25519 签名
python3 -m tourdesk.cli verify-permit --permit tour-desk/issuer/issued/PERMIT-RSV-ROADSHOW-01-R4.json
python3 -m tourdesk.cli verify-applicability --list-id APPL-ROADSHOW-01
```

背书信任根使用每台读机随包自带的 `PUBLISHER.pub`（与随包 `verify.py` 一致）；适用清单与具名许可由复核台同一套 Ed25519 工具封印，巡讲事件追加进同一条哈希链账本 `review-desk/ledger.jsonl`。

## 目录

```text
mojiao/                     主线新版运行时与已审 resolver
wordlists/                  初始本地词表（旧表 + 新版 2.1.0）
updates/                    交付后才独立发布的新版词表 2.2.0
contracts/                  调用方约定
lab/overlays/               两个维护分支和反向演练的覆盖件
scripts/bootstrap_branches.py
reviewdesk/                 复核台、账本、签名、探针、模拟柜和编排
tourdesk/                   巡讲台：适用清单、发行席具名许可、驻馆场次、改期与开课联
bundle-assets/              随包发布的 ww 与 verify.py
classrooms/                 demo 后生成的虚构教室安装
dist/                       demo 后生成的交付包
review-desk/                账本、背书、报告、柜状态和公钥
tour-desk/                  巡讲演练状态、读机副本、许可、改期凭件、开课联与报告（可重生成）
```

私钥 `review-desk/publisher-ed25519.key.pem` 仅为本地演练生成，已被 `.gitignore` 忽略；这不是真实发布 CA。
