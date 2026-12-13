"""kubernetes/heldout-latency-timeouts: p99 latency / timeouts with no restarts.

Variants:
  cpu-cfs-throttling            -- CFS quota throttling at ~50% average CPU (Go GOMAXPROCS=16 under a 1-core limit)
  dns-ndots-resolver-throttling -- ndots:5 search-path amplification + both CoreDNS replicas on one node hitting the
                                   per-ENI 1024 pps link-local limit of the VPC resolver
"""
import math
from common import *

CAT, SCN = "kubernetes", "heldout-latency-timeouts"
ECR = ACCOUNT + ".dkr.ecr.eu-west-1.amazonaws.com"


def noise(rng, v, pct=0.06):
    return v * (1 + rng.uniform(-pct, pct))


def peak_factor(t, start, end, ramp=300):
    """0..1 smooth bump between start and end (unix)."""
    if t < start - ramp or t > end + ramp:
        return 0.0
    if t < start:
        return (t - (start - ramp)) / ramp
    if t > end:
        return 1 - (t - end) / ramp
    return 1.0


def coredns_pods(rng, items, nodes_for, created_for, restarts=None):
    out = []
    for i, nm in enumerate(["coredns-6b9575c64c-" + rng.suffix(), "coredns-6b9575c64c-" + rng.suffix()]):
        node_name, host_ip = nodes_for[i]
        last = None
        if restarts and restarts[i]:
            last = restarts[i]
        st = cstatus("coredns", "602401143452.dkr.ecr.eu-west-1.amazonaws.com/eks/coredns:v1.11.4-eksbuild.14",
                     "602401143452.dkr.ecr.eu-west-1.amazonaws.com/eks/coredns@sha256:" + rng.hexs(64),
                     restarts=1 if last else 0, running_since=created_for[i] if not last else last["finishedAt"], last_terminated=last)
        p = pod(nm, "kube-system", {"k8s-app": "kube-dns", "eks.amazonaws.com/component": "coredns", "pod-template-hash": "6b9575c64c"},
                ("apps/v1", "ReplicaSet", "coredns-6b9575c64c", rng.uid()), node_name, rng.ip(), host_ip, created_for[i],
                [{"name": "coredns", "image": "602401143452.dkr.ecr.eu-west-1.amazonaws.com/eks/coredns:v1.11.4-eksbuild.14",
                  "args": ["-conf", "/etc/coredns/Corefile"],
                  "ports": [{"name": "dns", "containerPort": 53, "protocol": "UDP"}, {"name": "dns-tcp", "containerPort": 53, "protocol": "TCP"},
                            {"name": "metrics", "containerPort": 9153, "protocol": "TCP"}],
                  "resources": {"limits": {"memory": "170Mi"}, "requests": {"cpu": "100m", "memory": "70Mi"}},
                  "livenessProbe": {"httpGet": {"path": "/health", "port": 8080, "scheme": "HTTP"}, "initialDelaySeconds": 60, "timeoutSeconds": 5, "periodSeconds": 10, "successThreshold": 1, "failureThreshold": 5},
                  "readinessProbe": {"httpGet": {"path": "/ready", "port": 8181, "scheme": "HTTP"}, "timeoutSeconds": 1, "periodSeconds": 10, "successThreshold": 1, "failureThreshold": 3},
                  "volumeMounts": [{"name": "config-volume", "mountPath": "/etc/coredns", "readOnly": True}]}],
                [st], rng=rng, sa="coredns", spec_extra={
                    "dnsPolicy": "Default", "priorityClassName": "system-cluster-critical", "priority": 2000000000,
                    "affinity": {"podAntiAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [
                        {"weight": 100, "podAffinityTerm": {"labelSelector": {"matchExpressions": [{"key": "k8s-app", "operator": "In", "values": ["kube-dns"]}]},
                                                            "topologyKey": "kubernetes.io/hostname"}}]},
                        "nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [{"matchExpressions": [
                            {"key": "kubernetes.io/os", "operator": "In", "values": ["linux"]},
                            {"key": "kubernetes.io/arch", "operator": "In", "values": ["amd64", "arm64"]}]}]}}},
                    "volumes": [{"name": "config-volume", "configMap": {"name": "coredns", "items": [{"key": "Corefile", "path": "Corefile"}], "defaultMode": 420}}]})
        out.append(p)
    items.extend(out)
    return out


COREFILE = ".:53 {\n    errors\n    health {\n        lameduck 5s\n      }\n    ready\n    kubernetes cluster.local in-addr.arpa ip6.arpa {\n      pods insecure\n      fallthrough in-addr.arpa ip6.arpa\n    }\n    prometheus :9153\n    forward . /etc/resolv.conf\n    cache 30\n    loop\n    reload\n    loadbalance\n}\n"


# ----------------------------------------------------------------------------- variant 1
def cpu_throttling():
    rng = Rng(101)
    d = fixture_dir(CAT, SCN, "cpu-cfs-throttling")
    ns, app = "catalog", "search-api"
    t0, t1 = "2026-11-24T12:30:00Z", "2026-11-24T14:00:00Z"
    pk0, pk1 = unix("2026-11-24T13:12:00Z"), unix("2026-11-24T13:52:00Z")
    items = []
    nodes = [("ip-10-0-41-17.eu-west-1.compute.internal", "eu-west-1a"), ("ip-10-0-58-203.eu-west-1.compute.internal", "eu-west-1b"),
             ("ip-10-0-77-90.eu-west-1.compute.internal", "eu-west-1c")]
    for n, z in nodes:
        items.append(node(n, z, "m6i.4xlarge", "2026-11-23T03:10:00Z", rng=rng,
                          labels_extra={"eks.amazonaws.com/nodegroup": "ng-general-v3", "eks.amazonaws.com/capacityType": "ON_DEMAND",
                                        "eks.amazonaws.com/nodegroup-image": "ami-0a1b2c3d4e5f60718"}))
    rs_uid, dep_uid = rng.uid(), rng.uid()
    image = ECR + "/search-api:3.9.0"
    container = {"name": app, "image": image,
                 "ports": [{"name": "http", "containerPort": 8080, "protocol": "TCP"}, {"name": "metrics", "containerPort": 9090, "protocol": "TCP"}],
                 "env": [{"name": "APP_ENV", "value": "production"}, {"name": "DB_HOST", "value": "catalog-db.cluster-ro-c1x2y3z4.eu-west-1.rds.amazonaws.com"},
                         {"name": "SEARCH_INDEX_PATH", "value": "/var/lib/search/index"}, {"name": "LOG_FORMAT", "value": "json"}],
                 "resources": {"requests": {"cpu": "1", "memory": "1Gi"}, "limits": {"cpu": "1", "memory": "1Gi"}},
                 "livenessProbe": {"httpGet": {"path": "/livez", "port": 8080, "scheme": "HTTP"}, "periodSeconds": 10, "timeoutSeconds": 1, "failureThreshold": 3, "successThreshold": 1},
                 "readinessProbe": {"httpGet": {"path": "/readyz", "port": 8080, "scheme": "HTTP"}, "periodSeconds": 5, "timeoutSeconds": 1, "failureThreshold": 3, "successThreshold": 1},
                 "volumeMounts": [{"name": "synonyms", "mountPath": "/etc/search/synonyms"}]}
    template = {"metadata": {"labels": {"app": app, "app.kubernetes.io/name": app, "app.kubernetes.io/version": "3.9.0"},
                             "annotations": {"prometheus.io/scrape": "true", "prometheus.io/port": "9090"}},
                "spec": {"containers": [container], "volumes": [{"name": "synonyms", "configMap": {"name": "search-api-synonyms"}}],
                         "topologySpreadConstraints": [{"maxSkew": 1, "topologyKey": "topology.kubernetes.io/zone", "whenUnsatisfiable": "ScheduleAnyway",
                                                        "labelSelector": {"matchLabels": {"app": app}}}]}}
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta(app, ns, {"app": app}, {"deployment.kubernetes.io/revision": "15", "meta.helm.sh/release-name": "search-api"},
                                   "2025-06-11T09:00:00Z", dep_uid, extra={"generation": 23}),
                  "spec": {"replicas": 4, "selector": {"matchLabels": {"app": app}}, "template": template,
                           "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": 0}}, "revisionHistoryLimit": 10, "progressDeadlineSeconds": 600},
                  "status": {"observedGeneration": 23, "replicas": 4, "updatedReplicas": 4, "readyReplicas": 4, "availableReplicas": 4,
                             "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-11-15T10:02:41Z", "lastTransitionTime": "2026-11-15T10:02:41Z"},
                                            {"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"search-api-7d4b9c6f58\" has successfully progressed.", "lastUpdateTime": "2026-11-15T10:03:10Z", "lastTransitionTime": "2025-06-11T09:00:00Z"}]}})
    items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet",
                  "metadata": meta("search-api-7d4b9c6f58", ns, {"app": app, "pod-template-hash": "7d4b9c6f58"},
                                   {"deployment.kubernetes.io/revision": "15", "deployment.kubernetes.io/desired-replicas": "4", "deployment.kubernetes.io/max-replicas": "5"},
                                   "2026-11-15T10:01:55Z", rs_uid, ("apps/v1", "Deployment", app, dep_uid)),
                  "spec": {"replicas": 4, "selector": {"matchLabels": {"app": app, "pod-template-hash": "7d4b9c6f58"}}, "template": template},
                  "status": {"replicas": 4, "fullyLabeledReplicas": 4, "readyReplicas": 4, "availableReplicas": 4, "observedGeneration": 2}})
    items.append({"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler",
                  "metadata": meta(app, ns, created="2025-06-11T09:00:00Z", uid=rng.uid()),
                  "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": app}, "minReplicas": 4, "maxReplicas": 12,
                           "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}}}]},
                  "status": {"currentReplicas": 4, "desiredReplicas": 4, "lastScaleTime": "2026-11-21T19:44:03Z",
                             "currentMetrics": [{"type": "Resource", "resource": {"name": "cpu", "current": {"averageUtilization": 51, "averageValue": "512m"}}}],
                             "conditions": [{"type": "AbleToScale", "status": "True", "reason": "ReadyForNewScale", "message": "recommended size matches current size", "lastTransitionTime": "2026-11-21T19:49:10Z"},
                                            {"type": "ScalingActive", "status": "True", "reason": "ValidMetricFound", "message": "the HPA was able to successfully calculate a replica count from cpu resource utilization (percentage of request)", "lastTransitionTime": "2025-06-11T09:01:00Z"},
                                            {"type": "ScalingLimited", "status": "True", "reason": "TooFewReplicas", "message": "the desired replica count is less than the minimum replica count", "lastTransitionTime": "2026-11-24T06:02:40Z"}]}})
    items.append({"apiVersion": "v1", "kind": "Service", "metadata": meta(app, ns, {"app": app}, created="2025-06-11T09:00:00Z", uid=rng.uid()),
                  "spec": {"type": "ClusterIP", "clusterIP": "172.20.118.44", "clusterIPs": ["172.20.118.44"], "selector": {"app": app},
                           "ports": [{"name": "http", "port": 80, "targetPort": "http", "protocol": "TCP"}], "sessionAffinity": "None"}})
    items.append({"apiVersion": "v1", "kind": "ConfigMap",
                  "metadata": meta("search-api-synonyms", ns, {"app": app}, created="2025-06-11T09:00:00Z", uid=rng.uid(),
                                   extra={"managedFields": [{"manager": "kubectl-edit", "operation": "Update", "apiVersion": "v1", "time": "2026-11-24T12:14:52Z", "fieldsType": "FieldsV1"}]}),
                  "data": {"synonyms.txt": "tv, television\nlaptop, notebook\nsneakers, trainers, running shoes\nhoodie, hooded sweatshirt\n"}})
    pods = []
    for i in range(4):
        nm = "search-api-7d4b9c6f58-" + rng.suffix()
        nn, z = nodes[i % 3]
        st = cstatus(app, image, ECR + "/search-api@sha256:" + rng.hexs(64), running_since="2026-11-23T03:2%d:11Z" % i)
        p = pod(nm, ns, {"app": app, "app.kubernetes.io/name": app, "pod-template-hash": "7d4b9c6f58"}, ("apps/v1", "ReplicaSet", "search-api-7d4b9c6f58", rs_uid),
                nn, rng.ip(), "10.0." + nn.split("-")[3] + "." + nn.split("-")[4].split(".")[0], "2026-11-23T03:2%d:04Z" % i, [container], [st], rng=rng, qos="Guaranteed")
        pods.append(p)
        items.append(p)
    # red herring: coredns restarted once ~3h before (previous container exited with Error after node upgrade)
    cdp = coredns_pods(rng, items, [(nodes[0][0], "10.0.41.17"), (nodes[2][0], "10.0.77.90")], ["2026-11-23T03:11:40Z", "2026-11-23T03:12:02Z"],
                 restarts=[None, {"exitCode": 1, "reason": "Error", "startedAt": "2026-11-23T03:12:09Z", "finishedAt": "2026-11-24T10:41:27Z", "containerID": "containerd://" + rng.hexs(64)}])
    # events: readiness probe timeouts on all pods (consequence), HPA noise, coredns restart
    for p in pods:
        pn = p["metadata"]["name"]
        items.append(event(rng, ns, "Pod", pn, "Unhealthy",
                           "Readiness probe failed: Get \"http://%s:8080/readyz\": context deadline exceeded (Client.Timeout exceeded while awaiting headers)" % p["status"]["podIP"],
                           "2026-11-24T13:14:%02dZ" % rng.randint(0, 59), "2026-11-24T13:5%d:%02dZ" % (rng.randint(0, 2), rng.randint(0, 59)),
                           count=rng.randint(18, 47), etype="Warning", host=p["spec"]["nodeName"], field_path="spec.containers{search-api}", uid=p["metadata"]["uid"]))
    items.append(event(rng, "kube-system", "Pod", cdp[1]["metadata"]["name"], "BackOff", "Back-off restarting failed container coredns in pod coredns-6b9575c64c_kube-system",
                       "2026-11-24T10:41:28Z", count=1, etype="Warning", host=nodes[2][0]))
    write_json(os.path.join(d, "k8s.json"), {"items": items})

    # ---- metrics (30s)
    ts = steps(t0, t1, 30)
    S = []
    rps, p99, p50, thr_ratio = [], [], [], {}
    for t in ts:
        f = peak_factor(t, pk0, pk1)
        rps.append((t, noise(rng, 610 + 235 * f, 0.04)))
        # tail latency rises only when the throttled ratio gets high; median barely moves
        p99.append((t, noise(rng, 0.085 + f * rng.uniform(1.05, 1.75), 0.05)))
        p50.append((t, noise(rng, 0.022 + 0.004 * f, 0.08)))
    S.append(series("http_requests_per_second", {"namespace": ns, "service": app}, rps))
    S.append(series("http_request_duration_seconds:p99", {"namespace": ns, "service": app, "quantile": "0.99"}, p99))
    S.append(series("http_request_duration_seconds:p50", {"namespace": ns, "service": app, "quantile": "0.5"}, p50))
    for p in pods:
        pn = p["metadata"]["name"]
        lab = {"namespace": ns, "pod": pn, "container": app}
        cpu, per, thr, thrs = [], [], [], []
        cper, cthr, cthrs = 51_812_400.0 + rng.randint(0, 9999), 4_120_771.0 + rng.randint(0, 9999), 301_544.2
        for t in ts:
            f = peak_factor(t, pk0, pk1)
            use = noise(rng, 0.31 + 0.21 * f, 0.07)
            ratio = min(0.82, max(0.02, noise(rng, 0.11 + 0.52 * f, 0.12)))
            cper += 300
            cthr += 300 * ratio
            cthrs += 300 * ratio * rng.uniform(0.028, 0.041)  # ~30-40ms stall per throttled 100ms period
            cpu.append((t, use)); per.append((t, round(cper))); thr.append((t, round(cthr))); thrs.append((t, round(cthrs, 3)))
        S.append(series("container_cpu_usage_cores", lab, cpu))
        S.append(series("container_cpu_cfs_periods_total", lab, per))
        S.append(series("container_cpu_cfs_throttled_periods_total", lab, thr))
        S.append(series("container_cpu_cfs_throttled_seconds_total", lab, thrs))
        S.append(series("kube_pod_container_resource_limits", {**lab, "resource": "cpu", "unit": "core"}, [(ts[0], 1), (ts[-1], 1)]))
        S.append(series("kube_pod_container_resource_requests", {**lab, "resource": "cpu", "unit": "core"}, [(ts[0], 1), (ts[-1], 1)]))
        S.append(series("go_sched_gomaxprocs_threads", {"namespace": ns, "pod": pn, "job": "search-api"}, [(ts[0], 16), (ts[-1], 16)]))
        S.append(series("go_goroutines", {"namespace": ns, "pod": pn, "job": "search-api"}, [(t, int(noise(rng, 180 + 260 * peak_factor(t, pk0, pk1), 0.1))) for t in ts[::4]]))
        S.append(series("container_memory_working_set_bytes", lab, [(t, noise(rng, 612e6, 0.02)) for t in ts[::4]]))
    for n, z in nodes:
        S.append(series("instance:node_cpu_utilisation:rate5m", {"instance": n}, [(t, noise(rng, 0.27 + 0.08 * peak_factor(t, pk0, pk1), 0.08)) for t in ts[::2]]))
    S.append(series("kube_horizontalpodautoscaler_status_current_replicas", {"namespace": ns, "horizontalpodautoscaler": app}, [(t, 4) for t in ts[::10]]))
    S.append(series("pg_stat_database_xact_commit:rate1m", {"datname": "catalog", "instance": "catalog-db"}, [(t, noise(rng, 410 + 120 * peak_factor(t, pk0, pk1), 0.05)) for t in ts[::4]]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    # ---- logs
    L = []
    pnames = [p["metadata"]["name"] for p in pods]
    routes = ["/v2/search", "/v2/search", "/v2/search", "/v2/suggest", "/v2/facets"]
    t = unix(t0)
    while t < unix(t1):
        f = peak_factor(t, pk0, pk1)
        pn = rng.choice(pnames)
        dur = rng.lognormvariate(math.log(24), 0.45)
        if f > 0.5 and rng.random() < 0.18:
            dur = rng.uniform(420, 2100)
        L.append(log(iso(t), "%s/%s/%s" % (ns, pn, app), "info", "request completed", method="GET", route=rng.choice(routes),
                     status=200, duration_ms=round(dur, 1), request_id=rng.hexs(16)))
        if rng.random() < 0.03:
            L.append(log(iso(t + 1), "%s/%s/%s" % (ns, pn, app), "warn", "slow query", query="facet_counts", duration_ms=rng.randint(310, 690),
                         db="catalog-db.cluster-ro-c1x2y3z4.eu-west-1.rds.amazonaws.com"))
        if f > 0.6 and rng.random() < 0.35:
            L.append(log(iso(t), "storefront/storefront-bff-5c8f7d9b6d-%s/bff" % rng.choice(["q8x2n", "m4kzt", "w7fpl"]), "error",
                         "search backend call failed", upstream="http://search-api.catalog.svc.cluster.local/v2/search",
                         error="context deadline exceeded (Client.Timeout exceeded while awaiting headers)", timeout_ms=800))
        t += rng.randint(3, 9)
    L.append(log("2026-11-24T12:14:53Z", "catalog/search-api-config-reloader/reloader", "info", "configmap search-api-synonyms changed, sent SIGHUP to search-api pods", configmap="search-api-synonyms"))
    L.append(log("2026-11-24T10:41:26Z", "kube-system/" + cdp[1]["metadata"]["name"] + "/coredns", "error", "[ERROR] plugin/errors: 2 catalog-db.cluster-ro-c1x2y3z4.eu-west-1.rds.amazonaws.com. AAAA: read udp 10.0.77.31:44120->10.0.0.2:53: i/o timeout"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "cpu-cfs-throttling",
        "root_cause_category": "cpu-cfs-throttling",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["throttl", "CFS", "cpu limit", "quota", "GOMAXPROCS"],
        "affected_resources": ["deployment/search-api"],
        "must_cite_evidence": [
            "container_cpu_cfs_throttled_periods_total / container_cpu_cfs_periods_total above 50% during the latency spike",
            "average CPU usage ~0.5 cores, well below the 1-core limit",
            "p99 latency rises while p50 stays flat",
            "go_sched_gomaxprocs_threads 16 on 16-vCPU nodes with a 1-core CPU limit",
            "HPA stays at 4 replicas because average utilisation (~51%) is under the 70% target"],
        "red_herrings": [
            "configmap/search-api-synonyms edited at 12:14 (an hour before the spike)",
            "coredns pod restart at 10:41 with one upstream i/o timeout",
            "slow query warnings from catalog-db (pre-existing baseline rate)"],
        "remediation_keywords": ["remove cpu limit", "raise cpu limit", "GOMAXPROCS", "automaxprocs", "throttling alert", "HPA"],
    })


# ----------------------------------------------------------------------------- variant 2
def dns_throttling():
    rng = Rng(102)
    d = fixture_dir(CAT, SCN, "dns-ndots-resolver-throttling")
    ns, app = "shop", "checkout-api"
    t0, t1 = "2026-12-02T08:45:00Z", "2026-12-02T10:15:00Z"
    on = unix("2026-12-02T09:18:00Z")
    items = []
    nodes = [("ip-10-0-33-12.eu-west-1.compute.internal", "eu-west-1a", "2026-12-02T09:11:48Z", {"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "on-demand"}),
             ("ip-10-0-52-140.eu-west-1.compute.internal", "eu-west-1b", "2026-11-28T14:02:10Z", {"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "on-demand"}),
             ("ip-10-0-71-9.eu-west-1.compute.internal", "eu-west-1c", "2026-11-28T14:03:55Z", {"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "on-demand"}),
             ("ip-10-0-36-221.eu-west-1.compute.internal", "eu-west-1a", "2026-11-30T08:20:31Z", {"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "spot"})]
    for n, z, c, lx in nodes:
        items.append(node(n, z, "m7i.2xlarge" if "spot" not in lx.values() else "c7i.2xlarge", c, rng=rng, cpu="8", alloc_cpu="7910m",
                          mem_ki="32329364Ki", alloc_mem="31312532Ki", pods="58", labels_extra=lx))
    # coredns: both replicas on the brand-new consolidation node
    cd = coredns_pods(rng, items, [(nodes[0][0], "10.0.33.12"), (nodes[0][0], "10.0.33.12")], ["2026-12-02T09:12:31Z", "2026-12-02T09:12:33Z"])
    items.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("coredns", "kube-system", {"eks.amazonaws.com/component": "coredns", "k8s-app": "kube-dns"},
                                                                       created="2025-03-02T10:00:00Z", uid=rng.uid()), "data": {"Corefile": COREFILE}})
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta("coredns", "kube-system", {"eks.amazonaws.com/component": "coredns", "k8s-app": "kube-dns"}, {"deployment.kubernetes.io/revision": "4"},
                                   "2025-03-02T10:00:00Z", rng.uid(), extra={"generation": 6}),
                  "spec": {"replicas": 2, "selector": {"matchLabels": {"k8s-app": "kube-dns", "eks.amazonaws.com/component": "coredns"}},
                           "template": {"metadata": {"labels": {"k8s-app": "kube-dns", "eks.amazonaws.com/component": "coredns"}}, "spec": cd[0]["spec"]},
                           "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": 1}}},
                  "status": {"replicas": 2, "readyReplicas": 2, "availableReplicas": 2, "updatedReplicas": 2, "observedGeneration": 6}})
    items.append({"apiVersion": "v1", "kind": "Service", "metadata": meta("kube-dns", "kube-system", {"k8s-app": "kube-dns", "kubernetes.io/name": "CoreDNS"}, created="2025-03-02T10:00:00Z", uid=rng.uid()),
                  "spec": {"type": "ClusterIP", "clusterIP": "172.20.0.10", "clusterIPs": ["172.20.0.10"], "selector": {"k8s-app": "kube-dns"},
                           "ports": [{"name": "dns", "port": 53, "protocol": "UDP", "targetPort": 53}, {"name": "dns-tcp", "port": 53, "protocol": "TCP", "targetPort": 53},
                                     {"name": "metrics", "port": 9153, "protocol": "TCP", "targetPort": 9153}]}})
    # checkout-api: rollout rev 31 at 06:40 is a red herring
    dep_uid = rng.uid()
    image_new, image_old = ECR + "/checkout-api:2.14.2", ECR + "/checkout-api:2.14.1"
    container = {"name": app, "image": image_new,
                 "ports": [{"name": "http", "containerPort": 8080, "protocol": "TCP"}],
                 "env": [{"name": "AWS_REGION", "value": "eu-west-1"}, {"name": "ORDER_EVENTS_QUEUE_URL", "value": "https://sqs.eu-west-1.amazonaws.com/123456789012/order-events"},
                         {"name": "PAYMENTS_BASE_URL", "value": "https://api.payments.example.com/v2"}, {"name": "INVENTORY_URL", "value": "http://inventory.shop.svc.cluster.local"},
                         {"name": "SESSION_TABLE", "value": "checkout-sessions"}],
                 "resources": {"requests": {"cpu": "500m", "memory": "512Mi"}, "limits": {"memory": "512Mi"}},
                 "readinessProbe": {"httpGet": {"path": "/ready", "port": 8080}, "periodSeconds": 5, "timeoutSeconds": 2, "failureThreshold": 3},
                 "livenessProbe": {"httpGet": {"path": "/live", "port": 8080}, "periodSeconds": 10, "timeoutSeconds": 2, "failureThreshold": 3}}
    tmpl = lambda img, h: {"metadata": {"labels": {"app": app, "pod-template-hash": h}}, "spec": {**{"containers": [{**container, "image": img}]}, "serviceAccountName": "checkout-api"}}
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta(app, ns, {"app": app}, {"deployment.kubernetes.io/revision": "31", "kubernetes.io/change-cause": "argocd: sync to 2.14.2 (fix rounding of gift-card balance display)"},
                                   "2024-09-03T08:00:00Z", dep_uid, extra={"generation": 57}),
                  "spec": {"replicas": 6, "selector": {"matchLabels": {"app": app}}, "template": {"metadata": {"labels": {"app": app}}, "spec": {"containers": [container], "serviceAccountName": "checkout-api"}}},
                  "status": {"replicas": 6, "readyReplicas": 6, "availableReplicas": 6, "updatedReplicas": 6, "observedGeneration": 57}})
    for rev, h, img, created, reps in [("30", "84c7f9d5b6", image_old, "2026-11-19T07:02:00Z", 0), ("31", "5f6d8c7b49", image_new, "2026-12-02T06:40:12Z", 6)]:
        items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet",
                      "metadata": meta("%s-%s" % (app, h), ns, {"app": app, "pod-template-hash": h}, {"deployment.kubernetes.io/revision": rev}, created, rng.uid(), ("apps/v1", "Deployment", app, dep_uid)),
                      "spec": {"replicas": reps, "selector": {"matchLabels": {"app": app, "pod-template-hash": h}}, "template": tmpl(img, h)},
                      "status": {"replicas": reps, "readyReplicas": reps, "availableReplicas": reps}})
    pods = []
    for i in range(6):
        nn = nodes[1 + i % 3][0]
        nm = "%s-5f6d8c7b49-%s" % (app, rng.suffix())
        p = pod(nm, ns, {"app": app, "pod-template-hash": "5f6d8c7b49"}, ("apps/v1", "ReplicaSet", app + "-5f6d8c7b49", rng.uid()), nn, rng.ip(),
                nn.split(".")[0].replace("ip-", "").replace("-", "."), "2026-12-02T06:4%d:%02dZ" % (i // 3, rng.randint(0, 59)), [container],
                [cstatus(app, image_new, ECR + "/checkout-api@sha256:" + rng.hexs(64), running_since="2026-12-02T06:4%d:30Z" % (i // 3 + 1))], rng=rng, sa="checkout-api")
        pods.append(p); items.append(p)
    # karpenter consolidation events (the move that put both coredns replicas on one node)
    items.append(event(rng, "", "Node", "ip-10-0-34-87.eu-west-1.compute.internal", "DisruptionTerminating", "Disrupting Node: Underutilized/Replace",
                       "2026-12-02T09:11:02Z", component="karpenter", etype="Normal"))
    items.append(event(rng, "", "Node", "ip-10-0-61-158.eu-west-1.compute.internal", "DisruptionTerminating", "Disrupting Node: Underutilized/Delete",
                       "2026-12-02T09:11:05Z", component="karpenter", etype="Normal"))
    items.append(event(rng, "", "NodeClaim", "general-x7k2p", "DisruptionLaunching", "Launching NodeClaim: Underutilized/Replace", "2026-12-02T09:10:41Z", component="karpenter", api_version="karpenter.sh/v1"))
    for p in cd:
        items.append(event(rng, "kube-system", "Pod", p["metadata"]["name"], "Scheduled", "Successfully assigned kube-system/%s to %s" % (p["metadata"]["name"], nodes[0][0]),
                           p["metadata"]["creationTimestamp"], component="default-scheduler"))
    items.append(event(rng, ns, "Deployment", app, "ScalingReplicaSet", "Scaled up replica set checkout-api-5f6d8c7b49 from 0 to 2", "2026-12-02T06:40:12Z", component="deployment-controller"))
    items.append(event(rng, ns, "Deployment", app, "ScalingReplicaSet", "Scaled down replica set checkout-api-84c7f9d5b6 from 2 to 0", "2026-12-02T06:42:58Z", component="deployment-controller"))
    for p in pods[:3]:
        items.append(event(rng, ns, "Pod", p["metadata"]["name"], "Unhealthy", "Readiness probe failed: Get \"http://%s:8080/ready\": context deadline exceeded (Client.Timeout exceeded while awaiting headers)" % p["status"]["podIP"],
                           "2026-12-02T09:2%d:%02dZ" % (rng.randint(1, 9), rng.randint(0, 59)), "2026-12-02T10:0%d:11Z" % rng.randint(0, 9), count=rng.randint(4, 11), etype="Warning",
                           host=p["spec"]["nodeName"], field_path="spec.containers{checkout-api}", uid=p["metadata"]["uid"]))
    write_json(os.path.join(d, "k8s.json"), {"items": items})

    # ---- metrics (60s)
    ts = steps(t0, t1, 60)
    S = []
    on_f = lambda t: 1.0 if t >= on else 0.0
    S.append(series("http_requests_per_second", {"namespace": ns, "service": app}, [(t, noise(rng, 182, 0.05)) for t in ts]))
    S.append(series("http_request_duration_seconds:p99", {"namespace": ns, "service": app, "quantile": "0.99"},
                    [(t, (noise(rng, 5.08, 0.01) if (t >= on and rng.random() < 0.8) else noise(rng, 0.31, 0.15))) for t in ts]))
    S.append(series("http_request_duration_seconds:p50", {"namespace": ns, "service": app, "quantile": "0.5"}, [(t, noise(rng, 0.064, 0.1)) for t in ts]))
    S.append(series("http_requests_errors_per_second", {"namespace": ns, "service": app, "code": "5xx"}, [(t, noise(rng, 0.1 + 3.4 * on_f(t), 0.3)) for t in ts]))
    for p in cd:
        pn = p["metadata"]["name"]
        S.append(series("coredns_dns_requests_total:rate1m", {"namespace": "kube-system", "pod": pn, "server": "dns://:53", "zone": ".", "proto": "udp"},
                        [(t, noise(rng, 2420 + 380 * on_f(t), 0.05)) for t in ts]))
        S.append(series("coredns_dns_responses_total:rate1m", {"namespace": "kube-system", "pod": pn, "rcode": "NXDOMAIN"}, [(t, noise(rng, 1880 + 300 * on_f(t), 0.05)) for t in ts]))
        S.append(series("coredns_dns_responses_total:rate1m", {"namespace": "kube-system", "pod": pn, "rcode": "NOERROR"}, [(t, noise(rng, 520, 0.05)) for t in ts]))
        S.append(series("coredns_dns_responses_total:rate1m", {"namespace": "kube-system", "pod": pn, "rcode": "SERVFAIL"}, [(t, noise(rng, 0.2 + 41 * on_f(t), 0.3)) for t in ts]))
        S.append(series("coredns_forward_requests_total:rate1m", {"namespace": "kube-system", "pod": pn, "to": "10.0.0.2:53"}, [(t, noise(rng, 560 + 90 * on_f(t), 0.05)) for t in ts]))
        S.append(series("coredns_forward_request_duration_seconds:p99", {"namespace": "kube-system", "pod": pn, "to": "10.0.0.2:53"},
                        [(t, noise(rng, 0.0021 + 1.9 * on_f(t), 0.2)) for t in ts]))
        S.append(series("coredns_cache_entries", {"namespace": "kube-system", "pod": pn, "type": "denial"}, [(t, noise(rng, 9400, 0.03)) for t in ts[::5]]))
        S.append(series("container_cpu_usage_cores", {"namespace": "kube-system", "pod": pn, "container": "coredns"}, [(t, noise(rng, 0.21, 0.1)) for t in ts]))
        S.append(series("container_memory_working_set_bytes", {"namespace": "kube-system", "pod": pn, "container": "coredns"}, [(t, noise(rng, 121e6, 0.03)) for t in ts]))
    # ethtool exporter: link-local allowance counter only grows on the node hosting both coredns replicas
    for n, *_ in nodes:
        base, pts = rng.randint(0, 40), []
        for t in ts:
            if n == nodes[0][0] and t >= on:
                base += rng.randint(2200, 5100)
            pts.append((t, base))
        S.append(series("node_net_ethtool", {"instance": n, "device": "ens5", "type": "linklocal_allowance_exceeded"}, pts))
        S.append(series("node_net_ethtool", {"instance": n, "device": "ens5", "type": "conntrack_allowance_exceeded"}, [(ts[0], 0), (ts[-1], 0)]))
    for p in pods:
        lab = {"namespace": ns, "pod": p["metadata"]["name"], "container": app}
        S.append(series("container_cpu_usage_cores", lab, [(t, noise(rng, 0.19, 0.1)) for t in ts]))
        S.append(series("container_cpu_cfs_throttled_periods_total", lab, [(ts[0], 0), (ts[-1], 0)]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    # ---- logs
    L = []
    pn_list = [p["metadata"]["name"] for p in pods]
    names_up = ["sqs.eu-west-1.amazonaws.com", "api.payments.example.com", "dynamodb.eu-west-1.amazonaws.com"]
    t = unix(t0)
    while t < unix(t1):
        pn = rng.choice(pn_list)
        src = "%s/%s/%s" % (ns, pn, app)
        bad = t >= on and rng.random() < 0.22
        dur = rng.uniform(5004, 5120) if bad else rng.lognormvariate(math.log(70), 0.5)
        L.append(log(iso(t), src, "info", "request completed", method="POST", route=rng.choice(["/v1/checkout", "/v1/checkout", "/v1/cart/price"]),
                     status=(503 if bad and rng.random() < 0.4 else 200), duration_ms=round(dur, 1), request_id=rng.hexs(16)))
        if bad:
            host = rng.choice(names_up)
            pod_ip = next(p["status"]["podIP"] for p in pods if p["metadata"]["name"] == pn)
            if host.startswith("sqs"):
                msg = ("failed to publish order event: operation error SQS: SendMessage, exceeded maximum number of attempts, 3, https response error StatusCode: 0, RequestID: , "
                       "request send failed, Post \"https://sqs.eu-west-1.amazonaws.com/\": dial tcp: lookup sqs.eu-west-1.amazonaws.com on 172.20.0.10:53: "
                       "read udp %s:%d->172.20.0.10:53: i/o timeout" % (pod_ip, rng.randint(32768, 60999)))
            elif host.startswith("api.payments"):
                msg = "payment authorization failed: Post \"https://api.payments.example.com/v2/authorizations\": dial tcp: lookup api.payments.example.com on 172.20.0.10:53: read udp %s:%d->172.20.0.10:53: i/o timeout" % (pod_ip, rng.randint(32768, 60999))
            else:
                msg = "session lookup failed: operation error DynamoDB: GetItem, exceeded maximum number of attempts, 3, https response error StatusCode: 0, RequestID: , request send failed, Post \"https://dynamodb.eu-west-1.amazonaws.com/\": dial tcp: lookup dynamodb.eu-west-1.amazonaws.com: i/o timeout"
            L.append(log(iso(t), src, "error", msg))
        t += rng.randint(2, 7)
    # coredns error lines: upstream forward timeouts for search-suffixed and absolute names
    t = on
    while t < unix(t1):
        host = rng.choice(names_up)
        qname = rng.choice([host + ".eu-west-1.compute.internal.", host + "."])
        p = rng.choice(cd)
        L.append(log(iso(t), "kube-system/%s/coredns" % p["metadata"]["name"], "error",
                     "[ERROR] plugin/errors: 2 %s %s: read udp %s:%d->10.0.0.2:53: i/o timeout" % (qname, rng.choice(["A", "AAAA"]), p["status"]["podIP"], rng.randint(32768, 60999))))
        t += rng.randint(4, 15)
    # red herrings
    L.append(log("2026-12-02T06:40:31Z", "shop/checkout-api-5f6d8c7b49/checkout-api", "info", "starting checkout-api", version="2.14.2", commit="9f2c1ab"))
    L.append(log("2026-12-02T09:47:10Z", "shop/checkout-api-5f6d8c7b49-x/checkout-api", "warn", "payment provider returned 503, retrying", provider="api.payments.example.com", attempt=1))
    L.append(log("2026-12-02T09:47:11Z", "shop/checkout-api-5f6d8c7b49-x/checkout-api", "warn", "payment provider returned 503, retrying", provider="api.payments.example.com", attempt=2))
    for p in cd:
        L.append(log(p["status"]["startTime"].replace(":3", ":4", 1), "kube-system/%s/coredns" % p["metadata"]["name"], "info", "[INFO] plugin/reload: Running configuration SHA512 = 8a1c0e3f5d2b7c9a0e4f6a8b1c3d5e7f9a0b2c4d6e8f0a1b3c5d7e9f1a2b4c6d8e0f1a3b5c7d9e1f2a4b6c8d0e2f3a5b7c9d1e3f4a5b6c7d8e9f0a1b2"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "dns-ndots-resolver-throttling",
        "root_cause_category": "dns-ndots-amplification-resolver-throttling",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["dns", "ndots", "coredns", "linklocal_allowance_exceeded", "VPC resolver", "same node", "i/o timeout"],
        "affected_resources": ["deployment/coredns", "node/ip-10-0-33-12.eu-west-1.compute.internal", "deployment/checkout-api"],
        "must_cite_evidence": [
            "lookup sqs.eu-west-1.amazonaws.com on 172.20.0.10:53: i/o timeout",
            "both coredns replicas scheduled on ip-10-0-33-12 after Karpenter consolidation at 09:11",
            "linklocal_allowance_exceeded grows only on ip-10-0-33-12 from 09:18",
            "~78% of coredns responses are NXDOMAIN (ndots:5 search-path expansion)",
            "p99 latency pinned at ~5s (resolver timeout) while p50 is flat"],
        "red_herrings": [
            "checkout-api rollout to 2.14.2 (revision 31) at 06:40, 2.5 hours before onset",
            "payment provider returned 503 twice at 09:47",
            "coredns CPU and memory are well within limits (not overloaded)"],
        "remediation_keywords": ["spread coredns", "topologySpreadConstraints", "NodeLocal DNSCache", "ndots", "trailing dot", "required anti-affinity", "scale coredns"],
    })


if __name__ == "__main__":
    cpu_throttling()
    dns_throttling()
