"""kubernetes/heldout-nodegroup-upgrade-stuck: EKS managed node group version update fails with PodEvictionFailure.

Variants:
  pdb-blocks-eviction        -- PodDisruptionBudget minAvailable 3 on a Deployment that was scaled from 5 to 3:
                                disruptionsAllowed 0, every eviction returns 429
  toleration-reschedules-pod -- a Deployment copy-pasted `tolerations: [{operator: Exists}]` from a DaemonSet and prefers the
                                old instance type; each evicted pod is rescheduled onto the cordoned node, so the drain never ends
"""
import json
from common import *

CAT, SCN = "kubernetes", "heldout-nodegroup-upgrade-stuck"
ECR = ACCOUNT + ".dkr.ecr.eu-west-1.amazonaws.com"
OLDV, NEWV = "v1.32.9-eks-113cf36", "v1.33.5-eks-ba74326"
UPDATE_ID = "4c1f9a2e-7b3d-4e8a-9f61-2d5c0b8e7a13"


def cluster_nodes(rng, items):
    old = ["ip-10-0-12-34.eu-west-1.compute.internal", "ip-10-0-45-67.eu-west-1.compute.internal", "ip-10-0-88-201.eu-west-1.compute.internal"]
    new = ["ip-10-0-14-150.eu-west-1.compute.internal", "ip-10-0-40-22.eu-west-1.compute.internal", "ip-10-0-91-73.eu-west-1.compute.internal"]
    zones = ["eu-west-1a", "eu-west-1b", "eu-west-1c"]
    for n, z in zip(old, zones):
        items.append(node(n, z, "m6i.2xlarge", "2026-09-10T03:00:00Z", rng=rng, cpu="8", alloc_cpu="7910m", mem_ki="32329364Ki", alloc_mem="31312532Ki", pods="58", kubelet=OLDV,
                          unschedulable=True, taints=[{"key": "node.kubernetes.io/unschedulable", "effect": "NoSchedule", "timeAdded": "2026-12-03T09:06:41Z"}],
                          labels_extra={"eks.amazonaws.com/nodegroup": "ng-general", "eks.amazonaws.com/capacityType": "ON_DEMAND", "eks.amazonaws.com/nodegroup-image": "ami-0aa11bb22cc33dd40",
                                        "node.kubernetes.io/exclude-from-external-load-balancers": "true"}))
    for n, z in zip(new, zones):
        items.append(node(n, z, "m7i.2xlarge", "2026-12-03T09:04:%02dZ" % rng.randint(0, 59), rng=rng, cpu="8", alloc_cpu="7910m", mem_ki="32329364Ki", alloc_mem="31312532Ki", pods="58", kubelet=NEWV,
                          labels_extra={"eks.amazonaws.com/nodegroup": "ng-general", "eks.amazonaws.com/capacityType": "ON_DEMAND", "eks.amazonaws.com/nodegroup-image": "ami-0ee99ff88aa77bb60"}))
    return old, new


def hip(n):
    return n.split(".")[0].replace("ip-", "").replace("-", ".")


def daemonset_pods(rng, items, nodes_):
    ds = [("fluent-bit", "logging", "public.ecr.aws/aws-observability/aws-for-fluent-bit:2.32.5", [{"operator": "Exists"}]),
          ("aws-node", "kube-system", "602401143452.dkr.ecr.eu-west-1.amazonaws.com/amazon-k8s-cni:v1.19.2-eksbuild.1", [{"operator": "Exists"}]),
          ("kube-proxy", "kube-system", "602401143452.dkr.ecr.eu-west-1.amazonaws.com/eks/kube-proxy:v1.32.6-minimal-eksbuild.2", [{"operator": "Exists"}])]
    for name, ns, img, tol in ds:
        dsuid = rng.uid()
        items.append({"apiVersion": "apps/v1", "kind": "DaemonSet", "metadata": meta(name, ns, {"app.kubernetes.io/name": name}, created="2025-03-02T10:00:00Z", uid=dsuid),
                      "spec": {"selector": {"matchLabels": {"app.kubernetes.io/name": name}},
                               "template": {"metadata": {"labels": {"app.kubernetes.io/name": name}}, "spec": {"tolerations": tol, "containers": [{"name": name, "image": img}]}}},
                      "status": {"desiredNumberScheduled": 6, "currentNumberScheduled": 6, "numberReady": 6}})
        for n in nodes_:
            p = pod("%s-%s" % (name, rng.suffix()), ns, {"app.kubernetes.io/name": name, "controller-revision-hash": rng.hexs(10)}, ("apps/v1", "DaemonSet", name, dsuid), n, hip(n) if name != "fluent-bit" else rng.ip(),
                    hip(n), "2026-09-10T03:0%d:00Z" % rng.randint(1, 9), [{"name": name, "image": img}], [cstatus(name, img, img.split(":")[0] + "@sha256:" + rng.hexs(64), running_since="2026-09-10T03:10:00Z")],
                    rng=rng, spec_extra={"tolerations": tol})
            items.append(p)


def web_objects(rng, items, new, pdb_ok=True):
    dep_uid, rs_uid = rng.uid(), rng.uid()
    img = ECR + "/web:12.4.0"
    items.append({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta("web", "frontend", {"app": "web"}, {"deployment.kubernetes.io/revision": "77"}, "2023-01-10T10:00:00Z", dep_uid),
                  "spec": {"replicas": 4, "selector": {"matchLabels": {"app": "web"}}, "template": {"metadata": {"labels": {"app": "web"}}, "spec": {"containers": [{"name": "web", "image": img}]}}},
                  "status": {"replicas": 4, "readyReplicas": 4, "availableReplicas": 4, "updatedReplicas": 4}})
    items.append({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget", "metadata": meta("web", "frontend", {"app": "web"}, created="2024-05-02T10:00:00Z", uid=rng.uid(), extra={"generation": 1}),
                  "spec": {"maxUnavailable": 1, "selector": {"matchLabels": {"app": "web"}}},
                  "status": {"observedGeneration": 1, "currentHealthy": 4, "desiredHealthy": 3, "disruptionsAllowed": 1, "expectedPods": 4,
                             "conditions": [{"type": "DisruptionAllowed", "status": "True", "reason": "SufficientPods", "message": "", "observedGeneration": 1, "lastTransitionTime": "2026-12-03T09:31:12Z"}]}})
    for i in range(4):
        n = new[i % 3]
        nm = "web-7f8d9c6b5-" + rng.suffix()
        created = "2026-12-03T09:%02d:%02dZ" % (8 + i * 6, rng.randint(0, 59))
        items.append(pod(nm, "frontend", {"app": "web", "pod-template-hash": "7f8d9c6b5"}, ("apps/v1", "ReplicaSet", "web-7f8d9c6b5", rs_uid), n, rng.ip(), hip(n), created,
                         [{"name": "web", "image": img}], [cstatus("web", img, ECR + "/web@sha256:" + rng.hexs(64), running_since=plus(created, seconds=12))], rng=rng))


def audit(rng, ts, verb, ns, podname, code, user="eks:node-manager", msg=None, causes=None, sub="eviction"):
    ev = {"kind": "Event", "apiVersion": "audit.k8s.io/v1", "level": "Metadata", "auditID": rng.uid(), "stage": "ResponseComplete",
          "requestURI": "/api/v1/namespaces/%s/pods/%s/eviction" % (ns, podname), "verb": verb,
          "user": {"username": user, "uid": "aws-iam-authenticator:%s:AROA%s" % (ACCOUNT, rng.hexs(16).upper()), "groups": ["system:authenticated"],
                   "extra": {"accessKeyId": ["ASIACJO8V5AK7EXAMPLE"], "arn": ["arn:aws:sts::%s:assumed-role/AWSServiceRoleForAmazonEKSNodegroup/EKS" % ACCOUNT],
                             "canonicalArn": ["arn:aws:iam::%s:role/aws-service-role/eks-nodegroup.amazonaws.com/AWSServiceRoleForAmazonEKSNodegroup" % ACCOUNT],
                             "sessionName": ["EKS"]}},
          "sourceIPs": ["10.0.%d.%d" % (rng.randint(1, 10), rng.randint(2, 250))], "userAgent": "eks-nodegroup-manager/v1.0.0 (linux/amd64)",
          "objectRef": {"resource": "pods", "namespace": ns, "name": podname, "apiVersion": "v1", "subresource": sub},
          "responseStatus": {"metadata": {}, "code": code}, "requestReceivedTimestamp": iso(ts) .replace("Z", ".%06dZ" % rng.randint(0, 999999)),
          "stageTimestamp": iso(ts).replace("Z", ".%06dZ" % rng.randint(0, 999999)),
          "annotations": {"authorization.k8s.io/decision": "allow", "authorization.k8s.io/reason": "RBAC: allowed by ClusterRoleBinding \"eks:node-manager\" of ClusterRole \"eks:node-manager\" to User \"eks:node-manager\""}}
    if msg:
        ev["responseStatus"].update({"status": "Failure", "message": msg, "reason": "TooManyRequests"})
        if causes:
            ev["responseStatus"]["details"] = {"causes": causes}
    return log(iso(ts), "eks/prod-eu/kube-apiserver-audit-" + rng.choice(["5c1e0b3a9d7f42e6a8b1c3d5e7f90a2b", "e2a4c6e8f0b1d3f5a7c9e1b3d5f7a9c1"]), "info", json.dumps(ev, separators=(",", ":")))


def aws_common(captured):
    return {
        "_meta": {"account_id": ACCOUNT, "region": "eu-west-1", "captured_at": captured},
        "eks:DescribeCluster": {"cluster": {"name": "prod-eu", "arn": "arn:aws:eks:eu-west-1:%s:cluster/prod-eu" % ACCOUNT, "createdAt": "2025-03-02T09:40:00.000Z", "version": "1.33",
                                            "endpoint": "https://8A1B2C3D4E5F60718293A4B5C6D7E8F9.gr7.eu-west-1.eks.amazonaws.com", "roleArn": "arn:aws:iam::%s:role/prod-eu-cluster-role" % ACCOUNT,
                                            "status": "ACTIVE", "platformVersion": "eks.9", "upgradePolicy": {"supportType": "STANDARD"},
                                            "kubernetesNetworkConfig": {"serviceIpv4Cidr": "172.20.0.0/16", "ipFamily": "ipv4"}}},
        "eks:DescribeNodegroup": {"nodegroup": {"nodegroupName": "ng-general", "nodegroupArn": "arn:aws:eks:eu-west-1:%s:nodegroup/prod-eu/ng-general/9ec8a1f2-1111-2222-3333-444455556666" % ACCOUNT,
                                                "clusterName": "prod-eu", "version": "1.32", "releaseVersion": "1.32.9-20251016", "createdAt": "2025-03-02T10:10:00.000Z", "modifiedAt": "2026-12-03T09:52:40.000Z",
                                                "status": "ACTIVE", "capacityType": "ON_DEMAND", "scalingConfig": {"minSize": 3, "maxSize": 9, "desiredSize": 3},
                                                "instanceTypes": ["m6i.2xlarge", "m7i.2xlarge"], "subnets": ["subnet-0a1f2e3d4c5b6a701", "subnet-0b2e3d4c5b6a7f802", "subnet-0c3d4c5b6a7f8e903"],
                                                "amiType": "AL2023_x86_64_STANDARD", "nodeRole": "arn:aws:iam::%s:role/prod-eu-node-role" % ACCOUNT, "labels": {}, "taints": [],
                                                "resources": {"autoScalingGroups": [{"name": "eks-ng-general-9ec8a1f2-1111-2222-3333-444455556666"}]}, "health": {"issues": []},
                                                "updateConfig": {"maxUnavailable": 1}, "tags": {"team": "platform"}}},
        "eks:ListUpdates": {"updateIds": [UPDATE_ID, "0b7d2c4e-1a3f-4b5c-8d9e-6f7a8b9c0d1e"]},
        "eks:DescribeUpdate": {"update": {"id": UPDATE_ID, "status": "Failed", "type": "VersionUpdate",
                                          "params": [{"type": "Version", "value": "1.33"}, {"type": "ReleaseVersion", "value": "1.33.5-20251120"}],
                                          "createdAt": "2026-12-03T09:00:12.000Z",
                                          "errors": [{"errorCode": "PodEvictionFailure", "errorMessage": "Reached max retries while trying to evict pods from nodes in node group ng-general",
                                                      "resourceIds": ["ip-10-0-12-34.eu-west-1.compute.internal"]}]}},
        "eks:DescribeAddon": {"addon": {"addonName": "kube-proxy", "clusterName": "prod-eu", "status": "ACTIVE", "addonVersion": "v1.32.6-eksbuild.2", "health": {"issues": []},
                                        "createdAt": "2025-03-02T10:05:00.000Z", "modifiedAt": "2026-07-01T08:00:00.000Z"}},
    }


# ----------------------------------------------------------------------------- variant 1
def pdb_blocks():
    rng = Rng(401)
    d = fixture_dir(CAT, SCN, "pdb-blocks-eviction")
    items = []
    old, new = cluster_nodes(rng, items)
    daemonset_pods(rng, items, old + new)
    web_objects(rng, items, new)
    dep_uid, rs_uid = rng.uid(), rng.uid()
    img = ECR + "/ledger:3.11.2"
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta("ledger", "payments", {"app": "ledger"}, {"deployment.kubernetes.io/revision": "29"}, "2024-01-15T10:00:00Z", dep_uid,
                                   extra={"generation": 52, "managedFields": [
                                       {"manager": "argocd-controller", "operation": "Apply", "apiVersion": "apps/v1", "time": "2026-11-18T10:02:00Z", "fieldsType": "FieldsV1"},
                                       {"manager": "kubectl", "operation": "Update", "apiVersion": "apps/v1", "time": "2026-10-14T16:40:51Z", "fieldsType": "FieldsV1", "subresource": "scale"}]}),
                  "spec": {"replicas": 3, "selector": {"matchLabels": {"app": "ledger"}},
                           "template": {"metadata": {"labels": {"app": "ledger"}}, "spec": {"containers": [{"name": "ledger", "image": img, "resources": {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"memory": "2Gi"}}}],
                                                                                           "topologySpreadConstraints": [{"maxSkew": 1, "topologyKey": "topology.kubernetes.io/zone", "whenUnsatisfiable": "DoNotSchedule", "labelSelector": {"matchLabels": {"app": "ledger"}}}]}}},
                  "status": {"replicas": 3, "readyReplicas": 3, "availableReplicas": 3, "updatedReplicas": 3, "observedGeneration": 52}})
    items.append({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget",
                  "metadata": meta("ledger-pdb", "payments", {"app": "ledger"}, {"meta.helm.sh/release-name": "ledger"}, "2024-01-15T10:00:00Z", rng.uid(), extra={"generation": 1}),
                  "spec": {"minAvailable": 3, "selector": {"matchLabels": {"app": "ledger"}}},
                  "status": {"observedGeneration": 1, "currentHealthy": 3, "desiredHealthy": 3, "disruptionsAllowed": 0, "expectedPods": 3,
                             "conditions": [{"type": "DisruptionAllowed", "status": "False", "reason": "InsufficientPods", "message": "", "observedGeneration": 1, "lastTransitionTime": "2026-10-14T16:41:02Z"}]}})
    ledger = []
    for i, n in enumerate(old):
        nm = "ledger-6b7c8d9f5-" + rng.suffix()
        p = pod(nm, "payments", {"app": "ledger", "pod-template-hash": "6b7c8d9f5"}, ("apps/v1", "ReplicaSet", "ledger-6b7c8d9f5", rs_uid), n, rng.ip(), hip(n), "2026-11-18T10:0%d:00Z" % (3 + i),
                [{"name": "ledger", "image": img}], [cstatus("ledger", img, ECR + "/ledger@sha256:" + rng.hexs(64), running_since="2026-11-18T10:0%d:30Z" % (3 + i))], rng=rng, sa="ledger")
        ledger.append(p); items.append(p)
    # report-renderer with emptyDir: evicted fine earlier (red herring)
    items.append(event(rng, "reports", "Pod", "report-renderer-5d4c7b8f9-" + rng.suffix(), "Killing", "Stopping container renderer", "2026-12-03T09:07:12Z", host=old[0], field_path="spec.containers{renderer}"))
    items.append(event(rng, "", "Node", old[0], "NodeNotSchedulable", "Node %s status is now: NodeNotSchedulable" % old[0], "2026-12-03T09:06:41Z", host=old[0]))
    for n in old[1:]:
        items.append(event(rng, "", "Node", n, "NodeNotSchedulable", "Node %s status is now: NodeNotSchedulable" % n, "2026-12-03T09:06:4%dZ" % rng.randint(2, 9), host=n))
    write_json(os.path.join(d, "k8s.json"), {"items": items})
    write_json(os.path.join(d, "aws.json"), aws_common("2026-12-03T10:05:00.000Z"))

    L = []
    t = unix("2026-12-03T09:07:05Z")
    for nm in ["web-7f8d9c6b5-" + rng.suffix(), "report-renderer-5d4c7b8f9-" + rng.suffix()]:
        L.append(audit(rng, t, "create", "frontend" if nm.startswith("web") else "reports", nm, 201))
        t += 3
    target = ledger[0]["metadata"]["name"]
    t = unix("2026-12-03T09:07:12Z")
    while t < unix("2026-12-03T09:52:30Z"):
        L.append(audit(rng, t, "create", "payments", target, 429, msg="Cannot evict pod as it would violate the pod's disruption budget.",
                       causes=[{"reason": "DisruptionBudget", "message": "The disruption budget ledger-pdb needs 3 healthy pods and has 3 currently"}]))
        t += rng.randint(5, 30)
    for _ in range(40):
        tt = rng.randint(unix("2026-12-03T09:00:00Z"), unix("2026-12-03T10:00:00Z"))
        L.append(log(iso(tt), "payments/%s/ledger" % rng.choice(ledger)["metadata"]["name"], "info", "posted journal batch", entries=rng.randint(50, 400), duration_ms=rng.randint(20, 300)))
    L.append(log("2026-12-03T09:31:40Z", "logging/fluent-bit/fluent-bit", "warn", "[engine] failed to flush chunk '1-1733218300.12345678.flb', retry in 9 seconds: task_id=3, input=tail.0 > output=cloudwatch_logs.0 (out_id=0)"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "pdb-blocks-eviction",
        "root_cause_category": "pdb-blocks-eviction",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["PodDisruptionBudget", "ledger-pdb", "minAvailable", "disruptionsAllowed 0", "eviction", "429"],
        "affected_resources": ["poddisruptionbudget/ledger-pdb", "deployment/ledger", "nodegroup/ng-general"],
        "must_cite_evidence": [
            "PodEvictionFailure: Reached max retries while trying to evict pods from nodes in node group ng-general",
            "ledger-pdb minAvailable 3 with 3 replicas: disruptionsAllowed 0",
            "eviction of the ledger pod on ip-10-0-12-34 returns 429: The disruption budget ledger-pdb needs 3 healthy pods and has 3 currently",
            "ledger was scaled from 5 to 3 replicas with kubectl on 2026-10-14 (PDB unchanged)"],
        "red_herrings": [
            "PodDisruptionBudget frontend/web (maxUnavailable 1, disruptionsAllowed 1) is healthy",
            "fluent-bit / aws-node / kube-proxy DaemonSet pods still on the cordoned nodes (drain ignores DaemonSets)",
            "kube-proxy add-on still at v1.32.6 while new nodes run 1.33",
            "fluent-bit flush retry warning"],
        "remediation_keywords": ["maxUnavailable 1", "minAvailable lower than replicas", "scale ledger up", "temporarily delete PDB", "--force", "policy check on PDB"],
    })


# ----------------------------------------------------------------------------- variant 2
def toleration():
    rng = Rng(402)
    d = fixture_dir(CAT, SCN, "toleration-reschedules-pod")
    items = []
    old, new = cluster_nodes(rng, items)
    daemonset_pods(rng, items, old + new)
    web_objects(rng, items, new)
    # ledger already moved, PDB healthy -> red herring
    dep_uid, rs_uid = rng.uid(), rng.uid()
    img = ECR + "/ledger:3.11.2"
    items.append({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta("ledger", "payments", {"app": "ledger"}, {"deployment.kubernetes.io/revision": "29"}, "2024-01-15T10:00:00Z", dep_uid),
                  "spec": {"replicas": 3, "selector": {"matchLabels": {"app": "ledger"}}, "template": {"metadata": {"labels": {"app": "ledger"}}, "spec": {"containers": [{"name": "ledger", "image": img}]}}},
                  "status": {"replicas": 3, "readyReplicas": 3, "availableReplicas": 3, "updatedReplicas": 3}})
    items.append({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget", "metadata": meta("ledger-pdb", "payments", {"app": "ledger"}, created="2024-01-15T10:00:00Z", uid=rng.uid(), extra={"generation": 2}),
                  "spec": {"maxUnavailable": 1, "selector": {"matchLabels": {"app": "ledger"}}},
                  "status": {"observedGeneration": 2, "currentHealthy": 3, "desiredHealthy": 2, "disruptionsAllowed": 1, "expectedPods": 3,
                             "conditions": [{"type": "DisruptionAllowed", "status": "True", "reason": "SufficientPods", "message": "", "observedGeneration": 2, "lastTransitionTime": "2026-12-03T09:12:40Z"}]}})
    for i, n in enumerate(new):
        nm = "ledger-6b7c8d9f5-" + rng.suffix()
        items.append(pod(nm, "payments", {"app": "ledger", "pod-template-hash": "6b7c8d9f5"}, ("apps/v1", "ReplicaSet", "ledger-6b7c8d9f5", rs_uid), n, rng.ip(), hip(n), "2026-12-03T09:%02d:10Z" % (8 + 2 * i),
                         [{"name": "ledger", "image": img}], [cstatus("ledger", img, ECR + "/ledger@sha256:" + rng.hexs(64), running_since="2026-12-03T09:%02d:40Z" % (8 + 2 * i))], rng=rng, sa="ledger"))
    # the culprit
    np_dep, np_rs = rng.uid(), rng.uid()
    nimg = ECR + "/net-probe:0.9.4"
    tol = [{"operator": "Exists"}]
    aff = {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 100, "preference": {"matchExpressions": [
        {"key": "node.kubernetes.io/instance-type", "operator": "In", "values": ["m6i.2xlarge"]}]}}]}}
    ncont = [{"name": "net-probe", "image": nimg, "args": ["--targets=/etc/net-probe/targets.yaml", "--interval=15s"], "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"memory": "128Mi"}}}]
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta("net-probe", "ops", {"app": "net-probe"}, {"deployment.kubernetes.io/revision": "3", "kubernetes.io/change-cause": "copy probe settings from node-exporter chart (tolerations) so it can run everywhere"},
                                   "2026-06-04T12:00:00Z", np_dep, extra={"generation": 3}),
                  "spec": {"replicas": 2, "selector": {"matchLabels": {"app": "net-probe"}},
                           "template": {"metadata": {"labels": {"app": "net-probe"}}, "spec": {"containers": ncont, "tolerations": tol, "affinity": aff, "serviceAccountName": "net-probe"}}},
                  "status": {"replicas": 2, "readyReplicas": 1, "availableReplicas": 1, "updatedReplicas": 2, "unavailableReplicas": 1, "observedGeneration": 3}})
    items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet", "metadata": meta("net-probe-7c9d8b6f4", "ops", {"app": "net-probe", "pod-template-hash": "7c9d8b6f4"}, {"deployment.kubernetes.io/revision": "3"}, "2026-08-21T09:30:00Z", np_rs, ("apps/v1", "Deployment", "net-probe", np_dep)),
                  "spec": {"replicas": 2, "selector": {"matchLabels": {"app": "net-probe", "pod-template-hash": "7c9d8b6f4"}},
                           "template": {"metadata": {"labels": {"app": "net-probe", "pod-template-hash": "7c9d8b6f4"}}, "spec": {"containers": ncont, "tolerations": tol, "affinity": aff}}},
                  "status": {"replicas": 2, "readyReplicas": 1, "availableReplicas": 1}})
    np_pods = []
    for n, created, running in [(old[0], "2026-12-03T10:04:31Z", "2026-12-03T10:04:33Z"), (old[1], "2026-08-21T09:30:20Z", "2026-08-21T09:30:24Z")]:
        nm = "net-probe-7c9d8b6f4-" + rng.suffix()
        p = pod(nm, "ops", {"app": "net-probe", "pod-template-hash": "7c9d8b6f4"}, ("apps/v1", "ReplicaSet", "net-probe-7c9d8b6f4", np_rs), n, rng.ip(), hip(n), created, ncont,
                [cstatus("net-probe", nimg, ECR + "/net-probe@sha256:" + rng.hexs(64), running_since=running, ready=(n != old[0]))], ready=(n != old[0]), rng=rng, sa="net-probe",
                spec_extra={"tolerations": tol, "affinity": aff})
        np_pods.append(p); items.append(p)
    # churn: evicted -> recreated -> scheduled back onto the cordoned node
    L = []
    t = unix("2026-12-03T09:07:20Z")
    names = []
    while t < unix("2026-12-03T10:04:31Z"):
        nm = "net-probe-7c9d8b6f4-" + rng.suffix()
        names.append((t, nm))
        t += rng.randint(25, 60)
    names.append((unix("2026-12-03T10:04:31Z"), np_pods[0]["metadata"]["name"]))
    for (tt, nm), (tn, nxt) in zip(names, names[1:]):
        L.append(audit(rng, tn - 2, "create", "ops", nm, 201))
    items.append(event(rng, "ops", "ReplicaSet", "net-probe-7c9d8b6f4", "SuccessfulCreate", "Created pod: %s" % names[-1][1], iso(names[0][0]), iso(names[-1][0]), count=len(names),
                       component="replicaset-controller", api_version="apps/v1"))
    for tt, nm in names[-6:]:
        items.append(event(rng, "ops", "Pod", nm, "Scheduled", "Successfully assigned ops/%s to %s" % (nm, old[0]), iso(tt + 1), component="default-scheduler"))
    for tt, nm in names[-6:-1]:
        items.append(event(rng, "ops", "Pod", nm, "Killing", "Stopping container net-probe", iso(tt + 40), host=old[0], field_path="spec.containers{net-probe}"))
    # ledger + web evictions succeeded early
    for i, ns_nm in enumerate([("payments", "ledger-6b7c8d9f5-" + rng.suffix()), ("frontend", "web-7f8d9c6b5-" + rng.suffix())]):
        L.append(audit(rng, unix("2026-12-03T09:07:05Z") + 3 * i, "create", ns_nm[0], ns_nm[1], 201))
    L.append(audit(rng, unix("2026-12-03T09:07:09Z"), "create", "payments", "ledger-6b7c8d9f5-" + rng.suffix(), 429, msg="Cannot evict pod as it would violate the pod's disruption budget.",
                   causes=[{"reason": "DisruptionBudget", "message": "The disruption budget ledger-pdb needs 2 healthy pods and has 2 currently"}]))
    items.append(event(rng, "", "Node", old[0], "NodeNotSchedulable", "Node %s status is now: NodeNotSchedulable" % old[0], "2026-12-03T09:06:41Z", host=old[0]))
    write_json(os.path.join(d, "k8s.json"), {"items": items})
    write_json(os.path.join(d, "aws.json"), aws_common("2026-12-03T10:05:00.000Z"))

    for tt, nm in names:
        L.append(log(iso(tt + 4), "ops/%s/net-probe" % nm, "info", "net-probe 0.9.4 starting, 14 targets, interval 15s"))
    L.append(log("2026-12-03T09:31:40Z", "logging/fluent-bit/fluent-bit", "warn", "[engine] failed to flush chunk '1-1733218300.12345678.flb', retry in 9 seconds: task_id=3, input=tail.0 > output=cloudwatch_logs.0 (out_id=0)"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "toleration-reschedules-pod",
        "root_cause_category": "toleration-reschedules-onto-draining-node",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["toleration", "operator: Exists", "unschedulable", "net-probe", "rescheduled", "cordoned", "instance-type affinity"],
        "affected_resources": ["deployment/net-probe", "node/ip-10-0-12-34.eu-west-1.compute.internal", "nodegroup/ng-general"],
        "must_cite_evidence": [
            "PodEvictionFailure: Reached max retries while trying to evict pods from nodes in node group ng-general",
            "net-probe tolerates all taints (tolerations: [{operator: Exists}]), including node.kubernetes.io/unschedulable",
            "evictions of net-probe pods succeed (201) but replacement pods are scheduled back onto ip-10-0-12-34",
            "preferred nodeAffinity for m6i.2xlarge (the old instance type) pulls replacements onto the cordoned nodes"],
        "red_herrings": [
            "ledger-pdb exists and refused one eviction at 09:07 (it allows 1 disruption and the ledger pods moved)",
            "fluent-bit DaemonSet has the same Exists toleration (normal for DaemonSets; drain ignores them)",
            "kube-proxy add-on still at v1.32.6"],
        "remediation_keywords": ["remove blanket toleration", "tolerate specific taints", "DaemonSet instead", "drop instance-type affinity", "--force"],
    })


if __name__ == "__main__":
    pdb_blocks()
    toleration()
