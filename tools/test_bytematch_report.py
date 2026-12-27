"""The ByteMatch report agrees with the committed inventory and README totals."""
import subprocess
import unittest

import bytematch_report as b
import progress_graphic


def row(address, quality, size, name):
    return {"Address": address, "Quality": quality, "Size": size, "Name": name}


class ReportTests(unittest.TestCase):
    def test_labels_units_and_source_paths(self):
        rows = [row("0x7100000010", "O", "000012", "_ZN3Foo3BarEv"), row("0x7100000020", "M", "000004", "f@A.cpp"),
                row("0x7100000030", "L", "000100", "lib"), row("0x7100000040", "O", "000008", "g")]
        owners = {"0x7100000010": "X/Server/Ai/A.cpp", "0x7100000020": "src/X/Server/AI/A.cpp",
                  "0x7100000040": "X/Common/Protobuf/B.pb.cc"}
        report = b.build(rows, owners, {"src/x/server/ai/a.cpp": "src/X/Server/AI/A.cpp"},
                         b.demangle([r["Name"] for r in rows]))
        generated, unit = report["units"]
        self.assertEqual((generated["name"], unit["name"]), ("X/Common/Protobuf/B.pb", "X/Server/AI/A"))
        self.assertNotIn("source_path", generated["metadata"])
        self.assertEqual(unit["metadata"], {"complete": False, "progress_categories": ["x-server"],
                                            "source_path": "src/X/Server/AI/A.cpp"})
        self.assertEqual([(f["metadata"]["demangled_name"], f["size"], f["fuzzy_match_percent"]) for f in unit["functions"]],
                         [("Foo::Bar()", "12", 100.0), ("f", "4", 0.0)])
        self.assertEqual((unit["measures"]["total_code"], unit["measures"]["matched_code"],
                          unit["measures"]["matched_code_percent"]), ("16", "12", 75.0))
        self.assertEqual((report["measures"]["total_functions"], report["measures"]["matched_functions"]), (3, 2))
        self.assertTrue(generated["metadata"]["complete"])
        self.assertEqual((report["measures"]["complete_code"], report["measures"]["complete_units"]), ("8", 1))

    def test_repository_report_agrees_with_the_readme(self):
        functions = b.read("functions.csv")
        owners = {r["Address"]: r["File"] for r in b.read("function_files.csv")}
        report = b.build(functions, owners, b.tracked_sources(), b.demangle([r["Name"] for r in functions]))
        m, s = report["measures"], progress_graphic.load()
        self.assertEqual((m["total_functions"], m["matched_functions"], int(m["total_code"]), int(m["matched_code"])),
                         (s["total"], s["match"], s["total_b"], s["match_b"]))
        for key in ("total_functions", "total_code"):
            self.assertEqual(sum(int(c["measures"][key]) for c in report["categories"]), int(m[key]))
        tracked = set(subprocess.check_output(["git", "ls-files", "src"], cwd=b.ROOT, text=True).splitlines())
        paths = [u["metadata"]["source_path"] for u in report["units"] if "source_path" in u["metadata"]]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertLessEqual(set(paths), tracked)


if __name__ == "__main__":
    unittest.main()
