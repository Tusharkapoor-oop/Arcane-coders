"""Build grading adapters from a profile id."""
from __future__ import annotations

from amte.config import Settings
from amte.grading.base import GraderError, GradingAdapter
from amte.grading.deterministic import PROFILES, DeterministicGrader
from amte.grading.llm import LLMGrader


def make_grader(profile_id: str, settings: Settings) -> GradingAdapter:
    if profile_id in PROFILES:
        mode = (settings.sandbox_mode or "local").strip().lower()
        if mode == "docker":
            from amte.grading.sandbox_docker import docker_available

            if not docker_available():
                raise GraderError(
                    "docker sandbox requested (AMTE_SANDBOX_MODE=docker) but 'docker' was not found on PATH"
                )
        return DeterministicGrader(
            PROFILES[profile_id],
            code_timeout=settings.code_timeout_seconds,
            sandbox_mode=mode,
            sandbox_image=settings.sandbox_image,
        )
    if profile_id == "llm":
        if not settings.llm_configured:
            raise GraderError(
                "LLM grader is not configured. Set AMTE_LLM_BASE_URL, AMTE_LLM_API_KEY and AMTE_LLM_MODEL."
            )
        return LLMGrader(
            base_url=settings.llm_base_url or "",
            api_key=settings.llm_api_key or "",
            model=settings.llm_model or "",
            timeout=settings.llm_timeout,
            max_retries=settings.llm_max_retries,
            max_tokens=settings.llm_max_tokens,
            redact=settings.llm_redact_pii,
            allow_insecure=settings.llm_allow_insecure,
        )
    raise GraderError(f"unknown grader profile '{profile_id}'")
