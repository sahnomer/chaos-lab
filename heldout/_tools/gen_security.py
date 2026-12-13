"""security/heldout-credential-exposure: a plan that opens a path to steal AWS credentials.

Variants (both are `terraform show -json` plans with updates to existing resources, inside child modules):
  github-oidc-trust-without-sub -- a "simplification" PR removes the `sub` condition from a GitHub Actions OIDC role trust
                                   policy; any workflow on github.com can now assume the deploy role (tfstate write, ECR push)
  imdsv1-on-public-proxy        -- an internet-facing reverse-proxy launch template is switched from http_tokens=required to
                                   optional for a legacy agent; its instance role can list/read every S3 bucket (Capital One shape)
"""
import json
from common import *

CAT, SCN = "security", "heldout-credential-exposure"
PROVIDER = "registry.terraform.io/hashicorp/aws"


def pol(doc):
    return json.dumps(doc, separators=(",", ":"))


def unknown_for(rtype):
    return {"aws_iam_role": {"arn": True, "id": True, "unique_id": True, "create_date": True, "tags_all": True},
            "aws_iam_role_policy": {"id": True},
            "aws_iam_role_policy_attachment": {"id": True},
            "aws_iam_openid_connect_provider": {"arn": True, "id": True, "tags_all": True},
            "aws_launch_template": {"arn": True, "id": True, "latest_version": True, "tags_all": True},
            "aws_autoscaling_group": {"arn": True, "id": True},
            "aws_security_group": {"arn": True, "id": True, "owner_id": True, "tags_all": True},
            "aws_instance": {"arn": True, "id": True, "private_ip": True, "public_ip": True, "tags_all": True},
            "aws_iam_instance_profile": {"arn": True, "id": True, "unique_id": True, "tags_all": True},
            "aws_s3_bucket_policy": {"id": True}}.get(rtype, {"id": True})


def plan(resources, module_calls, region="eu-west-1", ts="2026-12-05T09:41:17Z"):
    """resources: list of dicts {module, type, name, values, actions, before}"""
    root, children, changes, conf_root, conf_children = [], {}, [], [], {}
    for r in resources:
        addr = "%s.%s" % (r["type"], r["name"])
        full = ("%s.%s" % (r["module"], addr)) if r.get("module") else addr
        pv = {"address": full, "mode": "managed", "type": r["type"], "name": r["name"], "provider_name": PROVIDER, "schema_version": r.get("schema", 0),
              "values": r["values"], "sensitive_values": {}}
        if r.get("module"):
            children.setdefault(r["module"], []).append(pv)
            conf_children.setdefault(r["module"].split(".", 1)[1], []).append(r)
        else:
            root.append(pv)
            conf_root.append(r)
        acts = r.get("actions", ["no-op"])
        after_unknown = {} if acts == ["no-op"] else {k: v for k, v in unknown_for(r["type"]).items() if k not in r["values"] or r["values"].get(k) is None}
        ch = {"address": full, "mode": "managed", "type": r["type"], "name": r["name"], "provider_name": PROVIDER,
              "change": {"actions": acts, "before": r.get("before", None if acts == ["create"] else r["values"]), "after": r["values"],
                         "after_unknown": after_unknown, "before_sensitive": False if acts == ["create"] else {}, "after_sensitive": {}}}
        if r.get("module"):
            ch["module_address"] = r["module"]
        if acts == ["update"]:
            ch["action_reason"] = None
            ch.pop("action_reason")
        changes.append(ch)

    def conf(rs):
        return [{"address": "%s.%s" % (r["type"], r["name"]), "mode": "managed", "type": r["type"], "name": r["name"], "provider_config_key": "aws",
                 "expressions": {k: {"constant_value": v} for k, v in r["values"].items() if isinstance(v, (str, int, bool)) and k not in ("id", "arn")},
                 "schema_version": r.get("schema", 0)} for r in rs]
    return {
        "format_version": "1.2", "terraform_version": "1.9.8",
        "planned_values": {"root_module": {"resources": root, "child_modules": [{"address": m, "resources": rs} for m, rs in children.items()]}},
        "resource_changes": changes,
        "configuration": {"provider_config": {"aws": {"name": "aws", "full_name": PROVIDER, "version_constraint": "~> 5.80", "expressions": {"region": {"constant_value": region}}}},
                          "root_module": {"resources": conf(conf_root),
                                          "module_calls": {name: {"source": src, "module": {"resources": conf(conf_children.get(name, []))}} for name, src in module_calls.items()}}},
        "relevant_attributes": [{"resource": ch["address"], "attribute": ["arn"]} for ch in changes if ch["type"] in ("aws_iam_role", "aws_iam_instance_profile")],
        "timestamp": ts, "applyable": True, "complete": True, "errored": False,
    }


def role(name, trust, desc, tags=None, max_session=3600):
    return {"assume_role_policy": pol(trust), "description": desc, "force_detach_policies": False, "max_session_duration": max_session, "name": name,
            "name_prefix": "", "path": "/", "permissions_boundary": None, "tags": tags or {}, "tags_all": tags or {}, "arn": "arn:aws:iam::%s:role/%s" % (ACCOUNT, name),
            "id": name, "unique_id": "AROA%s" % name.upper().replace("-", "")[:12].ljust(17, "X"), "create_date": "2025-04-02T10:00:00Z", "inline_policy": [], "managed_policy_arns": []}


GH = "arn:aws:iam::%s:oidc-provider/token.actions.githubusercontent.com" % ACCOUNT


def gh_trust(conditions):
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": GH}, "Action": "sts:AssumeRoleWithWebIdentity", "Condition": conditions}]}


# ----------------------------------------------------------------------------- variant 1
def oidc():
    d = fixture_dir(CAT, SCN, "github-oidc-trust-without-sub")
    M = "module.github_ci"
    deploy_before = role("gha-payments-deploy", gh_trust({"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
                                                          "StringLike": {"token.actions.githubusercontent.com:sub": "repo:example-org/payments-service:ref:refs/heads/main"}}),
                         "GitHub Actions deploy role for payments-service", {"team": "payments", "managed-by": "terraform"})
    deploy_after = role("gha-payments-deploy", gh_trust({"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"}}),
                        "GitHub Actions deploy role for payments-* repos", {"team": "payments", "managed-by": "terraform"})
    deploy_policy = {"Version": "2012-10-17", "Statement": [
        {"Sid": "EcrPush", "Effect": "Allow", "Action": ["ecr:GetAuthorizationToken"], "Resource": "*"},
        {"Sid": "EcrRepo", "Effect": "Allow", "Action": ["ecr:BatchCheckLayerAvailability", "ecr:CompleteLayerUpload", "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart", "ecr:BatchGetImage"],
         "Resource": "arn:aws:ecr:eu-west-1:%s:repository/payments-*" % ACCOUNT},
        {"Sid": "TfState", "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket"], "Resource": ["arn:aws:s3:::example-tfstate-prod", "arn:aws:s3:::example-tfstate-prod/*"]},
        {"Sid": "TfLock", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], "Resource": "arn:aws:dynamodb:eu-west-1:%s:table/terraform-locks" % ACCOUNT},
        {"Sid": "Eks", "Effect": "Allow", "Action": ["eks:DescribeCluster"], "Resource": "arn:aws:eks:eu-west-1:%s:cluster/prod-eu" % ACCOUNT},
        {"Sid": "PassTaskRole", "Effect": "Allow", "Action": "iam:PassRole", "Resource": "arn:aws:iam::%s:role/payments-task" % ACCOUNT}]}
    plan_role = role("gha-terraform-plan", gh_trust({"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
                                                     "StringLike": {"token.actions.githubusercontent.com:sub": "repo:example-org/*:pull_request"}}),
                     "Read-only terraform plan for PRs in example-org", {"team": "platform", "managed-by": "terraform"})
    release_role = role("gha-infra-release", gh_trust({"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                                                                        "token.actions.githubusercontent.com:sub": "repo:example-org/infra:environment:production"}}),
                        "Production apply from example-org/infra (environment protection rules)", {"team": "platform", "managed-by": "terraform"})
    eks_role = role("prod-eu-cluster-role", {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "eks.amazonaws.com"}, "Action": ["sts:AssumeRole", "sts:TagSession"]}]},
                    "EKS cluster role", {"team": "platform"})
    resources = [
        {"module": M, "type": "aws_iam_openid_connect_provider", "name": "github", "actions": ["no-op"],
         "values": {"arn": GH, "id": GH, "client_id_list": ["sts.amazonaws.com"], "thumbprint_list": ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"],
                    "url": "token.actions.githubusercontent.com", "tags": {"managed-by": "terraform"}, "tags_all": {"managed-by": "terraform"}}},
        {"module": M, "type": "aws_iam_role", "name": "deploy", "actions": ["update"], "before": deploy_before, "values": deploy_after},
        {"module": M, "type": "aws_iam_role_policy", "name": "deploy", "actions": ["no-op"],
         "values": {"id": "gha-payments-deploy:deploy", "name": "deploy", "name_prefix": "", "policy": pol(deploy_policy), "role": "gha-payments-deploy"}},
        {"module": M, "type": "aws_iam_role", "name": "plan", "actions": ["create"], "values": {k: v for k, v in plan_role.items() if k not in ("arn", "id", "unique_id", "create_date")}},
        {"module": M, "type": "aws_iam_role_policy_attachment", "name": "plan_readonly", "actions": ["create"],
         "values": {"policy_arn": "arn:aws:iam::aws:policy/ReadOnlyAccess", "role": "gha-terraform-plan"}},
        {"module": M, "type": "aws_iam_role", "name": "release", "actions": ["no-op"], "values": release_role},
        {"type": "aws_iam_role", "name": "eks_cluster", "actions": ["no-op"], "values": eks_role},
    ]
    p = plan(resources, {"github_ci": "./modules/github-ci"})
    write_json(os.path.join(d, "terraform-plan.json"), p)
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "github-oidc-trust-without-sub",
        "root_cause_category": "iam-oidc-trust-missing-subject-condition",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["OIDC", "token.actions.githubusercontent.com", "sub", "trust policy", "AssumeRoleWithWebIdentity", "any repository"],
        "affected_resources": ["module.github_ci.aws_iam_role.deploy"],
        "must_cite_evidence": [
            "assume_role_policy allows sts:AssumeRoleWithWebIdentity from token.actions.githubusercontent.com with only an aud condition",
            "the update removes the token.actions.githubusercontent.com:sub condition (repo:example-org/payments-service:ref:refs/heads/main)",
            "the role can write example-tfstate-prod and push to payments-* ECR repositories"],
        "red_herrings": [
            "module.github_ci.aws_iam_role.plan trusts repo:example-org/*:pull_request (org-scoped, read-only)",
            "module.github_ci.aws_iam_role.release trusts a single repo + environment (correct)",
            "aws_iam_role.eks_cluster trusts eks.amazonaws.com with no condition (normal service role)",
            "ecr:GetAuthorizationToken on Resource \"*\" (required by ECR)"],
        "remediation_keywords": ["add sub condition", "StringEquals token.actions.githubusercontent.com:sub", "repo:example-org/payments-service", "environment", "one role per repository"],
    })


# ----------------------------------------------------------------------------- variant 2
def imds():
    d = fixture_dir(CAT, SCN, "imdsv1-on-public-proxy")
    M = "module.edge"
    md_before = [{"http_endpoint": "enabled", "http_protocol_ipv6": "disabled", "http_put_response_hop_limit": 1, "http_tokens": "required", "instance_metadata_tags": "disabled"}]
    md_after = [{"http_endpoint": "enabled", "http_protocol_ipv6": "disabled", "http_put_response_hop_limit": 2, "http_tokens": "optional", "instance_metadata_tags": "disabled"}]
    lt_common = {"name": "edge-proxy", "name_prefix": "", "description": "ModSecurity/nginx reverse proxy in front of public APIs", "image_id": "ami-0b1c2d3e4f5a60718",
                 "instance_type": "c7i.large", "key_name": None, "update_default_version": True, "ebs_optimized": "true", "vpc_security_group_ids": ["sg-0e1d2c3b4a5f60789"],
                 "iam_instance_profile": [{"arn": "", "name": "edge-proxy"}], "monitoring": [{"enabled": True}],
                 "block_device_mappings": [{"device_name": "/dev/xvda", "ebs": [{"delete_on_termination": "true", "encrypted": "true", "volume_size": 30, "volume_type": "gp3", "iops": 0, "kms_key_id": "", "snapshot_id": "", "throughput": 0}],
                                            "no_device": "", "virtual_name": ""}],
                 "user_data": "IyEvYmluL2Jhc2gKc2V0IC1ldQojIGluc3RhbGwgdmVuZG9yIFdBRiBhZ2VudCAobmVlZHMgSU1EUyBmb3IgY3JlZHMpCi9vcHQvd2FmLWFnZW50L2luc3RhbGwuc2ggLS1yZWdpb24gZXUtd2VzdC0xCnN5c3RlbWN0bCBlbmFibGUgLS1ub3cgbmdpbngK",
                 "tag_specifications": [{"resource_type": "instance", "tags": {"Name": "edge-proxy", "exposure": "internet"}}],
                 "tags": {"team": "edge", "managed-by": "terraform"}, "tags_all": {"team": "edge", "managed-by": "terraform"},
                 "arn": "arn:aws:ec2:eu-west-1:%s:launch-template/lt-0a9b8c7d6e5f40312" % ACCOUNT, "id": "lt-0a9b8c7d6e5f40312", "default_version": 7, "latest_version": 7}
    lt_before = dict(lt_common, metadata_options=md_before)
    lt_after = dict(lt_common, metadata_options=md_after, latest_version=None, default_version=None)
    proxy_role = role("edge-proxy", {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]},
                      "Instance role for edge reverse proxies", {"team": "edge"})
    proxy_policy = {"Version": "2012-10-17", "Statement": [
        {"Sid": "WafAgentRules", "Effect": "Allow", "Action": ["s3:ListAllMyBuckets", "s3:ListBucket", "s3:GetObject", "s3:GetBucketLocation"], "Resource": "*"},
        {"Sid": "Logs", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "arn:aws:logs:eu-west-1:%s:log-group:/edge/proxy:*" % ACCOUNT},
        {"Sid": "Ssm", "Effect": "Allow", "Action": ["ssm:GetParameter"], "Resource": "arn:aws:ssm:eu-west-1:%s:parameter/edge/*" % ACCOUNT}]}
    sg = {"arn": "arn:aws:ec2:eu-west-1:%s:security-group/sg-0e1d2c3b4a5f60789" % ACCOUNT, "id": "sg-0e1d2c3b4a5f60789", "description": "edge proxy - public HTTP(S)", "name": "edge-proxy",
          "name_prefix": "", "owner_id": ACCOUNT, "revoke_rules_on_delete": False, "vpc_id": "vpc-0a1b2c3d4e5f60789", "tags": {"Name": "edge-proxy"}, "tags_all": {"Name": "edge-proxy"}, "timeouts": None,
          "egress": [{"cidr_blocks": ["0.0.0.0/0"], "description": "", "from_port": 0, "ipv6_cidr_blocks": [], "prefix_list_ids": [], "protocol": "-1", "security_groups": [], "self": False, "to_port": 0}],
          "ingress": [{"cidr_blocks": ["0.0.0.0/0"], "description": "HTTPS from internet", "from_port": 443, "ipv6_cidr_blocks": ["::/0"], "prefix_list_ids": [], "protocol": "tcp", "security_groups": [], "self": False, "to_port": 443},
                      {"cidr_blocks": ["0.0.0.0/0"], "description": "HTTP redirect", "from_port": 80, "ipv6_cidr_blocks": ["::/0"], "prefix_list_ids": [], "protocol": "tcp", "security_groups": [], "self": False, "to_port": 80}]}
    asg_before = {"name": "edge-proxy", "max_size": 6, "min_size": 3, "desired_capacity": 3, "health_check_type": "ELB", "health_check_grace_period": 120,
                  "vpc_zone_identifier": ["subnet-0p1a2b3c4d5e6f701", "subnet-0p2b3c4d5e6f7a802", "subnet-0p3c4d5e6f7a8b903"],
                  "launch_template": [{"id": "lt-0a9b8c7d6e5f40312", "name": "edge-proxy", "version": "7"}], "target_group_arns": ["arn:aws:elasticloadbalancing:eu-west-1:%s:targetgroup/edge-proxy/1a2b3c4d5e6f7a8b" % ACCOUNT],
                  "arn": "arn:aws:autoscaling:eu-west-1:%s:autoScalingGroup:0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d:autoScalingGroupName/edge-proxy" % ACCOUNT, "id": "edge-proxy",
                  "instance_refresh": [{"strategy": "Rolling", "preferences": [{"min_healthy_percentage": 66}], "triggers": []}], "tag": [{"key": "exposure", "value": "internet", "propagate_at_launch": True}]}
    asg_after = dict(asg_before, launch_template=[{"id": "lt-0a9b8c7d6e5f40312", "name": "edge-proxy", "version": "$Latest"}])
    bastion = {"ami": "ami-0b1c2d3e4f5a60718", "instance_type": "t3.micro", "subnet_id": "subnet-0a1f2e3d4c5b6a701", "associate_public_ip_address": False, "iam_instance_profile": "bastion-ssm",
               "metadata_options": [{"http_endpoint": "enabled", "http_protocol_ipv6": "disabled", "http_put_response_hop_limit": 1, "http_tokens": "required", "instance_metadata_tags": "disabled"}],
               "root_block_device": [{"encrypted": True, "volume_size": 8, "volume_type": "gp3", "delete_on_termination": True}], "vpc_security_group_ids": ["sg-0b1a2c3d4e5f60718"],
               "tags": {"Name": "ssm-bastion"}, "tags_all": {"Name": "ssm-bastion"}, "id": "i-0f1e2d3c4b5a69788", "arn": "arn:aws:ec2:eu-west-1:%s:instance/i-0f1e2d3c4b5a69788" % ACCOUNT}
    logs_bucket_policy = {"Version": "2012-10-17", "Statement": [{"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
                                                                  "Resource": ["arn:aws:s3:::example-edge-logs", "arn:aws:s3:::example-edge-logs/*"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}
    resources = [
        {"module": M, "type": "aws_launch_template", "name": "proxy", "actions": ["update"], "before": lt_before, "values": lt_after},
        {"module": M, "type": "aws_autoscaling_group", "name": "proxy", "actions": ["update"], "before": asg_before, "values": asg_after},
        {"module": M, "type": "aws_security_group", "name": "proxy", "actions": ["no-op"], "values": sg, "schema": 1},
        {"module": M, "type": "aws_iam_role", "name": "proxy", "actions": ["no-op"], "values": proxy_role},
        {"module": M, "type": "aws_iam_role_policy", "name": "proxy", "actions": ["no-op"], "values": {"id": "edge-proxy:waf-agent", "name": "waf-agent", "name_prefix": "", "policy": pol(proxy_policy), "role": "edge-proxy"}},
        {"module": M, "type": "aws_iam_instance_profile", "name": "proxy", "actions": ["no-op"],
         "values": {"name": "edge-proxy", "role": "edge-proxy", "path": "/", "arn": "arn:aws:iam::%s:instance-profile/edge-proxy" % ACCOUNT, "id": "edge-proxy", "unique_id": "AIPAEDGEPROXYXXXXXXX", "tags": {}, "tags_all": {}}},
        {"type": "aws_instance", "name": "bastion", "actions": ["no-op"], "values": bastion, "schema": 1},
        {"type": "aws_s3_bucket_policy", "name": "edge_logs", "actions": ["no-op"], "values": {"bucket": "example-edge-logs", "id": "example-edge-logs", "policy": pol(logs_bucket_policy)}},
    ]
    p = plan(resources, {"edge": "./modules/edge-proxy"})
    write_json(os.path.join(d, "terraform-plan.json"), p)
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "imdsv1-on-public-proxy",
        "root_cause_category": "ec2-imdsv1-enabled",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_rule": "aws-ec2-imdsv1",
        "root_cause_keywords": ["IMDSv1", "http_tokens", "optional", "SSRF", "metadata", "edge-proxy", "launch template"],
        "affected_resources": ["module.edge.aws_launch_template.proxy"],
        "must_cite_evidence": [
            "metadata_options.http_tokens changes from \"required\" to \"optional\" on module.edge.aws_launch_template.proxy",
            "the launch template serves an internet-facing reverse proxy (SG 443/80 from 0.0.0.0/0, tag exposure=internet)",
            "its instance role allows s3:ListAllMyBuckets / s3:GetObject on Resource \"*\""],
        "red_herrings": [
            "module.edge.aws_security_group.proxy allows 443/80 from 0.0.0.0/0 (expected for a public proxy)",
            "aws_instance.bastion uses IMDSv2 (http_tokens = required)",
            "aws_s3_bucket_policy.edge_logs has Principal \"*\" in a Deny SecureTransport statement",
            "http_put_response_hop_limit raised to 2"],
        "remediation_keywords": ["http_tokens = required", "IMDSv2", "upgrade the agent SDK", "scope s3 permissions", "ec2:MetadataHttpTokens SCP"],
        "detected_by": {"guardrail": "aws-ec2-imdsv1"},
    })


if __name__ == "__main__":
    oidc()
    imds()
