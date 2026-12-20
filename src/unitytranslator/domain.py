"""Domain records independent of reader and provider libraries."""

from dataclasses import asdict, dataclass
from typing import Any, Literal

from unitytranslator import record_loaded_source
from unitytranslator.diagnostics import Diagnostic

record_loaded_source(__name__, __file__)


class OperationCancelled(Diagnostic):
    """A cooperative local operation stopped before publishing its result."""


@dataclass(frozen=True)
class TextUnitDraft:
    unit_id: str
    original_key: str
    source_file: str
    source_object: int
    source_language: str
    source_text: str
    source_hash: str
    category: str = "unknown"
    context: str = ""


# Bundled translation prompts a job profile may name; stored profiles keep their version.
# translate-v2 adds marker kinds, the literal percent rule and a Turkish suffix rule.
PROMPT_VERSIONS = ("translate-v1", "translate-v2")
CURRENT_PROMPT_VERSION = "translate-v2"


@dataclass(frozen=True)
class GenerationProfile:
    provider: Literal["lm-studio", "llama-cpp"]
    address: str
    model: str
    context_tokens: int
    output_tokens: int = 2048
    temperature: float = 0.2
    structured_output: bool = True
    glossary_version: str | None = None
    style_version: str | None = None
    # New profiles use the current prompt. Every stored profile records its version, so
    # older jobs and reviewed pilots keep translate-v1 and a new pilot is needed for v2.
    prompt_version: str = CURRENT_PROMPT_VERSION
    # default: server behaviour; none: thinking off; adaptive: per-record thinking budget.
    reasoning_effort: Literal["default", "none", "adaptive"] = "default"
    dialogue_context: Literal["none", "source-window-v1"] = "none"

    def to_dict(self) -> dict[str, Any]:
        """Keep the legacy default profile encoding byte-compatible."""
        value = asdict(self)
        if self.reasoning_effort == "default":
            value.pop("reasoning_effort")
        if self.dialogue_context == "none":
            value.pop("dialogue_context")
        return value


# The Model page's initial settings, used where no job profile is saved yet.
DEFAULT_PROVIDER: Literal["lm-studio", "llama-cpp"] = "lm-studio"
DEFAULT_ADDRESS = "http://127.0.0.1:1234"
DEFAULT_CONTEXT_TOKENS = 8192


def default_profile() -> GenerationProfile:
    """The profile a new job gets from the Model page's initial settings."""
    return GenerationProfile(
        provider=DEFAULT_PROVIDER, address=DEFAULT_ADDRESS, model="",
        context_tokens=DEFAULT_CONTEXT_TOKENS,
    )
