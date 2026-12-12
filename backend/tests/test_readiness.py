import json
import os
import subprocess
import sys

import httpx
import pytest

from app.config import Settings, get_settings
from app.evaluation.__main__ import Case, compare, evaluate, load_cases
from app.llm.demo_provider import DemoLLM
from app.llm.factory import build_llm_client
from app.main import app
from app.tracing import tracer


def test_metric_counts_missing_and_invented_skills():
    assert compare(["Java", "Redis"], ["java", "Docker"]) == {
        "tp": 1,
        "fp": 1,
        "fn": 1,
        "missing": ["redis"],
        "unexpected": ["docker"],
        "exact": False,
    }


def test_dataset_rejects_duplicate_ids(tmp_path):
    path = tmp_path / "cases.jsonl"
    row = json.dumps({"id": "same", "text": "Java backend developer", "skills": ["Java"]})
    path.write_text(row + "\n" + row, encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_cases(path)


def test_evaluation_validation_never_echoes_input(tmp_path):
    marker = "PRIVATE_JD_MARKER_73012"
    path = tmp_path / "cases.jsonl"
    path.write_text(
        json.dumps({"id": "invalid", "text": marker * 1000, "skills": [], marker: marker}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as error:
        load_cases(path)
    assert marker not in str(error.value)
    assert "dataset line 1" in str(error.value)
    assert "text: string_too_long" in str(error.value)
    command = subprocess.run(
        [sys.executable, "-m", "app.evaluation", "--dataset", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert command.returncode == 1
    assert marker not in command.stderr
    environment = dict(os.environ, DEMO_MODE=marker)
    command = subprocess.run(
        [sys.executable, "-m", "app.evaluation"],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert command.returncode == 1
    assert marker not in command.stderr
    assert "bool_parsing" in command.stderr


async def test_evaluation_failure_is_not_a_success():
    class Broken:
        async def chat(self, *args, **kwargs):
            raise RuntimeError("provider unavailable")

    report = await evaluate(
        Broken(), [Case(id="failure", text="Java backend engineer", skills=["Java"])]
    )
    assert report["errors"] == 1
    assert report["exact_matches"] == 0
    assert report["micro_f1"] == 0


async def test_offline_demo_real_lifespan_and_api(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("LLM_VENDOR", "demo")
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///" + (tmp_path / "demo.db").as_posix())
    get_settings.cache_clear()
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (await client.get("/api/runtime")).json()["demo"] is True
                jd = await client.post(
                    "/api/jd/parse",
                    json={"jd_text": "测试开发岗位要求掌握 Python 和 SQL，能够编写自动化测试。"},
                )
                assert jd.status_code == 200
                session = await client.post(
                    "/api/interview/start", json={"jd": jd.json(), "user_id": "demo"}
                )
                assert session.status_code == 200
                body = session.json()
                assert "离线演示" in body["turns"][0]["question"]
                reply = await client.post(
                    f"/api/interview/{body['session_id']}/answer",
                    json={"answer": "用单元测试覆盖边界。"},
                )
                assert reply.status_code == 200
                assert reply.json()["turns"][0]["evaluation"]["next_action"] == "switch_topic"
                await tracer.exporter.flush()
                assert (await client.get("/api/traces")).json()["total"] >= 3
    finally:
        get_settings.cache_clear()


def test_demo_requires_explicit_switch():
    assert isinstance(build_llm_client(Settings(demo_mode=True, llm_vendor="demo")), DemoLLM)
    with pytest.raises(Exception, match="未知"):
        build_llm_client(Settings(demo_mode=False, llm_vendor="demo"))
