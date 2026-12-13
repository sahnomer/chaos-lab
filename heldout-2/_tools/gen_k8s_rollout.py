"""heldout2-rollout-blocked: admission-webhook-unreachable, readonly-rootfs-injected."""
import json
import random
from datetime import timedelta
from common import *
from k8s_common import *

CAT, SCN = "kubernetes", "heldout2-rollout-blocked"
REGION = "eu-west-1"


def webhook():
    d = fixture_dir(CAT, SCN, "admission-webhook-unreachable")
    now = dt("2026-12-10T09:40:00Z")
    onset = dt("2026-12-10T09:04:30Z")
    items = []
    sys_new = []
    zones = ["eu-west-1a", "eu-west-1b", "eu-west-1c"]
    for i in range(3):
        n = "ip-10-50-%d-%d.eu-west-1.compute.internal" % (16 + i * 32, 140 + i)
        sys_new.append(n)
        items.append(node(n, zones[i], "m7i.large", iso(dt("2026-12-10T08:41:00Z") + timedelta(minutes=11 * i)),
                          labels={"karpenter.sh/nodepool": "system", "karpenter.sh/capacity-type": "on-demand", "node-role": "system"},
                          taints=[{"key": "CriticalAddonsOnly", "value": "true", "effect": "NoSchedule"}], internal_ip="10.50.%d.%d" % (16 + i * 32, 140 + i)))
    for i in range(9):
        n = "ip-10-50-%d-%d.eu-west-1.compute.internal" % (64 + (i % 3) * 32, 30 + i)
        items.append(node(n, zones[i % 3], "m6i.2xlarge", "2026-12-0%dT06:00:00Z" % (3 + i % 5), labels={"karpenter.sh/nodepool": "general"}, internal_ip="10.50.%d.%d" % (64 + (i % 3) * 32, 30 + i)))
    items.append({"apiVersion": "karpenter.k8s.aws/v1", "kind": "EC2NodeClass", "metadata": {"name": "system", "uid": uid("ec2nc-system"), "creationTimestamp": "2025-05-06T10:00:00Z", "generation": 7,
                  "annotations": {"karpenter.k8s.aws/ec2nodeclass-hash": "1446172409982274911", "karpenter.k8s.aws/ec2nodeclass-hash-version": "v4"},
                  "managedFields": [{"manager": "terraform", "operation": "Apply", "apiVersion": "karpenter.k8s.aws/v1", "time": "2026-12-09T15:33:12Z"}]},
                  "spec": {"amiSelectorTerms": [{"alias": "al2023@v20241213"}], "role": "KarpenterNodeRole-prod-euw1",
                           "subnetSelectorTerms": [{"tags": {"karpenter.sh/discovery": "prod-euw1", "tier": "private"}}],
                           "securityGroupSelectorTerms": [{"tags": {"Name": "eks-prod-euw1-system-nodes"}}],
                           "metadataOptions": {"httpEndpoint": "enabled", "httpPutResponseHopLimit": 1, "httpTokens": "required"}},
                  "status": {"securityGroups": [{"id": "sg-0e7a4c2b9d1f35a68", "name": "eks-prod-euw1-system-nodes"}],
                             "conditions": [{"type": "Ready", "status": "True", "reason": "Ready", "message": "", "lastTransitionTime": "2026-12-09T15:33:20Z"}]}})
    kyv_lab = {"app.kubernetes.io/name": "kyverno", "app.kubernetes.io/component": "admission-controller", "app.kubernetes.io/part-of": "kyverno", "app.kubernetes.io/instance": "kyverno"}
    kyv_spec = {"serviceAccountName": "kyverno-admission-controller", "priorityClassName": "system-cluster-critical",
                "tolerations": [{"key": "CriticalAddonsOnly", "operator": "Exists"}], "nodeSelector": {"node-role": "system"},
                "containers": [{"name": "kyverno", "image": "reg.kyverno.io/kyverno/kyverno:v1.12.6",
                                "args": ["--servicePort=443", "--webhookServerPort=9443", "--autoUpdateWebhooks=true", "--webhookTimeout=10"],
                                "ports": [{"name": "https", "containerPort": 9443, "protocol": "TCP"}, {"name": "metrics-port", "containerPort": 8000, "protocol": "TCP"}],
                                "readinessProbe": {"httpGet": {"path": "/health/readiness", "port": 9443, "scheme": "HTTPS"}, "periodSeconds": 10},
                                "livenessProbe": {"httpGet": {"path": "/health/liveness", "port": 9443, "scheme": "HTTPS"}, "periodSeconds": 30},
                                "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"memory": "384Mi"}}}]}
    items.append(deployment("kyverno", "kyverno-admission-controller", kyv_spec, kyv_lab, 4, 3, "2025-05-06T10:05:00Z", {
        "observedGeneration": 4, "replicas": 3, "updatedReplicas": 3, "readyReplicas": 3, "availableReplicas": 3,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-10T09:04:51Z", "lastTransitionTime": "2026-12-10T09:04:51Z"}]}))
    kimg = "reg.kyverno.io/kyverno/kyverno:v1.12.6"
    kpods = []
    for i, nn in enumerate(sys_new):
        pn = "kyverno-admission-controller-7d6c5b9f8-%s" % podsuffix("ky%d" % i)
        st = iso(dt("2026-12-10T08:44:00Z") + timedelta(minutes=10 * i))
        ip = "10.50.%d.%d" % (16 + i * 32, 200 + i)
        kpods.append((pn, ip, nn))
        items.append(pod("kyverno", pn, "kyverno-admission-controller-7d6c5b9f8", dict(kyv_lab, **{"pod-template-hash": "7d6c5b9f8"}), kyv_spec, nn, st, "Running",
                         [dict(running_status("kyverno", kimg, kimg + "@sha256:" + hexid("kyv", 64), add(st, seconds=6)), name="kyverno")], ip, "10.50.%d.%d" % (16 + i * 32, 140 + i),
                         conditions=ready_conditions(add(st, seconds=20)), qos="Burstable"))
    items.append({"apiVersion": "v1", "kind": "Service", "metadata": {"name": "kyverno-svc", "namespace": "kyverno", "uid": uid("kyvsvc"), "labels": kyv_lab},
                  "spec": {"type": "ClusterIP", "clusterIP": "172.20.77.14", "selector": {"app.kubernetes.io/component": "admission-controller", "app.kubernetes.io/instance": "kyverno", "app.kubernetes.io/part-of": "kyverno"},
                           "ports": [{"name": "https", "port": 443, "protocol": "TCP", "targetPort": "https"}]}})
    items.append({"apiVersion": "discovery.k8s.io/v1", "kind": "EndpointSlice", "metadata": {"name": "kyverno-svc-x7f2k", "namespace": "kyverno", "labels": {"kubernetes.io/service-name": "kyverno-svc"}},
                  "addressType": "IPv4", "ports": [{"name": "https", "port": 9443, "protocol": "TCP"}],
                  "endpoints": [{"addresses": [ip], "conditions": {"ready": True, "serving": True, "terminating": False}, "nodeName": nn, "targetRef": {"kind": "Pod", "namespace": "kyverno", "name": pn}} for pn, ip, nn in kpods]})
    items.append({"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingWebhookConfiguration",
                  "metadata": {"name": "kyverno-resource-validating-webhook-cfg", "uid": uid("vwc"), "labels": {"webhook.kyverno.io/managed-by": "kyverno"}},
                  "webhooks": [
                      {"name": "validate.kyverno.svc-fail", "admissionReviewVersions": ["v1"], "sideEffects": "NoneOnDryRun", "failurePolicy": "Fail", "matchPolicy": "Equivalent", "timeoutSeconds": 10,
                       "clientConfig": {"service": {"name": "kyverno-svc", "namespace": "kyverno", "path": "/validate/fail", "port": 443}, "caBundle": "LS0tLS1CRUdJTi...(truncated)"},
                       "namespaceSelector": {"matchExpressions": [{"key": "kubernetes.io/metadata.name", "operator": "NotIn", "values": ["kube-system", "kyverno"]}]},
                       "rules": [{"apiGroups": [""], "apiVersions": ["v1"], "operations": ["CREATE", "UPDATE"], "resources": ["pods"], "scope": "*"},
                                 {"apiGroups": ["apps"], "apiVersions": ["v1"], "operations": ["CREATE", "UPDATE"], "resources": ["deployments", "statefulsets", "daemonsets"], "scope": "*"}]},
                      {"name": "validate.kyverno.svc-ignore", "admissionReviewVersions": ["v1"], "sideEffects": "NoneOnDryRun", "failurePolicy": "Ignore", "matchPolicy": "Equivalent", "timeoutSeconds": 10,
                       "clientConfig": {"service": {"name": "kyverno-svc", "namespace": "kyverno", "path": "/validate/ignore", "port": 443}, "caBundle": "LS0tLS1CRUdJTi...(truncated)"},
                       "namespaceSelector": {"matchExpressions": [{"key": "kubernetes.io/metadata.name", "operator": "NotIn", "values": ["kube-system", "kyverno"]}]},
                       "rules": [{"apiGroups": ["*"], "apiVersions": ["*"], "operations": ["CREATE", "UPDATE", "DELETE", "CONNECT"], "resources": ["*/*"], "scope": "*"}]}]})
    items.append({"apiVersion": "kyverno.io/v1", "kind": "ClusterPolicy", "metadata": {"name": "require-team-label", "uid": uid("cp-rtl"), "generation": 4,
                  "annotations": {"policies.kyverno.io/title": "Require team label", "policies.kyverno.io/severity": "medium"},
                  "managedFields": [{"manager": "argocd-controller", "operation": "Apply", "apiVersion": "kyverno.io/v1", "time": "2026-12-10T08:30:14Z"}]},
                  "spec": {"validationFailureAction": "Enforce", "background": True, "failurePolicy": "Fail",
                           "rules": [{"name": "check-team", "match": {"any": [{"resources": {"kinds": ["Pod"]}}]},
                                      "validate": {"message": "label `team` is required", "pattern": {"metadata": {"labels": {"team": "?*"}}}}}]},
                  "status": {"conditions": [{"type": "Ready", "status": "True", "reason": "Succeeded", "message": "Ready", "lastTransitionTime": "2026-12-10T08:30:16Z"}],
                             "rulecount": {"validate": 1, "generate": 0, "mutate": 0, "verifyimages": 0}}})
    # victims
    lab = {"app.kubernetes.io/name": "catalog-api", "team": "catalog"}
    cspec = {"containers": [{"name": "app", "image": "%s.dkr.ecr.eu-west-1.amazonaws.com/catalog-api:4.3.0" % ACCOUNT, "resources": {"requests": {"cpu": "500m", "memory": "768Mi"}, "limits": {"memory": "768Mi"}}}]}
    items.append(deployment("catalog", "catalog-api", cspec, lab, 57, 6, "2024-10-01T00:00:00Z", {
        "observedGeneration": 57, "replicas": 6, "updatedReplicas": 0, "readyReplicas": 6, "availableReplicas": 6,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-01T00:00:00Z", "lastTransitionTime": "2026-12-01T00:00:00Z"},
                       {"type": "ReplicaFailure", "status": "True", "reason": "FailedCreate", "message": "Internal error occurred: failed calling webhook \"validate.kyverno.svc-fail\": failed to call webhook: Post \"https://kyverno-svc.kyverno.svc:443/validate/fail?timeout=10s\": context deadline exceeded", "lastUpdateTime": "2026-12-10T09:12:40Z", "lastTransitionTime": "2026-12-10T09:12:40Z"},
                       {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded", "message": "ReplicaSet \"catalog-api-5f7b8c9d6\" has timed out progressing.", "lastUpdateTime": "2026-12-10T09:22:40Z", "lastTransitionTime": "2026-12-10T09:22:40Z"}]},
        managed_by="argocd"))
    items.append(replicaset("catalog", "catalog-api", "5f7b8c9d6", 57, cspec, lab, "2026-12-10T09:12:39Z", 2, 0, change_cause="argocd: catalog-api 4.3.0"))
    wh_err = "Internal error occurred: failed calling webhook \"validate.kyverno.svc-fail\": failed to call webhook: Post \"https://kyverno-svc.kyverno.svc:443/validate/fail?timeout=10s\": context deadline exceeded"
    for ns, rs, first, cnt in (("catalog", "catalog-api-5f7b8c9d6", "2026-12-10T09:12:40Z", 17), ("checkout", "checkout-api-6c9d7b5f4", "2026-12-10T09:06:11Z", 23),
                               ("search", "search-api-84b6c9d7f", "2026-12-10T09:31:02Z", 6)):
        items.append(event(ns, "ReplicaSet", rs, "FailedCreate", "Error creating: " + wh_err, first, iso(now - timedelta(seconds=50)), cnt, source="replicaset-controller", api_version="apps/v1"))
    items.append(event("reporting", "Job", "nightly-export-29421000", "FailedCreate", "Error creating: " + wh_err, "2026-12-10T09:20:00Z", "2026-12-10T09:38:41Z", 6, source="job-controller", api_version="batch/v1"))
    items.append(event("checkout", "HorizontalPodAutoscaler", "checkout-api", "SuccessfulRescale", "New size: 9; reason: cpu resource utilization (percentage of request) above target", "2026-12-10T09:06:10Z", etype="Normal", source="horizontal-pod-autoscaler", api_version="autoscaling/v2"))
    for i, (pn, ip, nn) in enumerate(kpods):
        items.append(event("kyverno", "Pod", pn, "Scheduled", "Successfully assigned kyverno/%s to %s" % (pn, nn), iso(dt("2026-12-10T08:44:00Z") + timedelta(minutes=10 * i)), etype="Normal", source="default-scheduler"))
    for i in range(3):
        old = "ip-10-50-%d-%d.eu-west-1.compute.internal" % (16 + i * 32, 90 + i)
        items.append(event("default", "Node", old, "DisruptionTerminating", "Disrupting Node: Drifted/Replace", iso(dt("2026-12-10T08:43:00Z") + timedelta(minutes=10 * i)), etype="Normal", source="karpenter"))
    write_json(d, "k8s.json", {"items": items})

    # aws.json: SG of the new system nodes vs the cluster SG
    cl_sg, new_sg, gen_sg = "sg-0c1d2e3f4a5b6c7d8", "sg-0e7a4c2b9d1f35a68", "sg-0a9b8c7d6e5f40312"
    aws = {
        "eks:DescribeCluster": {"cluster": {"name": "prod-euw1", "arn": "arn:aws:eks:eu-west-1:%s:cluster/prod-euw1" % ACCOUNT, "version": "1.31", "platformVersion": "eks.18", "status": "ACTIVE",
                                "endpoint": "https://8A1B2C3D4E5F67890ABCDEF123456789.gr7.eu-west-1.eks.amazonaws.com",
                                "resourcesVpcConfig": {"subnetIds": ["subnet-0aa11bb22cc33dd44", "subnet-0bb22cc33dd44ee55", "subnet-0cc33dd44ee55ff66"], "securityGroupIds": [], "clusterSecurityGroupId": cl_sg,
                                                       "vpcId": "vpc-0f1e2d3c4b5a69788", "endpointPublicAccess": False, "endpointPrivateAccess": True}}},
        "ec2:DescribeSecurityGroups": {"SecurityGroups": [
            {"GroupId": cl_sg, "GroupName": "eks-cluster-sg-prod-euw1-1849302311", "Description": "EKS created security group applied to ENI that is attached to EKS Control Plane master nodes, as well as any managed workloads.",
             "VpcId": "vpc-0f1e2d3c4b5a69788", "OwnerId": ACCOUNT,
             "IpPermissions": [{"IpProtocol": "-1", "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": cl_sg, "UserId": ACCOUNT}]},
                               {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "10.50.0.0/16", "Description": "VPC to API"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []}],
             "IpPermissionsEgress": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []}],
             "Tags": [{"Key": "Name", "Value": "eks-cluster-sg-prod-euw1-1849302311"}, {"Key": "aws:eks:cluster-name", "Value": "prod-euw1"}]},
            {"GroupId": new_sg, "GroupName": "eks-prod-euw1-system-nodes", "Description": "system node pool (karpenter) - least privilege", "VpcId": "vpc-0f1e2d3c4b5a69788", "OwnerId": ACCOUNT,
             "IpPermissions": [
                 {"IpProtocol": "-1", "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": new_sg, "UserId": ACCOUNT, "Description": "node to node"}]},
                 {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": cl_sg, "UserId": ACCOUNT, "Description": "control plane to node 443"}]},
                 {"IpProtocol": "tcp", "FromPort": 10250, "ToPort": 10250, "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": cl_sg, "UserId": ACCOUNT, "Description": "control plane to kubelet"}]},
                 {"IpProtocol": "-1", "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": gen_sg, "UserId": ACCOUNT, "Description": "general nodes to system nodes"}]}],
             "IpPermissionsEgress": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []}],
             "Tags": [{"Key": "Name", "Value": "eks-prod-euw1-system-nodes"}, {"Key": "managed-by", "Value": "terraform"}, {"Key": "change", "Value": "PLAT-1290 least-privilege node SGs"}]}]},
    }
    write_json(d, "aws.json", aws)
    tf = assumed_role("terraform-platform-apply", "gitlab-ci-88213", created="2026-12-09T15:20:00Z")
    ct = [
        ct_record("2026-12-09T15:31:02Z", "ec2.amazonaws.com", "CreateSecurityGroup", REGION, tf, {"groupName": "eks-prod-euw1-system-nodes", "groupDescription": "system node pool (karpenter) - least privilege", "vpcId": "vpc-0f1e2d3c4b5a69788"},
                  {"_return": True, "groupId": new_sg}, user_agent="APN/1.0 HashiCorp/1.0 Terraform/1.9.8 terraform-provider-aws/5.80.0"),
        ct_record("2026-12-09T15:31:04Z", "ec2.amazonaws.com", "AuthorizeSecurityGroupIngress", REGION, tf, {"groupId": new_sg, "ipPermissions": {"items": [
            {"ipProtocol": "tcp", "fromPort": 443, "toPort": 443, "groups": {"items": [{"groupId": cl_sg, "description": "control plane to node 443"}]}}]}}, {"_return": True}, user_agent="APN/1.0 HashiCorp/1.0 Terraform/1.9.8 terraform-provider-aws/5.80.0"),
        ct_record("2026-12-09T15:31:05Z", "ec2.amazonaws.com", "AuthorizeSecurityGroupIngress", REGION, tf, {"groupId": new_sg, "ipPermissions": {"items": [
            {"ipProtocol": "tcp", "fromPort": 10250, "toPort": 10250, "groups": {"items": [{"groupId": cl_sg, "description": "control plane to kubelet"}]}}]}}, {"_return": True}, user_agent="APN/1.0 HashiCorp/1.0 Terraform/1.9.8 terraform-provider-aws/5.80.0"),
        ct_record("2026-12-09T15:31:05Z", "ec2.amazonaws.com", "AuthorizeSecurityGroupIngress", REGION, tf, {"groupId": new_sg, "ipPermissions": {"items": [
            {"ipProtocol": "-1", "groups": {"items": [{"groupId": gen_sg, "description": "general nodes to system nodes"}, {"groupId": new_sg, "description": "node to node"}]}}]}}, {"_return": True}, user_agent="APN/1.0 HashiCorp/1.0 Terraform/1.9.8 terraform-provider-aws/5.80.0"),
    ]
    kr = assumed_role("KarpenterControllerRole-prod-euw1", "1765356000000000000", created="2026-12-10T08:00:00Z")
    for i in range(3):
        t = iso(dt("2026-12-10T08:41:00Z") + timedelta(minutes=11 * i))
        ct.append(ct_record(t, "ec2.amazonaws.com", "CreateFleet", REGION, kr, {"CreateFleetRequest": {"Type": "instant", "TargetCapacitySpecification": {"TotalTargetCapacity": 1, "DefaultTargetCapacityType": "on-demand"},
                                "LaunchTemplateConfigs": {"LaunchTemplateSpecification": {"LaunchTemplateName": "karpenter.k8s.aws/1446172409982274911", "Version": "$Latest"}, "tag": 1}}},
                            {"CreateFleetResponse": {"fleetInstanceSet": {"item": {"instanceIds": {"item": "i-0%s" % hexid("sysnode%d" % i, 16)}, "instanceType": "m7i.large", "lifecycle": "on-demand"}}}}, user_agent="aws-sdk-go-v2/1.32.6 karpenter.sh-1.1.1"))
        ct.append(ct_record(add(t, seconds=-40), "ec2.amazonaws.com", "TerminateInstances", REGION, kr, {"instancesSet": {"items": [{"instanceId": "i-0%s" % hexid("oldsys%d" % i, 16)}]}}, None, user_agent="aws-sdk-go-v2/1.32.6 karpenter.sh-1.1.1"))
    ct.append(ct_record("2026-12-10T08:31:00Z", "sts.amazonaws.com", "AssumeRoleWithWebIdentity", REGION, {"type": "WebIdentityUser", "principalId": "arn:aws:iam::%s:oidc-provider/oidc.eks.eu-west-1.amazonaws.com/id/8A1B2C3D4E5F67890ABCDEF123456789:sts.amazonaws.com:system:serviceaccount:argocd:argocd-application-controller" % ACCOUNT, "userName": "system:serviceaccount:argocd:argocd-application-controller"},
                        {"roleArn": "arn:aws:iam::%s:role/argocd-controller" % ACCOUNT, "roleSessionName": "argocd"}, None, read_only=True, management=False))
    write_jsonl(d, "cloudtrail.jsonl", ct)

    L = [log("2026-12-09T15:30:41Z", "ci/gitlab/platform-eks", "info", "terraform apply (PLAT-1290 least-privilege node SGs): + aws_security_group.system_nodes, ~ kubectl_manifest.ec2nodeclass_system (securityGroupSelectorTerms: aws:eks:cluster-name=prod-euw1 -> Name=eks-prod-euw1-system-nodes)"),
         log("2026-12-10T08:30:14Z", "argocd/application-controller", "info", "app=platform-policies sync: ClusterPolicy require-team-label validationFailureAction Audit -> Enforce"),
         log("2026-12-10T09:06:11Z", "argocd/application-controller", "warning", "app=checkout HPA scale to 9 replicas: 0 new pods created")]
    for i in range(3):
        t = dt("2026-12-10T08:42:30Z") + timedelta(minutes=10 * i)
        L.append(log(iso(t), "karpenter/karpenter-5c7d9b8f6-vw2kd/controller", "info", json.dumps({"level": "INFO", "time": iso_ms(t), "logger": "controller", "message": "disrupting nodeclaim(s) via replace, terminating 1 nodes (2 pods) ip-10-50-%d-%d.eu-west-1.compute.internal/m6i.large/on-demand and replacing with on-demand node from types m7i.large, m6i.large" % (16 + i * 32, 90 + i), "controller": "disruption", "decision": "replace", "reason": "drifted"})))
    for i, (pn, ip, nn) in enumerate(kpods):
        t0 = dt("2026-12-10T08:44:06Z") + timedelta(minutes=10 * i)
        L.append(log(iso(t0), "kyverno/%s/kyverno" % pn, "info", "setup \"msg\"=\"starting webhook server\" \"addr\"=\":9443\""))
        L.append(log(iso(t0 + timedelta(seconds=9)), "kyverno/%s/kyverno" % pn, "info", "webhooks/server \"msg\"=\"leader election\" \"id\"=\"%s\"" % pn))
    for k in range(18):
        t = dt("2026-12-10T08:00:00Z") + timedelta(minutes=3 * k)
        L.append(log(iso(t), "kyverno/kyverno-admission-controller-7d6c5b9f8-old%d/kyverno" % (k % 3), "info", "webhooks/resource/validate \"msg\"=\"admission request\" \"kind\"=\"Pod\" \"namespace\"=\"checkout\" \"operation\"=\"CREATE\" \"latency\"=\"%dms\"" % (3 + k % 7)))
    for k in range(18):
        t = dt("2026-12-10T08:45:10Z") + timedelta(minutes=3 * k)
        L.append(log(iso(t), "eks-control-plane/kube-apiserver", "warning", "Failed calling webhook, failing closed validate.kyverno.svc-fail: failed calling webhook \"validate.kyverno.svc-fail\": failed to call webhook: Post \"https://kyverno-svc.kyverno.svc:443/validate/fail?timeout=10s\": context deadline exceeded"))
    write_jsonl(d, "logs.jsonl", L)

    ms = []
    t = dt("2026-12-10T08:00:00Z")
    req, rej, lat, kreq = [], [], [], []
    moves = [dt("2026-12-10T08:44:20Z"), dt("2026-12-10T08:54:20Z"), onset]
    while t <= now:
        frac = sum(1 for m in moves if t >= m) / 3.0   # share of kyverno endpoints on the new nodes
        tot = 4.1 + random.Random(unix(t)).uniform(-0.5, 0.6)
        req.append((unix(t), round(tot * (1 - frac), 2)))
        rej.append((unix(t), round(tot * frac, 2)))
        lat.append((unix(t), 10.0 if frac > 0 else round(0.004 + random.Random(unix(t) + 2).uniform(0, 0.003), 4)))
        t += timedelta(minutes=1)
    ms.append(series("kyverno_admission_requests_total:rate1m", {"resource_kind": "Pod", "resource_request_operation": "create"}, req))
    ms.append(series("apiserver_admission_webhook_rejection_count:rate1m", {"name": "validate.kyverno.svc-fail", "type": "validating", "operation": "CREATE", "error_type": "calling_webhook_error", "rejection_code": "500"}, rej))
    ms.append(series("apiserver_admission_webhook_admission_duration_seconds:p99", {"name": "validate.kyverno.svc-fail", "type": "validating", "operation": "CREATE"}, lat))
    write_json(d, "metrics.json", {"series": ms})
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "admission-webhook-unreachable",
        "root_cause_category": "admission-webhook-unreachable",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "undetermined",
        "root_cause_keywords": ["validating webhook", "kyverno", "failurePolicy: Fail", "context deadline exceeded", "security group", "9443", "control plane", "system nodes"],
        "affected_resources": ["validatingwebhookconfiguration/kyverno-resource-validating-webhook-cfg", "deployment/kyverno-admission-controller", "sg-0e7a4c2b9d1f35a68"],
        "must_cite_evidence": [
            "failed calling webhook \"validate.kyverno.svc-fail\" ... context deadline exceeded",
            "failurePolicy Fail on validate.kyverno.svc-fail",
            "kyverno pods are Running and Ready but were moved to new system nodes between 08:44 and 09:04, and failures grow with each move",
            "the new system node security group only allows 443 and 10250 from the cluster security group, not the webhook port 9443",
            "kyverno admission requests drop to zero at 09:04"],
        "red_herrings": [
            "ClusterPolicy require-team-label switched from Audit to Enforce at 08:30 (a policy denial would say 'admission webhook ... denied the request', not a timeout)",
            "checkout HPA scale-up to 9 replicas",
            "catalog-api 4.3.0 rollout"],
        "remediation_keywords": ["allow 9443 from the cluster security group", "control plane to webhook port", "failurePolicy Ignore", "revert the EC2NodeClass security group", "alert on webhook rejections"],
    })


def readonly_rootfs():
    d = fixture_dir(CAT, SCN, "readonly-rootfs-injected")
    now = dt("2026-12-10T10:20:00Z")
    ns, name = "storefront", "storefront-web"
    items = []
    items.append({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns, "uid": uid("ns-sf"), "creationTimestamp": "2023-04-02T09:00:00Z",
                  "labels": {"kubernetes.io/metadata.name": ns, "team": "web", "security-baseline": "enforced", "pod-security.kubernetes.io/warn": "restricted"},
                  "managedFields": [{"manager": "argocd-controller", "operation": "Apply", "apiVersion": "v1", "time": "2026-12-08T16:12:09Z"}]},
                  "status": {"phase": "Active"}})
    items.append({"apiVersion": "kyverno.io/v1", "kind": "ClusterPolicy", "metadata": {"name": "add-default-securitycontext", "uid": uid("cp-adsc"), "creationTimestamp": "2026-11-24T10:00:00Z", "generation": 3,
                  "annotations": {"policies.kyverno.io/title": "Add default securityContext", "policies.kyverno.io/category": "Security baseline wave 2",
                                  "policies.kyverno.io/description": "Adds a hardened container securityContext to Pods in namespaces labelled security-baseline=enforced when the workload does not set one."},
                  "managedFields": [{"manager": "argocd-controller", "operation": "Apply", "apiVersion": "kyverno.io/v1", "time": "2026-12-08T16:10:41Z"}]},
                  "spec": {"background": False, "rules": [{"name": "add-readonly-rootfs",
                           "match": {"any": [{"resources": {"kinds": ["Pod"], "namespaceSelector": {"matchLabels": {"security-baseline": "enforced"}}}}]},
                           "mutate": {"patchStrategicMerge": {"spec": {"containers": [{"(name)": "*", "securityContext": {"+(allowPrivilegeEscalation)": False, "+(readOnlyRootFilesystem)": True, "+(capabilities)": {"drop": ["ALL"]}}}]}}}}]},
                  "status": {"conditions": [{"type": "Ready", "status": "True", "reason": "Succeeded", "message": "Ready", "lastTransitionTime": "2026-12-08T16:10:43Z"}]}})
    labels = {"app.kubernetes.io/name": name, "team": "web"}

    def spec(tag):
        return {"containers": [{"name": "nginx", "image": "%s.dkr.ecr.eu-west-1.amazonaws.com/storefront-web:%s" % (ACCOUNT, tag),
                                "ports": [{"containerPort": 8080, "name": "http"}],
                                "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"memory": "256Mi"}},
                                "readinessProbe": {"httpGet": {"path": "/healthz", "port": "http"}, "periodSeconds": 5},
                                "volumeMounts": [{"name": "nginx-conf", "mountPath": "/etc/nginx/conf.d"}]}],
                "volumes": [{"name": "nginx-conf", "configMap": {"name": "storefront-nginx"}}]}

    def mutated(tag):
        s = spec(tag)
        s["containers"][0]["securityContext"] = {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True, "capabilities": {"drop": ["ALL"]}}
        return s

    items.append(deployment(ns, name, spec("2026.12.2"), labels, 88, 4, "2023-04-02T09:10:00Z", {
        "observedGeneration": 88, "replicas": 5, "updatedReplicas": 2, "readyReplicas": 3, "availableReplicas": 3, "unavailableReplicas": 2,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-10T09:41:00Z", "lastTransitionTime": "2026-12-10T09:41:00Z"},
                       {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded", "message": "ReplicaSet \"storefront-web-7c5d9f8b6\" has timed out progressing.", "lastUpdateTime": "2026-12-10T09:50:40Z", "lastTransitionTime": "2026-12-10T09:50:40Z"}]},
        managed_by="argocd"))
    items.append(replicaset(ns, name, "6b8c7d9f5", 87, spec("2026.12.1"), labels, "2026-12-03T11:00:00Z", 3, 3, change_cause="argocd: storefront-web 2026.12.1"))
    items.append(replicaset(ns, name, "7c5d9f8b6", 88, spec("2026.12.2"), labels, "2026-12-10T09:40:38Z", 2, 0, change_cause="argocd: storefront-web 2026.12.2"))
    items.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "storefront-nginx", "namespace": ns, "uid": uid("sfng"),
                  "managedFields": [{"manager": "argocd-controller", "operation": "Apply", "apiVersion": "v1", "time": "2026-12-10T09:40:37Z"}]},
                  "data": {"default.conf": "server {\n  listen 8080;\n  http2 on;\n  root /usr/share/nginx/html;\n  gzip on;\n  gzip_types text/css application/javascript application/json image/svg+xml;\n  location /healthz { return 200 'ok'; }\n  location / { try_files $uri /index.html; }\n}\n"}})
    img_old = "%s.dkr.ecr.eu-west-1.amazonaws.com/storefront-web:2026.12.1" % ACCOUNT
    img_new = "%s.dkr.ecr.eu-west-1.amazonaws.com/storefront-web:2026.12.2" % ACCOUNT
    for i in range(3):
        pn = "%s-6b8c7d9f5-%s" % (name, podsuffix("sfo%d" % i))
        st = iso(dt("2026-12-03T11:00:20Z") + timedelta(seconds=30 * i))
        items.append(pod(ns, pn, name + "-6b8c7d9f5", dict(labels, **{"pod-template-hash": "6b8c7d9f5"}), spec("2026.12.1"), "ip-10-60-%d-%d.eu-west-1.compute.internal" % (20 + i * 32, 11 + i), st, "Running",
                         [dict(running_status("nginx", img_old, img_old + "@sha256:" + hexid("sfo", 64), st), name="nginx")], "10.60.%d.%d" % (20 + i * 32, 101 + i), "10.60.%d.%d" % (20 + i * 32, 11 + i),
                         conditions=ready_conditions(st)))
    ann = {"policies.kyverno.io/last-applied-patches": "add-default-securitycontext.add-readonly-rootfs.kyverno.io: added /spec/containers/0/securityContext\n"}
    for i in range(2):
        pn = "%s-7c5d9f8b6-%s" % (name, podsuffix("sfn%d" % i))
        st = iso(dt("2026-12-10T09:40:39Z") + timedelta(seconds=25 * i))
        lt = terminated("Error", 1, iso(now - timedelta(minutes=3, seconds=40 + i * 50)), iso(now - timedelta(minutes=3, seconds=39 + i * 50)))
        cs = waiting_status("nginx", img_new, "CrashLoopBackOff", "back-off 5m0s restarting failed container=nginx pod=%s_%s(%s)" % (pn, ns, uid(ns + pn)), 9 - i, lt, img_new + "@sha256:" + hexid("sfn", 64))
        nn = "ip-10-60-%d-%d.eu-west-1.compute.internal" % (52 + i * 32, 41 + i)
        items.append(pod(ns, pn, name + "-7c5d9f8b6", dict(labels, **{"pod-template-hash": "7c5d9f8b6"}), mutated("2026.12.2"), nn, st, "Running", [cs], "10.60.%d.%d" % (52 + i * 32, 140 + i), "10.60.%d.%d" % (52 + i * 32, 41 + i),
                         conditions=ready_conditions(st, False, message="containers with unready status: [nginx]"), annotations=ann))
        items.append(event(ns, "Pod", pn, "BackOff", "Back-off restarting failed container nginx in pod %s_%s(%s)" % (pn, ns, uid(ns + pn)), add(st, seconds=20), iso(now - timedelta(seconds=30)), 41, host=nn, field_path="spec.containers{nginx}"))
        items.append(event(ns, "Pod", pn, "Pulled", "Successfully pulled image \"%s\" in 1.913s (1.913s including waiting). Image size: 21394411 bytes." % img_new, add(st, seconds=3), etype="Normal", host=nn))
        items.append(event(ns, "Pod", pn, "Created", "Created container: nginx", add(st, seconds=4), iso(now - timedelta(minutes=3, seconds=40)), 10 - i, etype="Normal", host=nn))
    items.append(event(ns, "Deployment", name, "ScalingReplicaSet", "Scaled up replica set storefront-web-7c5d9f8b6 from 0 to 1", "2026-12-10T09:40:38Z", etype="Normal", source="deployment-controller", api_version="apps/v1"))
    items.append(event(ns, "Deployment", name, "ScalingReplicaSet", "Scaled down replica set storefront-web-6b8c7d9f5 from 4 to 3", "2026-12-10T09:40:39Z", etype="Normal", source="deployment-controller", api_version="apps/v1"))
    items.append(event(ns, "Deployment", name, "ScalingReplicaSet", "Scaled up replica set storefront-web-7c5d9f8b6 from 1 to 2", "2026-12-10T09:40:39Z", etype="Normal", source="deployment-controller", api_version="apps/v1"))
    write_json(d, "k8s.json", {"items": items})
    L = [log("2026-12-08T16:10:41Z", "argocd/application-controller", "info", "app=platform-policies sync: ClusterPolicy add-default-securitycontext configured (wave 2 namespaces: storefront, content, cms)"),
         log("2026-12-08T16:12:09Z", "argocd/application-controller", "info", "app=platform-namespaces sync: Namespace storefront labels +security-baseline=enforced"),
         log("2026-12-10T09:40:37Z", "argocd/application-controller", "info", "app=storefront-web sync: image 2026.12.1 -> 2026.12.2 (\"bump @storefront/ui to 14.2\"), ConfigMap storefront-nginx: gzip_types += image/svg+xml")]
    for i in range(3):
        pn = "%s-6b8c7d9f5-%s" % (name, podsuffix("sfo%d" % i))
        L.append(log(iso(dt("2026-12-03T11:00:21Z") + timedelta(seconds=30 * i)), "%s/%s/nginx" % (ns, pn), "warning", "nginx: [warn] the \"listen ... http2\" directive is deprecated, use the \"http2\" directive instead in /etc/nginx/conf.d/default.conf:2"))
        for k in range(6):
            L.append(log(iso(now - timedelta(minutes=55 - 9 * k, seconds=i * 7)), "%s/%s/nginx" % (ns, pn), "info", "10.60.%d.%d - - [10/Dec/2026:%s +0000] \"GET /products/winter-sale HTTP/1.1\" 200 18233 \"-\" \"Mozilla/5.0\"" % (64, 5 + k, (now - timedelta(minutes=55 - 9 * k)).strftime("%H:%M:%S"))))
    for i in range(2):
        pn = "%s-7c5d9f8b6-%s" % (name, podsuffix("sfn%d" % i))
        t = dt("2026-12-10T09:40:43Z") + timedelta(seconds=25 * i)
        for r in range(10 - i):
            t = t + timedelta(seconds=min(300, 10 * 2 ** r))
            if t > now:
                break
            src = "%s/%s/nginx" % (ns, pn)
            L.append(log(iso(t), src, "info", "/docker-entrypoint.sh: /docker-entrypoint.d/ is not empty, will attempt to perform configuration"))
            L.append(log(iso(t), src, "info", "10-listen-on-ipv6-by-default.sh: info: can not modify /etc/nginx/conf.d/default.conf (read-only file system?)"))
            L.append(log(iso(t), src, "info", "/docker-entrypoint.sh: Configuration complete; ready for start up"))
            L.append(log(iso(t), src, "warning", "nginx: [warn] the \"listen ... http2\" directive is deprecated, use the \"http2\" directive instead in /etc/nginx/conf.d/default.conf:2"))
            L.append(log(iso(t), src, "error", "nginx: [emerg] mkdir() \"/var/cache/nginx/client_temp\" failed (30: Read-only file system)"))
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "readonly-rootfs-injected",
        "root_cause_category": "readonly-rootfs-injected-by-policy",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "application-crash",
        "root_cause_keywords": ["readOnlyRootFilesystem", "kyverno", "mutate", "add-default-securitycontext", "/var/cache/nginx", "Read-only file system", "security-baseline"],
        "affected_resources": ["deployment/storefront-web", "clusterpolicy/add-default-securitycontext"],
        "must_cite_evidence": [
            "mkdir() \"/var/cache/nginx/client_temp\" failed (30: Read-only file system)",
            "the new pods have securityContext.readOnlyRootFilesystem true but the Deployment and ReplicaSet templates do not",
            "policies.kyverno.io/last-applied-patches: add-default-securitycontext.add-readonly-rootfs",
            "namespace storefront labelled security-baseline=enforced on 2026-12-08, after the old pods were created",
            "old ReplicaSet pods (created 2026-12-03, before the policy) keep running"],
        "red_herrings": [
            "image bump 2026.12.1 -> 2026.12.2 in the same sync",
            "ConfigMap storefront-nginx gzip_types change in the same sync",
            "nginx 'listen ... http2 directive is deprecated' warning (present in healthy pods too)"],
        "remediation_keywords": ["emptyDir for /var/cache/nginx", "writable /tmp and /run", "nginx-unprivileged", "policy exclusion", "test mutating policies against workloads"],
    })


if __name__ == "__main__":
    webhook()
    readonly_rootfs()
