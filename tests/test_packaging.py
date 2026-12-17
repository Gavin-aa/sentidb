"""发布制品的回归判据：wheel 必须带上研究台真正要用的静态资源。

为什么单独测 wheel：可编辑安装直接读 `src/`，测试和本机演示都会绿；
但 `mm-ui` 在运行时从 `sentidb/ui/static/` 读页面与脚本。如果打包配置漏了它们，
装 wheel 的用户只会看到一个能启动、却对 `/` 与 `/static/*` 全回 404 的研究台。
所以这里不检查配置文本，而是真的构建一次 wheel，再核对产物里的文件。
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "src" / "sentidb" / "ui" / "static"


def test_built_wheel_ships_every_research_ui_asset(tmp_path):
    wheel_dir = tmp_path / "wheelhouse"
    wheel_dir.mkdir()
    result = subprocess.run(
        [
            sys.executable, "-m", "pip", "wheel", ".",
            "--no-deps", "--no-build-isolation", "--disable-pip-version-check",
            "--wheel-dir", str(wheel_dir),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    wheels = list(wheel_dir.glob("sentidb-*.whl"))
    assert len(wheels) == 1, wheels

    with zipfile.ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())

    expected = {
        "sentidb/ui/static/" + path.relative_to(STATIC_DIR).as_posix()
        for path in STATIC_DIR.rglob("*")
        if path.is_file()
    }
    assert expected, "源码里找不到研究台静态资源，测试前提不成立"
    missing = sorted(expected - names)
    assert not missing, f"wheel 缺少研究台静态资源：{missing}"
