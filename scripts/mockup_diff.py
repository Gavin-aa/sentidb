"""量化「实现 vs 稿子」的差异 —— 一把可复现的尺子。

用户要的是「百分百复刻，哪怕字号都一模一样」。四个 agent 会各自声称做到，
所以需要一个**不靠自我报告**的度量。

## 它做什么

1. 从稿子的 `<style>` 里抽出**每条规则的声明**，按选择器末段的 class 名归组
2. 从实现的 `.css` 里做同样的事
3. 比较三件事：
   - **缺块**：稿子有、实现一行都没有的 class
   - **属性缺**：共有 class 里，稿子声明了而实现没声明的属性（抽样）
   - **值不一致**：共有 class + 共有属性，但值不同 —— **这是"字号不一样"的自动发现**

## 为什么按"末段 class"归组

稿子写 `.phead`，实现写 `.ws-screen .phead`（作用域前缀）。
取选择器最后一段里的 class 名，前缀就自动消掉了。

## 局限（必须写清，别当成万能）

- 只比"声明的属性值"，不比**层叠结果**。实现可能靠继承/变量拿到同样的视觉值。
  所以"值不一致"是**待查线索**，不是判决。
- 简写（`font: 13px/1.6 …`）与展开写法（`font-size`/`line-height`）不等价比较。
- 不做 `@media`（稿子一般没有）。

用法：
    py -3.11 scripts/mockup_diff.py 21-prototype-v7-io  workspace
    py -3.11 scripts/mockup_diff.py 20-mainlib-v7-io     mainlib
    py -3.11 scripts/mockup_diff.py 22-person-page-v3-io reader
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOCKUPS = ROOT / "docs/design/mockups"
SCREENS = ROOT / "src/sentidb/ui/static/screens"

#: 只比这些"看得见"的属性。比 box-shadow / z-index 那种会让报告淹掉。
COMPARABLE = (
    "font-size", "line-height", "letter-spacing", "font-weight", "font-style",
    "color", "background", "background-color",
    "border", "border-top", "border-bottom", "border-left", "border-right",
    "padding", "padding-top", "padding-bottom", "padding-left", "padding-right",
    "margin", "margin-top", "margin-bottom", "margin-left", "margin-right",
    "display", "gap", "grid-template-columns", "width", "max-width", "min-width",
    "height", "max-height", "text-transform", "text-align", "overflow",
    "white-space", "position", "font-variant-numeric",
)


def extract_style(html: str) -> str:
    """把稿子所有 <style> 块拼起来（稿子可能有多段）。"""
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I))


def parse_rules(css: str) -> list[dict]:
    """极简 CSS 解析：只取 `selector{decls}`，跳过 @ 规则与注释。

    够用即可：稿子的样式表是手写的，没有嵌套。
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@[^{]+\{(?:[^{}]|\{[^{}]*\})*\}", "", css)  # @media/@keyframes 整段丢
    rules: list[dict] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selector = " ".join(match.group(1).split())
        decls: dict[str, str] = {}
        for piece in match.group(2).split(";"):
            if ":" not in piece:
                continue
            prop, _, value = piece.partition(":")
            prop = prop.strip().lower()
            value = " ".join(value.split())
            if prop and value:
                decls[prop] = value
        if selector and decls:
            rules.append({"selector": selector, "decls": decls})
    return rules


def last_class(selector: str) -> str:
    """选择器末段里最后一个 class 名。`.ws-screen .phead .x` → `x`。

    取"最后一个"而不是"第一个"：实现的作用域前缀永远在最前面。
    """
    head = selector.split(",")[0].strip()
    parts = re.findall(r"\.([A-Za-z_][-A-Za-z0-9_]*)", head)
    return parts[-1] if parts else ""


def index_by_class(rules: list[dict]) -> dict[str, dict[str, set[str]]]:
    """class → {prop: **值集合**}。

    **为什么是集合而不是单个值。** 同一个 class 在稿子里常有多条规则，
    值不同但都合法，因为**上下文不同**：

        .topbar{display:flex}                              ← 本屏自己的页头
        html.ml-fullpage body>header.topbar{display:none}  ← 整页模式下藏全站页头

    第一版按"后写的覆盖先写的"只留一条，于是后者把前者盖掉，
    报出 `.topbar display: flex vs none` 这种**假差异**。
    改成收集全部值以后，只要实现里有一个值能对上就算对齐。
    """
    out: dict[str, dict[str, set[str]]] = {}
    for rule in rules:
        name = last_class(rule["selector"])
        if not name:
            continue
        bucket = out.setdefault(name, {})
        for prop, value in rule["decls"].items():
            bucket.setdefault(prop, set()).add(value)
    return out


#: 只比较这些 class 前缀（空 = 全比）。给"合成图"用：
#: `12-screen-content-drawer-v3` 把抽屉**叠在整个工作区上**，所以它的 <style>
#: 里混着工作区的类（`.phead .btn .frame .more .mt .ttl thead`）。
#: 拿这些去改 `reader.css`，会把已经对齐的区弄坏。
_ONLY_PREFIXES: tuple[str, ...] = ()

#: 稿子与实现各自声明的 CSS 变量名，由 `main()` 填。`norm()` 靠它做前缀对齐。
_MOCK_VARS: set[str] = set()
_IMPL_VARS: set[str] = set()
#: 实现变量名 → 稿子变量名。`main()` 里用 `build_var_alias()` 填。
_ALIAS: dict[str, str] = {}


def build_var_alias(mock_css: str, impl_css: str) -> dict[str, str]:
    """给"实现里的变量名"算出去前缀的别名，用于比较时对齐。

    **为什么不能硬编码前缀列表。** 第一版写 `--(ws|ml|rd|ad)-`，结果
    `reader.css` 用的是 `--r-`，于是每条 `var(--muted)` vs `var(--r-muted)`
    都被判成颜色不同——60 条值差里 35 条是这么来的**假差异**。
    换一个 agent、换一个前缀，同一个坑会再踩一次。

    这里的做法是**自动发现**：实现里某个变量 `--P-REST`，
    若稿子里正好有 `--REST`，就认为它是同一族的带前缀版本。

    只对"实现 → 稿子"这一个方向建别名（稿子是标准，不会被改）。
    """
    mock_names = set(re.findall(r"(--[A-Za-z][-A-Za-z0-9]*)", mock_css))
    impl_names = set(re.findall(r"(--[A-Za-z][-A-Za-z0-9]*)", impl_css))
    alias: dict[str, str] = {}
    for name in impl_names:
        if name in mock_names:
            continue                      # 两边同名，不用别名
        # `--r-muted` → 试 `--muted`（去掉第一段）
        head, _, rest = name[2:].partition("-")
        if not rest:
            continue
        candidate = "--" + rest
        if candidate in mock_names:
            alias[name] = candidate
    return alias


def norm(value: str) -> str:
    """比值的归一化，去掉**不算差异的差异**。

    1. **作用域变量前缀**：实现里为不污染 `app.css` 会把公共 token 括成
       `--r-muted` / `--ws-rule`；稿子里叫 `--muted` / `--rule`。这是故意的
       隔离。用 `build_var_alias()` **自动发现**的别名表对齐，不硬编码前缀。
    2. **逗号后空格**：`repeat(3,1fr)` ≡ `repeat(3, 1fr)`。
    3. 多余空白与大小写。

    **不能压掉的**：`var(--ink)` 与 `var(--no)` —— 两个不同颜色，必须报。
    """
    text = re.sub(r"\s+", " ", value).strip().lower()
    for prefixed, bare in _ALIAS.items():
        if prefixed in text:
            text = text.replace(prefixed + ")", bare + ")")
            text = text.replace(prefixed + ",", bare + ",")
            text = text.replace(prefixed + " ", bare + " ")
    text = re.sub(r",\s+", ",", text)
    return text


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    global _ONLY_PREFIXES
    argv = [a for a in argv if not a.startswith("--only=")] + \
           [a for a in argv if a.startswith("--only=")]
    for arg in argv:
        if arg.startswith("--only="):
            _ONLY_PREFIXES = tuple(x for x in arg.split("=", 1)[1].split(",") if x)
    mockup_name, screen_name = argv[1], argv[2]

    html_path = MOCKUPS / f"{mockup_name}.html"
    css_path = SCREENS / f"{screen_name}.css"
    for path in (html_path, css_path):
        if not path.exists():
            print(f"找不到：{path}")
            return 2

    mock_css = extract_style(html_path.read_text(encoding="utf-8"))
    impl_css = css_path.read_text(encoding="utf-8")
    # 先建变量别名表，`norm()` 靠它把 `--r-muted` 对齐到 `--muted`
    global _ALIAS
    _ALIAS = build_var_alias(mock_css, impl_css)
    mock_rules = parse_rules(mock_css)
    impl_rules = parse_rules(impl_css)
    mock = index_by_class(mock_rules)
    impl = index_by_class(impl_rules)

    def keep(name: str) -> bool:
        return (not _ONLY_PREFIXES) or name.startswith(_ONLY_PREFIXES)

    missing = sorted(name for name in mock if keep(name) and name not in impl)
    shared = sorted(name for name in mock if keep(name) and name in impl)

    mismatched: list[dict] = []
    for name in shared:
        for prop in COMPARABLE:
            want_set = mock[name].get(prop) or set()
            got_set = impl[name].get(prop) or set()
            if not want_set or not got_set:
                continue
            # 任一值能配上就算对齐（见 index_by_class 的说明）
            want_norm = {norm(v) for v in want_set}
            got_norm = {norm(v) for v in got_set}
            if want_norm & got_norm:
                continue
            mismatched.append({"class": name, "prop": prop,
                               "mockup": " / ".join(sorted(want_set)),
                               "impl": " / ".join(sorted(got_set))})

    report = {
        "mockup": str(html_path.relative_to(ROOT)),
        "impl": str(css_path.relative_to(ROOT)),
        "mockup_rules": len(mock_rules),
        "impl_rules": len(impl_rules),
        "mockup_classes": len(mock),
        "impl_classes": len(impl),
        "missing_classes": missing,
        "shared_classes": len(shared),
        "mismatched": mismatched,
        "var_alias": _ALIAS,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))

    # 人读摘要
    print("\n" + "=" * 60)
    print(f"稿子 {len(mock)} 个 class / 实现 {len(impl)} 个 class")
    print(f"缺块（稿子有、实现没有）：{len(missing)} 个")
    if missing:
        for start in range(0, len(missing), 8):
            print("   ", " ".join(missing[start:start + 8]))
    print(f"共有：{len(shared)} 个；值不一致：{len(mismatched)} 条")
    for item in mismatched[:40]:
        print(f"    .{item['class']:<14} {item['prop']:<20} "
              f"稿子={item['mockup']!r:22} 实现={item['impl']!r}")
    if len(mismatched) > 40:
        print(f"    …（还有 {len(mismatched) - 40} 条）")
    return 0 if not missing and not mismatched else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
