"""Shared adapter behaviors for harnesses that Harbor runs as installed agents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .base import HarnessAdapter

if TYPE_CHECKING:
    from harbor.agents.base import BaseAgent


@dataclass(frozen=True, slots=True)
class SupportedModelProfile:
    """Model support metadata for adapter validation and reporting."""

    reasoning_levels: tuple[str, ...] = ()


class HarborCliAdapter(HarnessAdapter):
    """Reusable base for harnesses executed as Harbor installed agents."""

    CLI_ENV_VAR: str = ""
    DEFAULT_BINARY: str = ""
    HARBOR_HARNESS_NAME: str = ""
    SUPPORTED_MODELS: dict[str, SupportedModelProfile] = {}
    CUSTOM_MODEL_PATTERN: re.Pattern[str] | None = None
    CUSTOM_MODEL_PROFILE: SupportedModelProfile | None = None
    REQUIRED_PROVIDER: str = ""
    ADAPTER_LABEL: str = ""

    @classmethod
    def native_agent_class(cls) -> type[BaseAgent]:
        """The Raidar class that runs this harness's Harbor agent with the definition's isolation.

        It implements ``raidar.subject.agent.protocol.NativeAgent``.
        """
        raise NotImplementedError(f"{cls.__name__} declares no native agent class")

    @classmethod
    def isolation_kwargs(cls, settings: Any) -> dict[str, Any]:
        """The native agent's keyword arguments for an agent definition's ``settings``."""
        return {}

    @classmethod
    def supports_provider(cls, provider: str) -> bool:
        """Return whether ``provider`` is accepted by this adapter."""
        return not cls.REQUIRED_PROVIDER or provider == cls.REQUIRED_PROVIDER

    @classmethod
    def model_profile(cls, model_name: str) -> SupportedModelProfile | None:
        """Return the supported model profile for ``model_name``, or ``None`` if unsupported."""
        known = cls.SUPPORTED_MODELS.get(model_name)
        if known is not None:
            return known
        if (
            cls.CUSTOM_MODEL_PROFILE is not None
            and cls.CUSTOM_MODEL_PATTERN is not None
            and cls.CUSTOM_MODEL_PATTERN.fullmatch(model_name)
        ):
            return cls.CUSTOM_MODEL_PROFILE
        return None

    @classmethod
    def supported_model_summary(cls) -> str:
        if not cls.REQUIRED_PROVIDER:
            return super().supported_model_summary()
        return ", ".join(
            f"{cls.REQUIRED_PROVIDER}/{model}" for model in sorted(cls.SUPPORTED_MODELS)
        )

    def validate(self) -> None:
        self._validate_model()
        self._resolve_cli()
        self._validate_credentials()

    def _validate_model(self) -> None:
        label = self.ADAPTER_LABEL or self.config.harness.value
        provider = self.config.model.provider
        if not self.supports_provider(provider):
            raise ValueError(
                f"{label} only supports models with provider '{self.REQUIRED_PROVIDER}'. "
                f"Received '{provider}'."
            )
        model_profile = self.model_profile(self.config.model.name)
        if model_profile is None:
            supported = ", ".join(sorted(self.SUPPORTED_MODELS))
            raise ValueError(
                f"{label} only supports models: {supported}. Received '{self.config.model.name}'."
            )
        reasoning_effort = self.config.model.reasoning_effort
        if reasoning_effort is None:
            return
        allowed = model_profile.reasoning_levels
        if reasoning_effort not in allowed:
            allowed_rendered = ", ".join(allowed) if allowed else "(none)"
            raise ValueError(
                f"Model '{self.config.model.name}' only supports reasoning levels: "
                f"{allowed_rendered}. Received '{reasoning_effort}'."
            )

    def harbor_harness(self) -> str:
        return self.HARBOR_HARNESS_NAME

    def model_argument(self) -> str:
        return f"{self.config.model.provider}/{self.config.model.name}"

    def runtime_env(self) -> dict[str, str]:
        return {self.CLI_ENV_VAR: self._resolve_cli()}
