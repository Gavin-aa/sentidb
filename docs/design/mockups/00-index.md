# 界面草图存档

**这个目录只增不改。** 定稿的页面永远保留原样；要改就出新版本号，旧版本留在原地。

- 命名：`NN-<页面>-v<N>.html`
- 这里的是**存档**；`.superpowers/brainstorm/s1/content/` 里的是**工作副本**，给浏览器草图服务用，随时可以被新文件顶掉。
- 每个文件都是完整的独立网页（不带外部依赖），双击就能看。

| # | 页面 | 文件 | 状态 | 这一屏定了什么 |
|---|---|---|---|---|
| 01 | 产品页 / 登录 | [`01-landing-v1.html`](01-landing-v1.html) | **已确认**（2026-11-11） | 开门前先报规格；主门是登录，次门是游客看总库；「不能回答」比「能回答」显眼 |
| 02 | 登录后（普通用户 / 管理员） | [`02-post-login-v1.html`](02-post-login-v1.html) | 待确认 | 两屏共用一副骨架；用户三块（我建的 / 别人公开的 / 我的申请）；管理员多一块「等你处理的」，管库用同一套四动作词 |
| 03 | 进入一个区 | [`03-workspace-v1.html`](03-workspace-v1.html) | 待确认 | 身份条（改）+ 工具条（查/选择/增）+ 左栏（口袋 + 分面）+ 列表（删）+ 抽屉（引用可见物）+ 底部语句栏 |

---

## 已被推翻的版本（不留文件，只记教训）

**产品页第一版**（未存档）：整页围绕「版本序号 + 时间轴」展开，首屏讲"能回答/不能回答"，时间带是主角。

推翻原因（负责人原话）：版本序号和时间轴是**可以提到但不该全部讲它**的东西；这个项目的优势在**增删改查的设计、三个库的融合、工作区**。诊断：我把交接文档的三条自述（时间 / 身份 / 可指认的状态）当成了产品的重心，而负责人的重心在别处。

---

## 怎么把草图服务再起起来

服务端是 skill 里的一个 node 脚本，**不要绑定 owner 进程**（绑了它会在 60 秒后自杀）：

```powershell
$sd = 'D:\thinking\数据库\.superpowers\brainstorm\s1'
Remove-Item Env:BRAINSTORM_OWNER_PID -ErrorAction SilentlyContinue
$env:BRAINSTORM_DIR  = $sd
$env:BRAINSTORM_HOST = '127.0.0.1'
$env:BRAINSTORM_URL_HOST = 'localhost'
Set-Location 'C:\Users\23916\.agents\skills\brainstorming\scripts'
& 'C:\Program Files\nodejs\node.exe' server.cjs
```

后台跑起来之后，端口在 `$sd\state\server-info` 里。它会**在 30 分钟无操作后自动退出**，所以隔一段时间要重起一次。

它总是返回 `content/` 目录里**最新写入**的那个 html —— 所以每次画新屏都要用新文件名，不要覆盖。
