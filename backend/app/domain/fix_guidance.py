"""Structure of ``Finding.fix_guidance`` (master plan, section 8.3).

Every control must produce at least a summary, a reason, a CLI command, a
downtime risk and whether the fix can be undone, in English and in French.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import DowntimeRisk

_NonEmpty = Field(min_length=1)


class IacSnippets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    terraform: str | None = None
    cloudformation: str | None = None
    bicep: str | None = None
    pulumi: str | None = None


class FixGuidance(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary_en: str = _NonEmpty
    summary_fr: str = _NonEmpty
    why_en: str = _NonEmpty
    why_fr: str = _NonEmpty
    # Pre-filled with the real identifier and region of the resource.
    cli: str = _NonEmpty
    iac: IacSnippets = Field(default_factory=IacSnippets)
    downtime_risk: DowntimeRisk
    reversible: bool
    prerequisites: list[str] = Field(default_factory=list)
    docs_url: str | None = None

    @model_validator(mode="after")
    def _irreversible_needs_a_safety_step(self) -> "FixGuidance":
        # An irreversible action always shows what to do first (backup, snapshot,
        # or an explicit statement that nothing needs saving).
        if not self.reversible and not self.prerequisites:
            raise ValueError("An irreversible fix must list at least one prerequisite")
        return self
