"""Which model answers. One function, any provider.

    MODEL=fake                          offline stand-in, no key
    MODEL=anthropic:<model>             ANTHROPIC_API_KEY
    MODEL=openai:<model>                OPENAI_API_KEY
    MODEL=openrouter:<provider>/<model> OPENROUTER_API_KEY (one key, many models)
    MODEL=groq:<model>                  GROQ_API_KEY (generous free tier, fast)
    MODEL=bedrock_converse:<model id>   AWS credentials (IAM role), no key
                                        needs: uv sync --extra aws

Design: the Strategy pattern. Nothing else in the code names a provider, so
switching models is a configuration change, not a code change.
"""
from __future__ import annotations

import importlib.util

from langchain.chat_models import init_chat_model

from .config import settings
from .fake_model import FakeModel

# provider -> the env var holding its key. None: no key, the provider signs
# requests with AWS credentials (the ECS task role, or your AWS profile).
PROVIDERS: dict[str, str | None] = {
    "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY", "groq": "GROQ_API_KEY",
    "bedrock_converse": None}

# providers whose integration lives in an optional extra, not the base install
EXTRAS = {"bedrock_converse": ("langchain_aws", "aws")}


def get_model(name: str | None = None):
    """Build the chat model named by MODEL (or `name`)."""
    name = name or settings().model
    if name == "fake":
        return FakeModel()
    provider = name.split(":", 1)[0]
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown provider in MODEL={name!r}. "
                         f"Use one of: fake, {', '.join(PROVIDERS)}.")
    _require_extra(provider)
    # Free tiers limit tokens per minute: retrying with backoff (the SDKs
    # honour Retry-After) rides out a burst instead of failing the chat.
    return init_chat_model(name, temperature=0, max_retries=5)


def _require_extra(provider: str) -> None:
    """Fail with the install command, not a deep ImportError, when the
    provider's package is an optional extra that isn't installed."""
    if provider not in EXTRAS:
        return
    module, extra = EXTRAS[provider]
    if not _installed(module):
        raise ImportError(f"MODEL uses {provider!r}, which needs the {extra!r} "
                          f"extra:  uv sync --extra {extra}")


def _installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def describe(model) -> str:
    """A short label for the UI."""
    if isinstance(model, FakeModel):
        return "FakeModel (offline, no key)"
    return str(getattr(model, "model", getattr(model, "model_name", model)))
