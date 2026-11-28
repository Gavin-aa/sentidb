"""生成合成的中文舆情样例数据（离线、确定性），用于端到端冒烟。

运行：python scripts/prepare_sample_data.py
产出：data/sample.jsonl，每行 {"text", "source", "timestamp", "metadata"}
"""

import json
import random
from pathlib import Path

CITIES = ["临江市", "云州市", "北山县", "望海区", "峡口镇"]

TOPICS = [
    {
        "templates": ["{city}发生{m}级地震", "{city}地震致{n}人受伤，救援已展开",
                      "{city}震后余震{n}次，群众安置中"],
        "start_day": 0, "count": 800,
    },
    {
        "templates": ["{city}演唱会门票开售秒罄", "歌手在{city}开唱，现场观众{n}人",
                      "{city}演唱会周边酒店涨价{n}成"],
        "start_day": 2, "count": 500,
    },
    {
        "templates": ["油价今日上调，每升涨{n}毛", "{city}车主排队加油应对油价上调",
                      "油价年内第{n}次调整落地"],
        "start_day": 4, "count": 700,
    },
]

SOURCES = ["微博", "新闻", "论坛"]


def main() -> None:
    random.seed(42)
    docs = []
    for topic in TOPICS:
        for _ in range(topic["count"]):
            text = random.choice(topic["templates"]).format(
                city=random.choice(CITIES), m=round(random.uniform(3, 6), 1),
                n=random.randint(2, 900))
            ts = (topic["start_day"] + random.random()) * 86400.0
            docs.append({"text": text, "source": random.choice(SOURCES),
                         "timestamp": ts, "metadata": {}})
    Path("data").mkdir(exist_ok=True)
    out = Path("data/sample.jsonl")
    with out.open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    print(f"已生成 {len(docs)} 条 → {out}")


if __name__ == "__main__":
    main()
