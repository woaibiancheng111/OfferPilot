import argparse
import asyncio
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.agents.jd_parser import JD_PARSER_SYSTEM, parse_jd
from app.agents.prompts import version_of
from app.config import Settings
from app.llm.demo_provider import DemoLLM
from app.llm.errors import LLMError
from app.llm.factory import build_llm_client


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    text: str = Field(min_length=10, max_length=20000)
    skills: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]]


def load_cases(path):
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("dataset exceeds 2 MB")
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeError:
        raise ValueError("dataset must use UTF-8 encoding") from None
    cases = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            cases.append(Case.model_validate(json.loads(line)))
        except ValidationError as exc:
            raise ValueError(f"dataset line {number}: {validation_summary(exc)}") from None
        except json.JSONDecodeError:
            raise ValueError(f"dataset line {number}: invalid JSON") from None
    if not cases or len({case.id for case in cases}) != len(cases):
        raise ValueError("dataset must contain unique, nonempty cases")
    return cases, hashlib.sha256(raw).hexdigest()


def validation_summary(error):
    fields = {"id", "text", "skills", *Settings.model_fields}
    details = []
    for issue in error.errors(include_input=False, include_context=False, include_url=False):
        location = ".".join(
            str(part) if isinstance(part, int) or part in fields else "unknown_field"
            for part in issue["loc"]
        )
        details.append(f"{location or 'configuration'}: {issue['type']}")
    return "; ".join(details)


def compare(expected, predicted):
    gold = {value.strip().casefold() for value in expected}
    actual = {value.strip().casefold() for value in predicted}
    return {
        "tp": len(gold & actual),
        "fp": len(actual - gold),
        "fn": len(gold - actual),
        "missing": sorted(gold - actual),
        "unexpected": sorted(actual - gold),
        "exact": gold == actual,
    }


def protect_inputs(output, inputs):
    output = output.expanduser().resolve()
    for source in inputs:
        source = source.expanduser().resolve()
        if output == source or (output.exists() and source.exists() and output.samefile(source)):
            raise ValueError("--out must not overwrite the dataset or baseline")
    return output


def load_baseline(report, baseline_path):
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeError):
        raise ValueError("baseline must contain a valid JSON report") from None
    if not isinstance(baseline, dict):
        raise ValueError("baseline must contain a JSON report object")
    for field in ("dataset_sha256", "mode"):
        if baseline.get(field) != report[field]:
            raise ValueError(f"baseline {field} does not match the current report")
    rows = baseline.get("results")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("id"), str)
        or type(row.get("exact")) is not bool
        for row in rows
    ):
        raise ValueError("baseline results must contain case IDs and boolean exact results")
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(rows) or set(by_id) != {row["id"] for row in report["results"]}:
        raise ValueError("baseline case IDs do not match the current report")
    f1, errors = baseline.get("micro_f1"), baseline.get("errors")
    if type(f1) not in (int, float) or not 0 <= f1 <= 1:
        raise ValueError("baseline micro_f1 must be between 0 and 1")
    if type(errors) is not int or errors != sum("error" in row for row in rows):
        raise ValueError("baseline errors must match its failed result count")
    return baseline


def compare_baseline(report, baseline_path, max_f1_drop):
    return regression_result(report, load_baseline(report, baseline_path), max_f1_drop)


def regression_result(report, baseline, max_f1_drop):
    by_id = {row["id"]: row for row in baseline["results"]}
    delta = report["micro_f1"] - baseline["micro_f1"]
    errors_delta = report["errors"] - baseline["errors"]
    return {
        "micro_f1_delta": delta,
        "errors_delta": errors_delta,
        "passed_to_failed_ids": sorted(
            row["id"] for row in report["results"] if by_id[row["id"]]["exact"] and not row["exact"]
        ),
        "baseline_prompt_version": baseline.get("prompt_version"),
        "max_f1_drop": max_f1_drop,
        "passed": (
            delta >= -max_f1_drop or math.isclose(delta, -max_f1_drop, rel_tol=1e-9, abs_tol=1e-12)
        )
        and errors_delta <= 0,
    }


def write_report(output, report):
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


async def evaluate(client, cases):
    results = []
    for case in cases:
        started = perf_counter()
        try:
            parsed = await parse_jd(client, case.text)
            row = {
                "id": case.id,
                **compare(case.skills, parsed.analysis.skills_required),
                "attempts": parsed.attempts,
                "input_tokens": parsed.usage.input_tokens,
                "output_tokens": parsed.usage.output_tokens,
            }
        except Exception as exc:
            row = {
                "id": case.id,
                **compare(case.skills, []),
                "exact": False,
                "error": type(exc).__name__,
            }
        row["latency_ms"] = round((perf_counter() - started) * 1000, 2)
        results.append(row)
    tp = sum(row["tp"] for row in results)
    fp = sum(row["fp"] for row in results)
    fn = sum(row["fn"] for row in results)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not fn else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if not fp else 0.0)
    return {
        "cases": len(cases),
        "errors": sum("error" in row for row in results),
        "exact_matches": sum(row["exact"] for row in results),
        "micro_precision": precision,
        "micro_recall": recall,
        "micro_f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 1.0,
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate JD required-skill extraction")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "eval" / "jd-smoke.jsonl",
    )
    parser.add_argument("--out", type=Path, default=Path("var/evaluation.json"))
    parser.add_argument("--live", action="store_true", help="call the configured paid provider")
    parser.add_argument("--min-f1", type=float, default=1.0)
    parser.add_argument(
        "--baseline", type=Path, help="compare a report from the same dataset and mode"
    )
    parser.add_argument(
        "--max-f1-drop", type=float, help="allowed F1 drop from baseline, default 0"
    )
    args = parser.parse_args()
    if not 0 <= args.min_f1 <= 1:
        parser.error("--min-f1 must be between 0 and 1")
    if args.max_f1_drop is not None and (not args.baseline or not 0 <= args.max_f1_drop <= 1):
        parser.error("--max-f1-drop requires --baseline and must be between 0 and 1")
    try:
        output = protect_inputs(
            args.out, [args.dataset, *([args.baseline] if args.baseline else [])]
        )
        cases, digest = load_cases(args.dataset)
        mode = "live" if args.live else "synthetic-regression"
        baseline = None
        if args.baseline:
            baseline = load_baseline(
                {
                    "dataset_sha256": digest,
                    "mode": mode,
                    "results": [{"id": case.id} for case in cases],
                },
                args.baseline,
            )
        settings = Settings()
        if args.live and (settings.demo_mode or settings.llm_vendor == "demo"):
            raise ValueError("--live requires a real configured provider and DEMO_MODE=false")
        client = build_llm_client(settings) if args.live else DemoLLM()
        report = asyncio.run(evaluate(client, cases))
        report.update(
            mode=mode,
            provider=settings.llm_vendor if args.live else "demo",
            model=settings.llm_model if args.live else DemoLLM.model,
            dataset_sha256=digest,
            prompt_version=version_of(JD_PARSER_SYSTEM),
            scope="Required-skill set extraction only; not interview quality or judge calibration.",
        )
        if baseline is not None:
            report["regression"] = regression_result(report, baseline, args.max_f1_drop or 0.0)
        write_report(output, report)
    except ValidationError as exc:
        parser.exit(1, f"Evaluation configuration failed: {validation_summary(exc)}\n")
    except (OSError, ValueError, LLMError) as exc:
        parser.exit(1, f"Evaluation failed: {exc}\n")
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "results"},
            ensure_ascii=False,
            indent=2,
        )
    )
    passed = (
        not report["errors"]
        and report["micro_f1"] >= args.min_f1
        and report.get("regression", {}).get("passed", True)
    )
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
