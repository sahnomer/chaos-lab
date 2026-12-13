"""heldout2-pods-pending: anti-affinity-selector-too-broad, karpenter-nodepool-limit."""
import json
import random
from datetime import timedelta
from common import *
from k8s_common import *

CAT, SCN = "kubernetes", "heldout2-pods-pending"


def anti_affinity():
    d = fixture_dir(CAT, SCN, "anti-affinity-selector-too-broad")
    now = "2026-12-10T10:40:00Z"
    items = []
    # nodes: 2 system, 8 general (Karpenter), 6 search (fixed managed node group)
    zones = ["us-east-1a", "us-east-1b", "us-east-1c"]
    sysn, gen, srch = [], [], []
    for i in range(2):
        n = "ip-10-20-%d-%d.ec2.internal" % (10 + i * 40, 11 + i)
        sysn.append(n)
        items.append(node(n, zones[i], "m6i.large", "2026-10-02T08:00:00Z", labels={"eks.amazonaws.com/nodegroup": "system", "role": "system"},
                          taints=[{"key": "CriticalAddonsOnly", "value": "true", "effect": "NoSchedule"}], internal_ip="10.20.%d.%d" % (10 + i * 40, 11 + i)))
    for i in range(8):
        n = "ip-10-20-%d-%d.ec2.internal" % (64 + (i % 3) * 32, 100 + i)
        gen.append(n)
        items.append(node(n, zones[i % 3], ["m6i.2xlarge", "m7i.2xlarge", "c6i.2xlarge"][i % 3], add("2026-12-09T22:00:00Z", minutes=37 * i),
                          labels={"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "spot" if i % 2 else "on-demand"},
                          internal_ip="10.20.%d.%d" % (64 + (i % 3) * 32, 100 + i)))
    for i in range(6):
        n = "ip-10-20-%d-%d.ec2.internal" % (12 + (i % 3) * 32, 200 + i)
        srch.append(n)
        extra = None
        items.append(node(n, zones[i % 3], "r6i.2xlarge", "2026-11-18T09:30:00Z",
                          labels={"eks.amazonaws.com/nodegroup": "search-r6i", "pool": "search"},
                          taints=[{"key": "dedicated", "value": "search", "effect": "NoSchedule"}], alloc_mem="63221532Ki",
                          internal_ip="10.20.%d.%d" % (12 + (i % 3) * 32, 200 + i)))
    srch_labels = {"app.kubernetes.io/name": "search-api", "app.kubernetes.io/part-of": "search", "team": "discovery"}
    ingest_labels = {"app.kubernetes.io/name": "search-ingest", "app.kubernetes.io/part-of": "search", "team": "data-platform"}

    def srch_spec(tag):
        return {
            "nodeSelector": {"pool": "search"},
            "tolerations": [{"key": "dedicated", "operator": "Equal", "value": "search", "effect": "NoSchedule"}],
            "affinity": {"podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
                {"labelSelector": {"matchLabels": {"app.kubernetes.io/part-of": "search"}}, "topologyKey": "kubernetes.io/hostname"}]}},
            "containers": [{"name": "app", "image": "%s.dkr.ecr.us-east-1.amazonaws.com/search-api:%s" % (ACCOUNT, tag),
                            "resources": {"requests": {"cpu": "3", "memory": "24Gi"}, "limits": {"memory": "24Gi"}},
                            "ports": [{"containerPort": 8080, "name": "http"}],
                            "readinessProbe": {"httpGet": {"path": "/ready", "port": "http"}, "periodSeconds": 5}}],
        }

    ingest_spec = {
        "nodeSelector": {"pool": "search"},
        "tolerations": [{"key": "dedicated", "operator": "Equal", "value": "search", "effect": "NoSchedule"}],
        "containers": [{"name": "ingest", "image": "%s.dkr.ecr.us-east-1.amazonaws.com/search-ingest:1.0.3" % ACCOUNT,
                        "resources": {"requests": {"cpu": "1", "memory": "4Gi"}, "limits": {"memory": "4Gi"}}}],
    }
    items.append(deployment("search", "search-api", srch_spec("3.12.0"), srch_labels, 31, 4, "2025-02-14T10:00:00Z", {
        "observedGeneration": 31, "replicas": 5, "updatedReplicas": 1, "readyReplicas": 4, "availableReplicas": 4, "unavailableReplicas": 1,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-11-18T10:02:00Z", "lastTransitionTime": "2026-11-18T10:02:00Z"},
                       {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded", "message": "ReplicaSet \"search-api-6f8d7c5b9\" has timed out progressing.", "lastUpdateTime": "2026-12-10T10:15:04Z", "lastTransitionTime": "2026-12-10T10:15:04Z"}]},
        strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}, managed_by="argocd"))
    items.append(replicaset("search", "search-api", "84b6c9d7f", 30, srch_spec("3.11.4"), srch_labels, "2026-11-26T14:20:00Z", 4, 4, change_cause="argocd sync: search-api 3.11.4"))
    items.append(replicaset("search", "search-api", "6f8d7c5b9", 31, srch_spec("3.12.0"), srch_labels, "2026-12-10T10:05:01Z", 1, 0, change_cause="argocd sync: search-api 3.12.0"))
    items.append(deployment("search", "search-ingest", ingest_spec, ingest_labels, 1, 2, "2026-12-09T16:40:12Z", {
        "observedGeneration": 1, "replicas": 2, "updatedReplicas": 2, "readyReplicas": 2, "availableReplicas": 2,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-09T16:41:30Z", "lastTransitionTime": "2026-12-09T16:41:30Z"}]}, managed_by="Helm"))
    items.append(replicaset("search", "search-ingest", "5d7f9b8c6", 1, ingest_spec, ingest_labels, "2026-12-09T16:40:12Z", 2, 2))
    img_old = "%s.dkr.ecr.us-east-1.amazonaws.com/search-api:3.11.4" % ACCOUNT
    for i, nn in enumerate(srch[:4]):
        pn = "search-api-84b6c9d7f-%s" % podsuffix("sa%d" % i)
        items.append(pod("search", pn, "search-api-84b6c9d7f", dict(srch_labels, **{"pod-template-hash": "84b6c9d7f"}), srch_spec("3.11.4"), nn, "2026-11-26T14:2%d:00Z" % i, "Running",
                         [running_status("app", img_old, img_old + "@sha256:" + hexid("sa-img", 64), "2026-11-26T14:2%d:20Z" % i)], "10.20.%d.%d" % (12 + (i % 3) * 32, 30 + i), "10.20.%d.%d" % (12 + (i % 3) * 32, 200 + i),
                         conditions=ready_conditions("2026-11-26T14:2%d:40Z" % i)))
    for i, nn in enumerate(srch[4:]):
        pn = "search-ingest-5d7f9b8c6-%s" % podsuffix("si%d" % i)
        img = ingest_spec["containers"][0]["image"]
        items.append(pod("search", pn, "search-ingest-5d7f9b8c6", dict(ingest_labels, **{"pod-template-hash": "5d7f9b8c6"}), ingest_spec, nn, "2026-12-09T16:40:13Z", "Running",
                         [dict(running_status("ingest", img, img + "@sha256:" + hexid("si", 64), "2026-12-09T16:41:02Z"), name="ingest")], "10.20.%d.%d" % (12 + ((i + 4) % 3) * 32, 60 + i), "10.20.%d.%d" % (12 + ((i + 4) % 3) * 32, 204 + i),
                         conditions=ready_conditions("2026-12-09T16:41:30Z")))
    pend = "search-api-6f8d7c5b9-%s" % podsuffix("pend")
    msg = ("0/16 nodes are available: 2 node(s) had untolerated taint {CriticalAddonsOnly: true}, 6 node(s) didn't match pod anti-affinity rules, "
           "8 node(s) didn't match Pod's node affinity/selector. preemption: 0/16 nodes are available: 10 Preemption is not helpful for scheduling, "
           "6 No preemption victims found for incoming pod.")
    items.append(pod("search", pend, "search-api-6f8d7c5b9", dict(srch_labels, **{"pod-template-hash": "6f8d7c5b9"}), srch_spec("3.12.0"), None, "2026-12-10T10:05:01Z", "Pending", None, None, None,
                     conditions=ready_conditions("2026-12-10T10:05:01Z", scheduled=False, message=msg)))
    items.append(event("search", "Pod", pend, "FailedScheduling", msg, "2026-12-10T10:05:01Z", "2026-12-10T10:39:12Z", 9, source="default-scheduler"))
    items.append(event("search", "Pod", pend, "FailedScheduling", "Failed to schedule pod, incompatible with nodepool \"general\", did not tolerate taint (dedicated=search:NoSchedule); incompatible requirements, label \"pool\" does not have known values",
                       "2026-12-10T10:05:03Z", "2026-12-10T10:38:55Z", 31, source="karpenter"))
    items.append(event("search", "Deployment", "search-api", "ScalingReplicaSet", "Scaled up replica set search-api-6f8d7c5b9 from 0 to 1", "2026-12-10T10:05:01Z", etype="Normal", source="deployment-controller", api_version="apps/v1"))
    items.append(event("search", "Deployment", "search-ingest", "ScalingReplicaSet", "Scaled up replica set search-ingest-5d7f9b8c6 from 0 to 2", "2026-12-09T16:40:12Z", etype="Normal", source="deployment-controller", api_version="apps/v1"))
    items.append(event("default", "Node", srch[2], "NodeNotReady", "Node %s status is now: NodeNotReady" % srch[2], "2026-12-10T03:12:40Z", source="node-controller"))
    items.append(event("default", "Node", srch[2], "NodeReady", "Node %s status is now: NodeReady" % srch[2], "2026-12-10T03:13:21Z", etype="Normal", source="kubelet", host=srch[2]))
    items.append({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget", "metadata": {"name": "search-api", "namespace": "search", "uid": uid("sapdb"), "creationTimestamp": "2025-02-14T10:00:00Z"},
                  "spec": {"maxUnavailable": 1, "selector": {"matchLabels": {"app.kubernetes.io/name": "search-api"}}},
                  "status": {"currentHealthy": 4, "desiredHealthy": 3, "disruptionsAllowed": 1, "expectedPods": 4, "observedGeneration": 1}})
    write_json(d, "k8s.json", {"items": items})
    L = [
        log("2026-12-09T16:40:10Z", "ci/gitlab/data-platform/search-ingest", "info", "helm install search-ingest charts/search-ingest -n search --set nodeSelector.pool=search --set commonLabels.app\\.kubernetes\\.io/part-of=search (MR !2231 'co-locate ingest with search nodes for local index builds')"),
        log("2026-12-10T10:05:00Z", "argocd/application-controller", "info", "app=search-api sync started: image search-api:3.11.4 -> 3.12.0 (revision 9c41e2a)"),
        log("2026-12-10T10:15:04Z", "argocd/application-controller", "warning", "app=search-api health status Degraded: Deployment \"search-api\" exceeded its progress deadline"),
        log("2026-12-10T03:12:38Z", "node/%s/kubelet" % srch[2], "warning", "PLEG is not healthy: pleg was last seen active 3m2.118s ago; threshold is 3m0s"),
        log("2026-12-10T03:13:21Z", "node/%s/kubelet" % srch[2], "info", "Node became ready"),
        log("2026-12-10T10:05:03Z", "karpenter/karpenter-7c9d8f6b5-2xkqv/controller", "error", json.dumps({"level": "ERROR", "time": "2026-12-10T10:05:03.411Z", "logger": "controller", "message": "could not schedule pod", "controller": "provisioner",
            "Pod": {"name": pend, "namespace": "search"}, "error": "incompatible with nodepool \"general\", did not tolerate taint (dedicated=search:NoSchedule); incompatible requirements, label \"pool\" does not have known values"})),
        log("2026-12-10T10:22:41Z", "search/search-api-84b6c9d7f-%s/app" % podsuffix("sa1"), "warning", "slow query: index=products took=1840ms q=\"winter boots\""),
    ]
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "anti-affinity-selector-too-broad",
        "root_cause_category": "pod-anti-affinity-unsatisfiable",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "insufficient-node-resources",
        "root_cause_keywords": ["podAntiAffinity", "requiredDuringScheduling", "app.kubernetes.io/part-of", "search-ingest", "labelSelector too broad", "kubernetes.io/hostname"],
        "affected_resources": ["deployment/search-api", "deployment/search-ingest"],
        "must_cite_evidence": [
            "6 node(s) didn't match pod anti-affinity rules",
            "search-api anti-affinity selects app.kubernetes.io/part-of=search, not app.kubernetes.io/name=search-api",
            "search-ingest pods (part-of=search) landed on the two free search nodes yesterday",
            "the search node group is fixed at 6 nodes and Karpenter cannot provision for pool=search",
            "maxSurge 1 / maxUnavailable 0 so the rollout needs a seventh free node"],
        "red_herrings": [
            "2 node(s) had untolerated taint {CriticalAddonsOnly: true} (system nodes, expected)",
            "NodeNotReady blip on a search node at 03:12 (PLEG, recovered in 41s)",
            "search-api 3.12.0 image (the rollout is the trigger, not the cause)",
            "slow query warnings"],
        "remediation_keywords": ["narrow the anti-affinity selector", "app.kubernetes.io/name", "preferredDuringScheduling", "topologySpreadConstraints", "move search-ingest", "add nodes to the search pool"],
    })


def karpenter_limit():
    d = fixture_dir(CAT, SCN, "karpenter-nodepool-limit")
    now = dt("2026-12-10T14:30:00Z")
    items = []
    zones = ["us-east-1a", "us-east-1b", "us-east-1c"]
    nodes = []
    for i in range(3):
        n = "ip-10-30-%d-%d.ec2.internal" % (8 + i * 32, 5 + i)
        items.append(node(n, zones[i], "m6i.large", "2026-09-01T00:00:00Z", labels={"eks.amazonaws.com/nodegroup": "system"},
                          taints=[{"key": "CriticalAddonsOnly", "value": "true", "effect": "NoSchedule"}], internal_ip="10.30.%d.%d" % (8 + i * 32, 5 + i)))
    types = ["c6i.4xlarge", "c7i.4xlarge", "m6i.4xlarge", "c6a.4xlarge"]
    for i in range(23):
        n = "ip-10-30-%d-%d.ec2.internal" % (64 + (i % 3) * 32, 20 + i)
        nodes.append(n)
        it = types[i % 4]
        items.append(node(n, zones[i % 3], it, iso(now - timedelta(hours=60 - i * 2)), alloc_cpu="15890m", alloc_mem="29207928Ki", capacity_pods="234",
                          labels={"karpenter.sh/nodepool": "default", "karpenter.sh/capacity-type": "spot" if i % 3 else "on-demand",
                                  "karpenter.k8s.aws/instance-family": it.split(".")[0]}, internal_ip="10.30.%d.%d" % (64 + (i % 3) * 32, 20 + i)))
    items.append({"apiVersion": "karpenter.sh/v1", "kind": "NodePool", "metadata": {"name": "default", "uid": uid("np-default"), "creationTimestamp": "2025-08-19T12:00:00Z", "generation": 3,
                  "annotations": {"karpenter.sh/nodepool-hash": "6718442339318734910", "karpenter.sh/nodepool-hash-version": "v3"}},
                  "spec": {"template": {"spec": {"nodeClassRef": {"group": "karpenter.k8s.aws", "kind": "EC2NodeClass", "name": "default"},
                                                 "requirements": [{"key": "karpenter.k8s.aws/instance-category", "operator": "In", "values": ["c", "m"]},
                                                                  {"key": "karpenter.k8s.aws/instance-size", "operator": "In", "values": ["4xlarge"]},
                                                                  {"key": "karpenter.sh/capacity-type", "operator": "In", "values": ["spot", "on-demand"]}],
                                                 "expireAfter": "720h"}},
                           "limits": {"cpu": "400", "memory": "1600Gi"},
                           "disruption": {"consolidationPolicy": "WhenEmptyOrUnderutilized", "consolidateAfter": "1m", "budgets": [{"nodes": "10%"}]}},
                  "status": {"resources": {"cpu": "368", "memory": "736Gi", "ephemeral-storage": "1840Gi", "nodes": "23", "pods": "5382"},
                             "conditions": [{"type": "Ready", "status": "True", "reason": "Ready", "message": "", "lastTransitionTime": "2025-08-19T12:00:10Z", "observedGeneration": 3},
                                            {"type": "ValidationSucceeded", "status": "True", "reason": "ValidationSucceeded", "message": "", "lastTransitionTime": "2025-08-19T12:00:10Z", "observedGeneration": 3},
                                            {"type": "NodeClassReady", "status": "True", "reason": "NodeClassReady", "message": "", "lastTransitionTime": "2025-08-19T12:00:10Z", "observedGeneration": 3}]}})
    lab = {"app.kubernetes.io/name": "order-workers", "app.kubernetes.io/part-of": "orders"}
    spec = {"containers": [{"name": "worker", "image": "%s.dkr.ecr.us-east-1.amazonaws.com/order-workers:7.4.1" % ACCOUNT,
                            "resources": {"requests": {"cpu": "2", "memory": "3Gi"}, "limits": {"memory": "3Gi"}},
                            "env": [{"name": "QUEUE_URL", "value": "https://sqs.us-east-1.amazonaws.com/%s/order-settlement" % ACCOUNT}]}],
            "terminationGracePeriodSeconds": 120}
    items.append(deployment("orders", "order-workers", spec, lab, 18, 60, "2025-09-03T09:00:00Z", {
        "observedGeneration": 18, "replicas": 60, "updatedReplicas": 60, "readyReplicas": 44, "availableReplicas": 44, "unavailableReplicas": 16,
        "conditions": [{"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"order-workers-7b9c6d5f8\" has successfully progressed.", "lastUpdateTime": "2026-12-02T11:00:00Z", "lastTransitionTime": "2026-12-02T11:00:00Z"},
                       {"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-10T13:50:00Z", "lastTransitionTime": "2026-12-10T13:50:00Z"}]}))
    items.append(replicaset("orders", "order-workers", "7b9c6d5f8", 18, spec, lab, "2026-12-02T11:00:00Z", 60, 44))
    items.append({"apiVersion": "keda.sh/v1alpha1", "kind": "ScaledObject", "metadata": {"name": "order-workers", "namespace": "orders", "uid": uid("so-ow"), "creationTimestamp": "2025-09-03T09:00:00Z"},
                  "spec": {"scaleTargetRef": {"name": "order-workers"}, "minReplicaCount": 8, "maxReplicaCount": 60, "pollingInterval": 30,
                           "triggers": [{"type": "aws-sqs-queue", "metadata": {"queueURL": "https://sqs.us-east-1.amazonaws.com/%s/order-settlement" % ACCOUNT, "queueLength": "200", "awsRegion": "us-east-1"}, "authenticationRef": {"name": "keda-irsa"}}]},
                  "status": {"conditions": [{"type": "Ready", "status": "True", "reason": "ScaledObjectReady", "message": "ScaledObject is defined correctly and is ready for scaling"},
                                            {"type": "Active", "status": "True", "reason": "ScalerActive", "message": "Scaling is performed because triggers are active"}],
                             "originalReplicaCount": 8, "lastActiveTime": "2026-12-10T14:29:30Z", "health": {"s0-aws-sqs-queue-order-settlement": {"numberOfFailures": 0, "status": "Happy"}}}})
    img = spec["containers"][0]["image"]
    for i in range(60):
        pn = "order-workers-7b9c6d5f8-%s" % podsuffix("ow%d" % i)
        if i < 44:
            nn = nodes[i % 23]
            st = iso(now - timedelta(minutes=40 if i >= 20 else 500))
            items.append(pod("orders", pn, "order-workers-7b9c6d5f8", dict(lab, **{"pod-template-hash": "7b9c6d5f8"}), spec, nn, st, "Running",
                             [dict(running_status("worker", img, img + "@sha256:" + hexid("ow", 64), st), name="worker")], "10.30.%d.%d" % (64 + (i % 3) * 32, 100 + i), "10.30.%d.%d" % (64 + (i % 23 % 3) * 32, 20 + i % 23),
                             conditions=ready_conditions(st)))
        else:
            st = iso(now - timedelta(minutes=38 - (i - 44)))
            msg = ("0/26 nodes are available: 23 Insufficient cpu, 3 node(s) had untolerated taint {CriticalAddonsOnly: true}. preemption: 0/26 nodes are available: "
                   "23 No preemption victims found for incoming pod, 3 Preemption is not helpful for scheduling.")
            items.append(pod("orders", pn, "order-workers-7b9c6d5f8", dict(lab, **{"pod-template-hash": "7b9c6d5f8"}), spec, None, st, "Pending", None, None, None,
                             conditions=ready_conditions(st, scheduled=False, message=msg)))
            if i < 48:
                items.append(event("orders", "Pod", pn, "FailedScheduling", msg, st, iso(now - timedelta(minutes=1)), 14, source="default-scheduler"))
                items.append(event("orders", "Pod", pn, "FailedScheduling", "Failed to schedule pod, all available instance types exceed limits for nodepool: \"default\"", add(st, seconds=2), iso(now - timedelta(seconds=40)), 37, source="karpenter"))
    # red herrings: spot interruption and an ICE earlier today
    items.append(event("default", "Node", "ip-10-30-96-17.ec2.internal", "DisruptionTerminating", "Disrupting Node: Interrupted", "2026-12-10T07:12:05Z", source="karpenter"))
    items.append(event("default", "Node", "ip-10-30-96-17.ec2.internal", "SpotInterrupted", "Spot interruption warning was triggered", "2026-12-10T07:12:03Z", source="karpenter"))
    write_json(d, "k8s.json", {"items": items})

    L = []
    L.append(log("2026-12-10T07:12:03Z", "karpenter/karpenter-6b8f9c7d4-q9wzl/controller", "info", json.dumps({"level": "INFO", "time": "2026-12-10T07:12:03.882Z", "logger": "controller", "message": "initiating delete from interruption message", "controller": "interruption", "messageKind": "spot_interrupted", "NodeClaim": {"name": "default-x7k2p"}, "action": "CordonAndDrain", "Node": {"name": "ip-10-30-96-17.ec2.internal"}})))
    L.append(log("2026-12-10T07:12:20Z", "karpenter/karpenter-6b8f9c7d4-q9wzl/controller", "error", json.dumps({"level": "ERROR", "time": "2026-12-10T07:12:20.104Z", "logger": "controller", "message": "failed launching nodeclaim", "controller": "nodeclaim.lifecycle", "NodeClaim": {"name": "default-m4c9t"},
        "error": "creating instance, insufficient capacity, with fleet error(s), InsufficientInstanceCapacity: We currently do not have sufficient c6i.4xlarge capacity in the Availability Zone you requested (us-east-1b). Our system will be working on provisioning additional capacity."})))
    L.append(log("2026-12-10T07:12:41Z", "karpenter/karpenter-6b8f9c7d4-q9wzl/controller", "info", json.dumps({"level": "INFO", "time": "2026-12-10T07:12:41.551Z", "logger": "controller", "message": "launched nodeclaim", "controller": "nodeclaim.lifecycle", "NodeClaim": {"name": "default-r2v8n"}, "provider-id": "aws:///us-east-1b/i-0a1b2c3d4e5f60718", "instance-type": "c7i.4xlarge", "zone": "us-east-1b", "capacity-type": "spot", "allocatable": {"cpu": "15890m", "memory": "27Gi", "pods": "234"}})))
    for k in range(20):
        t = now - timedelta(minutes=38 - k * 2)
        L.append(log(iso(t), "karpenter/karpenter-6b8f9c7d4-q9wzl/controller", "error", json.dumps({"level": "ERROR", "time": iso_ms(t), "logger": "controller", "message": "could not schedule pod", "controller": "provisioner",
            "Pod": {"name": "order-workers-7b9c6d5f8-%s" % podsuffix("ow%d" % (44 + k % 16)), "namespace": "orders"}, "error": "all available instance types exceed limits for nodepool: \"default\""})))
    L.append(log(iso(now - timedelta(minutes=41)), "keda/keda-operator-5f9c8b7d6-hx2pk/keda-operator", "info", "scaled object orders/order-workers: Successfully updated ScaleTarget, Original Replicas Count 20, New Replicas Count 60"))
    L.append(log(iso(now - timedelta(minutes=42)), "orders/order-settlement-cron-29420940-7xk2p/job", "info", "published 48211 settlement messages to order-settlement (month-end batch for merchant tier B)"))
    L.append(log("2026-08-19T11:58:00Z", "ci/terraform/platform-eks", "info", "helm_release.karpenter_nodepools: nodepool default limits cpu=400 memory=1600Gi (initial)"))
    write_jsonl(d, "logs.jsonl", L)

    # metrics: hourly for 30 days of nodepool usage (organic growth), 1 min for today
    ms = []
    pts_u, pts_l = [], []
    t0 = now - timedelta(days=30)
    t = t0
    while t <= now:
        day = (t - t0).total_seconds() / 86400
        base = 230 + day * 3.6 + 40 * max(0, 1 - abs((t.hour + t.minute / 60) - 14) / 6)
        u = min(368, round(base / 16) * 16)
        if t > now - timedelta(minutes=42):
            u = 368
        pts_u.append((unix(t), u))
        pts_l.append((unix(t), 400))
        t += timedelta(hours=1) if t < now - timedelta(hours=3) else timedelta(minutes=5)
    ms.append(series("karpenter_nodepools_usage", {"nodepool": "default", "resource_type": "cpu"}, pts_u))
    ms.append(series("karpenter_nodepools_limit", {"nodepool": "default", "resource_type": "cpu"}, pts_l))
    pend, sqs = [], []
    t = now - timedelta(hours=3)
    while t <= now:
        m = (t - (now - timedelta(minutes=42))).total_seconds() / 60
        pend.append((unix(t), 0 if m < 0 else min(16, int(m * 2))))
        sqs.append((unix(t), int(900 + (0 if m < 0 else 48000 * max(0.0, 1 - m / 400)))))
        t += timedelta(minutes=2)
    ms.append(series("karpenter_provisioner_scheduling_queue_depth", {"controller": "provisioner"}, pend))
    ms.append(series("aws_sqs_approximate_number_of_messages_visible", {"queue_name": "order-settlement"}, sqs))
    ms.append(series("kube_deployment_status_replicas_unavailable", {"namespace": "orders", "deployment": "order-workers"}, pend))
    write_json(d, "metrics.json", {"series": ms})
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "karpenter-nodepool-limit",
        "root_cause_category": "insufficient-node-resources",
        "expected_mechanism": "autoscaler-nodepool-limit-reached: the cluster cannot grow because the Karpenter NodePool cpu limit is reached; a correct answer names the limit, not just 'add nodes'",
        "root_cause_keywords": ["NodePool", "limits", "cpu 400", "Karpenter", "exceed limits", "default"],
        "affected_resources": ["deployment/order-workers", "nodepool/default"],
        "must_cite_evidence": [
            "all available instance types exceed limits for nodepool: \"default\"",
            "NodePool default limits cpu 400 with status.resources cpu 368 (another 16-vCPU node would exceed it)",
            "23 Insufficient cpu",
            "nodepool usage grew steadily for a month toward the limit set in 2025"],
        "red_herrings": [
            "InsufficientInstanceCapacity for c6i.4xlarge in us-east-1b at 07:12 (Karpenter launched c7i.4xlarge instead)",
            "spot interruption of ip-10-30-96-17 at 07:12",
            "KEDA scale-out from 20 to 60 replicas on the month-end SQS backlog (the trigger, not the cause)",
            "3 node(s) had untolerated taint {CriticalAddonsOnly: true}"],
        "remediation_keywords": ["raise the NodePool limit", "limits.cpu", "second NodePool", "cap KEDA maxReplicaCount", "alert on karpenter_nodepools_usage"],
    })


if __name__ == "__main__":
    anti_affinity()
    karpenter_limit()
