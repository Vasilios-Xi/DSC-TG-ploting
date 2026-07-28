from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from dsc_tg_app import core
from prepare_dsc_tg_data import prepare_file


def write_synthetic_csv(path: Path, sample: str = "SyntheticGlass") -> None:
    lines = [
        f"#SAMPLE,{sample}",
        "##Temp./°C,Time/min,DSC/(uV/mg),Sensit./(uV/mW),Mass/%,Segment,Gas Flow/(mL/min)",
    ]
    for index in range(400):
        temperature = 25.0 + index * 2.4
        time_min = index * 0.2
        transition = 2.5 / (1.0 + pow(2.718281828, -(temperature - 710.0) / 12.0))
        dsc = 0.0015 * temperature + transition
        mass = 100.0 - 0.0002 * temperature
        lines.append(
            f"{temperature:.6f},{time_min:.6f},{dsc:.9f},1,"
            f"{mass:.9f},1,50"
        )
    path.write_text("\n".join(lines), encoding="utf-8")


class InputAndPreparationTests(unittest.TestCase):
    def test_folder_input_is_sorted_and_non_csv_files_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_synthetic_csv(root / "B.csv", "B")
            write_synthetic_csv(root / "a.CSV", "A")
            (root / "ignore.txt").write_text("ignore", encoding="utf-8")

            files = core.list_csv_files(root)

            self.assertEqual([path.name for path in files], ["a.CSV", "B.csv"])

    def test_manual_baseline_requires_two_finite_ordered_values(self) -> None:
        self.assertEqual(core.validate_baseline_range(None, None), (None, None))
        self.assertEqual(core.validate_baseline_range(100, 600), (100.0, 600.0))
        for values in ((100, None), (None, 600), (600, 100)):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    core.validate_baseline_range(*values)

    def test_prepare_file_preserves_raw_and_derived_columns(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sample.csv"
            work = root / "work"
            write_synthetic_csv(source)

            diagnostics = prepare_file(source, work)

            self.assertEqual(diagnostics["sample"], "SyntheticGlass")
            self.assertEqual(diagnostics["output_stem"], "SyntheticGlass_DSC-TG")
            self.assertGreaterEqual(int(diagnostics["heating_rows"]), 100)
            self.assertTrue((work / "origin_data.csv").is_file())
            self.assertTrue((work / "summary.json").is_file())
            self.assertEqual(
                diagnostics["axes"]["upper_headroom_fraction_before_rounding"],
                0.10,
            )


class OrchestrationTests(unittest.TestCase):
    @staticmethod
    def fake_origin(
        prepared_manifest: Path,
        stage: Path,
        result_json: Path,
    ) -> None:
        manifest = json.loads(prepared_manifest.read_text(encoding="utf-8"))
        results = []
        for item in manifest["items"]:
            summary = json.loads(
                (Path(item["work_dir"]) / "summary.json").read_text(
                    encoding="utf-8"
                )
            )
            stem = summary["output_stem"]
            (stage / f"{stem}.opju").write_bytes(b"O" * 2048)
            Image.new("RGB", (1800, 1377), "white").save(
                stage / f"{stem}.png",
                "PNG",
            )
            results.append({"sample": summary["sample"], "stem": stem})
        result_json.write_text(
            json.dumps(results, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_job_publishes_only_after_validation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sample.csv"
            output = root / "output"
            write_synthetic_csv(source)

            with mock.patch.object(
                core,
                "_run_origin_plotter",
                side_effect=self.fake_origin,
            ):
                result = core.run_dsc_tg_job(source, output)

            self.assertEqual(result["csv_files"], 1)
            self.assertTrue(
                (output / "SyntheticGlass_DSC-TG.opju").is_file()
            )
            self.assertTrue(
                (output / "SyntheticGlass_DSC-TG.png").is_file()
            )
            self.assertFalse(
                any(path.name.startswith(".dsc_tg_stage_") for path in output.iterdir())
            )

    def test_existing_exact_outputs_require_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sample.csv"
            output = root / "output"
            output.mkdir()
            write_synthetic_csv(source)
            (output / "SyntheticGlass_DSC-TG.png").write_bytes(b"old")

            with self.assertRaises(FileExistsError):
                core.run_dsc_tg_job(source, output)


if __name__ == "__main__":
    unittest.main()
