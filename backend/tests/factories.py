"""Small builders shared by tenancy and findings tests."""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import ActionType, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money, StaticFxRates
from app.models.cloud_account import CloudAccount
from app.models.finding import Control
from app.models.organization import ManagedClient, Organization
from app.models.user import User
from app.schemas.cloud_account import CloudAccountCreate
from app.services.organizations import ensure_personal_organization, get_default_client

FX = StaticFxRates("EUR", {"USD": Decimal("1.25")})

IDLE_VOLUME = ControlSpec(
    id="AWS-14",
    provider="aws",
    title_en="Unattached EBS volume",
    title_fr="Volume EBS non attaché",
    action_type=ActionType.DELETE,
    finding_category=FindingCategory.IDLE_RESOURCE,
    default_severity=Severity.LOW,
)

PUBLIC_BUCKET = ControlSpec(
    id="AWS-01",
    provider="aws",
    title_en="Public S3 bucket",
    title_fr="Bucket S3 public",
    action_type=ActionType.SECURE,
    finding_category=FindingCategory.PUBLIC_EXPOSURE,
    default_severity=Severity.CRITICAL,
)


@dataclass
class Tenant:
    user: User
    organization: Organization
    client: ManagedClient
    account: CloudAccount

    def context(self, **overrides: object) -> CheckContext:
        values: dict[str, object] = {
            "organization_id": self.organization.id,
            "cloud_account_id": self.account.id,
            "provider": "aws",
            "account_identifier": self.account.account_identifier,
            "account_name": self.account.account_name,
            "billing_currency": "USD",
            "client_id": self.client.id,
        }
        values.update(overrides)
        return CheckContext(**values)  # type: ignore[arg-type]


async def make_tenant(db: AsyncSession, email: str, account_name: str = "acme-prod") -> Tenant:
    user = User(email=email, hashed_password="x", is_active=True, email_verified=True)
    db.add(user)
    await db.flush()
    return await tenant_for(db, user, account_name)


async def tenant_for(db: AsyncSession, user: User, account_name: str = "acme-prod") -> Tenant:
    """Organization and AWS account for an existing user."""
    organization = await ensure_personal_organization(db, user)
    client = await get_default_client(db, organization.id)
    assert client is not None
    account = CloudAccount(
        user_id=user.id,
        organization_id=organization.id,
        client_id=client.id,
        provider="aws",
        account_name=account_name,
        account_identifier=str(uuid.uuid4().int)[:12],
        credentials_encrypted=None,
        connection_method="role",
    )
    db.add(account)
    await db.commit()
    return Tenant(user=user, organization=organization, client=client, account=account)


async def add_controls(db: AsyncSession, *specs: ControlSpec) -> None:
    for spec in specs:
        if await db.get(Control, spec.id) is None:
            db.add(
                Control(
                    id=spec.id,
                    provider=spec.provider,
                    title_en=spec.title_en,
                    title_fr=spec.title_fr,
                    source=spec.source.value,
                    action_type=spec.action_type.value,
                    finding_category=spec.finding_category.value,
                    default_severity=spec.default_severity.value,
                )
            )
    await db.flush()


def guidance(resource_id: str = "vol-0abc", reversible: bool = False) -> FixGuidance:
    return FixGuidance(
        summary_en=f"Delete {resource_id}.",
        summary_fr=f"Supprimer {resource_id}.",
        why_en="It costs money and nobody uses it.",
        why_fr="Il coûte de l'argent et personne ne s'en sert.",
        cli=f"aws ec2 delete-volume --volume-id {resource_id} --region eu-west-3",
        downtime_risk="none",  # type: ignore[arg-type]
        reversible=reversible,
        prerequisites=[] if reversible else ["Create a snapshot first"],
    )


def volume_draft(
    resource_id: str = "vol-0abc",
    saving: str = "25",
    tags: dict[str, str] | None = None,
) -> FindingDraft:
    return FindingDraft(
        resource=ResourceRef(
            resource_id=resource_id,
            resource_type="ebs_volume",
            region="eu-west-3",
            tags=tags,
        ),
        monthly_cost=Money(Decimal(saving), "USD"),
        monthly_saving=Money(Decimal(saving), "USD"),
        evidence={"state": "available", "attachments": []},
        fix_guidance=guidance(resource_id),
    )


async def create_account(db: AsyncSession, user: User, data: CloudAccountCreate) -> CloudAccount:
    """Connect a cloud account the way the API does: in the user's organization.

    AWS lands as a pre-V0-04 ``legacy_keys`` account: new AWS accounts can no
    longer be created with keys, but legacy ones still exist and must keep working.
    """
    import json

    from app.core.security import credential_encryption
    from app.crud import cloud_account as cloud_account_crud

    organization = await ensure_personal_organization(db, user)
    if data.provider != "aws":
        return await cloud_account_crud.create_cloud_account(db, organization.id, user.id, data)
    if not data.aws_access_key_id or not data.aws_secret_access_key:
        raise ValueError("AWS credentials are required for a legacy account")
    account = CloudAccount(
        user_id=user.id,
        organization_id=organization.id,
        provider="aws",
        account_name=data.account_name,
        account_identifier=data.account_identifier,
        connection_method="legacy_keys",
        credentials_encrypted=credential_encryption.encrypt(
            json.dumps(
                {
                    "access_key_id": data.aws_access_key_id,
                    "secret_access_key": data.aws_secret_access_key,
                }
            )
        ),
        regions=data.regions,
        description=data.description,
        is_active=data.is_active,
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return account
