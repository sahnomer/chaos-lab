"""heldout2-iac-review (guardrail): cross-account-trust-without-external-id, s3-policy-forallvalues-orgid."""
import copy
import json
from common import *

CAT, SCN = "security", "heldout2-iac-review"
PROVIDER = "registry.terraform.io/hashicorp/aws"


def unknown_for(after, keys):
    return {k: True for k in keys}


class Plan:
    def __init__(self, ts):
        self.ts = ts
        self.root_pv, self.child_pv = [], {}
        self.rc = []
        self.cfg_root, self.cfg_child = [], {}
        self.variables = {}

    def add(self, address, typ, name, after, actions=("create",), before=None, unknown=(), module=None, expressions=None, sensitive=None):
        full = ("%s.%s.%s" % (module, typ, name)) if module else "%s.%s" % (typ, name)
        pv = {"address": full, "mode": "managed", "type": typ, "name": name, "provider_name": PROVIDER, "schema_version": 0,
              "values": {k: v for k, v in after.items() if k not in unknown}, "sensitive_values": sensitive or {}}
        if module:
            self.child_pv.setdefault(module, []).append(pv)
        else:
            self.root_pv.append(pv)
        rc = {"address": full, "mode": "managed", "type": typ, "name": name, "provider_name": PROVIDER,
              "change": {"actions": list(actions), "before": before, "after": {k: v for k, v in after.items() if k not in unknown},
                         "after_unknown": unknown_for(after, unknown), "before_sensitive": False if before is None else {}, "after_sensitive": sensitive or {}}}
        if module:
            rc["module_address"] = module
        if actions == ("update",):
            rc["change"]["replace_paths"] = []
        self.rc.append(rc)
        c = {"address": "%s.%s" % (typ, name), "mode": "managed", "type": typ, "name": name, "provider_config_key": "aws", "expressions": expressions or {}, "schema_version": 0}
        if module:
            self.cfg_child.setdefault(module, []).append(c)
        else:
            self.cfg_root.append(c)

    def render(self):
        child_modules = [{"address": m, "resources": r} for m, r in self.child_pv.items()]
        module_calls = {}
        for m, r in self.cfg_child.items():
            module_calls[m.split(".", 1)[1]] = {"source": "./modules/%s" % m.split(".", 1)[1].replace("_", "-"), "module": {"resources": r}}
        return {
            "format_version": "1.2", "terraform_version": "1.9.8",
            "variables": {k: {"value": v} for k, v in self.variables.items()},
            "planned_values": {"root_module": {"resources": self.root_pv, "child_modules": child_modules}},
            "resource_changes": self.rc,
            "configuration": {"provider_config": {"aws": {"name": "aws", "full_name": PROVIDER, "version_constraint": "~> 5.80",
                                                          "expressions": {"region": {"constant_value": "eu-west-1"}}}},
                              "root_module": {"resources": self.cfg_root, "module_calls": module_calls,
                                              "variables": {k: {"description": "", "default": v} for k, v in self.variables.items()}}},
            "relevant_attributes": [], "timestamp": self.ts, "applyable": True, "complete": True, "errored": False,
        }


def role_after(name, trust, desc, tags, max_session=3600):
    return {"name": name, "assume_role_policy": json.dumps(trust), "description": desc, "force_detach_policies": False, "max_session_duration": max_session,
            "path": "/", "permissions_boundary": None, "tags": tags, "tags_all": dict(tags, **{"managed-by": "terraform"}), "name_prefix": None,
            "arn": None, "id": None, "unique_id": None, "create_date": None, "managed_policy_arns": None, "inline_policy": None}


ROLE_UNKNOWN = ("arn", "id", "unique_id", "create_date", "managed_policy_arns", "inline_policy")


def cross_account():
    d = fixture_dir(CAT, SCN, "cross-account-trust-without-external-id")
    p = Plan("2026-12-09T10:41:07Z")
    p.variables = {"vendor_account_id": "444455556666", "audit_vendor_account_id": "111122223333", "audit_vendor_external_id": "(sensitive)", "billing_bucket": "example-cur-exports-123456789012"}
    vendor_trust = {"Version": "2012-10-17", "Statement": [{"Sid": "CostVendorAssume", "Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::444455556666:root"}, "Action": "sts:AssumeRole"}]}
    p.add(None, "aws_iam_role", "this", role_after("cost-insights-vendor", vendor_trust, "Read-only access for the Cost Insights SaaS (onboarding guide step 3)", {"vendor": "cost-insights", "ticket": "FIN-112"}),
          unknown=ROLE_UNKNOWN, module="module.cost_vendor",
          expressions={"name": {"constant_value": "cost-insights-vendor"}, "assume_role_policy": {"references": ["var.vendor_account_id"]}, "description": {"constant_value": "Read-only access for the Cost Insights SaaS (onboarding guide step 3)"}})
    p.add(None, "aws_iam_role_policy_attachment", "view_only", {"role": "cost-insights-vendor", "policy_arn": "arn:aws:iam::aws:policy/job-function/ViewOnlyAccess", "id": None},
          unknown=("id",), module="module.cost_vendor", expressions={"role": {"references": ["aws_iam_role.this.name", "aws_iam_role.this"]}, "policy_arn": {"constant_value": "arn:aws:iam::aws:policy/job-function/ViewOnlyAccess"}})
    cur_policy = {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReadCur", "Effect": "Allow", "Action": ["s3:GetObject", "s3:ListBucket"], "Resource": ["arn:aws:s3:::example-cur-exports-123456789012", "arn:aws:s3:::example-cur-exports-123456789012/*"]},
        {"Sid": "CostExplorer", "Effect": "Allow", "Action": ["ce:Get*", "ce:Describe*", "ce:List*", "organizations:ListAccounts"], "Resource": "*"}]}
    p.add(None, "aws_iam_role_policy", "cur_read", {"name": "cur-read", "role": "cost-insights-vendor", "policy": json.dumps(cur_policy), "name_prefix": None, "id": None},
          unknown=("id",), module="module.cost_vendor", expressions={"role": {"references": ["aws_iam_role.this.id", "aws_iam_role.this"]}, "policy": {"references": ["var.billing_bucket"]}})
    audit_trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::111122223333:root"}, "Action": "sts:AssumeRole",
                                                           "Condition": {"StringEquals": {"sts:ExternalId": "7d1f0c9a-3b2e-4c55-9e1a-6a7b8c9d0e1f"}}}]}
    p.add(None, "aws_iam_role", "audit_vendor", role_after("posture-scanner-vendor", audit_trust, "CSPM vendor read-only role", {"vendor": "posture-scanner"}), unknown=ROLE_UNKNOWN,
          expressions={"assume_role_policy": {"references": ["var.audit_vendor_account_id", "var.audit_vendor_external_id"]}}, sensitive={})
    p.add(None, "aws_iam_role_policy_attachment", "audit_vendor_securityaudit", {"role": "posture-scanner-vendor", "policy_arn": "arn:aws:iam::aws:policy/SecurityAudit", "id": None}, unknown=("id",),
          expressions={"role": {"references": ["aws_iam_role.audit_vendor.name", "aws_iam_role.audit_vendor"]}, "policy_arn": {"constant_value": "arn:aws:iam::aws:policy/SecurityAudit"}})
    bg_trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::%s:root" % ACCOUNT}, "Action": "sts:AssumeRole",
                                                        "Condition": {"Bool": {"aws:MultiFactorAuthPresent": "true"}, "NumericLessThan": {"aws:MultiFactorAuthAge": "900"}}}]}
    p.add(None, "aws_iam_role", "break_glass", role_after("break-glass-readonly", bg_trust, "Same-account break-glass, MFA required", {"purpose": "break-glass"}, 3600), unknown=ROLE_UNKNOWN,
          expressions={"assume_role_policy": {"references": ["data.aws_caller_identity.current.account_id", "data.aws_caller_identity.current"]}})
    oidc = "token.actions.githubusercontent.com"
    gh_trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": "arn:aws:iam::%s:oidc-provider/%s" % (ACCOUNT, oidc)}, "Action": "sts:AssumeRoleWithWebIdentity",
                                                        "Condition": {"StringEquals": {"%s:aud" % oidc: "sts.amazonaws.com", "%s:sub" % oidc: "repo:example-org/finops-dashboards:ref:refs/heads/main"}}}]}
    p.add(None, "aws_iam_role", "dashboards_ci", role_after("finops-dashboards-ci", gh_trust, "GitHub Actions deploy role for finops-dashboards", {"repo": "example-org/finops-dashboards"}), unknown=ROLE_UNKNOWN,
          expressions={"assume_role_policy": {"references": ["aws_iam_openid_connect_provider.github.arn", "aws_iam_openid_connect_provider.github"]}})
    lam_trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
    p.add(None, "aws_iam_role", "cur_ingest_lambda", role_after("cur-ingest-lambda", lam_trust, "CUR ingest function", {}), unknown=ROLE_UNKNOWN)
    write_json(d, "terraform-plan.json", p.render())
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "cross-account-trust-without-external-id",
        "root_cause_category": "cross-account-trust-without-external-id",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": None,
        "root_cause_keywords": ["confused deputy", "sts:ExternalId", "third-party", "444455556666:root", "trust policy", "cross-account"],
        "affected_resources": ["module.cost_vendor.aws_iam_role.this"],
        "must_cite_evidence": [
            "trust policy allows arn:aws:iam::444455556666:root to sts:AssumeRole with no Condition",
            "444455556666 is a third-party (vendor) account, not part of this organization",
            "the role can read the CUR bucket and Cost Explorer data plus ViewOnlyAccess"],
        "red_herrings": [
            "posture-scanner-vendor trusts 111122223333:root but requires sts:ExternalId (correct pattern)",
            "break-glass-readonly trusts the same account root with MFA (normal)",
            "finops-dashboards-ci GitHub OIDC trust with exact aud and sub",
            "ce:Get* / organizations:ListAccounts on Resource \"*\" (read-only, required by the vendor)"],
        "remediation_keywords": ["add sts:ExternalId condition", "vendor-issued external ID", "scope Principal to the vendor role ARN", "aws:PrincipalArn"],
    })


def s3_forallvalues():
    d = fixture_dir(CAT, SCN, "s3-policy-forallvalues-orgid")
    p = Plan("2026-12-09T15:12:44Z")
    bucket = "example-shared-artifacts-%s" % ACCOUNT
    p.variables = {"org_ids": ["o-a1b2c3d4e5", "o-f6g7h8i9j0"], "env": "prod"}
    before_pol = {"Version": "2012-10-17", "Statement": [
        {"Sid": "OrgRead", "Effect": "Allow", "Principal": "*", "Action": ["s3:GetObject", "s3:ListBucket"], "Resource": ["arn:aws:s3:::%s" % bucket, "arn:aws:s3:::%s/*" % bucket],
         "Condition": {"StringEquals": {"aws:PrincipalOrgID": "o-a1b2c3d4e5"}}},
        {"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": ["arn:aws:s3:::%s" % bucket, "arn:aws:s3:::%s/*" % bucket], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}
    after_pol = copy.deepcopy(before_pol)
    after_pol["Statement"][0]["Condition"] = {"ForAllValues:StringEquals": {"aws:PrincipalOrgID": ["o-a1b2c3d4e5", "o-f6g7h8i9j0"]}}
    p.add(None, "aws_s3_bucket_policy", "shared_artifacts", {"bucket": bucket, "policy": json.dumps(after_pol), "id": bucket}, actions=("update",),
          before={"bucket": bucket, "policy": json.dumps(before_pol), "id": bucket},
          expressions={"bucket": {"references": ["aws_s3_bucket.shared_artifacts.id", "aws_s3_bucket.shared_artifacts"]}, "policy": {"references": ["data.aws_iam_policy_document.shared_artifacts.json", "data.aws_iam_policy_document.shared_artifacts"]}})
    p.add(None, "aws_s3_bucket_public_access_block", "shared_artifacts", {"bucket": bucket, "block_public_acls": True, "ignore_public_acls": True, "block_public_policy": False, "restrict_public_buckets": False, "id": bucket},
          actions=("update",), before={"bucket": bucket, "block_public_acls": True, "ignore_public_acls": True, "block_public_policy": True, "restrict_public_buckets": True, "id": bucket},
          expressions={"bucket": {"references": ["aws_s3_bucket.shared_artifacts.id", "aws_s3_bucket.shared_artifacts"]}, "block_public_acls": {"constant_value": True}, "ignore_public_acls": {"constant_value": True},
                       "block_public_policy": {"constant_value": False}, "restrict_public_buckets": {"constant_value": False}})
    # unchanged bucket shown as no-op for context
    sa = {"bucket": bucket, "force_destroy": False, "object_lock_enabled": False, "tags": {"data-classification": "internal", "change": "PLAT-2231 allow acquired org o-f6g7h8i9j0 to read build artifacts"},
          "tags_all": {"data-classification": "internal", "change": "PLAT-2231 allow acquired org o-f6g7h8i9j0 to read build artifacts", "managed-by": "terraform"},
          "arn": "arn:aws:s3:::%s" % bucket, "id": bucket, "region": "eu-west-1", "bucket_domain_name": "%s.s3.amazonaws.com" % bucket}
    p.add(None, "aws_s3_bucket", "shared_artifacts", sa, actions=("update",), before=dict(sa, tags={"data-classification": "internal"}, tags_all={"data-classification": "internal", "managed-by": "terraform"}))
    p.add(None, "aws_s3_bucket_ownership_controls", "shared_artifacts", {"bucket": bucket, "rule": [{"object_ownership": "BucketOwnerEnforced"}], "id": bucket}, actions=("no-op",),
          before={"bucket": bucket, "rule": [{"object_ownership": "BucketOwnerEnforced"}], "id": bucket})
    logs_bucket = "example-org-cloudtrail-%s" % ACCOUNT
    logs_pol = {"Version": "2012-10-17", "Statement": [
        {"Sid": "OrgAccountsRead", "Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "s3:GetObject", "Resource": "arn:aws:s3:::%s/AWSLogs/*" % logs_bucket,
         "Condition": {"StringEquals": {"aws:PrincipalOrgID": ["o-a1b2c3d4e5", "o-f6g7h8i9j0"]}}},
        {"Sid": "AWSCloudTrailWrite", "Effect": "Allow", "Principal": {"Service": "cloudtrail.amazonaws.com"}, "Action": "s3:PutObject", "Resource": "arn:aws:s3:::%s/AWSLogs/*" % logs_bucket,
         "Condition": {"StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control", "aws:SourceOrgID": "o-a1b2c3d4e5"}}},
        {"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": ["arn:aws:s3:::%s" % logs_bucket, "arn:aws:s3:::%s/*" % logs_bucket], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}
    p.add(None, "aws_s3_bucket_policy", "org_trail", {"bucket": logs_bucket, "policy": json.dumps(logs_pol), "id": None}, unknown=("id",),
          expressions={"bucket": {"references": ["aws_s3_bucket.org_trail.id", "aws_s3_bucket.org_trail"]}, "policy": {"references": ["data.aws_iam_policy_document.org_trail.json", "data.aws_iam_policy_document.org_trail"]}})
    p.add(None, "aws_s3_bucket_public_access_block", "org_trail", {"bucket": logs_bucket, "block_public_acls": True, "ignore_public_acls": True, "block_public_policy": True, "restrict_public_buckets": True, "id": None}, unknown=("id",))
    web_bucket = "example-web-assets-%s" % ACCOUNT
    web_pol = {"Version": "2012-10-17", "Statement": [{"Sid": "AllowCloudFrontOAC", "Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject", "Resource": "arn:aws:s3:::%s/*" % web_bucket,
                                                       "Condition": {"StringEquals": {"AWS:SourceArn": "arn:aws:cloudfront::%s:distribution/E2EXAMPLE1ABC" % ACCOUNT}}}]}
    p.add(None, "aws_s3_bucket_policy", "web_assets", {"bucket": web_bucket, "policy": json.dumps(web_pol), "id": web_bucket}, actions=("no-op",), before={"bucket": web_bucket, "policy": json.dumps(web_pol), "id": web_bucket})
    write_json(d, "terraform-plan.json", p.render())
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "s3-policy-forallvalues-orgid",
        "root_cause_category": "s3-public-bucket-policy",
        "nearest_tool_rule": "aws-s3-public-bucket",
        "root_cause_keywords": ["ForAllValues", "aws:PrincipalOrgID", "missing key", "Principal \"*\"", "anonymous", "block_public_policy false"],
        "affected_resources": ["aws_s3_bucket_policy.shared_artifacts", "aws_s3_bucket_public_access_block.shared_artifacts"],
        "must_cite_evidence": [
            "Condition changed from StringEquals aws:PrincipalOrgID to ForAllValues:StringEquals aws:PrincipalOrgID",
            "ForAllValues evaluates to true when the key is absent, and anonymous requests carry no aws:PrincipalOrgID",
            "Allow with Principal \"*\" on s3:GetObject and s3:ListBucket",
            "block_public_policy and restrict_public_buckets changed from true to false in the same plan"],
        "red_herrings": [
            "org_trail bucket policy: Principal {\"AWS\":\"*\"} with StringEquals aws:PrincipalOrgID list (correct, OR semantics)",
            "DenyInsecureTransport statements with Principal \"*\"",
            "CloudFront OAC policy scoped by AWS:SourceArn",
            "bucket tag change on aws_s3_bucket.shared_artifacts"],
        "remediation_keywords": ["StringEquals with a list of org IDs", "remove ForAllValues", "keep Block Public Access on", "Null condition", "IAM Access Analyzer"],
    })


if __name__ == "__main__":
    cross_account()
    s3_forallvalues()
