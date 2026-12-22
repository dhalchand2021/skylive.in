"""MiniMax M Plan / Token Plan subscription key (OpenAI-compatible).

Subscription keys are separate from pay-as-you-go API keys and use
https://api.minimax.cn/v1 for mainland China accounts. All tiers include
MiniMax-M3.1-Flash, which reads images and requires adaptive thinking."""

from __future__ import annotations

from .minimax import MiniMaxProvider

BASE_URL = "https://api.minimax.cn/v1"
KEY_ENV = "MINIMAX_PLAN_API_KEY"


class MiniMaxPlanProvider(MiniMaxProvider):
    vendor = "minimax-plan"
    key_env = KEY_ENV


def create(model: str, config) -> MiniMaxPlanProvider:
    return MiniMaxPlanProvider(model, config.api_key("minimax-plan"), config.base_url("minimax-plan") or BASE_URL)
