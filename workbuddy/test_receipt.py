import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SCRIPT = Path(__file__).parent / "skills/huoze-0209/receipt.py"
SECTIONS = {
    "归属、主体和经办": 24,
    "产品、期间和运输货物": 14,
    "车辆清单": 9,
    "保障、销售和收付": 18,
}
HEADER = "| 字段 | 依据 | 值或状态 | 缺项 |\n| --- | :--- | ---: | --- |"
ROW = "| 合成字段0 | 原件 | 已核实 | 已齐 |"


class ReceiptCountTest(unittest.TestCase):
    def setUp(self):
        groups = [
            f"## {title}\n\n{HEADER}\n"
            + "\n".join(f"| 合成字段{index} | 原件 | 已核实 | 已齐 |" for index in range(count))
            for title, count in SECTIONS.items()
        ]
        self.receipt = (
            f"## 来源索引\n\n{HEADER}\n| 证据 | A | 原件 | 无 |\n\n"
            + "\n\n".join(groups)
            + f"\n\n## 补件汇总\n\n{HEADER}\n| 补件 | 证据 | 待补 | 授权材料 |"
        )

    def run_counter(self, receipt):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "0209本单收件清单.md"
            path.write_text(receipt, encoding="utf-8-sig")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPT), str(path)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(path.read_text(encoding="utf-8-sig"), receipt)
            return result

    def test_uses_only_field_detail_rows(self):
        result = self.run_counter(self.receipt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"sections": SECTIONS, "total": 65})

    def test_counts_new_rows_and_accepts_escaped_pipe(self):
        row = r"| 合成新增字段 | 页 1 \| 页 2 | 待补 | 原件 |"
        result = self.run_counter(self.receipt.replace(ROW, f"{ROW}\n{row}", 1))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["total"], 66)

    def test_reports_malformed_receipts(self):
        for text in (
            self.receipt.replace(ROW, "| 合成字段 | 已齐 |", 1),
            self.receipt.replace(ROW, ROW[:-1], 1),
            self.receipt.replace(ROW, ROW + "\n\n", 1),
            self.receipt.replace("## 车辆清单", "## 自定义章节"),
        ):
            with self.subTest(text=text[:80]):
                self.assertEqual(self.run_counter(text).returncode, 2)


if __name__ == "__main__":
    unittest.main()
