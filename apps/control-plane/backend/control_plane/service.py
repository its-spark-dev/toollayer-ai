"""The Control Plane's use cases.

Everything the API can do lives here as a function that takes a session and returns domain
objects. Handlers stay thin: they translate HTTP into arguments, call one of these, and
translate the result back. Business rules never live in a route, so they can be tested
without a client and reused by the demo script and the CLI.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from control_plane.models import (
    Connector,
    ConnectorDraft,
    Deployment,
    DeploymentSnapshot,
    PublishedVersion,
    utc_now,
)
from control_plane.publication import build_connector_document
from control_plane.review import ReviewState, ReviewUpdate, apply_update, build_initial_review
from control_plane.serialization import serialize_analysis
from toollayer_contracts import (
    CONTRACT_VERSION,
    ConnectorDefinition,
    canonical_json,
    content_digest,
    parse_version,
    sign_document,
    validate_deployment_snapshot,
)
from toollayer_contracts.errors import (
    ConflictError,
    ErrorCode,
    ImmutabilityError,
    NotFoundError,
    RevisionConflictError,
    ValidationError,
)
from toollayer_contracts.signing import SigningKey
from toollayer_contracts.version import compare_precedence
from toollayer_openapi import SourceLimits, analyze_document, load_document

__all__ = [
    "SnapshotSelection",
    "create_deployment",
    "create_snapshot",
    "create_version_draft",
    "disable_version",
    "get_active_snapshot",
    "get_connector",
    "get_draft",
    "get_version",
    "list_connectors",
    "list_deployments",
    "list_versions",
    "publish_draft",
    "register_connector",
    "update_review",
]


# --------------------------------------------------------------------------------------
# Connectors and drafts
# --------------------------------------------------------------------------------------


def _flush_draft_change(session: Session) -> None:
    try:
        session.flush()
    except StaleDataError:
        session.rollback()
        raise RevisionConflictError(
            "the draft changed during the request; reload the review before continuing",
            pointer="/expected_revision",
        ) from None


def register_connector(
    session: Session,
    *,
    connector_key: str,
    display_name: str | None,
    summary: str | None,
    source_bytes: bytes,
    source_filename: str,
    proposed_version: str | None = None,
    base_url_override: str | None = None,
    auth_profile_ref: str | None = None,
    max_source_bytes: int = 2 * 1024 * 1024,
) -> ConnectorDraft:
    """Ingest an API description and produce a reviewable draft.

    Registering the same connector twice replaces its draft rather than failing. Re-uploading
    a corrected specification is the normal way to fix an analysis problem, and forcing the
    reviewer to delete the old draft first would add a step that only ever has one answer.
    Published versions are untouched by this — they are immutable and live in separate rows.

    When the caller does not name a version, the next one is derived from what is already
    published rather than fixed at ``0.1.0``. Fixing it would make the second registration of
    a connector fail against its own published history, which is exactly the moment a
    reviewer is most likely to be re-uploading a corrected specification.
    """
    loaded = load_document(
        source_bytes,
        filename=source_filename,
        limits=SourceLimits(max_bytes=max_source_bytes),
    )
    analysis = analyze_document(loaded, base_url_override=base_url_override)

    connector = session.scalar(select(Connector).where(Connector.connector_key == connector_key))
    if connector is None:
        connector = Connector(
            connector_key=connector_key,
            display_name=display_name or analysis.api_title,
            summary=summary or analysis.api_summary,
        )
        session.add(connector)
        session.flush()
    else:
        if display_name:
            connector.display_name = display_name
        if summary:
            connector.summary = summary
        connector.updated_at = utc_now()

    if proposed_version is None:
        proposed_version = _next_version(session, connector)
    else:
        parse_version(proposed_version)
        _reject_version_regression(session, connector, proposed_version)

    serialized = serialize_analysis(analysis)
    review = build_initial_review(serialized)

    if connector.draft is not None:
        session.delete(connector.draft)
        _flush_draft_change(session)

    draft = ConnectorDraft(
        connector_id=connector.id,
        revision=1,
        proposed_version=proposed_version,
        base_url=analysis.base_url,
        auth_profile_ref=auth_profile_ref,
        source_bytes=source_bytes,
        source_filename=loaded.filename,
        source_digest=loaded.digest,
        source_byte_length=loaded.byte_length,
        source_format=loaded.source_format,
        spec_version=loaded.spec_version,
        analyzer_version=analysis.analyzer_version,
        analysis=serialized,
        review=review.to_dict(),
    )
    session.add(draft)
    session.flush()
    return draft


def create_version_draft(session: Session, connector_key: str, version: str) -> ConnectorDraft:
    """Open a review using only the selected immutable contract as input."""
    row = get_version(session, connector_key, version)
    connector = row.connector
    if connector.draft is not None:
        raise ConflictError("this connector already has a review draft")

    document = row.document
    operations = []
    for index, tool in enumerate(document["tools"]):
        provenance = tool["provenance"]
        method, path = provenance["source_method"], provenance["source_path"]
        operations.append(
            {
                "key": f"{method} {path}",
                "method": method,
                "path": path,
                "pointer": f"/tools/{index}",
                "source_operation": None,
                "tool": tool,
                "diagnostics": [],
            }
        )

    runtime = document["runtime"]
    analysis = {
        "base_version": version,
        "api_title": document["display_name"],
        "api_summary": document["summary"],
        "operations": operations,
        "diagnostics": [],
        "base_url": runtime["base_url"],
        "spec_version": document["source"]["spec_version"],
        "analyzer_version": row.analyzer_version,
    }
    source = canonical_json(document).encode("utf-8")
    draft = ConnectorDraft(
        connector_id=connector.id,
        revision=1,
        proposed_version=_next_version(session, connector),
        base_url=runtime["base_url"],
        auth_profile_ref=runtime["auth_profile_ref"],
        source_bytes=source,
        source_digest=row.document_digest,
        source_byte_length=len(source),
        source_format="json",
        source_filename=f"{version}.json",
        spec_version=analysis["spec_version"],
        analyzer_version=row.analyzer_version,
        analysis=analysis,
        review=build_initial_review(analysis).to_dict(),
    )
    session.add(draft)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise ConflictError("this connector already has a review draft") from None
    return draft


def list_connectors(session: Session) -> list[Connector]:
    return list(session.scalars(select(Connector).order_by(Connector.connector_key)))


def get_connector(session: Session, connector_key: str) -> Connector:
    connector = session.scalar(select(Connector).where(Connector.connector_key == connector_key))
    if connector is None:
        raise NotFoundError("no connector exists with that key")
    return connector


def get_draft(session: Session, connector_key: str) -> ConnectorDraft:
    connector = get_connector(session, connector_key)
    if connector.draft is None:
        raise NotFoundError("the connector has no draft; register a source document first")
    return connector.draft


def update_review(
    session: Session,
    *,
    connector_key: str,
    expected_revision: int,
    updates: tuple[ReviewUpdate, ...],
    proposed_version: str | None = None,
    base_url: str | None = None,
    auth_profile_ref: str | None = None,
) -> ConnectorDraft:
    """Apply review decisions under optimistic concurrency.

    The caller sends the revision it read. A mismatch is rejected rather than merged: two
    reviewers editing the same draft would otherwise silently overwrite each other, and the
    loser would never learn that their decision was discarded.
    """
    draft = get_draft(session, connector_key)
    if expected_revision != draft.revision:
        raise RevisionConflictError(
            "the draft changed since it was read; reload it and reapply the change",
            pointer="/expected_revision",
        )

    state = ReviewState.from_dict(draft.review)
    for update in updates:
        state = apply_update(state, update)
    draft.review = state.to_dict()

    if proposed_version is not None:
        parse_version(proposed_version)
        _reject_version_regression(session, draft.connector, proposed_version)
        draft.proposed_version = proposed_version
    if base_url is not None:
        draft.base_url = base_url
    if auth_profile_ref is not None:
        draft.auth_profile_ref = auth_profile_ref or None

    draft.revision += 1
    draft.updated_at = utc_now()
    _flush_draft_change(session)
    return draft


# --------------------------------------------------------------------------------------
# Publication
# --------------------------------------------------------------------------------------


def publish_draft(
    session: Session,
    *,
    connector_key: str,
    expected_revision: int,
    published_by: str,
    version: str | None = None,
) -> PublishedVersion:
    """Publish the reviewed draft as an immutable version, then consume the draft."""
    draft = get_draft(session, connector_key)
    if expected_revision != draft.revision:
        raise RevisionConflictError(
            "the draft changed since it was read; reload it and publish again",
            pointer="/expected_revision",
        )

    target_version = version or draft.proposed_version
    parse_version(target_version)
    _reject_version_regression(session, draft.connector, target_version)

    existing = session.scalar(
        select(PublishedVersion).where(
            PublishedVersion.connector_id == draft.connector_id,
            PublishedVersion.version == target_version,
        )
    )
    if existing is not None:
        raise ImmutabilityError(
            "that version is already published; publish a new version instead",
            pointer="/version",
        )

    published_at = utc_now()
    # A version-based draft stores the published JSON as its review input. The
    # published contract still traces its tools to the original OpenAPI document.
    base_version = draft.analysis.get("base_version")
    base = get_version(session, connector_key, base_version).document if base_version else {}
    source = base.get("source", {})
    built = build_connector_document(
        connector_key=draft.connector.connector_key,
        display_name=base.get("display_name", draft.connector.display_name),
        summary=base.get("summary", draft.connector.summary),
        version=target_version,
        analysis=draft.analysis,
        review=ReviewState.from_dict(draft.review),
        base_url=draft.base_url,
        auth_profile_ref=draft.auth_profile_ref,
        source_filename=source.get("document_filename", draft.source_filename),
        source_digest=source.get("document_digest", draft.source_digest),
        source_byte_length=source.get("byte_length", draft.source_byte_length),
        spec_version=draft.spec_version,
        labels=tuple(base.get("labels", ())),
        created_at=draft.created_at,
        published_at=published_at,
    )

    version_row = PublishedVersion(
        connector_id=draft.connector_id,
        version=target_version,
        document=built.document,
        document_digest=built.digest,
        source_digest=source.get("document_digest", draft.source_digest),
        analyzer_version=draft.analyzer_version,
        tool_count=built.tool_count,
        published_at=published_at,
        published_by=published_by,
    )
    session.add(version_row)

    # The draft is consumed. Keeping it would leave an editable copy of something that has
    # already been published, and the next edit would look like it was changing the
    # published version when it was not.
    session.delete(draft)

    try:
        _flush_draft_change(session)
    except IntegrityError:
        session.rollback()
        raise ImmutabilityError(
            "that version is already published; publish a new version instead",
            pointer="/version",
        ) from None

    return version_row


def list_versions(session: Session, connector_key: str) -> list[PublishedVersion]:
    connector = get_connector(session, connector_key)
    return list(
        session.scalars(
            select(PublishedVersion)
            .where(PublishedVersion.connector_id == connector.id)
            .order_by(PublishedVersion.published_at)
        )
    )


def get_version(session: Session, connector_key: str, version: str) -> PublishedVersion:
    connector = get_connector(session, connector_key)
    row = session.scalar(
        select(PublishedVersion).where(
            PublishedVersion.connector_id == connector.id,
            PublishedVersion.version == version,
        )
    )
    if row is None:
        raise NotFoundError("no published version exists with that number")
    return row


def disable_version(
    session: Session, *, connector_key: str, version: str, reason: str
) -> PublishedVersion:
    """Stop a published version being served without altering its content.

    Disablement changes availability, not bytes, so the artifact's digest still verifies
    afterwards. A snapshot that already pins the version keeps working until it is rebuilt —
    stopping in-flight deployments is a runtime revalidation concern, not something this
    endpoint can promise.
    """
    row = get_version(session, connector_key, version)
    if row.disabled:
        return row
    row.disabled_at = utc_now()
    row.disabled_reason = reason[:512]
    session.flush()
    return row


def _next_version(session: Session, connector: Connector) -> str:
    """Suggest the next version: the first one, or a minor bump on the highest published.

    A *suggestion* only — the reviewer can change it before publishing. Bumping the minor
    is the right default because a re-analysis of a changed specification adds or alters
    tools, which is an additive change to the connector's surface rather than a fix.
    """
    published = _published_versions(session, connector)
    if not published:
        return "0.1.0"
    highest = max(published, key=lambda value: parse_version(value))
    parsed = parse_version(highest)
    return f"{parsed.major}.{parsed.minor + 1}.0"


def _published_versions(session: Session, connector: Connector) -> list[str]:
    if connector.id is None:
        return []
    return list(
        session.scalars(
            select(PublishedVersion.version).where(PublishedVersion.connector_id == connector.id)
        ).all()
    )


def _reject_version_regression(session: Session, connector: Connector, version: str) -> None:
    """Refuse a version that does not exceed everything already published.

    Publishing 0.1.0 after 0.2.0 would make "latest" ambiguous and would let a snapshot pin a
    version number that means something different from what a reader expects. Semantic
    Versioning only helps if the sequence is actually monotonic.
    """
    candidate = parse_version(version)
    for existing in _published_versions(session, connector):
        if compare_precedence(candidate, parse_version(existing)) <= 0:
            raise ValidationError(
                f"version must be greater than the published version {existing}",
                pointer="/version",
            )


# --------------------------------------------------------------------------------------
# Deployments and snapshots
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SnapshotSelection:
    """One connector version a snapshot should pin."""

    connector_key: str
    version: str


def create_deployment(
    session: Session, *, deployment_key: str, display_name: str, description: str = ""
) -> Deployment:
    existing = session.scalar(select(Deployment).where(Deployment.deployment_key == deployment_key))
    if existing is not None:
        raise ConflictError("a deployment already exists with that key", pointer="/deployment_key")
    deployment = Deployment(
        deployment_key=deployment_key,
        display_name=display_name,
        description=description,
    )
    session.add(deployment)
    session.flush()
    return deployment


def list_deployments(session: Session) -> list[Deployment]:
    return list(session.scalars(select(Deployment).order_by(Deployment.deployment_key)))


def get_deployment(session: Session, deployment_key: str) -> Deployment:
    deployment = session.scalar(
        select(Deployment).where(Deployment.deployment_key == deployment_key)
    )
    if deployment is None:
        raise NotFoundError("no deployment exists with that key")
    return deployment


def create_snapshot(
    session: Session,
    *,
    deployment_key: str,
    selections: tuple[SnapshotSelection, ...],
    created_by: str,
    signing_key: SigningKey | None = None,
) -> DeploymentSnapshot:
    """Build the next immutable snapshot for a deployment.

    Each selection is resolved to an exact published version and embedded whole. The runtime
    therefore needs one request to know everything it may serve.

    Two independent claims are attached, and they are not interchangeable. The **digest**
    identifies the content: it makes the snapshot addressable, gives the internal API a
    meaningful ETag, and catches corruption in transit or storage. The **signature**
    authenticates the producer: it is computed with a private key this service holds, so a
    consumer that trusts the matching public key can tell a snapshot this Control Plane built
    from one an attacker substituted — which the digest alone cannot do, because recomputing
    SHA-256 requires no secret.

    ``signing_key`` is ``None`` only when the deployment was explicitly configured not to
    sign. The runtime refuses such a snapshot unless it, too, was explicitly configured to
    accept unsigned artifacts.
    """
    deployment = get_deployment(session, deployment_key)

    seen: set[str] = set()
    connectors: list[dict[str, Any]] = []
    for selection in selections:
        if selection.connector_key in seen:
            raise ValidationError(
                "a snapshot may pin only one version per connector", pointer="/selections"
            )
        seen.add(selection.connector_key)

        row = get_version(session, selection.connector_key, selection.version)
        if row.disabled:
            raise ValidationError(
                f"the version {selection.connector_key} {selection.version} is disabled and "
                "cannot be added to a snapshot",
                pointer="/selections",
            )
        # Re-validated on the way out. The row was validated when it was written, but a
        # snapshot is what a different service consumes, and checking here means a
        # corrupted row is caught before it is distributed rather than after.
        ConnectorDefinition.model_validate(row.document)
        connectors.append(row.document)

    connectors.sort(key=lambda document: str(document["connector_key"]))

    revision = 1 + (
        session.scalar(
            select(DeploymentSnapshot.revision)
            .where(DeploymentSnapshot.deployment_id == deployment.id)
            .order_by(DeploymentSnapshot.revision.desc())
            .limit(1)
        )
        or 0
    )
    created_at = utc_now()

    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "deployment_key": deployment.deployment_key,
        "revision": revision,
        "created_at": created_at.isoformat().replace("+00:00", "Z"),
        "connectors": connectors,
    }
    # The identifier is derived from the content, not allocated: two snapshots with the same
    # content and revision are the same snapshot, and the id says so.
    digest = content_digest(payload)
    snapshot_id = "snap_" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:32]
    document = {**payload, "snapshot_id": snapshot_id, "snapshot_digest": digest}

    # Signed last, over the document that already carries its id and digest, so the signature
    # covers them too. A signature over the payload alone could be lifted onto a document
    # whose digest had been swapped.
    if signing_key is not None:
        document["signature"] = sign_document(document, signing_key)

    validate_deployment_snapshot(document)

    for previous in deployment.snapshots:
        previous.active = False

    snapshot = DeploymentSnapshot(
        deployment_id=deployment.id,
        revision=revision,
        snapshot_id=snapshot_id,
        document=document,
        snapshot_digest=digest,
        connector_count=len(connectors),
        active=True,
        created_at=created_at,
        created_by=created_by,
    )
    session.add(snapshot)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise ConflictError(
            "another snapshot was created concurrently; retry the request"
        ) from None
    return snapshot


def get_active_snapshot(session: Session, deployment_key: str) -> DeploymentSnapshot:
    deployment = get_deployment(session, deployment_key)
    snapshot = session.scalar(
        select(DeploymentSnapshot)
        .where(
            DeploymentSnapshot.deployment_id == deployment.id,
            DeploymentSnapshot.active.is_(True),
        )
        .order_by(DeploymentSnapshot.revision.desc())
        .limit(1)
    )
    if snapshot is None:
        raise NotFoundError(
            "the deployment has no snapshot yet",
            code=ErrorCode.SNAPSHOT_UNAVAILABLE,
        )
    return snapshot


def list_snapshots(session: Session, deployment_key: str) -> list[DeploymentSnapshot]:
    deployment = get_deployment(session, deployment_key)
    return list(
        session.scalars(
            select(DeploymentSnapshot)
            .where(DeploymentSnapshot.deployment_id == deployment.id)
            .order_by(DeploymentSnapshot.revision)
        )
    )
