"""发布制品的回归判据：wheel 必须带上研究台静态资源与许可证。

为什么单独测 wheel：可编辑安装直接读 `src/`，测试和本机演示都会绿；
但 `mm-ui` 在运行时从 `sentidb/ui/static/` 读页面与脚本。如果打包配置漏了它们，
装 wheel 的用户只会看到一个能启动、却对 `/` 与 `/static/*` 全回 404 的研究台。
所以这里不检查配置文本，而是真的构建一次 wheel，再核对产物里的文件与元数据。
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "src" / "sentidb" / "ui" / "static"


def _build_wheel(wheel_dir: Path) -> Path:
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
    return wheels[0]


def test_built_wheel_ships_every_research_ui_asset(tmp_path):
    wheel = _build_wheel(tmp_path / "wheelhouse")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())

    expected = {
        "sentidb/ui/static/" + path.relative_to(STATIC_DIR).as_posix()
        for path in STATIC_DIR.rglob("*")
        if path.is_file()
    }
    assert expected, "源码里找不到研究台静态资源，测试前提不成立"
    missing = sorted(expected - names)
    assert not missing, f"wheel 缺少研究台静态资源：{missing}"


def test_built_wheel_declares_and_ships_the_mit_license(tmp_path):
    wheel = _build_wheel(tmp_path / "licensed-wheelhouse")
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
        metadata_lines = archive.read(metadata_name).decode("utf-8").splitlines()
        license_names = [name for name in names if name.endswith("/licenses/LICENSE")]

        assert "License-Expression: MIT" in metadata_lines
        assert len(license_names) == 1, names
        license_text = archive.read(license_names[0]).decode("utf-8")

    assert license_text.startswith("MIT License\n")
    assert "Copyright (c) 2026 Gavin-aa" in license_text
    assert "Permission is hereby granted, free of charge" in license_text
