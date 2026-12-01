"""Run the 0209 synthetic acceptance cases without a network connection."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path

from receipt import SECTIONS, count_sections


CASE = "DEMO-0209-001"
BUSINESS_FILE = "业务确认单-演练.json"
VEHICLE_FILE = "车辆01-行驶证-演练.json"
SUBJECT_FILE = "主体信息-演练.json"
PLAN_FILE = "保障和收付方案-演练.json"
RECEIPT_FILE = "0209本单收件清单.md"
DEFAULT_RISK = "普通货物运输"

FIELD_GROUPS = (
    (
        ("subject", "name", "主体名称"), ("subject", "reference", "主体证件依据"),
        ("subject", "address", "主体地址"), ("subject", "validity", "证件有效期"),
        ("business", "org", "归属机构"), ("business", "operator", "业务员姓名"),
        ("business", "operator_code", "业务员工号"), ("business", "insured", "被保险人关系"),
        ("business", "contact", "经办人和电话"), ("business", "delegation", "是否委托"),
    ),
    (
        ("business", "product", "产品"), ("business", "policy_type", "保单类型"),
        ("business", "jurisdiction", "司法管辖"), ("business", "dispute", "争议方式"),
        ("business", "currency", "币别"), ("business", "vehicle_count", "运输工具数量"),
        ("business", "region", "运输区域"), ("business", "risk_level", "风险等级"),
        ("business", "risk", "风险问询结论"), ("business", "cargo_type", "货物类别"),
        ("business", "cargo", "货物名称"), ("business", "marks", "唛头"),
    ),
    (
        ("vehicle", "key", "车牌号"), ("vehicle", "vin", "VIN"),
        ("vehicle", "type", "车辆类型"), ("vehicle", "engine", "发动机号"),
        ("vehicle", "registered", "登记日期"), ("vehicle", "fuel", "行驶证能源类型"),
        ("vehicle", "use", "使用性质"),
    ),
    (
        ("plan", "version", "获批方案及版本"), ("plan", "main", "主险责任"),
        ("plan", "additional", "附加险责任"), ("plan", "limit", "分项限额"),
        ("plan", "rate", "费率"), ("plan", "deductible", "免赔"), ("plan", "special", "特约"),
        ("plan", "channel", "渠道协议"), ("plan", "charges", "费用明细"),
        ("plan", "installments", "缴费期次及比例"), ("plan", "pay_rule", "见费条件"),
        ("plan", "invoice", "开票要求"), ("plan", "coinsurance", "联共保"),
    ),
)
SOURCES = {
    "subject": (SUBJECT_FILE, "录单员"),
    "business": (BUSINESS_FILE, "业务负责人"),
    "vehicle": (VEHICLE_FILE, "车辆资料提供人"),
    "plan": (PLAN_FILE, "业务负责人"),
}


def read_object(directory, filename):
    try:
        path = directory / filename
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 64_000:
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def write_object(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def inspection(directory):
    payload = {key: read_object(directory, filename) for key, (filename, _) in SOURCES.items()}
    business = payload["business"]
    vehicle = payload["vehicle"]
    if business.get("ordinary_goods") is True:
        business.setdefault("risk", DEFAULT_RISK)
    gaps = []
    for fields in FIELD_GROUPS:
        for group, key, label in fields:
            value = payload[group].get(key)
            if not isinstance(value, str) or not value.strip():
                filename, owner = SOURCES[group]
                gaps.append((label, owner, filename))

    try:
        if date.fromisoformat(business["start"]) > date.fromisoformat(business["end"]):
            raise ValueError("reversed dates")
    except (KeyError, TypeError, ValueError):
        gaps.append(("有效的保险起止日期", "业务负责人", BUSINESS_FILE))

    load = vehicle.get("load_kg")
    if type(load) is not int or load <= 0 or vehicle.get("load_basis") not in (
        "核定载质量", "准牵引总质量",
    ):
        gaps.append(("行驶证的载重数值（kg）及指标名称", "车辆资料提供人", VEHICLE_FILE))
    return gaps, payload


def write_receipt(directory, gaps, payload):
    """Record the actual fixture fields and the source keys used for each."""
    missing = {label for label, _, _ in gaps}
    groups = [list(fields) for fields in FIELD_GROUPS]
    groups[1].append(("business", "start/end", "有效的保险起止日期"))
    groups[2].append(("vehicle", "load_basis/load_kg", "行驶证的载重数值（kg）及指标名称"))
    lines = ["# 0209 本单收件清单（合成演练）", "", "待补料" if gaps else "资料齐全"]
    for section, fields in zip(SECTIONS, groups, strict=True):
        lines.extend(["", f"## {section}", "", "| 字段 | 出处 | 值或状态 | 缺项 |", "| --- | --- | --- | --- |"])
        for group, key, label in fields:
            filename, _ = SOURCES[group]
            values = [str(payload[group].get(part, "")) for part in key.split("/")]
            value = " / ".join(values).replace("|", r"\|")
            source_key = key
            if key == "risk" and payload["business"].get("ordinary_goods") is True:
                if "risk" not in read_object(directory, BUSINESS_FILE):
                    source_key = "ordinary_goods"
            source = f"`{filename}` · `{source_key}`"
            if label in missing:
                lines.append(f"| {label} | {source} | 待补 | {label} |")
            else:
                lines.append(f"| {label} | {source} | {value}（已核实） | 已齐 |")
    path = directory / RECEIPT_FILE
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return count_sections(path.read_text(encoding="utf-8"))["total"]


def simulate_draft(database, case, payload):
    """Read back the initial draft, then verify the completed draft under the same ID."""
    base = {key: payload[key] for key in ("subject", "business")}
    initial = json.dumps(base, ensure_ascii=False, sort_keys=True)
    core = json.dumps({**base, "plan": payload["plan"]}, ensure_ascii=False, sort_keys=True)
    vehicle = json.dumps(payload["vehicle"], ensure_ascii=False, sort_keys=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, core TEXT, vehicle TEXT)")
        connection.execute("INSERT INTO drafts VALUES (?, ?, NULL) ON CONFLICT(id) DO NOTHING", (case, initial))
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        saved = connection.execute("SELECT core, vehicle FROM drafts WHERE id = ?", (case,)).fetchone()
        if saved == (initial, None):
            connection.execute("UPDATE drafts SET core = ?, vehicle = ? WHERE id = ?", (core, vehicle, case))
        elif saved != (core, vehicle):
            raise RuntimeError("同一草稿已关联不同资料，操作已停止")
    with closing(sqlite3.connect(database)) as connection:
        saved = connection.execute("SELECT core, vehicle FROM drafts WHERE id = ?", (case,)).fetchone()
    if saved != (core, vehicle):
        raise RuntimeError("草稿回查存在差异，操作已停止")
    return case, 1


def demo(directory):
    directory.mkdir(parents=True, exist_ok=False)
    pending = directory / "待补料"
    complete = directory / "补齐后"
    subject = {
        "name": "合成演练运输主体", "reference": "DEMO-SUBJECT-01",
        "address": "演练地址", "validity": "长期",
    }
    business = {
        "org": "合成机构", "operator": "演练业务员", "operator_code": "DEMO-OP-01",
        "insured": "同投保人", "contact": "合成经办人 / DEMO-TEL-01", "delegation": "否",
        "product": "0209", "policy_type": "定期", "jurisdiction": "境内", "dispute": "诉讼",
        "currency": "CNY", "vehicle_count": "1", "region": "演练线路",
        "ordinary_goods": True, "risk_level": "DEMO-RISK-01",
        "cargo_type": "演练货物类别", "cargo": "纸箱", "marks": "DEMO-MARK",
        "start": "2031-01-01", "end": "2031-12-31",
    }
    vehicle = {
        "key": "DEMO-TRUCK-01", "vin": "DEMO-VIN-01", "type": "牵引车",
        "engine": "DEMO-ENGINE-01", "registered": "2030-01-01", "use": "货运",
    }
    plan = {
        "version": "DEMO-PLAN-v1", "main": "合成主险责任", "additional": "合成附加责任",
        "limit": "合成限额 10000 CNY", "rate": "1‰", "deductible": "合成免赔方案",
        "special": "合成特约", "channel": "合成直销渠道", "charges": "合成费用 0 CNY",
        "installments": "1 期 × 100%", "pay_rule": "见费", "invoice": "不开票", "coinsurance": "非联共保",
    }
    for folder in (pending, complete):
        folder.mkdir()
        write_object(folder / SUBJECT_FILE, subject)
        write_object(folder / BUSINESS_FILE, business)
        write_object(folder / PLAN_FILE, plan)
    write_object(pending / VEHICLE_FILE, vehicle)
    gaps, payload = inspection(pending)
    if len(gaps) != 2 or (directory / "演练草稿.sqlite3").exists():
        raise RuntimeError("缺件案例的预期停点校验失败")
    total = write_receipt(pending, gaps, payload)
    lines = ["## 本地演练 · 待补料", "", f"已核对 {total} 个合成字段。缺 {len(gaps)} 项，停在首存前。",
             "", f"演练补料目录 `{pending}`", "", "| 请补 | 谁补 | 文件 |",
             "| --- | --- | --- |"]
    by_file = defaultdict(list)
    for item, owner, filename in gaps:
        by_file[(owner, filename)].append(item)
    lines.extend(f"| {'、'.join(items)} | {owner} | `{filename}` |"
                 for (owner, filename), items in by_file.items())

    vehicle.update(fuel="天然气", load_kg=40000, load_basis="准牵引总质量")
    write_object(complete / VEHICLE_FILE, vehicle)
    gaps, payload = inspection(complete)
    if gaps:
        raise RuntimeError("补齐后的预检校验失败")
    if write_receipt(complete, gaps, payload) != total:
        raise RuntimeError("补齐后字段数不一致")
    database = directory / "演练草稿.sqlite3"
    case, count = simulate_draft(database, CASE, payload)
    if simulate_draft(database, CASE, payload) != (case, count):
        raise RuntimeError("演练回查编号不一致")
    lines.extend(["", "## 本地演练 · 待人工核对", "", f"**{case}** · 暂存草稿 · {count} 辆车",
                  "", f"风险问询按演练默认值「{payload['business']['risk']}」填写。",
                  "首次暂存及基础回查、同号车辆及保障与收付、二次暂存及回查均通过，输入差异 0 项。",
                  "同单重试保持原编号。业务系统没有写入。", ""])
    receipt = "\n".join(lines)
    (directory / "演练回执.md").write_text(receipt, encoding="utf-8")
    print(receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["demo"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    demo(args.directory.resolve())
