import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
    skills: list[str]


def load_cases(path):
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("dataset exceeds 2 MB")
    cases = []
    for number, line in enumerate(raw.decode("utf-8-sig").splitlines(), start=1):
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
    args = parser.parse_args()
    if not 0 <= args.min_f1 <= 1:
        parser.error("--min-f1 must be between 0 and 1")
    try:
        cases, digest = load_cases(args.dataset)
        settings = Settings()
        if args.live and (settings.demo_mode or settings.llm_vendor == "demo"):
            raise ValueError("--live requires a real configured provider and DEMO_MODE=false")
        client = build_llm_client(settings) if args.live else DemoLLM()
        report = asyncio.run(evaluate(client, cases))
        report.update(
            mode="live" if args.live else "synthetic-regression",
            provider=settings.llm_vendor if args.live else "demo",
            model=settings.llm_model if args.live else DemoLLM.model,
            dataset_sha256=digest,
            prompt_version=version_of(JD_PARSER_SYSTEM),
            scope="Required-skill set extraction only; not interview quality or judge calibration.",
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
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
    raise SystemExit(0 if not report["errors"] and report["micro_f1"] >= args.min_f1 else 1)


if __name__ == "__main__":
    main()
