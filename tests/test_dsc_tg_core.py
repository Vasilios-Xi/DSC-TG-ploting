from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from dsc_tg_app import core
from dsc_tg_app import gui
from prepare_dsc_tg_data import preliminary_events, prepare_file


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

    def test_explicit_csv_selection_preserves_comparison_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "z.csv"
            second = root / "a.csv"
            write_synthetic_csv(first, "First")
            write_synthetic_csv(second, "Second")

            files = core.list_csv_files([first, second])

            self.assertEqual(files, [first.resolve(), second.resolve()])
            with self.assertRaisesRegex(ValueError, "重复选择"):
                core.list_csv_files([first, first])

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
                diagnostics["data_window"]["mode"],
                "full first heating segment",
            )
            self.assertEqual(diagnostics["data_window"]["discarded_rows"], 0)
            self.assertEqual(
                diagnostics["axes"]["upper_headroom_fraction_before_rounding"],
                0.18,
            )

    def test_flat_signal_does_not_invent_a_tg_value(self) -> None:
        temperature = np.linspace(25.0, 900.0, 1000)
        events = preliminary_events(temperature, np.zeros_like(temperature))

        self.assertIsNone(events["tg_C"])
        self.assertIsNone(events["tp_C"])

    def test_manual_baseline_is_applied_and_must_fit_the_heating_range(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sample.csv"
            write_synthetic_csv(source)

            diagnostics = prepare_file(
                source,
                root / "manual",
                baseline_from_c=100,
                baseline_to_c=600,
            )

            self.assertEqual(
                diagnostics["baseline"]["mode"],
                "user-specified window with data truncation",
            )
            self.assertEqual(diagnostics["baseline"]["from_C"], 100.0)
            self.assertEqual(diagnostics["baseline"]["to_C"], 600.0)
            self.assertEqual(
                diagnostics["data_window"]["mode"],
                "manual interval; rows outside were discarded",
            )
            self.assertGreater(diagnostics["data_window"]["discarded_rows"], 0)
            self.assertLess(
                diagnostics["heating_rows"],
                diagnostics["source_heating_rows"],
            )
            self.assertGreaterEqual(diagnostics["temperature_range_C"][0], 100.0)
            self.assertLessEqual(diagnostics["temperature_range_C"][1], 600.0)
            self.assertEqual(
                diagnostics["source_temperature_range_C"],
                [25.0, 982.6],
            )
            self.assertEqual(diagnostics["axes"]["x"]["from"], 100.0)
            self.assertEqual(diagnostics["axes"]["x"]["to"], 600.0)
            with (root / "manual" / "origin_data.csv").open(
                encoding="utf-8",
                newline="",
            ) as handle:
                retained_temperatures = [
                    float(row["temperature_C"])
                    for row in csv.DictReader(handle)
                ]
            self.assertGreaterEqual(min(retained_temperatures), 100.0)
            self.assertLessEqual(max(retained_temperatures), 600.0)
            with self.assertRaisesRegex(ValueError, "超出当前升温段"):
                prepare_file(
                    source,
                    root / "outside",
                    baseline_from_c=10,
                    baseline_to_c=600,
                )

    def test_origin_2021_is_accepted_but_older_versions_are_rejected(self) -> None:
        with (
            mock.patch.object(gui, "origin_com_registered", return_value=True),
            mock.patch.object(
                gui,
                "_origin_uninstall_entries",
                return_value=[
                    {
                        "name": "Origin2021b",
                        "version": "9.85",
                        "location": r"C:\Origin2021b",
                    }
                ],
            ),
        ):
            self.assertTrue(gui.origin_status()["compatible"])

        with (
            mock.patch.object(gui, "origin_com_registered", return_value=True),
            mock.patch.object(
                gui,
                "_origin_uninstall_entries",
                return_value=[
                    {
                        "name": "Origin2020b",
                        "version": "9.75",
                        "location": r"C:\Origin2020b",
                    }
                ],
            ),
        ):
            self.assertFalse(gui.origin_status()["compatible"])

    def test_origin_script_uses_legacy_double_y_without_2023_property(self) -> None:
        script = core.plot_script_path().read_text(encoding="utf-8")
        self.assertIn("template:=doubleY", script)
        self.assertIn("[switch]$StagingOutput", script)
        self.assertIn("$comparisonMode", script)
        self.assertIn(
            "Legend.x1=layer.x.to-Legend.dx-",
            script,
        )
        self.assertIn("dscLegendRight=Legend.x1+Legend.dx", script)
        self.assertNotIn("Legend.x1=layer.x.to-0.34*$xSpan", script)
        self.assertEqual(
            core.COMPARISON_STYLES[:2],
            (
                {"tg_color": "#272727", "dsc_color": "#E53935"},
                {"tg_color": "#2E7D32", "dsc_color": "#1F5AA6"},
            ),
        )
        palette_colors = [
            color
            for style in core.COMPARISON_STYLES
            for color in style.values()
        ]
        self.assertEqual(len(palette_colors), len(set(palette_colors)))
        self.assertIn("function Get-SingleTgAnnotationLayout", script)
        self.assertIn("0.015 * $xSpan", script)
        self.assertIn("0.020 * $tgSpan", script)
        self.assertIn('"0.0", $culture', script)
        self.assertIn('"Tg = $tgValueText °C"', script)
        self.assertIn("Get-OriginLTVar $origin \"TgLabel.dx\"", script)
        self.assertIn("Get-OriginLTVar $origin \"Legend.dx\"", script)
        self.assertIn('arrow_mode = "box-leader"', script)
        self.assertIn("TgLabel.background=1", script)
        self.assertIn("TgLabel.fillcolor=color(white)", script)
        self.assertIn('TgLabel.bordercolor=color(`"#E53935`")', script)
        self.assertIn("TgLabel.margin=20", script)
        self.assertIn("$gridFractions = @(0.0, 0.25, 0.5, 0.75, 1.0)", script)
        self.assertIn("Test-LineSegmentIntersectsPlotRectangle", script)
        self.assertNotIn('placement = "reserved-top-left"', script)
        self.assertNotIn('arrow_mode = "local-marker"', script)
        self.assertIn("TgArrow.arrowEndShape=2", script)
        self.assertNotIn("IndivScale", script)

    def test_long_or_dense_comparison_legends_start_with_smaller_fonts(self) -> None:
        short = core._comparison_legend_settings(
            [{"sample": "A"}, {"sample": "B"}]
        )
        long = core._comparison_legend_settings(
            [
                {"sample": "A" * 50},
                {"sample": "B" * 50},
            ]
        )
        dense = core._comparison_legend_settings(
            [{"sample": f"Sample-{index}"} for index in range(10)]
        )

        self.assertEqual(short["font_size_pt"], 15)
        self.assertLess(long["font_size_pt"], short["font_size_pt"])
        self.assertEqual(dense["font_size_pt"], 9)
        self.assertLessEqual(long["maximum_width_fraction"], 0.62)
        self.assertLessEqual(dense["maximum_height_fraction"], 0.72)
        self.assertEqual(long["display_name_max_chars"], 48)

    def test_frozen_worker_forwards_manual_baseline_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request_path = root / "request.json"
            result_path = root / "result.json"
            request_path.write_text(
                json.dumps(
                    {
                        "input": "sample.csv",
                        "output_directory": "output",
                        "baseline_from_c": 125.0,
                        "baseline_to_c": 575.0,
                        "overwrite": True,
                    }
                ),
                encoding="utf-8",
            )
            runner = mock.Mock(return_value={"results": []})

            with mock.patch.object(gui, "run_dsc_tg_job", runner):
                exit_code = gui.worker_main(request_path, result_path)

            self.assertEqual(exit_code, 0)
            runner.assert_called_once_with(
                "sample.csv",
                "output",
                baseline_from_c=125.0,
                baseline_to_c=575.0,
                comparison=False,
                overwrite=True,
            )
            self.assertTrue(
                json.loads(result_path.read_text(encoding="utf-8"))["ok"]
            )


class OrchestrationTests(unittest.TestCase):
    origin_result_as_single_object = False

    def fake_origin(
        self,
        prepared_manifest: Path,
        stage: Path,
        result_json: Path,
    ) -> None:
        manifest = json.loads(prepared_manifest.read_text(encoding="utf-8"))
        results = []
        if manifest.get("mode") == "comparison":
            self.assertEqual(
                manifest["items"][0]["tg_color"],
                "#272727",
            )
            self.assertEqual(
                manifest["items"][0]["dsc_color"],
                "#E53935",
            )
            self.assertEqual(
                manifest["items"][1]["tg_color"],
                "#2E7D32",
            )
            self.assertEqual(
                manifest["items"][1]["dsc_color"],
                "#1F5AA6",
            )
            self.assertLessEqual(
                manifest["comparison"]["legend"]["maximum_width_fraction"],
                0.62,
            )
            stem = manifest["comparison"]["output_stem"]
            (stage / f"{stem}.opju").write_bytes(b"O" * 2048)
            Image.new("RGB", (1800, 1377), "white").save(
                stage / f"{stem}.png",
                "PNG",
            )
            summaries = []
            axes = manifest["comparison"]["axes"]
            x_span = axes["x"]["to"] - axes["x"]["from"]
            tg_span = axes["tg"]["to"] - axes["tg"]["from"]
            legend_layout = {
                "left": axes["x"]["to"] - 0.50 * x_span,
                "right": axes["x"]["to"] - 0.025 * x_span,
                "bottom": axes["tg"]["to"] - 0.30 * tg_span,
                "top": axes["tg"]["to"] - 0.025 * tg_span,
                "font_size_pt": manifest["comparison"]["legend"][
                    "font_size_pt"
                ],
                "layer_left": axes["x"]["from"],
                "layer_right": axes["x"]["to"],
                "layer_bottom": axes["tg"]["from"],
                "layer_top": axes["tg"]["to"],
            }
            for item in manifest["items"]:
                summary = json.loads(
                    (Path(item["work_dir"]) / "summary.json").read_text(
                        encoding="utf-8"
                    )
                )
                summaries.append(summary)
                results.append(
                    {
                        "sample": summary["sample"],
                        "stem": stem,
                        "legend_layout": legend_layout,
                    }
                )
            for axis_name in ("tg", "dsc"):
                self.assertGreater(
                    manifest["comparison"]["axes"][axis_name]["to"],
                    max(
                        summary["axes"][axis_name]["to"]
                        for summary in summaries
                    ),
                )
            self.assertEqual(
                manifest["comparison"]["axes"]["x"]["from"],
                min(summary["axes"]["x"]["from"] for summary in summaries),
            )
            self.assertEqual(
                manifest["comparison"]["axes"]["x"]["to"],
                max(summary["axes"]["x"]["to"] for summary in summaries),
            )
            result_json.write_text(
                json.dumps(results, ensure_ascii=False),
                encoding="utf-8",
            )
            return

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
            tg_value = summary["events_preliminary"]["tg_C"]
            annotation_layout = None
            if tg_value is not None:
                annotation_layout = {
                    "text": f"Tg = {tg_value:.1f} °C",
                    "value_C": tg_value,
                    "left": 100.0,
                    "right": 220.0,
                    "bottom": 99.0,
                    "top": 100.0,
                    "placement": "adaptive-grid-75-50",
                    "leader_used": True,
                    "arrow_used": True,
                    "arrow_mode": "box-leader",
                    "clearance_passed": True,
                }
            results.append(
                {
                    "sample": summary["sample"],
                    "stem": stem,
                    "tg_annotation_layout": annotation_layout,
                }
            )
        payload = results[0] if self.origin_result_as_single_object else results
        result_json.write_text(
            json.dumps(payload, ensure_ascii=False),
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
            annotation = result["results"][0]["tg_annotation_layout"]
            self.assertRegex(annotation["text"], r"^Tg = \d+\.\d °C$")
            self.assertTrue(annotation["clearance_passed"])
            self.assertTrue(annotation["arrow_used"])
            self.assertTrue(
                (output / "SyntheticGlass_DSC-TG.opju").is_file()
            )
            self.assertTrue(
                (output / "SyntheticGlass_DSC-TG.png").is_file()
            )
            self.assertFalse(
                any(path.name.startswith(".dsc_tg_stage_") for path in output.iterdir())
            )

    def test_single_origin_result_object_preserves_tg_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sample.csv"
            write_synthetic_csv(source)
            self.origin_result_as_single_object = True
            try:
                with mock.patch.object(
                    core,
                    "_run_origin_plotter",
                    side_effect=self.fake_origin,
                ):
                    result = core.run_dsc_tg_job(source, root / "output")
            finally:
                self.origin_result_as_single_object = False

            annotation = result["results"][0]["tg_annotation_layout"]
            self.assertIsNotNone(annotation)
            self.assertTrue(annotation["clearance_passed"])

    def test_comparison_job_publishes_one_shared_project_and_png(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first.csv"
            second = root / "second.csv"
            output = root / "output"
            write_synthetic_csv(first, "First")
            write_synthetic_csv(second, "Second")

            with mock.patch.object(
                core,
                "_run_origin_plotter",
                side_effect=self.fake_origin,
            ):
                result = core.run_dsc_tg_job(
                    [first, second],
                    output,
                    comparison=True,
                )

            expected_stem = "First_vs_Second_对比_DSC-TG"
            self.assertEqual(result["mode"], "comparison")
            self.assertEqual(result["csv_files"], 2)
            self.assertLessEqual(
                result["legend_layout"]["right"],
                result["legend_layout"]["layer_right"],
            )
            self.assertGreaterEqual(
                result["legend_layout"]["left"],
                result["legend_layout"]["layer_left"],
            )
            self.assertTrue((output / f"{expected_stem}.opju").is_file())
            self.assertTrue((output / f"{expected_stem}.png").is_file())
            self.assertEqual(
                {item["opju"] for item in result["results"]},
                {str(output / f"{expected_stem}.opju")},
            )
            self.assertEqual(
                len(result["verification"]["files"]),
                1,
            )

    def test_comparison_requires_at_least_two_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sample.csv"
            write_synthetic_csv(source)

            with self.assertRaisesRegex(ValueError, "至少需要选择 2 个"):
                core.run_dsc_tg_job(
                    [source],
                    root / "output",
                    comparison=True,
                )

    def test_manual_baseline_survives_the_complete_orchestration(self) -> None:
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
                result = core.run_dsc_tg_job(
                    source,
                    output,
                    baseline_from_c=100,
                    baseline_to_c=600,
                )

            self.assertEqual(result["baseline_mode"], "manual")
            self.assertEqual(result["results"][0]["baseline_from_C"], 100.0)
            self.assertEqual(result["results"][0]["baseline_to_C"], 600.0)
            self.assertGreaterEqual(
                result["results"][0]["temperature_range_C"][0],
                100.0,
            )
            self.assertLessEqual(
                result["results"][0]["temperature_range_C"][1],
                600.0,
            )

    def test_manual_interval_truncates_every_comparison_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first.csv"
            second = root / "second.csv"
            output = root / "output"
            write_synthetic_csv(first, "First")
            write_synthetic_csv(second, "Second")

            with mock.patch.object(
                core,
                "_run_origin_plotter",
                side_effect=self.fake_origin,
            ):
                result = core.run_dsc_tg_job(
                    [first, second],
                    output,
                    baseline_from_c=100,
                    baseline_to_c=600,
                    comparison=True,
                )

            self.assertEqual(result["mode"], "comparison")
            for item in result["results"]:
                self.assertGreater(item["discarded_rows"], 0)
                self.assertGreaterEqual(item["temperature_range_C"][0], 100.0)
                self.assertLessEqual(item["temperature_range_C"][1], 600.0)

    def test_publish_retries_a_transient_windows_sharing_violation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = root / "stage"
            destination = root / "output"
            stage.mkdir()
            destination.mkdir()
            (stage / "Sample.opju").write_bytes(b"O" * 2048)
            Image.new("RGB", (1800, 1377), "white").save(
                stage / "Sample.png",
                "PNG",
            )
            real_replace = core.os.replace
            calls = 0

            def flaky_replace(source: Path, target: Path) -> None:
                nonlocal calls
                calls += 1
                if calls <= 2:
                    raise PermissionError(32, "file in use", str(source))
                real_replace(source, target)

            with (
                mock.patch.object(core.os, "replace", side_effect=flaky_replace),
                mock.patch.object(core.time, "sleep"),
            ):
                published = core._publish_outputs(
                    stage,
                    destination,
                    ["Sample"],
                    overwrite=False,
                )

            self.assertGreaterEqual(calls, 4)
            self.assertTrue(Path(published[0]["opju"]).is_file())
            self.assertTrue(Path(published[0]["png"]).is_file())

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
