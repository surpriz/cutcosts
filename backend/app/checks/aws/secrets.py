"""Secrets in plain text in Lambda environment variables: AWS-12.

Default severity high: anyone allowed to read the function configuration
(often broad read-only roles, CI, third-party tools) reads the secret, and a
leaked cloud or AI key turns into a bill within hours.

Reads lambda:ListFunctions and lambda:GetFunctionConfiguration. Never
lambda:GetFunction: it returns a link to the function code (rule 7.6).

The values of the variables are inspected in memory and dropped. A finding
keeps only the variable name and the label of the pattern that matched: no
value, no fragment, no hash, no length. Nothing here logs.
"""

import re
from typing import Any

from app.checks.aws.client import AWS_CONFIG, require_regions
from app.checks.aws.common import AwsCheck
from app.checks.aws.helpers import q, zero
from app.checks.engine.base import (
    CheckContext,
    CheckFailedError,
    ControlSpec,
    FindingDraft,
    ResourceRef,
)
from app.checks.secret_detection import detect_secret, safe_name
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance

LAMBDA_RESOURCE_TYPE = "lambda_function"


CUSTOMER_KEY = "CustomerManagedKey"


class LambdaPlaintextSecretCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-12",
        provider="aws",
        title_en="Plain-text secret in Lambda function variables",
        title_fr="Secret en clair dans les variables d'une fonction Lambda",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.SECRET_LEAK,
        default_severity=Severity.HIGH,
    )
    per_region = True
    required_actions = ("lambda:ListFunctions", "lambda:GetFunctionConfiguration")

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        aws = self.caller()
        session = self.session(context)
        drafts: list[FindingDraft] = []
        unreadable: list[str] = []
        for region in require_regions(self.spec.id, context.regions):
            async with session.client("lambda", region_name=region, config=AWS_CONFIG) as api:
                # Only the ARNs are kept from the listing; the variables are
                # read through GetFunctionConfiguration, one function at a time.
                arns = [
                    f["FunctionArn"] async for f in aws.paginate(api, "list_functions", "Functions")
                ]
                for arn in arns:
                    config = await aws.call(
                        api,
                        "get_function_configuration",
                        absent=("ResourceNotFoundException",),  # deleted meanwhile
                        FunctionName=arn,
                    )
                    if config is None:
                        continue
                    error = self._unreadable(config)
                    if error:
                        unreadable.append(error)
                        continue
                    matches = self._scan(config)
                    if matches:
                        drafts.append(self._draft(context, region, config, matches))
        if unreadable:
            # One function we cannot read must not hide the secrets of the others.
            # An outdated role comes first: it is the one the customer can fix.
            code = next((c for c in unreadable if c != CUSTOMER_KEY), CUSTOMER_KEY)
            raise CheckFailedError(
                self.spec.id,
                code,
                f"{len(unreadable)} function(s) with unreadable variables",
                partial=drafts,
            )
        return drafts

    @staticmethod
    def _unreadable(config: dict[str, Any]) -> str | None:
        """Why AWS could not return the variables (e.g. a customer KMS key).

        Must not look like "no secret". Only the AWS error code is kept,
        never the message. A function encrypted with the customer's own key is
        named apart: nothing is wrong with the role, CutCosts never gets it.
        """
        environment = config.get("Environment") or {}
        error = environment.get("Error")
        if error and not environment.get("Variables"):
            if config.get("KMSKeyArn"):
                return CUSTOMER_KEY
            code = re.sub(r"[^A-Za-z0-9]", "", str(error.get("ErrorCode") or ""))[:64]
            return code or "EnvironmentError"
        return None

    @staticmethod
    def _scan(config: dict[str, Any]) -> list[dict[str, str]]:
        variables = (config.get("Environment") or {}).get("Variables") or {}
        matches = []
        for name in sorted(variables):
            label = detect_secret(name, str(variables[name]))
            if label:
                matches.append({"name": name, "pattern": label})
        return matches

    def _draft(
        self,
        context: CheckContext,
        region: str,
        config: dict[str, Any],
        matches: list[dict[str, str]],
    ) -> FindingDraft:
        function_name = config["FunctionName"]
        names = [m["name"] for m in matches]
        r = q(region)
        create_secrets = [
            f"aws secretsmanager create-secret --name {q(function_name + '/' + name)} "
            f"--secret-string file://<file-holding-{safe_name(name)}> --region {r}"
            for name in names
        ]
        guidance = FixGuidance(
            summary_en=(
                f"Move {', '.join(names)} of Lambda function {function_name} ({region}) to "
                "Secrets Manager or SSM Parameter Store, then rotate the exposed values."
            ),
            summary_fr=(
                f"Déplacer {', '.join(names)} de la fonction Lambda {function_name} ({region}) "
                "vers Secrets Manager ou SSM Parameter Store, puis renouveler les valeurs "
                "exposées."
            ),
            why_en=(
                "Lambda variables are shown in clear to anyone allowed to read the function "
                "configuration, console included, even when encrypted at rest. A leaked cloud "
                "or AI API key can run up thousands of euros in a few hours."
            ),
            why_fr=(
                "Les variables Lambda s'affichent en clair pour quiconque peut lire la "
                "configuration de la fonction, console comprise, même chiffrées au repos. Une "
                "clé cloud ou d'API d'IA fuitée peut coûter des milliers d'euros en quelques "
                "heures."
            ),
            cli="\n".join(
                create_secrets
                + [
                    "# Deploy code that reads the secrets, then remove the variables:",
                    f"aws lambda update-function-configuration --function-name "
                    f"{q(function_name)} --region {r} "
                    "--environment file://<environment-without-secrets.json>",
                ]
            ),
            downtime_risk=DowntimeRisk.LOW,
            reversible=False,
            prerequisites=[
                "Rotate each exposed credential at its provider: it must be treated as "
                "already leaked.",
                "Deploy and test code that reads the secret store before removing the "
                "variables.",
                "Pass secret values through files, not on the command line (shell history).",
            ],
            docs_url="https://docs.aws.amazon.com/lambda/latest/dg/configuration-envvars.html",
        )
        return FindingDraft(
            resource=ResourceRef(
                resource_id=config.get("FunctionArn") or function_name,
                resource_type=LAMBDA_RESOURCE_TYPE,
                region=region,
                name=function_name,
            ),
            monthly_cost=zero(context),
            monthly_saving=zero(context),
            evidence={
                "function": function_name,
                "runtime": config.get("Runtime"),
                "customer_managed_kms_key": bool(config.get("KMSKeyArn")),
                "variables": matches,
                "source": "lambda:GetFunctionConfiguration",
            },
            fix_guidance=guidance,
        )
