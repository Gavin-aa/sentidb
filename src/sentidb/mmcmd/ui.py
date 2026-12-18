"""`mm-ui`：本机研究台的入口（零依赖 `http.server`）。

> 迭代状态（2026-12-18）：研究台功能冻结。保留现有页面、接口与回归测试；
> 不再新增界面能力或做交互打磨，安全与数据正确性回归除外。新研究能力先走 CLI。

## 读面：数字来自真命令

GET 请求由 `sentidb.ui.views` 装配数据：视图层只调 `mm-* --json`（当前 21 条不同命令），
自己不实现查询。因此「页面上的每个数字来自真命令」是**结构性保证**，不是纪律。

## 写面：只有显式受控的 POST

- `POST /api/login`、`POST /api/logout`：登录态；口令不进缓存。
- `POST /api/workspace/action`：建区/移出成员等经命令层写 app.db；检查更新与预检仍是读。
- `POST /api/admin/action`：管理面分组（`server.py` 的 `ADMIN_*_ACTIONS`）。它不是只读接口：
  包含快照/恢复/重建/压缩（改盘）、账号启停与改密、审批/驳回（可触发抓取入库）、
  删账号/删区、语料增删改、启动扩库等；各自由命令层校验 admin 身份、`confirm`
  （不可逆动作还校验服务端自查的 `confirm_name`）。
- `POST /api/export`：按当前查询或指定条目导出三件套到 `<store 的父目录>/exports/`；
  不写内容库、不写 app.db、不写仓库文件。

GET 只读；写动作必须走上述显式 POST 与命令层校验，不存在可绕过确认的旁路。
"""
from __future__ import annotations

import argparse

from sentidb import cli as _cli


def register(sub) -> None:
    parser = sub.add_parser(
        "mm-ui",
        help="本机研究台（功能已冻结；GET 读面 + 经确认的受控 POST）：`http://127.0.0.1:<port>/`",
        description="起一个**本机**的研究台（零依赖 `http.server`，页面无框架；2026-12-18 起功能冻结）。\n\n"
                    "前端**不实现任何查询**：它调 `sentidb.ui.views`，那一层调 **21 条**"
                    "不同的 `mm-*` 命令的 `--json`；其中网络 / 分组那两块会带 `--into`，"
                    "把结果落成库内制品（`.results/`，不进提交点、不改语料）。\n"
                    "所以「每个数字来自真命令」是**结构性保证**，不是纪律。\n\n"
                    "游客态：起服务不需要登录；页面自己探（用一个必须登录的命令探一次），"
                    "探不通就把入口灰着并写明原因。\n\n"
                    "**写面不是只有导出**：GET 只读；写动作只走显式 POST，包括登录/登出会话、"
                    "工作区动作、管理面动作（快照/恢复/重建/压缩、账号治理、审批、语料写动作等，"
                    "按 server.py 的动作分组校验权限与 confirm），以及导出。"
                    "`POST /api/export` 交付三件套到 `<store 的父目录>/exports/`；"
                    "其余写动作由各自命令层决定落点与审计，不新增旁路。`Ctrl+C` 停。\n\n"
                    "页面的**展示默认值**（都写在这里，免得「页面上的数」没有出处）：\n"
                    "  一页 50 条、最多 200 条（`mm-ui` 自己的取数窗口，不是 `--limit` 的缺省）\n"
                    "  作者分面显示前 10 条（`mm-agg --json` 本来给全部组）\n"
                    "  一次批量最多 1000 条（与 `mm-ws-add --help` 印的是同一个常量）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR", help="多模型库目录")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--port", type=int, default=8080, metavar="N",
                        help="监听端口（缺省 8080；`0` = 让系统挑一个）")
    parser.add_argument("--host", default="127.0.0.1", metavar="ADDR",
                        help="监听地址（缺省 127.0.0.1：**只在本机**）")
    parser.set_defaults(handler=_cmd_mm_ui)


def _cmd_mm_ui(args: argparse.Namespace) -> int:
    from sentidb.ui import server as ui_server

    if args.port < 0 or args.port > 65535:
        raise _cli.UsageError(f"`--port` 要在 0–65535 之间：收到 {args.port}")
    httpd = ui_server.serve(args.store, args.app_db, port=args.port, host=args.host)
    actual = httpd.server_address[1]
    print(f"# 研究台：http://{args.host}:{actual}/")
    print("# GET 只读；写动作只经显式受控 POST。页面数字来自 `mm-* --json`；Ctrl+C 停。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("# 已停止")
    finally:
        httpd.server_close()
    return _cli.EXIT_OK
