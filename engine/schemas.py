"""Flat Pydantic v2 contracts (nesting <= 3) for EssayMind v1.0 Hybrid DAG."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from engine.patch_guard import validate_patch_op, validate_patch_path


# ---------------------------------------------------------------------------
# Stage 0: Physical sentence indexing
# ---------------------------------------------------------------------------

class SentenceEntry(BaseModel):
    sentence_id: str
    paragraph_index: int
    sentence_index: int
    text: str


class SentenceMap(BaseModel):
    prompt_sentences: list[SentenceEntry]
    essay_paragraphs: list[list[SentenceEntry]] = Field(default_factory=list)
    by_id: dict[str, str] = Field(default_factory=dict)

    @property
    def has_essay(self) -> bool:
        return len(self.essay_paragraphs) > 0


# ---------------------------------------------------------------------------
# M1 (Stage 1a): Fast non-thinking unlock (3-color locks + hidden preconditions)
# ---------------------------------------------------------------------------

class PromptLockItem(BaseModel):
    phrase: str
    group: Literal["time", "actor", "result"]
    groupLabel: str
    unlock: str


class HiddenPreconditionItem(BaseModel):
    surfacePhrase: str
    impliedPremise: str
    coreConflict: str


class SwitchItem(BaseModel):
    keyword: str
    explain: str


class DeepDimOption(BaseModel):
    key: str
    text: str
    isDeep: bool
    feedback: str


class DeepDimItem(BaseModel):
    dim: str
    question: str
    options: list[DeepDimOption] = Field(min_length=2)
    reveal: str


class Stage1aLocksOutput(BaseModel):
    promptLocks: list[PromptLockItem] = Field(min_length=1)
    hiddenPreconditions: list[HiddenPreconditionItem] = Field(min_length=1)
    thinkQuestions: list[str] = Field(min_length=2)
    switches: list[SwitchItem] = Field(min_length=1)
    deepDimFirst: DeepDimItem


# ---------------------------------------------------------------------------
# M2 (Stage 1b): Global blueprint (strong reasoning, inherits Stage 1a locks)
# ---------------------------------------------------------------------------

class LockedLockRefinement(BaseModel):
    phrase: str
    refinement_note: str


class KeyTermItem(BaseModel):
    term: str
    literal: str
    essence: str
    example: str
    notThis: str
    leadsTo: str


class ConceptRelation(BaseModel):
    type: str
    explain: str


class AngleItem(BaseModel):
    level: str
    text: str
    verdict: str
    evidence: str = ""
    isAuthorLevel: bool = False


class BlueprintStageItem(BaseModel):
    stage: str
    element: str
    detail: str


class ConceptAnalysis(BaseModel):
    keyTerms: list[KeyTermItem] = Field(min_length=2)
    relation: ConceptRelation
    coreIssue: str
    angles: list[AngleItem] = Field(min_length=3)
    authorThesis: str
    blueprint: list[BlueprintStageItem] = Field(min_length=2)


class GlobalBlueprintOutput(BaseModel):
    categoryId: Literal["cat_01", "cat_02", "cat_03", "cat_04", "cat_05"]
    title: str
    exam: str
    badge: str
    isTeacherDemo: bool = False
    sourceDomain: Literal["科技", "教育", "艺术", "历史", "生态", "体育", "公共治理"]
    lockedLockRefinements: list[LockedLockRefinement] = Field(min_length=1)
    realQuestion: str
    conceptAnalysis: ConceptAnalysis
    extraDeepDims: list[DeepDimItem] = Field(min_length=2)
    selectedConceptIds: list[str] = Field(min_length=2, max_length=2)
    paragraphRoles: list[str] = Field(min_length=2)
    transferSkeleton: str


# ---------------------------------------------------------------------------
# Stage 1 Unified Strong-Reasoning Truth (First-Principles Prompt Deconstruction)
# ---------------------------------------------------------------------------

PromptArchetype = Literal[
    "binary_choice_superlative",
    "phenomenon_psychology_cause",
    "analogical_mechanism",
    "cross_domain_dual_positive",
    "dynamic_term_growth",
]


class SurfaceTriggerLock(BaseModel):
    surface_span: str
    lock_role: Literal["time_space", "actor_relation", "stance_constraint", "mechanism_part"]
    rejected_naive_reading: str = Field(min_length=10)
    unpacked_premise: str = Field(min_length=14)


class ConceptTensionPair(BaseModel):
    everyday_term: str
    axis_primary: str
    axis_secondary: str
    language_boundary_not_this: str = Field(min_length=10)


class TrapPrediction(BaseModel):
    band_range: Literal["off_topic_40_45", "swap_concept_46_50", "even_split_50_54", "shallow_positive_55_56"]
    trap_pattern: str = Field(min_length=10)
    why_capped: str = Field(min_length=10)


class BreakthroughAllocation(BaseModel):
    primary_stance_or_focus: str = Field(min_length=10)
    weight_rule: str
    non_negotiable_boundary: str = Field(min_length=10)
    chosen_single_entity: str = ""
    expected_vs_actual_delta: str = ""


class AtomicPromptDeconstruction(BaseModel):
    archetype: PromptArchetype
    implicit_context_premise: str = Field(min_length=20)
    surface_locks: list[SurfaceTriggerLock] = Field(min_length=2, max_length=6)
    concept_tensions: list[ConceptTensionPair] = Field(min_length=2, max_length=4)
    predicted_traps: list[TrapPrediction] = Field(min_length=2, max_length=4)
    breakthrough: BreakthroughAllocation


class Stage1UnifiedTruthOutput(BaseModel):
    """Unified Stage-1 strong-reasoning output locked via SHA-256 before Wave-2 fan-out."""

    categoryId: Literal["cat_01", "cat_02", "cat_03", "cat_04", "cat_05"]
    title: str
    exam: str
    badge: str
    isTeacherDemo: bool = False
    sourceDomain: Literal["科技", "教育", "艺术", "历史", "生态", "体育", "公共治理"]
    atomicDeconstruction: AtomicPromptDeconstruction
    promptLocks: list[PromptLockItem] = Field(min_length=2, max_length=4)
    hiddenPreconditions: list[HiddenPreconditionItem] = Field(min_length=2)
    thinkQuestions: list[str] = Field(min_length=2)
    switches: list[SwitchItem] = Field(min_length=1)
    realQuestion: str
    conceptAnalysis: ConceptAnalysis
    deepDims: list[DeepDimItem] = Field(min_length=3)
    selectedConceptIds: list[str] = Field(min_length=2, max_length=2)
    paragraphRoles: list[str] = Field(min_length=2)
    transferSkeleton: str


# ---------------------------------------------------------------------------
# M3 (Stage 2): Paragraph dissection vs Bare prompt coach (discriminated union)
# ---------------------------------------------------------------------------

class OptionItem(BaseModel):
    key: str
    text: str
    isAuthorChoice: bool = False


class GlossaryItem(BaseModel):
    term: str
    brief: str
    collectable: bool
    cardId: str = ""
    readOnlyTip: str = ""


class MicroStepSpec(BaseModel):
    label: str
    sentence_id: str
    quoteSpan: str
    removed_mechanism: str
    causal_before_after: str
    concrete_evidence_span: str
    promptBridge: str
    whyNext: str
    ifSkipped: str
    badExample: str = ""
    whyWorse: str = ""
    isCoreReasoning: bool = False


class AblationSpec(BaseModel):
    toggleLabel: str
    degradedLabel: str
    strippedText: str
    diagnosis: str


class BoneSpec(BaseModel):
    index: int
    knife: str
    text: str


class ForkDissectionSpec(BaseModel):
    id: str
    title: str
    leadIn: str = ""
    question: str
    options: list[OptionItem] = Field(min_length=2)
    sentence_ids: list[str] = Field(min_length=1)
    glossary: list[GlossaryItem] = Field(default_factory=list)
    analysis: str
    microSteps: list[MicroStepSpec] = Field(min_length=2)
    ablation: AblationSpec
    bone: BoneSpec | None = None


class ParagraphDissectionFull(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["full_reverse_verified"]
    forks: list[ForkDissectionSpec] = Field(min_length=3)
    backfilled_paragraphs: list[list[dict[str, str]]] = Field(default_factory=list)


class BareSliceMicroStep(BaseModel):
    label: str
    quoteSpan: str
    removed_mechanism: str
    causal_before_after: str
    promptBridge: str
    whyNext: str
    ifSkipped: str
    isCoreReasoning: bool = False


class MechanismSlice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    title: str
    sliceText: str = Field(min_length=120, max_length=240)
    microSteps: list[BareSliceMicroStep] = Field(min_length=2)
    ablation: AblationSpec


class ParagraphDissectionBare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["bare_prompt_coach"]
    notice: str
    mechanismSlices: list[MechanismSlice] = Field(min_length=2, max_length=2)


ParagraphDissectionUnion = Annotated[
    Union[ParagraphDissectionFull, ParagraphDissectionBare],
    Field(discriminator="mode"),
]


# ---------------------------------------------------------------------------
# M4 (Stage 2): Prerequisite-backtracking concept cards & verb notebook
# ---------------------------------------------------------------------------

class PrerequisiteLadder(BaseModel):
    l0_lifeAnchor: str
    l1_gears: list[str] = Field(min_length=3, max_length=3)
    l2_examUsage: str


class LabelVsLogic(BaseModel):
    badLabel: str
    goodLogic: str


class CrossPromptItem(BaseModel):
    topic: str
    how: str


class ConceptCardSpec(BaseModel):
    id: str
    term: str
    matchKeywords: list[str] = Field(default_factory=list)
    plain: str
    usageSentence: str
    scenarios: str
    pitfall: str
    lifePain: str
    mechanism: str
    whenNotToUse: str
    prerequisiteLadder: PrerequisiteLadder
    labelVsLogic: LabelVsLogic
    crossPrompts: list[CrossPromptItem] = Field(min_length=2)


class VerbCardSpec(BaseModel):
    id: str
    term: str
    matchKeywords: list[str] = Field(default_factory=list)
    plain: str
    before: str
    after: str
    example: str


class ExtendedTermSpec(BaseModel):
    id: str
    term: str
    matchKeywords: list[str] = Field(default_factory=list)
    plain: str
    usageSentence: str
    scenarios: str


class ConceptLadderOutput(BaseModel):
    intro: str
    readOnlyReminder: str
    concepts: list[ConceptCardSpec] = Field(min_length=2, max_length=2)
    verbs: list[VerbCardSpec] = Field(min_length=3, max_length=3)
    extendedTerms: list[ExtendedTermSpec] = Field(min_length=1)


# ---------------------------------------------------------------------------
# M5 (Stage 2): Step 3 summary, Step 4 3-tier practice, Step 5 flaws, Pillars
# ---------------------------------------------------------------------------

class ScoreNavItem(BaseModel):
    band: str
    focus: str
    reason: str


class PreWriteLock(BaseModel):
    step: str
    group: Literal["time", "actor", "result"]
    signalWords: list[str] = Field(min_length=1)
    deduce: str


class PreWriteMap(BaseModel):
    title: str
    subtitle: str
    locks: list[PreWriteLock] = Field(min_length=2)
    keyHighlights: list[str] = Field(min_length=4)


class XrayRow(BaseModel):
    para: str
    summary: str
    bone: str


class TransferItem(BaseModel):
    topic: str
    apply: str


class TransferChain(BaseModel):
    title: str
    limitNote: str
    formula: str
    transfers: list[TransferItem] = Field(min_length=2)


class Step3Spec(BaseModel):
    preWriteMap: PreWriteMap
    xrayTitle: str
    xrayRows: list[XrayRow] = Field(min_length=3)
    compareTitle: str
    compareHeaders: list[str] = Field(min_length=3)
    compareRows: list[list[str]] = Field(min_length=2)
    transferChain: TransferChain


class PathAItem(BaseModel):
    label: str
    bone: str
    template: str


class StuckHelpItem(BaseModel):
    issue: str
    hint: str


class Step4Spec(BaseModel):
    practicePrompt: str
    suggestedTerms: list[str] = Field(min_length=2)
    pathA: list[PathAItem] = Field(min_length=3)
    pathBPrompt: str
    stuckHelp: list[StuckHelpItem] = Field(min_length=3)
    halfStepContext: str
    halfStepLeft: str
    halfStepRight: str
    halfStepQuestion: str
    halfStepAnswer: str


class FlawItem(BaseModel):
    tag: str
    title: str
    detail: str


class Step5Spec(BaseModel):
    title: str
    intro: str
    flaws: list[FlawItem] = Field(min_length=1)


class PillarSpec(BaseModel):
    id: str
    name: str
    principle: str
    pages: list[str]
    primaryOn: list[str]
    concepts: list[str]
    how: str
    where: str
    jumpTo: str


class SourceMetaItem(BaseModel):
    label: str
    detail: str


class SummaryPracticeFlawOutput(BaseModel):
    knives: list[str] = Field(min_length=3, max_length=3)
    introNote: str
    scoreNav: list[ScoreNavItem] = Field(min_length=3)
    step3: Step3Spec
    step4: Step4Spec
    step5: Step5Spec
    pillars: list[PillarSpec] = Field(min_length=6, max_length=6)
    sourceMeta: list[SourceMetaItem] = Field(min_length=1)


# ---------------------------------------------------------------------------
# M6 (Stage 2): Transfer & diagnostic micro-questions (Webb DOK 3-4 / SOLO S4)
# ---------------------------------------------------------------------------

class WarmupOption(BaseModel):
    key: str
    text: str
    isBest: bool


class WarmupItem(BaseModel):
    kind: str
    plain: str
    hint: str
    isBoundaryCounterExample: bool = False
    options: list[WarmupOption] = Field(min_length=2)
    answer: str


class TransferGuideSpec(BaseModel):
    coreLens: str
    steps: list[str] = Field(min_length=2)
    pitfall: str
    selfChecks: list[str] = Field(min_length=2)


class TransferDiagnosticOutput(BaseModel):
    targetDay7Domain: Literal["科技", "教育", "艺术", "历史", "生态", "体育", "公共治理"]
    warmup: list[WarmupItem] = Field(min_length=2)
    day3: str
    day3Guide: TransferGuideSpec
    day7: str
    day7Guide: TransferGuideSpec
    selfCheck: list[str] = Field(min_length=3)


# ---------------------------------------------------------------------------
# Stage 3 Audit (AG-UI /modules/* patch whitelist) & Telemetry
# ---------------------------------------------------------------------------

class AuditPatchOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["replace", "add"]
    path: str
    value: object

    @field_validator("path")
    @classmethod
    def check_module_whitelist(cls, v: str) -> str:
        return validate_patch_path(v)

    @model_validator(mode="after")
    def check_full_op(self) -> "AuditPatchOp":
        issues = validate_patch_op({"op": self.op, "path": self.path, "value": self.value})
        if issues:
            raise ValueError("; ".join(issues))
        return self


class ConsistencyAuditOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["PASS", "PATCHED"]
    patches: list[AuditPatchOp] = Field(default_factory=list, max_length=24)
    notes: str = ""
    four_point_checks: dict[str, bool] = Field(default_factory=dict)


class ModuleTrace(BaseModel):
    run_id: str
    sample_id: str
    stage: str
    module_id: str
    attempt: int
    status: Literal["ready", "retry", "degraded", "failed"]
    model: str
    prefix_sha256: str
    finish_reason: str
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    latency_ms: float
    estimated_cost_cny: float
    violations: list[str] = Field(default_factory=list)


class PipelineRunReport(BaseModel):
    run_id: str
    sample_id: str
    mode: Literal["full_reverse_verified", "bare_prompt_coach"]
    category_id: str
    prefix_sha256: str
    success: bool
    finish_reason_length_count: int
    verbatim_drift_count: int
    localized_retry_count: int
    localized_retry_recovered: int
    wave2_cache_hit_rate: float
    total_prompt_tokens: int
    total_cached_tokens: int
    total_completion_tokens: int
    total_cost_cny: float
    total_latency_ms: float
    # Stage-3 deterministic 4-point consistency audit & pass^k stability fields
    stage1_truth_sha256: str = ""
    warmup_ping_ms: float = 0.0
    audit_verdict: Literal["PASS", "PATCHED", "FAILED"] = "PASS"
    audit_patch_count: int = 0
    consistency_violations: list[str] = Field(default_factory=list)
    traces: list[ModuleTrace] = Field(default_factory=list)
