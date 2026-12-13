"""heldout2-image-pull-failing: pull-secret-in-other-namespace, ecr-kms-grant-revoked."""
import json
from datetime import timedelta
from common import *
from k8s_common import *

CAT, SCN = "kubernetes", "heldout2-image-pull-failing"


def secret_meta(ns, name, typ, created, updated=None):
    m = {"name": name, "namespace": ns, "uid": uid(ns + name), "creationTimestamp": created}
    if updated:
        m["managedFields"] = [{"manager": "external-secrets", "operation": "Update", "apiVersion": "v1", "time": updated}]
    return {"apiVersion": "v1", "kind": "Secret", "metadata": m, "type": typ, "data": {"(redacted)": ""}}


def pull_secret():
    d = fixture_dir(CAT, SCN, "pull-secret-in-other-namespace")
    now = dt("2026-12-10T09:20:00Z")
    img = "harbor.example.com/integrations/edi-gateway:4.2.1"
    envoy = "docker.io/envoyproxy/envoy:v1.32.1"
    items = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "partner-sync", "uid": uid("ns-ps"), "creationTimestamp": "2026-12-09T15:02:11Z",
              "labels": {"kubernetes.io/metadata.name": "partner-sync", "team": "integrations"}}, "status": {"phase": "Active"}},
             {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "integrations", "uid": uid("ns-int"), "creationTimestamp": "2022-05-17T08:00:00Z",
              "labels": {"kubernetes.io/metadata.name": "integrations", "team": "integrations"}}, "status": {"phase": "Active"}},
             secret_meta("integrations", "harbor-robot-integrations", "kubernetes.io/dockerconfigjson", "2023-01-10T10:00:00Z", "2026-12-04T11:30:02Z"),
             secret_meta("integrations", "edi-gateway-tls", "kubernetes.io/tls", "2024-03-01T10:00:00Z"),
             secret_meta("partner-sync", "edi-gateway-tls", "kubernetes.io/tls", "2026-12-09T15:02:40Z"),
             secret_meta("partner-sync", "edi-gateway-as2-keys", "Opaque", "2026-12-09T15:02:40Z"),
             {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "edi-gateway", "namespace": "partner-sync", "uid": uid("sa-ps"), "creationTimestamp": "2026-12-09T15:02:40Z"}},
             {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "edi-gateway", "namespace": "integrations", "uid": uid("sa-int"), "creationTimestamp": "2022-05-17T08:00:00Z"},
              "imagePullSecrets": [{"name": "harbor-robot-integrations"}]}]
    lab = {"app.kubernetes.io/name": "edi-gateway", "app.kubernetes.io/instance": "edi-gateway-partner"}

    def spec():
        return {"serviceAccountName": "edi-gateway", "imagePullSecrets": [{"name": "harbor-robot-integrations"}],
                "containers": [{"name": "gateway", "image": img, "ports": [{"containerPort": 4080, "name": "as2"}],
                                "resources": {"requests": {"cpu": "250m", "memory": "512Mi"}, "limits": {"memory": "512Mi"}},
                                "volumeMounts": [{"name": "tls", "mountPath": "/etc/edi/tls"}]},
                               {"name": "envoy", "image": envoy, "args": ["-c", "/etc/envoy/envoy.yaml"], "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"memory": "128Mi"}}}],
                "volumes": [{"name": "tls", "secret": {"secretName": "edi-gateway-tls"}}]}
    items.append(deployment("partner-sync", "edi-gateway", spec(), lab, 1, 2, "2026-12-09T15:02:41Z", {
        "observedGeneration": 1, "replicas": 2, "updatedReplicas": 2, "unavailableReplicas": 2,
        "conditions": [{"type": "Available", "status": "False", "reason": "MinimumReplicasUnavailable", "message": "Deployment does not have minimum availability.", "lastUpdateTime": "2026-12-09T15:02:41Z", "lastTransitionTime": "2026-12-09T15:02:41Z"},
                       {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded", "message": "ReplicaSet \"edi-gateway-59d8c7b6f4\" has timed out progressing.", "lastUpdateTime": "2026-12-09T15:12:42Z", "lastTransitionTime": "2026-12-09T15:12:42Z"}]}))
    items.append(replicaset("partner-sync", "edi-gateway", "59d8c7b6f4", 1, spec(), lab, "2026-12-09T15:02:41Z", 2, 0))
    lab_old = {"app.kubernetes.io/name": "edi-gateway", "app.kubernetes.io/instance": "edi-gateway"}
    old_spec = spec()
    items.append(deployment("integrations", "edi-gateway", old_spec, lab_old, 41, 1, "2022-05-17T08:05:00Z", {
        "observedGeneration": 41, "replicas": 1, "updatedReplicas": 1, "readyReplicas": 1, "availableReplicas": 1,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-10T06:12:40Z", "lastTransitionTime": "2026-12-10T06:12:40Z"}]},
        annotations={"edi.example.com/decommission": "after partner-sync cutover (INT-982)"}))
    pull_msg = ("Failed to pull image \"%s\": failed to pull and unpack image \"%s\": failed to resolve reference \"%s\": pull access denied, "
                "repository does not exist or may require authorization: server message: insufficient_scope: authorization failed") % (img, img, img)
    for i in range(2):
        pn = "edi-gateway-59d8c7b6f4-%s" % podsuffix("edi%d" % i)
        nn = "ip-10-70-%d-%d.eu-central-1.compute.internal" % (24 + 32 * i, 51 + i)
        st = add("2026-12-09T15:02:42Z", seconds=i)
        items.append(pod("partner-sync", pn, "edi-gateway-59d8c7b6f4", dict(lab, **{"pod-template-hash": "59d8c7b6f4"}), spec(), nn, st, "Pending",
                         [waiting_status("gateway", img, "ImagePullBackOff", "Back-off pulling image \"%s\"" % img),
                          dict(running_status("envoy", envoy, "docker.io/envoyproxy/envoy@sha256:" + hexid("envoy", 64), add(st, seconds=9)), name="envoy")],
                         "10.70.%d.%d" % (24 + 32 * i, 160 + i), "10.70.%d.%d" % (24 + 32 * i, 51 + i),
                         conditions=ready_conditions(st, False, message="containers with unready status: [gateway]")))
        items += [event("partner-sync", "Pod", pn, "FailedToRetrieveImagePullSecret", "Unable to retrieve some image pull secrets (harbor-robot-integrations); attempting to pull the image may not succeed.", add(st, seconds=2), iso(now - timedelta(minutes=2)), 212, host=nn),
                  event("partner-sync", "Pod", pn, "Pulling", "Pulling image \"%s\"" % img, add(st, seconds=2), iso(now - timedelta(minutes=2)), 211, etype="Normal", host=nn, field_path="spec.containers{gateway}"),
                  event("partner-sync", "Pod", pn, "Failed", pull_msg, add(st, seconds=3), iso(now - timedelta(minutes=2)), 211, host=nn, field_path="spec.containers{gateway}"),
                  event("partner-sync", "Pod", pn, "Failed", "Error: ErrImagePull", add(st, seconds=3), iso(now - timedelta(minutes=2)), 211, host=nn, field_path="spec.containers{gateway}"),
                  event("partner-sync", "Pod", pn, "BackOff", "Back-off pulling image \"%s\"" % img, add(st, seconds=20), iso(now - timedelta(seconds=20)), 4630, etype="Normal", host=nn, field_path="spec.containers{gateway}"),
                  event("partner-sync", "Pod", pn, "Failed", "Error: ImagePullBackOff", add(st, seconds=20), iso(now - timedelta(seconds=20)), 4630, host=nn, field_path="spec.containers{gateway}"),
                  event("partner-sync", "Pod", pn, "Pulled", "Successfully pulled image \"%s\" in 3.212s (3.212s including waiting). Image size: 61204833 bytes." % envoy, add(st, seconds=8), etype="Normal", host=nn, field_path="spec.containers{envoy}")]
    opn = "edi-gateway-6f7c9d8b5-%s" % podsuffix("ediold")
    onode = "ip-10-70-88-19.eu-central-1.compute.internal"
    items.append(pod("integrations", opn, "edi-gateway-6f7c9d8b5", dict(lab_old, **{"pod-template-hash": "6f7c9d8b5"}), old_spec, onode, "2026-12-10T06:11:58Z", "Running",
                     [dict(running_status("gateway", img, "harbor.example.com/integrations/edi-gateway@sha256:" + hexid("edi", 64), "2026-12-10T06:12:31Z"), name="gateway"),
                      dict(running_status("envoy", envoy, "docker.io/envoyproxy/envoy@sha256:" + hexid("envoy", 64), "2026-12-10T06:12:33Z"), name="envoy")],
                     "10.70.88.140", "10.70.88.19", conditions=ready_conditions("2026-12-10T06:12:40Z")))
    items.append(event("integrations", "Pod", opn, "Pulled", "Successfully pulled image \"%s\" in 4.881s (4.881s including waiting). Image size: 188412093 bytes." % img, "2026-12-10T06:12:30Z", etype="Normal", host=onode, field_path="spec.containers{gateway}"))
    items.append(event("integrations", "Pod", opn, "Scheduled", "Successfully assigned integrations/%s to %s" % (opn, onode), "2026-12-10T06:11:58Z", etype="Normal", source="default-scheduler"))
    items.append(event("default", "Node", "ip-10-70-88-19.eu-central-1.compute.internal", "RegisteredNode", "Node ip-10-70-88-19.eu-central-1.compute.internal event: Registered Node ip-10-70-88-19.eu-central-1.compute.internal in Controller", "2026-12-10T06:10:44Z", etype="Normal", source="node-controller"))
    write_json(d, "k8s.json", {"items": items})
    L = [log("2026-12-04T11:29:55Z", "harbor/core", "info", "audit: operator=admin@example.com operation=update resource=robot$integrations+k8s-pull secret refreshed (90-day rotation)"),
         log("2026-12-04T11:30:02Z", "external-secrets/external-secrets-7b9c8d6f5-2qk8n/external-secrets", "info", "reconciled ExternalSecret integrations/harbor-robot-integrations: secret updated"),
         log("2026-12-09T15:02:10Z", "ci/gitlab/integrations/edi-gateway", "info", "helm upgrade --install edi-gateway-partner charts/edi-gateway -n partner-sync --create-namespace -f values-partner.yaml (INT-982 split partner traffic into its own namespace)"),
         log("2026-12-09T15:02:40Z", "ci/gitlab/integrations/edi-gateway", "info", "kubectl apply -n partner-sync -f secrets/edi-gateway-tls.yaml -f secrets/edi-gateway-as2-keys.yaml"),
         log("2026-12-09T15:12:43Z", "ci/gitlab/integrations/edi-gateway", "warning", "helm --wait timed out: deployment partner-sync/edi-gateway not ready (0/2); pipeline marked allow_failure"),
         log("2026-12-10T08:55:12Z", "harbor/core", "warning", "unauthorized: anonymous pull of integrations/edi-gateway denied (project integrations is private) from 10.70.24.51"),
         log("2026-12-10T08:55:40Z", "harbor/core", "warning", "unauthorized: anonymous pull of integrations/edi-gateway denied (project integrations is private) from 10.70.56.52"),
         log("2026-12-10T06:12:26Z", "harbor/core", "info", "pull integrations/edi-gateway:4.2.1 by robot$integrations+k8s-pull from 10.70.88.19")]
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "pull-secret-in-other-namespace",
        "root_cause_category": "registry-auth-failure",
        "root_cause_keywords": ["imagePullSecrets", "harbor-robot-integrations", "namespace", "partner-sync", "not found", "anonymous pull"],
        "affected_resources": ["deployment/edi-gateway"],
        "must_cite_evidence": [
            "Unable to retrieve some image pull secrets (harbor-robot-integrations)",
            "secret harbor-robot-integrations exists only in namespace integrations, not in partner-sync",
            "pull access denied ... insufficient_scope: authorization failed",
            "the same image pulls fine in namespace integrations with the robot account (06:12 today)"],
        "red_herrings": [
            "Harbor robot secret rotated on 2026-12-04 (the rotated secret works in integrations)",
            "'repository does not exist' wording in the pull error (the repository and tag exist)",
            "envoy sidecar pulls fine from Docker Hub"],
        "remediation_keywords": ["copy the pull secret into partner-sync", "ExternalSecret in the new namespace", "service account imagePullSecrets", "chart creates the secret"],
    })


def ecr_kms():
    d = fixture_dir(CAT, SCN, "ecr-kms-grant-revoked")
    region = "eu-west-1"
    now = dt("2026-12-10T08:15:00Z")
    key_id = "3f9c2a1e-7b4d-4e8a-9c61-0d2e5f7a8b90"
    key_arn = "arn:aws:kms:%s:%s:key/%s" % (region, ACCOUNT, key_id)
    reg = "%s.dkr.ecr.%s.amazonaws.com" % (ACCOUNT, region)
    pay = "%s/payments-api:3.30.2" % reg
    web = "%s/checkout-web:9.1.0" % reg
    layer = "sha256:" + hexid("paylayer", 64)
    s3url = "https://prod-%s-starport-layer-bucket.s3.%s.amazonaws.com/%s/%s?X-Amz-Security-Token=(redacted)" % (region, region, hexid("starport", 4) + "-" + ACCOUNT + "-" + hexid("x", 8), hexid("blob", 32))
    pull_err = ("Failed to pull image \"%s\": failed to pull and unpack image \"%s\": failed to copy: httpReadSeeker: failed open: unexpected status code %s: 403 Forbidden") % (pay, pay, s3url)
    items = []
    old_nodes = ["ip-10-80-%d-%d.eu-west-1.compute.internal" % (16 + 32 * (i % 3), 20 + i) for i in range(4)]
    new_nodes = ["ip-10-80-%d-%d.eu-west-1.compute.internal" % (16 + 32 * (i % 3), 120 + i) for i in range(3)]
    for i, n in enumerate(old_nodes):
        items.append(node(n, "eu-west-1" + "abc"[i % 3], "m6i.2xlarge", "2026-12-0%dT10:00:00Z" % (2 + i), labels={"karpenter.sh/nodepool": "general"}, internal_ip="10.80.%d.%d" % (16 + 32 * (i % 3), 20 + i)))
    for i, n in enumerate(new_nodes):
        items.append(node(n, "eu-west-1" + "abc"[i % 3], "m7i.2xlarge", iso(dt("2026-12-10T07:31:00Z") + timedelta(minutes=2 * i)), labels={"karpenter.sh/nodepool": "general"}, internal_ip="10.80.%d.%d" % (16 + 32 * (i % 3), 120 + i)))
    lab = {"app.kubernetes.io/name": "payments-api", "team": "payments"}
    spec = {"serviceAccountName": "payments-api", "containers": [{"name": "app", "image": pay, "resources": {"requests": {"cpu": "1", "memory": "1Gi"}, "limits": {"memory": "1Gi"}}}]}
    items.append(deployment("payments", "payments-api", spec, lab, 52, 9, "2024-01-15T00:00:00Z", {
        "observedGeneration": 52, "replicas": 9, "updatedReplicas": 9, "readyReplicas": 6, "availableReplicas": 6, "unavailableReplicas": 3,
        "conditions": [{"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"payments-api-8c6d7f9b5\" has successfully progressed.", "lastUpdateTime": "2026-12-08T14:00:00Z", "lastTransitionTime": "2026-12-08T14:00:00Z"},
                       {"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-08T14:00:00Z", "lastTransitionTime": "2026-12-08T14:00:00Z"}]}))
    items.append(replicaset("payments", "payments-api", "8c6d7f9b5", 52, spec, lab, "2026-12-08T13:58:00Z", 9, 6, change_cause="payments-api 3.30.2"))
    items.append({"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": {"name": "payments-api", "namespace": "payments", "uid": uid("payhpa")},
                  "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "payments-api"}, "minReplicas": 6, "maxReplicas": 20,
                           "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 60}}}]},
                  "status": {"currentReplicas": 9, "desiredReplicas": 9, "lastScaleTime": "2026-12-10T07:29:30Z"}})
    for i in range(9):
        pn = "payments-api-8c6d7f9b5-%s" % podsuffix("pay%d" % i)
        if i < 6:
            nn = old_nodes[i % 4]
            st = "2026-12-08T13:58:%02dZ" % (10 + i)
            items.append(pod("payments", pn, "payments-api-8c6d7f9b5", dict(lab, **{"pod-template-hash": "8c6d7f9b5"}), spec, nn, st, "Running",
                             [running_status("app", pay, reg + "/payments-api@sha256:" + hexid("payimg", 64), add(st, seconds=20))], "10.80.%d.%d" % (16 + 32 * (i % 3), 200 + i), "10.80.%d.%d" % (16 + 32 * (i % 4 % 3), 20 + i % 4),
                             conditions=ready_conditions(add(st, seconds=30))))
        else:
            nn = new_nodes[i - 6]
            st = iso(dt("2026-12-10T07:33:00Z") + timedelta(minutes=2 * (i - 6)))
            items.append(pod("payments", pn, "payments-api-8c6d7f9b5", dict(lab, **{"pod-template-hash": "8c6d7f9b5"}), spec, nn, st, "Pending",
                             [waiting_status("app", pay, "ImagePullBackOff", "Back-off pulling image \"%s\"" % pay)], "10.80.%d.%d" % (16 + 32 * ((i - 6) % 3), 210 + i), "10.80.%d.%d" % (16 + 32 * ((i - 6) % 3), 120 + i - 6),
                             conditions=ready_conditions(st, False)))
            items += [event("payments", "Pod", pn, "Pulling", "Pulling image \"%s\"" % pay, add(st, seconds=1), iso(now - timedelta(minutes=1)), 11, etype="Normal", host=nn, field_path="spec.containers{app}"),
                      event("payments", "Pod", pn, "Failed", pull_err, add(st, seconds=4), iso(now - timedelta(minutes=1)), 11, host=nn, field_path="spec.containers{app}"),
                      event("payments", "Pod", pn, "Failed", "Error: ErrImagePull", add(st, seconds=4), iso(now - timedelta(minutes=1)), 11, host=nn, field_path="spec.containers{app}"),
                      event("payments", "Pod", pn, "BackOff", "Back-off pulling image \"%s\"" % pay, add(st, seconds=15), iso(now - timedelta(seconds=10)), 160, etype="Normal", host=nn, field_path="spec.containers{app}")]
    wpn = "checkout-web-5b7d8c9f6-%s" % podsuffix("cw")
    items.append(pod("web", wpn, "checkout-web-5b7d8c9f6", {"app.kubernetes.io/name": "checkout-web", "pod-template-hash": "5b7d8c9f6"},
                     {"containers": [{"name": "web", "image": web}]}, new_nodes[0], "2026-12-10T07:34:10Z", "Running",
                     [running_status("web", web, reg + "/checkout-web@sha256:" + hexid("cw", 64), "2026-12-10T07:34:16Z")], "10.80.16.230", "10.80.16.120", conditions=ready_conditions("2026-12-10T07:34:20Z")))
    items.append(event("web", "Pod", wpn, "Pulled", "Successfully pulled image \"%s\" in 2.402s (2.402s including waiting). Image size: 48812310 bytes." % web, "2026-12-10T07:34:15Z", etype="Normal", host=new_nodes[0], field_path="spec.containers{web}"))
    lpn = "ledger-worker-29421420-%s" % podsuffix("lw")
    lw = "%s/ledger-worker:1.18.0" % reg
    items.append(pod("payments", lpn, "ledger-worker-29421420", {"app.kubernetes.io/name": "ledger-worker", "batch.kubernetes.io/job-name": "ledger-worker-29421420"},
                     {"containers": [{"name": "worker", "image": lw}], "restartPolicy": "Never"}, new_nodes[1], "2026-12-10T08:00:01Z", "Pending",
                     [waiting_status("worker", lw, "ErrImagePull", pull_err.replace(pay, lw).replace("payments-api", "ledger-worker"))], "10.80.48.231", "10.80.48.121", conditions=ready_conditions("2026-12-10T08:00:01Z", False), owner_kind="Job"))
    items.append(event("payments", "Pod", lpn, "Failed", pull_err.replace(pay, lw), "2026-12-10T08:00:05Z", "2026-12-10T08:14:10Z", 5, host=new_nodes[1], field_path="spec.containers{worker}"))
    items.append(event("payments", "HorizontalPodAutoscaler", "payments-api", "SuccessfulRescale", "New size: 9; reason: cpu resource utilization (percentage of request) above target", "2026-12-10T07:29:30Z", etype="Normal", source="horizontal-pod-autoscaler", api_version="autoscaling/v2"))
    write_json(d, "k8s.json", {"items": items})

    key_policy = {"Version": "2012-10-17", "Id": "ecr-prod-cmk", "Statement": [
        {"Sid": "EnableRootAccount", "Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::%s:root" % ACCOUNT}, "Action": "kms:*", "Resource": "*"},
        {"Sid": "KeyAdministrators", "Effect": "Allow", "Principal": {"AWS": ["arn:aws:iam::%s:role/SecurityAdmin" % ACCOUNT, "arn:aws:iam::%s:role/platform-key-admins" % ACCOUNT]},
         "Action": ["kms:Create*", "kms:Describe*", "kms:Enable*", "kms:List*", "kms:Put*", "kms:Update*", "kms:Revoke*", "kms:Disable*", "kms:Get*", "kms:Delete*", "kms:TagResource", "kms:UntagResource", "kms:ScheduleKeyDeletion", "kms:CancelKeyDeletion"], "Resource": "*"},
        {"Sid": "AllowEcrUse", "Effect": "Allow", "Principal": {"AWS": "*"}, "Action": ["kms:Decrypt", "kms:GenerateDataKey*", "kms:DescribeKey", "kms:CreateGrant"], "Resource": "*",
         "Condition": {"StringEquals": {"kms:CallerAccount": ACCOUNT, "kms:ViaService": "ecr.%s.amazonaws.com" % region}}}]}
    aws = {
        "ecr:DescribeRepositories": {"repositories": [
            {"repositoryArn": "arn:aws:ecr:%s:%s:repository/payments-api" % (region, ACCOUNT), "registryId": ACCOUNT, "repositoryName": "payments-api", "repositoryUri": reg + "/payments-api",
             "createdAt": "2024-01-10T09:12:44+00:00", "imageTagMutability": "IMMUTABLE", "imageScanningConfiguration": {"scanOnPush": True}, "encryptionConfiguration": {"encryptionType": "KMS", "kmsKey": key_arn}},
            {"repositoryArn": "arn:aws:ecr:%s:%s:repository/ledger-worker" % (region, ACCOUNT), "registryId": ACCOUNT, "repositoryName": "ledger-worker", "repositoryUri": reg + "/ledger-worker",
             "createdAt": "2024-02-01T11:02:10+00:00", "imageTagMutability": "IMMUTABLE", "imageScanningConfiguration": {"scanOnPush": True}, "encryptionConfiguration": {"encryptionType": "KMS", "kmsKey": key_arn}},
            {"repositoryArn": "arn:aws:ecr:%s:%s:repository/checkout-web" % (region, ACCOUNT), "registryId": ACCOUNT, "repositoryName": "checkout-web", "repositoryUri": reg + "/checkout-web",
             "createdAt": "2023-06-20T08:00:00+00:00", "imageTagMutability": "MUTABLE", "imageScanningConfiguration": {"scanOnPush": False}, "encryptionConfiguration": {"encryptionType": "AES256"}}]},
        "kms:DescribeKey": {"KeyMetadata": {"AWSAccountId": ACCOUNT, "KeyId": key_id, "Arn": key_arn, "CreationDate": "2024-01-10T09:00:00+00:00", "Enabled": True, "Description": "ECR prod repositories (PCI)",
                            "KeyUsage": "ENCRYPT_DECRYPT", "KeyState": "Enabled", "Origin": "AWS_KMS", "KeyManager": "CUSTOMER", "CustomerMasterKeySpec": "SYMMETRIC_DEFAULT", "KeySpec": "SYMMETRIC_DEFAULT",
                            "EncryptionAlgorithms": ["SYMMETRIC_DEFAULT"], "MultiRegion": False}},
        "kms:GetKeyPolicy": {"Policy": json.dumps(key_policy), "PolicyName": "default"},
        "kms:ListGrants": {"Grants": [
            {"KeyId": key_arn, "GrantId": hexid("ebsgrant", 64), "Name": "", "CreationDate": "2026-11-02T10:00:00+00:00", "GranteePrincipal": "arn:aws:sts::%s:assumed-role/AWSServiceRoleForAutoScaling/AutoScaling" % ACCOUNT,
             "IssuingAccount": "arn:aws:iam::%s:root" % ACCOUNT, "Operations": ["Decrypt", "GenerateDataKeyWithoutPlaintext"]}], "Truncated": False},
        "ecr:GetRegistryScanningConfiguration": {"registryId": ACCOUNT, "scanningConfiguration": {"scanType": "BASIC", "rules": []}},
    }
    write_json(d, "aws.json", aws)
    sec = assumed_role("SecurityAdmin", "j.doe@example.com", mfa=True, created="2026-12-09T14:00:00Z")
    hyg = assumed_role("kms-grant-hygiene-lambda-role", "kms-grant-hygiene", created="2026-12-10T02:00:01Z")
    node_role = assumed_role("KarpenterNodeRole-prod-euw1", "i-0%s" % hexid("newnode0", 16), created="2026-12-10T07:31:40Z")
    ecr_grants = [hexid("ecrgrant1", 64), hexid("ecrgrant2", 64), hexid("ecrgrant3", 64), hexid("ecrgrant4", 64)]
    ct = [ct_record("2026-12-09T14:22:31Z", "kms.amazonaws.com", "PutKeyPolicy", region, sec, {"keyId": key_id, "policyName": "default", "policy": json.dumps(key_policy), "bypassPolicyLockoutSafetyCheck": False}, None,
                    user_agent="console.amazonaws.com", source_ip="203.0.113.10", resources=[{"accountId": ACCOUNT, "type": "AWS::KMS::Key", "ARN": key_arn}]),
          ct_record("2026-12-10T02:00:09Z", "kms.amazonaws.com", "ListGrants", region, hyg, {"keyId": key_arn, "limit": 100}, None, read_only=True, user_agent="Boto3/1.35.80 md/Botocore#1.35.80 ua/2.0 os/linux lang/python#3.12.7 exec-env/AWS_Lambda_python3.12",
                    resources=[{"accountId": ACCOUNT, "type": "AWS::KMS::Key", "ARN": key_arn}])]
    for i, g in enumerate(ecr_grants):
        ct.append(ct_record("2026-12-10T02:00:1%dZ" % i, "kms.amazonaws.com", "RevokeGrant", region, hyg, {"keyId": key_arn, "grantId": g}, None,
                            user_agent="Boto3/1.35.80 md/Botocore#1.35.80 ua/2.0 os/linux lang/python#3.12.7 exec-env/AWS_Lambda_python3.12", resources=[{"accountId": ACCOUNT, "type": "AWS::KMS::Key", "ARN": key_arn}]))
    ct.append(ct_record("2026-12-10T07:33:02Z", "ecr.amazonaws.com", "GetAuthorizationToken", region, node_role, None, None, read_only=True, user_agent="ecr-credential-provider/v1.31.0", source_ip="10.80.16.120"))
    for k, t in enumerate(["2026-12-10T07:33:04Z", "2026-12-10T07:35:05Z", "2026-12-10T07:37:04Z", "2026-12-10T08:00:05Z"]):
        repo = "ledger-worker" if k == 3 else "payments-api"
        ct.append(ct_record(t, "ecr.amazonaws.com", "BatchGetImage", region, node_role, {"registryId": ACCOUNT, "repositoryName": repo, "imageIds": [{"imageTag": "1.18.0" if k == 3 else "3.30.2"}], "acceptedMediaTypes": ["application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"]},
                            None, read_only=True, user_agent="containerd/1.7.23", source_ip="10.80.16.120"))
        ct.append(ct_record(add(t, seconds=1), "ecr.amazonaws.com", "GetDownloadUrlForLayer", region, node_role, {"registryId": ACCOUNT, "repositoryName": repo, "layerDigest": layer}, None, read_only=True, user_agent="containerd/1.7.23", source_ip="10.80.16.120"))
        ct.append(ct_record(add(t, seconds=1), "kms.amazonaws.com", "Decrypt", region, aws_service("ecr.amazonaws.com"),
                            {"encryptionContext": {"aws:ecr:arn": "arn:aws:ecr:%s:%s:repository/%s" % (region, ACCOUNT, repo), "aws:s3:arn": "arn:aws:s3:::prod-%s-starport-layer-bucket/%s" % (region, layer)}, "encryptionAlgorithm": "SYMMETRIC_DEFAULT"},
                            None, error_code="AccessDeniedException", error_message="The ciphertext refers to a customer master key that does not exist, does not exist in this region, or you are not allowed to access.",
                            source_ip="ecr.amazonaws.com", user_agent="ecr.amazonaws.com", read_only=True, resources=[{"accountId": ACCOUNT, "type": "AWS::KMS::Key", "ARN": key_arn}]))
    ct.append(ct_record("2026-12-10T07:34:14Z", "ecr.amazonaws.com", "BatchGetImage", region, node_role, {"registryId": ACCOUNT, "repositoryName": "checkout-web", "imageIds": [{"imageTag": "9.1.0"}]}, None, read_only=True, user_agent="containerd/1.7.23", source_ip="10.80.16.120"))
    write_jsonl(d, "cloudtrail.jsonl", ct)
    L = [log("2026-12-10T02:00:08Z", "aws/lambda/kms-grant-hygiene", "info", "START scan of 14 customer managed keys (policy: revoke grants whose grantee is not in allowlist SEC-STD-031)"),
         log("2026-12-10T02:00:10Z", "aws/lambda/kms-grant-hygiene", "warning", "key %s (alias/ecr-prod-cmk): 4 grants with non-allowlisted grantee ecr.eu-west-1.amazonaws.com -> revoking" % key_id),
         log("2026-12-10T02:00:14Z", "aws/lambda/kms-grant-hygiene", "info", "key %s: revoked 4 grants" % key_id),
         log("2026-12-10T02:00:21Z", "aws/lambda/kms-grant-hygiene", "info", "END revoked=4 skipped=31 keys=14 dry_run=false"),
         log("2026-12-09T14:22:40Z", "slack/#sec-changes", "info", "j.doe: updated key policy on alias/ecr-prod-cmk to add platform-key-admins as key administrators (SEC-1188)"),
         log("2026-12-10T07:29:30Z", "payments/payments-api-8c6d7f9b5-%s/app" % podsuffix("pay0"), "info", "traffic: 1840 rps (morning ramp)")]
    for k, nn in enumerate(new_nodes):
        L.append(log(iso(dt("2026-12-10T07:33:04Z") + timedelta(minutes=2 * k)), "node/%s/containerd" % nn, "error",
                     "PullImage \"%s\" failed error=\"rpc error: code = Unknown desc = failed to pull and unpack image \\\"%s\\\": failed to copy: httpReadSeeker: failed open: unexpected status code %s: 403 Forbidden\"" % (pay, pay, s3url)))
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "ecr-kms-grant-revoked",
        "root_cause_category": "ecr-kms-grant-revoked",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "registry-auth-failure",
        "root_cause_keywords": ["KMS", "grant", "RevokeGrant", "ECR", "customer managed key", "Decrypt", "kms-grant-hygiene"],
        "affected_resources": ["deployment/payments-api", "kms key alias/ecr-prod-cmk", "ecr repository payments-api", "ecr repository ledger-worker"],
        "must_cite_evidence": [
            "RevokeGrant on the ECR repository key at 02:00 by kms-grant-hygiene",
            "kms Decrypt AccessDeniedException with encryptionContext aws:ecr:arn",
            "403 Forbidden from the starport layer bucket, not from the registry",
            "only repositories encrypted with the customer managed key fail; checkout-web (AES256) pulls fine on the same new node",
            "pods on old nodes with the image cached keep running"],
        "red_herrings": [
            "PutKeyPolicy on the same key the day before (only added key administrators; root and ViaService statements unchanged)",
            "HPA scale-up to 9 replicas during the morning ramp (the trigger that needed new nodes)",
            "ECR GetAuthorizationToken and BatchGetImage succeed (node IAM permissions are fine)"],
        "remediation_keywords": ["recreate the repository", "do not revoke ECR grants", "allowlist ecr grantee", "push images to a new repository", "fix the hygiene lambda"],
    })


if __name__ == "__main__":
    pull_secret()
    ecr_kms()
