"""Count field rows in an 0209 receipt without modifying it."""

import argparse
import json
import re
from pathlib import Path


SECTIONS = ("归属、主体和经办", "产品、期间和运输货物", "车辆清单", "保障、销售和收付")


def table_cells(line):
    line = line.strip()
    if not line.startswith("|"):
        return []
    if not line.endswith("|"):
        raise ValueError("字段表行缺少末尾竖线")
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line[1:-1])]


def count_sections(markdown):
    counts = {}
    for section in re.split(r"(?m)^##[ \t]+", markdown)[1:]:
        title, _, body = section.partition("\n")
        title = title.strip()
        if title not in SECTIONS:
            continue
        if title in counts:
            raise ValueError(f"重复的字段章节 {title}")

        rows = [table_cells(line) for line in body.splitlines()]
        headers = [index for index, row in enumerate(rows) if row and row[0] == "字段"]
        if len(headers) != 1:
            raise ValueError(f"{title}须有一张以「字段」为首列的表")
        header = headers[0]
        separator = rows[header + 1] if header + 1 < len(rows) else []
        if len(rows[header]) != 4 or len(separator) != 4 or not all(
            re.fullmatch(r":?-{3,}:?", cell) for cell in separator
        ):
            raise ValueError(f"{title}的字段表需要四列及分隔行")

        details = rows[header + 2:]
        count = 0
        for row in details:
            if not row:
                break
            if len(row) != 4 or not row[0]:
                raise ValueError(f"{title}的第 {count + 1} 条字段行格式有误")
            count += 1
        if not count or any(details[count:]):
            raise ValueError(f"{title}缺少字段行")
        counts[title] = count

    missing = [title for title in SECTIONS if title not in counts]
    if missing:
        raise ValueError(f"缺少字段章节 {'、'.join(missing)}")
    return {"sections": counts, "total": sum(counts.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    try:
        result = count_sections(args.receipt.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result))
