"""把一批向量投影到 2 维（T-07）：**手写 PCA**，不引第三方依赖。

## 为什么手写

项目里已经有一整套纯 Python 向量运算（余弦、点积都在 `embedding` 那几条里），但
**没有**特征分解。两维 PCA 只需要**两个主成分**：协方差矩阵上跑幂迭代，再对剩余
方向做一次 deflation 就够。`numpy` 会多一个几百 MB 的依赖，而这里要的是 60 行。

## 三条口径（都是**输出契约**，不是实现细节）

1. **符号必须确定**：特征向量 `v` 与 `-v` 都对，但坐标的符号不能"每次刷新换一边"。
   规则：**每个主成分里绝对值最大的那个分量取正**（并列时取**下标最小**的那个）。
   这条只依赖数据本身，不依赖迭代起点，所以两次跑同号。
2. **中心化**：先减均值（否则第一主成分会被"整体偏移"占满，图的形状是错的）。
3. **样本少/退化时明说**：`n < 2` ⇒ 抛错（一个点没有方向）；零方差 ⇒ 坐标全 0 且标
   `零方差`；前两维解释方差合计 < `MIN_EXPLAINED` ⇒ 坐标照给，但标 `低可信`。
   **绝不静默给出两个几乎随机的数**。

## `fast=True`：同一条数学，换一个数值后端（2026-11-18 加）

`mm-vector --all` 要投**作用域内全部活行**（真库上百万级向量 × 512 维）。纯 Python 的
`_covariance` 是 `O(n·d²)` 次解释器内循环，实测 1,500 条 × 512 维就 **20.5 s**，按线性外推
8,386 条 ≈ 115 s、82,719 条 ≈ 32 min —— 那条命令会跑到界面超时，而"跑不动"不该由
"降低样本量"来救（少投一半点就是静默降级）。

所以这里给同一个 `project_2d` 加一个**显式**的数值后端开关：`fast=True` 时中心化、协方差、
幂迭代、deflate、投影点全部交给 `numpy`（`numpy>=1.26` 本来就是运行依赖，见
`pyproject.toml`）。**不是第二套 PCA**：`_fix_sign`（符号规则）与 `_finish`（解释方差 /
零方差 / 低可信这三条口径）两条路径**共用同一段代码**，差别只有"用谁来算浮点"。

* 缺省 `fast=False` ⇒ 逐字节沿用加这个开关之前的纯 Python 实现（既有 `--project` 的
  `px`/`py` 一个数都不动）；
* `numpy` 不可导入时 `fast=True` 也回落到纯 Python（**同一份数学，只慢不假**）；
* 两条路径的一致性由 `tests/test_t07_projection.py` 的
  `test_the_two_backends_agree` 钉住（同一批数据，坐标差 < 1e-6）。
"""
from __future__ import annotations

import math

#: 前两维解释方差合计低于这个值就标 `低可信`（5%：低于它的"形状"基本是噪声）。
MIN_EXPLAINED = 0.05

#: 幂迭代的收敛阈值与轮数上限（2 维、样本量在千级时 200 轮绰绰有余）。
_TOLERANCE = 1e-12
_MAX_ROUNDS = 500


class ProjectionError(ValueError):
    """样本太少/维度不一致——**调用方**决定映射成哪个退出码。"""


def _dot(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(_dot(vector, vector))
    if norm == 0.0:
        return vector
    return [value / norm for value in vector]


def _fix_sign(vector: list[float]) -> list[float]:
    """符号规则：**绝对值最大的分量取正**（并列取下标最小的那个）。

    这条让主成分的方向只由数据决定——不依赖迭代起点、不依赖机器。
    """
    if not vector:
        return vector
    pivot = max(range(len(vector)), key=lambda index: (abs(vector[index]), -index))
    if vector[pivot] < 0:
        return [-value for value in vector]
    return vector


def _covariance(centered: list[list[float]]) -> list[list[float]]:
    dimensions = len(centered[0])
    covariance = [[0.0] * dimensions for _ in range(dimensions)]
    for row in centered:
        for i in range(dimensions):
            value = row[i]
            if value == 0.0:
                continue
            for j in range(i, dimensions):
                covariance[i][j] += value * row[j]
    count = len(centered)
    for i in range(dimensions):
        for j in range(i, dimensions):
            covariance[i][j] /= count
            covariance[j][i] = covariance[i][j]
    return covariance


def _power_iteration(matrix: list[list[float]], start: list[float],
                     ) -> tuple[list[float], float]:
    """最大特征值 + 特征向量（用矩阵的一个列当起点：确定性，不用随机）。"""
    vector = _normalize(list(start))
    if not any(vector):
        return vector, 0.0
    eigenvalue = 0.0
    for _round in range(_MAX_ROUNDS):
        product = [_dot(row, vector) for row in matrix]
        eigenvalue = _dot(vector, product)
        norm = math.sqrt(_dot(product, product))
        if norm == 0.0:
            return [0.0] * len(vector), 0.0
        new_vector = [value / norm for value in product]
        delta = sum(abs(a - b) for a, b in zip(new_vector, vector))
        vector = new_vector
        if delta < _TOLERANCE:
            break
    return _fix_sign(vector), max(eigenvalue, 0.0)


def _deflate(matrix: list[list[float]], vector: list[float], eigenvalue: float,
             ) -> list[list[float]]:
    """去掉一个主成分：`C - λ·v·vᵀ`。"""
    return [[matrix[i][j] - eigenvalue * vector[i] * vector[j]
             for j in range(len(vector))] for i in range(len(vector))]


def _check_shape(vectors: list[list[float]]) -> int:
    """样本数与维度校验（两条后端**共用**）：返回维度，坏输入 ⇒ `ProjectionError`。"""
    if len(vectors) < 2:
        raise ProjectionError(
            f"投影至少要两个点：收到 {len(vectors)} 个"
            "（一个点没有方向，凑不出主成分）")
    dimensions = len(vectors[0])
    if dimensions < 2:
        raise ProjectionError(f"向量只有 {dimensions} 维，投不出二维")
    if any(len(vector) != dimensions for vector in vectors):
        raise ProjectionError("这批向量的维度不一致：PCA 要求同一个向量空间")
    return dimensions


def _finish(points, lambda_1: float, lambda_2: float, total: float,
            count: int, dimensions: int) -> dict:
    """两条后端**共用**的收尾：解释方差 / 零方差 / `低可信` 三条口径。

    放在一个函数里是刻意的——"低于 5% 要明说"这条判据只该有一份实现，两个数值后端各写
    一遍就是第二份真值（而两份不一致时什么都不会报错）。
    """
    points = list(points)
    if total <= 0.0:
        return {"points": [(0.0, 0.0) for _ in points], "explained": (0.0, 0.0),
                "total": 0.0, "low_confidence": "零方差（这批向量完全相同）"}
    explained = (lambda_1 / total, lambda_2 / total)
    reason = None
    if explained[0] + explained[1] < MIN_EXPLAINED:
        reason = (f"低可信：前两维只解释了 {explained[0] + explained[1]:.1%} 的方差"
                  f"（< {MIN_EXPLAINED:.0%}；样本数 {count}、维数 {dimensions}）")
    return {"points": points, "explained": explained, "total": total,
            "low_confidence": reason}


def project_2d(vectors: list[list[float]], *, fast: bool = False) -> dict:
    """一批向量 → 二维坐标 + 解释方差。

    返回 `{"points": [(px, py), …], "explained": (r1, r2), "total": 总方差,
    "low_confidence": str | None}`。`low_confidence` 是**原因**（`零方差` / `低可信`），
    `None` 表示这次投影可信。

    `fast=True` ⇒ 换 numpy 数值后端（**同一份数学**；见模块 docstring）。
    """
    dimensions = _check_shape(vectors)
    count = len(vectors)
    if fast:
        accelerated = _project_2d_numpy(vectors, count=count, dimensions=dimensions)
        if accelerated is not None:
            return accelerated
    return _project_2d_pure(vectors, count=count, dimensions=dimensions)


def _project_2d_numpy(vectors, *, count: int, dimensions: int) -> dict | None:
    """numpy 后端；`numpy` 不在（几乎不可能：它是运行依赖）⇒ `None`（调用方回落）。"""
    try:
        import numpy as np
    except ImportError:                        # pragma: no cover - 运行依赖，装不上另有报错
        return None

    data = np.asarray(vectors, dtype=np.float64)
    mean = data.mean(axis=0)
    centered = data - mean
    covariance = (centered.T @ centered) / count

    # 起点与纯 Python 那条逐条对齐：**方差最大那一列**（并列取下标最小的）。
    start_index = int(np.argmax(np.diag(covariance)))
    first, lambda_1 = _power_iteration_numpy(np, covariance, covariance[:, start_index])
    deflated = covariance - lambda_1 * np.outer(first, first)
    second, lambda_2 = _power_iteration_numpy(
        np, deflated, covariance[:, (start_index + 1) % dimensions])
    if not second.any():                       # 退化：第二维没有方向
        second = np.zeros(dimensions, dtype=np.float64)
        lambda_2 = 0.0

    total = float(np.trace(covariance))
    coordinates = centered @ np.column_stack((first, second))
    points = [(round(float(row[0]), 6), round(float(row[1]), 6)) for row in coordinates]
    return _finish(points, float(lambda_1), float(lambda_2), total, count, dimensions)


def _power_iteration_numpy(np, matrix, start) -> tuple:
    """`_power_iteration` 的 numpy 版本（轮数上限/收敛阈值/符号规则**逐字相同**）。"""
    vector = start / np.linalg.norm(start) if np.linalg.norm(start) != 0.0 else start.copy()
    if not vector.any():
        return vector, 0.0
    eigenvalue = 0.0
    for _round in range(_MAX_ROUNDS):
        product = matrix @ vector
        eigenvalue = float(vector @ product)
        norm = float(np.linalg.norm(product))
        if norm == 0.0:
            return np.zeros(len(vector), dtype=np.float64), 0.0
        new_vector = product / norm
        delta = float(np.abs(new_vector - vector).sum())
        vector = new_vector
        if delta < _TOLERANCE:
            break
    return np.asarray(_fix_sign([float(value) for value in vector]),
                      dtype=np.float64), max(eigenvalue, 0.0)


def _project_2d_pure(vectors, *, count: int, dimensions: int) -> dict:
    """纯 Python 后端（**加 `fast` 之前的那份实现，逐字节不变**）。"""
    mean = [sum(vector[i] for vector in vectors) / count for i in range(dimensions)]
    centered = [[vector[i] - mean[i] for i in range(dimensions)] for vector in vectors]
    covariance = _covariance(centered)

    # 起点取协方差矩阵里**方差最大**的那一列：确定性的、且通常已经接近第一主成分。
    start_index = max(range(dimensions),
                      key=lambda i: (covariance[i][i], -i))
    first, lambda_1 = _power_iteration(covariance, covariance[start_index])
    second, lambda_2 = _power_iteration(_deflate(covariance, first, lambda_1),
                                        covariance[(start_index + 1) % dimensions])
    if not any(second):                       # 退化：第二维没有方向
        second = [0.0] * dimensions
        lambda_2 = 0.0

    total = sum(covariance[i][i] for i in range(dimensions))
    points = [(round(_dot(row, first), 6), round(_dot(row, second), 6))
              for row in centered]
    return _finish(points, lambda_1, lambda_2, total, count, dimensions)
