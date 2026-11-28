# 库的管理那一屏 · 100% 复刻结果

- 日期：2026-11-16
- 稿子：`docs/superpowers/design/mockups/24-screen-admin-v3.html`
- 审计清单（第一步）：`docs/superpowers/reviews/2026-11-16-admin-audit.md`
- 实操截图：`docs/superpowers/reviews/shots/2026-11-16-admin/`（17 张 + `checks.json`）

## 1. 客观度量：`mockup_diff.py` exit 0

```
$ py -3.11 scripts/mockup_diff.py 24-screen-admin-v3 admin
稿子 154 个 class / 实现 158 个 class
缺块（稿子有、实现没有）：0 个
共有：154 个；值不一致：0 条
EXIT: 0
```

基线是「缺块 33 / 值不一致 5」，现在两栏都是 0。

## 2. 实操点击验证：46/46

`_scratch/admin_clickthrough.py`（Playwright，真实浏览器 + 真实后端），每条断言都记录在
`shots/2026-11-16-admin/checks.json`。覆盖：

- 导航恰好 5 项、标签 `守门/写库/维护/记账/危险区`、`rail-h` 写「五组」、**「审批」不是导航项**
- 守门表 7 列、四个筛选片、**平台链接**存在且是外链
- 每个会开弹层的按钮都走「点开 → 取消 → 再点开」，并对驳回弹层验「空理由不放行」与 **Esc 关闭**
- 维护：**恢复不是灰的**、`--from`/`--to` 两个输入、`--force`/`--no-rebuild`/`--dry-run` 三个开关
- 记账三页签、账号表 4 列（名字/角色/**状态**/动作）、每个账号两颗灰按钮都带原因
- 危险区三道门：没敲名字灰 → 名字不对灰 → **逐字对上才点亮** → 弹层 → 取消/Esc → 能再点
- 删区弹层的文案差异（`删掉区 … 没有墓碑，读不回来。` + `输入的名字会和这个区比对`）
- **真删一次**：删的是临时账号 `tmp_gate_probe`（建 → 走完整三道门 → 收条 → 从下拉消失）。
  收尾已核对：`principal` 表只剩 `admin`，两个区都还在（`主工作区` / `内卷研究` 199 行）。

## 3. 按裁决做的四件事

| 裁决 | 落地 |
|---|---|
| ① 导航 **5 组** | `VIEWS` 改成 `gate/write/maint/ledger/danger`；删掉「没有 undo 的」分段与第六组；`审批` 并入守门 |
| ② **恢复点亮** | 按 `mm-restore` 真实参数给控件；同时修掉一个**一直是坏的**按钮：旧 server 传的是位置参数（`mm-restore <src> --store …`），argparse 直接判缺 `--from/--to`，按下去永远不会成 |
| ③ 不新增「已复制」 | 没加 |
| ④ 深链 | 屏内状态照稿子存内存，没做 URL 同步；`app.js` 的 `#/admin` 路由没动 |

## 4. 后端补的动作（`/api/admin/*`，都在 admin 门内）

- `request-approve`（`--approve <id>`）、`request-reject`（`--reject <id> --note`，理由服务端再判一次）
- `request-approve-ids`（`--approve --ids <文件>`，要 `confirm`）、`request-reject-ids`（逐条 reject，一条失败不吞）
- `restore` 改成真参数：`--from` / `--to` / `--force` / `--no-rebuild` / `--dry-run`，
  **`--dry-run` 也要 `confirm`**；另加一条自保：`--from` 与 `--to` 同一个目录直接拒

`views.admin` 的 `requests.items[]` 多了 `who_name` / `zone_name` / `link`（`views._origin_url`
按 `kind + src_id` 拼，不 import 网页模板的私有函数），并加了 `requests.counts`（按 state 分）。

## 5. 两处**有意**不完全等于稿子（都写清了原因）

1. **`.gatebatch` 不写「批次 #N」**：命令面对审批不发批次号（申请不是批次表的行）。
   改成 `本次审批 · 全部成功 N/M`，`ok`/`bad` 是从**刷新后的载荷**数出来的，不先编一个数。
2. **账号动作列多了「停用/启用」**：稿子那里只有灰着的「改角色/改口令」。这两条有真命令
   （`--disable/--enable`），按「缺功能补功能」点亮；改角色/改口令仍灰且带载荷给的原因。

> **更正（2026-11-17）**：早先这里还有一条「`.topbar` 不渲染」，那是**错判**。
> 我当时按"这一屏嵌在全站页头下面，再画一条就是两条页头"推断，**没有去核对稿子 24 的
> markup**——稿子 `L339-345` 明确画了 `.topbar`（`mark` + `path` + `right`，42px，
> 文案 `Sentidb · 库的管理 · 提交 #7 · 最后观测 2026-11-08`，右侧 `回总库` + `admin`）。
> 已按稿子补上，并用**纯 CSS** `html:has(.admin-screen)` 把全站那层壳收起来
> （与 `mainlib.css` 的 `html:has(.mainlib)` 同一做法；**没有**挂 `hashchange`，
> 那会顶掉 `app.js` 的 `route`——`dom_stub.js` 的 window 监听器是单槽）。
> 实测：`#/admin` 可见页头**恰好 1 条、42px**，全站 `body > header.topbar` 是 `display:none`。

## 5b. 顶栏实测（真实浏览器）

```
visible_topbars      = [ { cls:"topbar", h:42, parent:"shell" } ]   ← 只有一条
admin_topbar_text    = SENTIDB · 库的管理 · 提交 #21 · 最后观测 2026-11-16 回总库 admin
admin_global_header  = display:none
回总库 href          = #/mainlib   → 500ms 后 .mainlib 渲染出来，全站页头仍 display:none
roundtrip admin→mainlib→admin = ok，console_errors = []
```

三个读数都是真的：`提交 #` ← `verify.head`；`最后观测` ← `views.admin` 新加的
`observed_at`（`_observed_time(stale)`，与其它屏同一个来源）；身份 ← `SCREEN_CTX.identity()`。

## 6. 一条运维提醒

`127.0.0.1:8080` 上那个进程是**改代码之前**启动的，内存里还是旧的 `views` 模块：
它 `/api/admin` 仍返回旧的 `notes.destructive` 文案（而静态 `.js/.css` 是每次从盘上读的，
所以**看起来像"改了没生效"**）。要看新后端得重启那个进程；
我验证时另起 8081 跑，验完已关掉，没动 8080。

## 7. 测试

- 管理面相关 13 条：**全过**（`pytest tests/test_ui.py -k "admin or delete or approve or last_admin"`）
- `node --check admin.js`：通过
- `pytest tests/test_ui.py` 整体：6 条失败，**都在 workspace / mainlib / reader**（并行 agent
  正在改那几个文件：`observed.available`、`#/workspace/main` 空渲染、mainlib 的 `1.2%` 硬编码等），
  与这一屏无关。
