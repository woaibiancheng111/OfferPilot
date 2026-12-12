"""Deterministic synthetic provider for an explicitly selected offline demonstration."""

import re
import uuid

from app.llm.base import (
    AssistantMessage,
    LLMResponse,
    ToolCall,
    ToolResultsMessage,
    Usage,
)
from app.tracing import record_llm_usage, trace_span

SKILLS = ("Java", "Python", "MySQL", "Redis", "Docker", "Linux", "SQL", "Spring Boot")


def matching_skills(text):
    return [
        skill
        for skill in SKILLS
        if re.search(r"(?<![A-Za-z])" + re.escape(skill) + r"(?![A-Za-z])", text, re.I)
    ]


class DemoLLM:
    model = "synthetic-demo-v1"

    @trace_span(kind="llm", name="demo.chat")
    async def chat(
        self, messages, *, system=None, tools=None, tool_choice="auto", prompt_version=None
    ):
        record_llm_usage(
            model=self.model, input_tokens=0, output_tokens=0, prompt_version=prompt_version
        )
        if messages and isinstance(messages[-1], ToolResultsMessage):
            return self._response("演示数据已提交。")
        text = str(messages[-1].content) if messages else ""
        names = {tool.name for tool in tools or []} if tool_choice != "none" else set()
        if "submit_jd_analysis" in names:
            skills = matching_skills(text)
            value = {
                "role_title": "演示岗位",
                "seniority": "未知",
                "seniority_reason": "离线演示仅匹配技术关键词，不推断职级。",
                "skills_required": skills,
                "keywords": skills,
            }
            return self._submit("submit_jd_analysis", value)
        if "submit_interview_plan" in names:
            skills = matching_skills(text)
            topics = list(dict.fromkeys([*skills, "故障排查", "项目取舍", "测试设计"]))[:3]
            return self._submit(
                "submit_interview_plan",
                {
                    "topics": [
                        {
                            "topic": topic,
                            "difficulty": "基础",
                            "source": "jd",
                            "why": "离线演示的固定考察模板；正式面试使用真实模型。",
                        }
                        for topic in topics
                    ],
                    "focus_points": ["解释原理", "提供可复现的证据"],
                    "opening": "这是离线演示，问题与评分来自固定模板。",
                },
            )
        if "submit_turn_evaluation" in names:
            return self._submit(
                "submit_turn_evaluation",
                {
                    "technical_depth": 3,
                    "clarity": 3,
                    "evidence": 3,
                    "relevance": 3,
                    "summary": "合成演示固定评分，不代表候选人真实水平。",
                    "next_action": "switch_topic",
                    "follow_up_reason": "演示模式按固定顺序切换考察点。",
                },
            )
        return self._response(self._question(text))

    @trace_span(kind="llm", name="demo.stream")
    async def stream_chat(self, messages, *, system=None, prompt_version=None):
        text = str(messages[-1].content) if messages else ""
        question = self._question(text)
        record_llm_usage(
            model=self.model, input_tokens=0, output_tokens=0, prompt_version=prompt_version
        )
        for offset in range(0, len(question), 8):
            yield question[offset : offset + 8]

    def _response(self, text, calls=None):
        return LLMResponse(
            AssistantMessage(text, calls or []),
            "tool_use" if calls else "end_turn",
            Usage(),
            self.model,
        )

    def _submit(self, name, value):
        return self._response("", [ToolCall(uuid.uuid4().hex, name, value)])

    @staticmethod
    def _question(text):
        match = re.search(r"当前考察点：(.+?)（", text)
        topic = match[1] if match else "项目设计"
        return f"[离线演示] 请结合一个具体场景，说明你如何验证{topic}的行为和边界？"
