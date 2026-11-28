"""`mm-ui`：本机研究台的入口（零依赖 `http.server`）。

## 它是「读面 + 一条受控的写动作」

页面上的每个数字都是页面背后一次 `mm-* --json`（`sentidb.ui.views`），所以
「每个数字来自真命令」是**结构性保证**，不是纪律。

写动作只有**一条**：`POST /api/export`（2026-11-19 加）。它把一次取数交付成三件套，
落在 `<store 的父目录>/exports/` —— **不写库、不写 app.db、不写仓库里的任何文件**，
且实现全部在 `sentidb.ui.exporting`（只拼 argv 调 CLI，不自己算一行）。
除了这一条，`do_GET` 与其余 `do_POST` 都不落文件、不写审计（`D-59 ⑧`）。

## 游客态

`mm-ui` 本身**不需要登录**（它只起一个服务）；能不能看到东西由页面自己探：
`views.landing` 用一个**必须登录**的命令探一次，探不通就是游客态，入口灰着并写明原因。
"""
from __future__ import annotations

import argparse

from sentidb import cli as _cli


def register(sub) -> None:
    parser = sub.add_parser(
        "mm-ui",
        help="本机研究台（读面 + 一条受控写动作「导出」）：`http://127.0.0.1:<port>/`，每个数字来自一次 `mm-* --json`",
        description="起一个**本机**的研究台（零依赖 `http.server`，页面无框架）。\n\n"
                    "前端**不实现任何查询**：它调 `sentidb.ui.views`，那一层调 **21 条**"
                    "不同的 `mm-*` 命令的 `--json`；其中网络 / 分组那两块会带 `--into`，"
                    "把结果落成库内制品（`.results/`，不进提交点、不改语料）。\n"
                    "所以「每个数字来自真命令」是**结构性保证**，不是纪律。\n\n"
                    "游客态：起服务不需要登录；页面自己探（用一个必须登录的命令探一次），"
                    "探不通就把入口灰着并写明原因。\n\n"
                    "**写动作只有一条**：`POST /api/export`（交付三件套，落在 "
                    "`<store 的父目录>/exports/`，不写库、不写 app.db）；其余端点只读、"
                    "不写审计、不写语料。`Ctrl+C` 停。\n\n"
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
    print("# 只读：页面上的每个数字来自一次 `mm-* --json`；Ctrl+C 停。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("# 已停止")
    finally:
        httpd.server_close()
    return _cli.EXIT_OK
