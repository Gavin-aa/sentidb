"""本机研究台：`http.server` + `views`（**只调 CLI 的 `--json`**）+ 三个静态文件。"""
from __future__ import annotations

from sentidb.ui import server, views

__all__ = ["server", "views"]
