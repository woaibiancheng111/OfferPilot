import copy
import json
import os
import sys

import pytest

from app.evaluation import __main__ as cli


@pytest.fixture
def dataset(tmp_path):
    path = tmp_path / "cases.jsonl"
    path.write_text(
        json.dumps({"id": "java", "text": "PRIVATE_JD Java backend role", "skills": [" Java "]}),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def report(dataset):
    _, digest = cli.load_cases(dataset)
    return {
        "cases": 1,
        "errors": 0,
        "micro_f1": 1.0,
        "results": [{"id": "java", "exact": True}],
        "mode": "synthetic-regression",
        "dataset_sha256": digest,
        "prompt_version": "old-prompt",
    }


def test_dataset_trims_skills_and_rejects_blank_labels(dataset):
    assert cli.load_cases(dataset)[0][0].skills == ["Java"]
    row = json.loads(dataset.read_text(encoding="utf-8"))
    row["skills"] = [" \t "]
    dataset.write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="skills.0: string_too_short") as error:
        cli.load_cases(dataset)
    assert "PRIVATE_JD" not in str(error.value)


@pytest.mark.parametrize("source_name", ["dataset", "baseline"])
@pytest.mark.parametrize("alias", ["normalized", "hardlink", "symlink"])
def test_output_cannot_overwrite_any_input_alias(tmp_path, source_name, alias):
    source = tmp_path / source_name
    source.write_text("original", encoding="utf-8")
    target = tmp_path / "alias"
    if alias == "normalized":
        target = tmp_path / "unused" / ".." / source_name
    elif alias == "hardlink":
        os.link(source, target)
    else:
        try:
            target.symlink_to(source)
        except OSError as error:
            pytest.skip(f"symlink creation unavailable: {type(error).__name__}")
    with pytest.raises(ValueError, match="must not overwrite"):
        cli.protect_inputs(target, [source])
    assert source.read_text(encoding="utf-8") == "original"


def test_output_relative_alias_is_protected(dataset, monkeypatch):
    monkeypatch.chdir(dataset.parent)
    with pytest.raises(ValueError, match="must not overwrite"):
        cli.protect_inputs(dataset, [dataset.relative_to(dataset.parent)])


def test_baseline_reports_deltas_and_allows_prompt_changes(tmp_path, report):
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(report), encoding="utf-8")
    current = copy.deepcopy(report)
    current.update(micro_f1=0.75, prompt_version="new-prompt")
    current["results"][0]["exact"] = False
    regression = cli.compare_baseline(current, baseline, 0.2)
    assert regression["micro_f1_delta"] == -0.25
    assert regression["errors_delta"] == 0
    assert regression["passed_to_failed_ids"] == ["java"]
    assert regression["baseline_prompt_version"] == "old-prompt"
    assert regression["passed"] is False
    assert cli.compare_baseline(current, baseline, 0.25)["passed"] is True
    current["errors"] = 1
    assert cli.compare_baseline(current, baseline, 1)["errors_delta"] == 1
    assert cli.compare_baseline(current, baseline, 1)["passed"] is False


def test_f1_drop_accepts_decimal_boundary_without_accepting_larger_drop(tmp_path, report):
    baseline = tmp_path / "baseline.json"
    report["micro_f1"] = 0.8
    baseline.write_text(json.dumps(report), encoding="utf-8")
    current = dict(report, micro_f1=0.7)
    assert cli.compare_baseline(current, baseline, 0.1)["passed"] is True
    current["micro_f1"] = 0.69999
    assert cli.compare_baseline(current, baseline, 0.1)["passed"] is False


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("dataset_sha256", "different", "dataset_sha256"),
        ("mode", "live", "mode"),
        ("results", [{"id": "other", "exact": True}], "case IDs"),
        ("results", [{"id": "java", "exact": True}] * 2, "case IDs"),
        ("results", [{"id": "java", "exact": 1}], "boolean"),
        ("errors", 1, "failed result count"),
        ("micro_f1", float("nan"), "micro_f1"),
    ],
)
def test_baseline_rejects_incomparable_or_invalid_reports(tmp_path, report, field, value, message):
    baseline = tmp_path / "baseline.json"
    changed = dict(report, **{field: value})
    baseline.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        cli.compare_baseline(report, baseline, 0)


@pytest.mark.parametrize("failure", ["serialization", "staging", "replace"])
def test_atomic_report_failure_preserves_previous_report(tmp_path, monkeypatch, failure):
    output = tmp_path / "report.json"
    output.write_text("previous report", encoding="utf-8")

    def fail(*args, **kwargs):
        raise OSError("write failed")

    report = {"micro_f1": 1}
    if failure == "serialization":
        report["micro_f1"] = float("nan")
    elif failure == "staging":
        monkeypatch.setattr(cli.os, "fsync", fail)
    else:
        monkeypatch.setattr(cli.os, "replace", fail)
    with pytest.raises((ValueError, OSError)):
        cli.write_report(output, report)
    assert output.read_text(encoding="utf-8") == "previous report"
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize(("drop", "exit_code"), [(0.1, 1), (0.25, 0)])
def test_cli_regression_exit_and_report(
    dataset, report, tmp_path, monkeypatch, capsys, drop, exit_code
):
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(report), encoding="utf-8")
    output = tmp_path / "report.json"

    async def degraded(client, cases):
        return {"errors": 0, "micro_f1": 0.75, "results": [{"id": "java", "exact": False}]}

    monkeypatch.setattr(cli, "evaluate", degraded)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluation",
            "--dataset",
            str(dataset),
            "--out",
            str(output),
            "--baseline",
            str(baseline),
            "--max-f1-drop",
            str(drop),
            "--min-f1",
            "0",
        ],
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == exit_code
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["regression"]["passed"] is (exit_code == 0)
    assert result["regression"]["passed_to_failed_ids"] == ["java"]
    assert "PRIVATE_JD" not in capsys.readouterr().out


def test_cli_refuses_dataset_output_before_evaluation(dataset, monkeypatch, capsys):
    original = dataset.read_bytes()
    monkeypatch.setattr(
        sys, "argv", ["evaluation", "--dataset", str(dataset), "--out", str(dataset)]
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert dataset.read_bytes() == original
    assert "PRIVATE_JD" not in capsys.readouterr().err


def test_cli_incompatible_baseline_preserves_output(dataset, report, tmp_path, monkeypatch, capsys):
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(dict(report, mode="live")), encoding="utf-8")
    output = tmp_path / "report.json"
    output.write_text("previous report", encoding="utf-8")

    def forbidden_provider(*args, **kwargs):
        pytest.fail("incompatible baseline must be rejected before constructing a provider")

    monkeypatch.setattr(cli, "build_llm_client", forbidden_provider)
    monkeypatch.setattr(cli, "DemoLLM", forbidden_provider)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluation",
            "--dataset",
            str(dataset),
            "--out",
            str(output),
            "--baseline",
            str(baseline),
        ],
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert output.read_text(encoding="utf-8") == "previous report"
    assert "PRIVATE_JD" not in capsys.readouterr().err
