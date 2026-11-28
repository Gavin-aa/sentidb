# 库的管理那一屏 · 100% 复刻审计清单

- 日期：2026-11-16
- 唯一标准：`docs/superpowers/design/mockups/24-screen-admin-v3.html`
- 状态：**第一步（只做审计清单，未看实现、未改代码）**
- 目标：把「库的管理」屏做到与稿子 100% 一致——内容、功能、设计、字号。

---

## 0. 硬事实普查（先数，不整份吞）

| 项 | 数值 |
|---|---|
| 文件 | 78,081 bytes / 71,269 chars / 1,763 行 |
| `<style>` 块 | **1** 个（19,667 CSS chars） |
| CSS 选择器组 | **235**（`{}` 块 436） |
| 不同 class 名 | **155** |
| `@media` | **1** 个：`(max-width:900px)`，只管 3 条 |
| `border-radius` | **1** 处 —— 只在 `.pulse`（`50%` 小圆点）。**全屏其余一律直角** |
| `font-size` 声明 | **107** 处，11 种 px：`9 / 9.5 / 10 / 10.5 / 11 / 11.5 / 12 / 12.5 / 13.5 / 14.5 / 17` |
| `letter-spacing` | **40** 处 |
| `line-height` | **32** 处 |
| 色值 | **21** 个 hex + **13** 个 `:root` token |
| `data-act` | 36 次出现 / **32** 个不同动作名 |
| 可点元素 | `button` **25** · `input` **13** · `select` **2** · `option` 4 · `<a>` **0** · `table` **6** · `div` 136 |
| 左导航 | **5 组**（下方 §1 第 1 条，与上一版实现冲突） |
| `blkh` 块标题 | 5 个：体检 / 整理索引 / 备份 / 删一个区 / 删一个账号 |

`@media (max-width:900px)` 原文只有三条：

```css
.adminrail{width:172px}
.pane{padding:18px 18px 22px}
.dinput{width:100%}
```

`:root` 13 token（必须逐个对齐，不许新造）：

```
--bg:#FAF9F6  --ink:#191816  --ink-2:#3B3833  --muted:#6E6A62  --faint:#9A948A
--rule:#E4DFD5  --rule-soft:#EFEBE3  --panel:#F5F2EA  --line2:#E8E2D6
--yes:#2C5D4F  --no:#8E3B2C  --sel:#EDE8DC
--mono / --sans 两套字体栈
```

危险区那套颜色（用户点名）已定位到行：

| 选择器 | 行 | 关键声明 |
|---|---|---|
| `.warnline` | L98 | `font-size:11.5px; color:var(--no); line-height:1.7` |
| `.drow` | L235 | `display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:9px` |
| `.dhit` | L238 | `margin:4px 0 10px; border:1px dashed var(--rule); background:#FCFBF8; padding:8px 11px` |
| `.dhit .hk` | L240 | `font-family:var(--mono); font-size:10px; color:var(--faint); letter-spacing:.02em` |
| `.dhit .ht` | L241 | `color:var(--ink); font-size:12px` |
| `.dhit.miss` | L242 | `color:var(--faint)` |
| `.danger .blkh b` | L234 | `color:var(--no)` |

> 结论性判断：`--no:#8E3B2C` 是唯一"红"，**没有第二种红**；`.dhit` 是**虚线**边框 + `#FCFBF8` 底（在 21 色里是独立一档，不是 `--panel`）；`.dhit.miss` 不改底不改框，**只把字变灰**。

---

## 1. 架构：要看 / 要验

- [ ] **导航是 5 组不是 6 组。** 稿子 `NAV = [gate 守门, write 写库, maint 维护, ledger 记账, danger 危险区]`，`rail-h` 文案写死「**五组**」。上一版实现的「审批」**不是导航项**。
- [ ] 「审批」在稿子里只出现在两处：① 最近批次的记录类型 `kind:'审批'`；② 设计说明段「审批看不到内容……你能看到的只有申请人、类型、标题、目标区，和一个平台链接」。→ **审批内容住在「守门」里**（§3 守门表 7 列）。
  - **需要用户拍板**：按「100% 复刻」应合并回 5 组；若保留 6 组即偏离稿子。
- [ ] 切换机制：`data-act="view"` + `data-v="<组>"`，落 `S.view`，`render()` 重画；当前项加 `.on`。**无 URL 变化** → 稿子**不支持深链直达某组**。是否要补 hash 深链属"锦上添花"，先按稿子不加深链。
- [ ] 非 admin / 游客进来：稿子是纯静态前端，**没有**权限分支。必须看实现：`/api/admin` 的鉴权、非 admin 被拒时的呈现（403 文案？跳登录？），并决定 403 是否也用 `vhead` 壳。
- [ ] 动作后怎么刷新：稿子全部走 `render(true)`（整块重画）或 `render()`；**没有局部 patch**。点击后必有视觉回执，不许静默。
- [ ] 加载态：稿子**没有 spinner / skeleton**，只有 `RUN`（进行中任务）与 `.pulse` 小圆点 + `run-empty`「没有进行中的任务」。
- [ ] 错误态：稿子只有 `.dhit.miss`（灰）、`.mnote`（注）、`disabled title="原因"` 三种，**没有 toast / banner 组件**（除 `pSrcHint` 一处行内提示）。
- [ ] 进行中 + 最近批次常驻左栏底部（`rail-foot` / `rail-h` / `rail-sep`），批次卡片类 `rc-row / rc-k / rc-h / rc-f`。
- [ ] 导航徽标：`gate` 待批数量 `.nn`；`maint` 固定 `.nn.red`「⚠ 831」——**红色数字在导航里是 `maint` 独有**。

---

## 2. 设计：要看 / 要验

- [ ] **圆角：全屏直角。** 唯一 `border-radius` 是 `.pulse` 的 `50%`。任何卡片/按钮/输入框/弹层出现圆角即偏离。
- [ ] **字号 11 档全表**：`9 / 9.5 / 10 / 10.5 / 11 / 11.5 / 12 / 12.5 / 13.5 / 14.5 / 17`。必须逐处对齐，不许"就近取整"。已知样例：`.warnline` 11.5、`.dhit .hk` 10、`.dhit .ht` 12、`.vhead` 右侧 mono 注 9.5。
- [ ] **字距 40 处**：大写小标签（`rail-h`、`blkh span`、`fcap`、`tab`）是宽字距，正文是 0。要逐处抄数值，不能用统一 `letter-spacing`。
- [ ] **行高 32 处**：`.warnline` 1.7 属宽松档；表格行、`mnote` 是另一档。
- [ ] 色值只用上述 21 hex + 13 token，**不许引入新灰/新红**。
- [ ] 间距：`.drow` `gap:10px`、`margin-bottom:9px`；`.dhit` `padding:8px 11px`、`margin:4px 0 10px`；`.pane` 内边距见 `@media` 对照（宽屏值需从原 CSS 取，与 900px 下的 `18px 18px 22px` 成对核对）。
- [ ] **发丝线**：`border-bottom:1px solid var(--rule)` 用于 `vhead`、表头、`rail-sep`；`--rule-soft` 用于更弱的线。要数清哪条线用哪个变量。
- [ ] **三态**：`navitem` 的 `.on`；`fw`（筛选片）的 `.on/off`；`btn` 的 `lite / dark / sm / no / passall`；`disabled` 的样式（L90-92 一处定义）。
- [ ] 滚动容器：`adminrail`（左栏自滚）、`pane`（右主区）。**页面本身不该出现双滚动条**——要实测。
- [ ] `@media` 只有 900px 一档三条；**不许自创 768/1200 断点**。
- [ ] 等宽数字：`.mono` 69 处使用，所有计数、时间、区名、指针数、命令全部等宽。
- [ ] 表格 6 个（`tbl / ptbl / actgrid / ...`）要逐表核对表头列数、列宽、对齐（`.c` 居中）。
- [ ] 弹层 `ovl / ovl-p / ovl-h / ovl-b / ovl-t / ovl-a / ovl-hint / ovl-in`：直角、`✕` 关闭、`.x` 类。

---

## 3. 功能：稿子每个动作的**意图**（32 个 `data-act` 全覆盖）

守门（gate）——**这就是"审批"屏**
- `gfilter` 四个筛选片 `待批/已批/已拒/失败`，每片带计数。意图：**筛选不丢计数**，选中片高亮。
- `gsel` / `gselAll` / `gclear` 行选、全选、清空。意图：全选**只选 pending 且非 busy**；没有可选项时全选框 `disabled`。
- `gapprove` 单条批准 → `doApprove`。意图：**批准会真抓一次**，抓不到即失败。
- `greject` 单条驳回 → `askReject`，**必须写一句理由**。
- `gbatchApprove` / `gbatchReject` 批量（`batchbar` 只在有选中时出现：`已选 N 条 · 批量批准 · 批量驳回 · 清空选择`）。
- `gallPass` 「全部通过 N 条 · 会真抓 N 次」，描边 `passall`，**放在四数字右侧、不抢逐条批准位**。
- 守门表 **7 列**：勾选 / 申请人 / 申请的是哪一条 / 进哪个区 / 申请时间 / 状态 / 动作。
- **「平台链接」= `.plink`（L296-297 `border-bottom:1px solid var(--rule)`，hover 转 ink）**，用于 `rid · <a class="plink" href=link>`。→ 用户指出的"审批缺平台链接"就在这，样式稿子已定义，直接补。

写库（write）——三个写动作共用一套壳
- `exStart` 采集开始（`RUN` 在跑时 `disabled title="一个任务还没结束"`）、`exExpand`、`exAll/exCm/exEst/exHops/exReqs/exRows/exSeed` 预估项、`wtab` 收录/重抓/删除共壳。
- `pAct` 动作、`pPaste` 读剪贴板粘贴、`pCsv` 选 CSV、`pCheck` 预检、`pGo` 滚到 `.actgrid`。

维护（maint）
- `mExec` 执行、`mDir` 目录、`mBackup` 备份、`mPhys` 物理、`mPrev` 预览。
- `blkh`：体检 / 整理索引 / 备份。**「恢复」按钮 `disabled title="恢复命令还没有（T-25）"`** ← 与用户"`mm-restore` ✓ 已可用"**冲突，需拍板**。

记账（ledger）
- `ltab` 切 审计 / 配额 / 账号。`aAdd` 加账号。

危险区（danger）——只剩两样不可恢复的
- `dZone` 选区 → `#dzZoneCount` 显示 `成员行 N 条 · 别人「当前区」指向它的有 M 个`
- `dZoneAsk` 删除按钮：**只有输入的区名与所选区名逐字相等才 `disabled` 解除**（`zOk`），否则旁边出 `.mnote`「先把这个区名打一遍」
- `dAcct` / `dAcctAsk` 同理，计数显示 `建的区 N 个 · 申请 M 条 · 凭据 K 份`
- `mclose` / `mok` 取消 / 确定
- 收条 `rcline`：删除后显示 `区已删除 · 成员行 N 条（物理删）· 清掉 M 个「当前区」指针`；`账号已删除 · 连带 N 个区、M 条申请、K 份凭据`
- 页脚 `.mnote.wide`：`两样都只写一行收条。收条之后没有「撤销」。` + `删一条内容不在这儿：它加的是墓碑，旧值读得回来，重抓能变回活行。那件事在写库 · 处理。`

**门控档数（对齐安全纪律）**：选区(1) → 逐字打名(2) → 按钮点亮(3) → 弹层 `确定吗`(4)。稿子已 ≥3 道；服务端 `confirm_name` 必须**自己再比一次名字**，不许信前端传值。改盘四样（rebuild/compact/snapshot/restore）走"二次确认"，独立于危险区。

---

## 4. 细节：空态 / 文案差异 / 禁用 / Esc / 复制

- [ ] **空态共 3 类，文案各不相同**：
  - 守门表 0 行：`colspan="7"`、`padding:16px 0; color:var(--faint); font-size:11.5px` → 「**这一类现在没有。换个筛选看看。**」
  - 危险区未选区/未选账号：`.dhit.miss` → 「**还没选区。**」/「**还没选账号。**」
  - 左栏：`.run-empty` → 「**没有进行中的任务**」
  - 另需覆盖 **0 账号 / 0 批次 / 0 申请** 三个真实空库场景，逐屏截图。
- [ ] **二次 vs 三次确认的文案差异**（必须逐字，不许统一）：
  - 删区：标题 `确定吗`；正文 `删掉区 <b>名</b>。<br>会物理删除 N 条成员行与 1 条区行，并清掉 M 个人「当前区」的指针。没有墓碑，读不回来。`；`hint`：`输入的名字会和这个区比对，差一个字都不动。`；按钮 `删除这个区`；**无输入框**（因为名字已在屏上打过）。
  - 删账号：标题 `确定吗`；正文 `删掉账号 <b>名</b>。<br>会连带删掉它建的 N 个区、M 条申请、K 份凭据。区里的成员行一并没。`；**无 `hint`**（为空）；按钮 `删除这个账号`。
  - 差异三条：① 区有 `hint`、账号没有；② 区说"没有墓碑，读不回来"，账号说"区里的成员行一并没"；③ 数量口径不同（成员行+区行+指针 vs 区+申请+凭据）。
- [ ] **禁用态**：16 处 `disabled`。三处"允许灰"必须带 `title` 写原因：配额不可调 / 账号不能改角色（无命令）/ 快照恢复（T-25）。采集状态无 `--json` 出口 → 灰 + 原因写「没 JSON 出口」。
- [ ] **Esc**：`keydown` 里只有一条 `if (e.key === 'Escape' && MODAL) closeModal();` → **只在弹层打开时生效**，不关页面、不清选择。必须实测：开弹层→Esc→焦点落回哪、按钮 disabled 是否保持。
- [ ] **「已复制」回落**：`clipboard` 全文只 2 处，且都是 `readText`（粘贴）；**没有 `writeText`、没有 `copy`、没有「已复制」字样**。→ 稿子本就没有复制按钮，**不要凭空加**；若实现里有，属超出稿子，需单独确认。
- [ ] 输入框 `spellcheck="false"`（`dzZoneName` / `dzAcctName` / `ovlIn`）——中文区名不能被红线。
- [ ] `input` 事件驱动按钮启用（L1728-1736 按 id 分派，只改 `disabled` + `render(true)`），**不是每次按键全量重画**——要核对焦点是否被打丢。

---

## 5. 与"我已知的上下文"的冲突（**需用户确认后才动手**）

| # | 冲突 | 稿子说法 | 现状/我的指令 | 建议 |
|---|---|---|---|---|
| 1 | 导航组数 | **5 组**，`rail-h` 写「五组」，审批并入守门 | 上一版 6 项（含审批） | 复刻 → 合并回 5 组 |
| 2 | 恢复命令 | 按钮 `disabled`「恢复命令还没有（T-25）」 | `mm-restore` ✓ 仅 admin | **以稿子为准还是以后端为准？** 我倾向：后端能用就点亮，`T-25` 文案作废 |
| 3 | 「已复制」回落 | 稿子无此物 | 指令提到要验 | 稿子优先，不新增；除非用户要求 |
| 4 | 深链 | 无 URL 同步 | 指令要"深链直达某组" | 复刻 → 不加；若要加需明说 |

## 6. 第二步~第四步的执行计划（本清单批准后）

1. **第二步 看稿子**：按 §0 数字定位，逐块抄 CSS 与 HTML 结构（只抄本屏，不抄别的屏）。
2. **第三步 逐一对照实现**：`src/sentidb/ui/static/screens/admin.{js,css}` + `views.py::admin` + `server.py /api/admin/*`；`admin.css` 已知 grep 基线 `adminrail 2 / navitem 4 / vhead 4 / tbl 14 / fw 5 / batchbar 4 / blk 3 / rd3 2 / ovl 1 / listfoot 1 / drow 5`，与稿子的 155 类逐项对差；**每个 `data-act` 追到后端命令**，功能缺则补、无命令则灰+原因。
3. **第四步 实操截图**：`http://127.0.0.1:8080`（`_scratch/demo5k/mm` · `app.db` · `admin/demo1234`），**每个按钮点→取消→再点**；危险区**只点到第二次确认**，第三次用临时建的账号/区验完即删；存储三套空态截图；对照设计稿出 diff 清单。

> 纪律：改盘四样必须二次确认 + 服务端校验 `confirm`；删账号/删区必须三次确认 + 服务端自比 `confirm_name`；`--dry-run` 不绕门。
> 只改：`screens/admin.{js,css}`、`views.py::admin`、`server.py /api/admin/*`。
