import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session, select

from dataops_control_plane.api.schemas import (
    RCAIncidentType,
    RCARecommendedAction,
    RecoveryActionType,
)
from dataops_control_plane.domain.models import (
    Incident,
    PipelineRun,
    RCAReport,
    RecoveryAttempt,
    RecoveryPlan,
)
from dataops_control_plane.services.recovery_audit import record_recovery_event

POLICY_VERSION = "recovery-v2"
MINIMUM_CONFIDENCE = 0.80

# Tier 1 and 2: reversible actions the platform may run without a person, but only for the
# incident types where they are the documented remedy (docs/07 fault table).
#   RETRY      - transient source failure (F03); bounded per commit.
#   QUARANTINE - bad input data (F01, F02, F05): keeps the batch out of trusted output.
# Tier 3: everything else that mutates (ROLLBACK_IMAGE, CREATE_PR) needs approval.
AUTOMATIC_ACTIONS: dict[RecoveryActionType, frozenset[RCAIncidentType]] = {
    RecoveryActionType.RETRY: frozenset({RCAIncidentType.SOURCE_TIMEOUT}),
    RecoveryActionType.QUARANTINE: frozenset(
        {
            RCAIncidentType.SCHEMA_DRIFT,
            RCAIncidentType.MISSING_VALUES,
            RCAIncidentType.DATA_QUALITY_VALIDITY,
            RCAIncidentType.VOLUME_ANOMALY,
        }
    ),
}


@dataclass(frozen=True)
class AutomationPolicy:
    automatic_recovery: bool = False
    retry_limit: int = 2


def automation_policy(settings: object) -> AutomationPolicy:
    return AutomationPolicy(
        automatic_recovery=bool(getattr(settings, "automatic_recovery_enabled", False)),
        retry_limit=int(getattr(settings, "automatic_retry_limit", 2)),
    )


class RecoveryPlanUnavailable(ValueError):
    pass


class RecoveryPlanAlreadyDecided(ValueError):
    pass


@dataclass(frozen=True)
class RecoveryPlanResult:
    plan: RecoveryPlan
    duplicate: bool


def create_recovery_plan(
    session: Session,
    incident: Incident,
    policy: AutomationPolicy | None = None,
) -> RecoveryPlanResult:
    policy = policy or AutomationPolicy()
    report = session.exec(
        select(RCAReport)
        .where(RCAReport.incident_id == incident.id)
        .order_by(RCAReport.created_at.desc())
    ).first()
    if report is None:
        raise RecoveryPlanUnavailable("A validated RCA report is required")

    existing = session.exec(
        select(RecoveryPlan).where(
            RecoveryPlan.rca_report_id == report.id,
            RecoveryPlan.policy_version == POLICY_VERSION,
        )
    ).one_or_none()
    if existing is not None:
        return RecoveryPlanResult(plan=existing, duplicate=True)

    recommendation = RCARecommendedAction.model_validate(report.recommended_action)
    risk_level = _risk_level(recommendation.type)
    policy_decision, approval_status, reasons = _evaluate(report, recommendation)
    if policy_decision == "REQUIRE_APPROVAL":
        policy_decision, approval_status, reasons = _automatic_tier(
            session,
            incident,
            report,
            recommendation,
            policy,
            (policy_decision, approval_status, reasons),
        )
    plan = RecoveryPlan(
        incident_id=incident.id,
        rca_report_id=report.id,
        action_type=recommendation.type.value,
        parameters=dict(recommendation.parameters),
        risk_level=risk_level,
        policy_decision=policy_decision,
        approval_status=approval_status,
        decision_reasons=reasons,
        policy_version=POLICY_VERSION,
        created_at=datetime.now(UTC),
    )
    session.add(plan)
    session.flush()
    record_recovery_event(
        session,
        incident_id=incident.id,
        plan_id=plan.id,
        event_type="PLAN_CREATED",
        actor="policy-engine",
        details={
            "policy_version": POLICY_VERSION,
            "policy_decision": policy_decision,
            "action_type": recommendation.type.value,
        },
    )
    session.commit()
    session.refresh(plan)
    return RecoveryPlanResult(plan=plan, duplicate=False)


def approve_recovery_plan(session: Session, plan: RecoveryPlan, *, actor: str) -> RecoveryPlan:
    _require_pending(plan)
    if plan.policy_decision != "REQUIRE_APPROVAL":
        raise RecoveryPlanUnavailable("Recovery plan is not eligible for approval")
    plan.approval_status = "APPROVED"
    plan.approved_by = actor
    plan.decided_at = datetime.now(UTC)
    session.add(plan)
    record_recovery_event(
        session,
        incident_id=plan.incident_id,
        plan_id=plan.id,
        event_type="PLAN_APPROVED",
        actor=actor,
    )
    session.commit()
    session.refresh(plan)
    return plan


def reject_recovery_plan(
    session: Session,
    plan: RecoveryPlan,
    *,
    actor: str,
    reason: str,
) -> RecoveryPlan:
    _require_pending(plan)
    plan.approval_status = "REJECTED"
    plan.approved_by = actor
    plan.decided_at = datetime.now(UTC)
    session.add(plan)
    record_recovery_event(
        session,
        incident_id=plan.incident_id,
        plan_id=plan.id,
        event_type="PLAN_REJECTED",
        actor=actor,
        details={"reason": reason},
    )
    session.commit()
    session.refresh(plan)
    return plan


def _require_pending(plan: RecoveryPlan) -> None:
    if plan.approval_status != "PENDING":
        raise RecoveryPlanAlreadyDecided("Recovery plan has already been decided")


def _evaluate(
    report: RCAReport,
    recommendation: RCARecommendedAction,
) -> tuple[str, str, list[str]]:
    reasons: list[str] = []
    if report.analysis_status != "VALIDATED":
        reasons.append("RCA report is not validated")
    if report.confidence < MINIMUM_CONFIDENCE:
        reasons.append(f"RCA confidence {report.confidence:.2f} is below {MINIMUM_CONFIDENCE:.2f}")
    if report.missing_information:
        reasons.append("RCA report still has missing information")
    if recommendation.type in {RecoveryActionType.ESCALATE, RecoveryActionType.NO_ACTION}:
        reasons.append("Recommendation is not an executable recovery action")
    if (
        recommendation.type == RecoveryActionType.ROLLBACK_IMAGE
        and not _has_immutable_rollback_parameters(recommendation.parameters)
        and not _is_bounded_rollout_undo(recommendation.parameters)
    ):
        reasons.append(
            "Rollback requires immutable web/api image tags and a full commit revision, "
            "or a rollout undo of named deployments"
        )
    if reasons:
        return "DENIED", "NOT_REQUIRED", reasons

    return (
        "REQUIRE_APPROVAL",
        "PENDING",
        ["Mutating recovery actions require explicit human approval"],
    )


def _automatic_tier(
    session: Session,
    incident: Incident,
    report: RCAReport,
    recommendation: RCARecommendedAction,
    policy: AutomationPolicy,
    manual: tuple[str, str, list[str]],
) -> tuple[str, str, list[str]]:
    if not policy.automatic_recovery:
        return manual
    allowed_types = AUTOMATIC_ACTIONS.get(recommendation.type)
    if allowed_types is None or report.incident_type not in allowed_types:
        return manual
    if recommendation.type == RecoveryActionType.RETRY:
        used = _automatic_retries_for_commit(session, incident)
        if used >= policy.retry_limit:
            return (
                "REQUIRE_APPROVAL",
                "PENDING",
                [f"Automatic retry limit ({policy.retry_limit}) reached for this commit"],
            )
        return (
            "AUTO_APPROVED",
            "NOT_REQUIRED",
            [
                f"Low-risk RETRY for {report.incident_type} runs automatically "
                f"({used + 1} of {policy.retry_limit} for this commit)"
            ],
        )
    return (
        "AUTO_APPROVED",
        "NOT_REQUIRED",
        [
            f"QUARANTINE for {report.incident_type} runs automatically: it only keeps "
            "the failing batch out of trusted output and can be released"
        ],
    )


def _automatic_retries_for_commit(session: Session, incident: Incident) -> int:
    run = session.get(PipelineRun, incident.pipeline_run_id)
    if run is None:
        return 0
    statement = (
        select(RecoveryAttempt.id)
        .join(RecoveryPlan, RecoveryPlan.id == RecoveryAttempt.plan_id)
        .join(Incident, Incident.id == RecoveryAttempt.incident_id)
        .join(PipelineRun, PipelineRun.id == Incident.pipeline_run_id)
        .where(
            RecoveryAttempt.action_type == RecoveryActionType.RETRY.value,
            RecoveryPlan.policy_decision == "AUTO_APPROVED",
            PipelineRun.commit_sha == run.commit_sha,
            PipelineRun.provider == run.provider,
            PipelineRun.project_ref == run.project_ref,
        )
    )
    return len(session.exec(statement).all())


def _risk_level(action_type: RecoveryActionType) -> str:
    return {
        RecoveryActionType.RETRY: "LOW",
        RecoveryActionType.QUARANTINE: "MEDIUM",
        RecoveryActionType.ROLLBACK_IMAGE: "HIGH",
        RecoveryActionType.CREATE_PR: "MEDIUM",
        RecoveryActionType.ESCALATE: "LOW",
        RecoveryActionType.NO_ACTION: "LOW",
    }[action_type]


ROLLOUT_UNDO_DEPLOYMENTS = frozenset({"frontend", "backend"})


def _is_bounded_rollout_undo(parameters: dict[str, object]) -> bool:
    """Kubernetes rollback to the previous ReplicaSet of known deployments only."""
    deployments = parameters.get("deployments")
    return (
        parameters.get("strategy") == "rollout_undo"
        and isinstance(deployments, list)
        and 0 < len(deployments) <= len(ROLLOUT_UNDO_DEPLOYMENTS)
        and all(isinstance(item, str) and item in ROLLOUT_UNDO_DEPLOYMENTS for item in deployments)
    )


def _has_immutable_rollback_parameters(parameters: dict[str, object]) -> bool:
    image_pattern = re.compile(r"^.+:sha-[0-9a-f]{40}$")
    revision_pattern = re.compile(r"^[0-9a-f]{40}$")
    web_image = parameters.get("target_web_image")
    api_image = parameters.get("target_api_image")
    revision = parameters.get("revision")
    return (
        isinstance(web_image, str)
        and image_pattern.fullmatch(web_image) is not None
        and isinstance(api_image, str)
        and image_pattern.fullmatch(api_image) is not None
        and isinstance(revision, str)
        and revision_pattern.fullmatch(revision) is not None
    )
