"""observability/heldout-log-volume-spike: log ingestion jumps several-fold at 10:06.

Variants:
  kubelet-orphaned-pod-spam  -- after an EFS CSI node-plugin upgrade, kubelet on 4 nodes logs the orphaned-pod volume error
                                on every 2 s housekeeping pass (kubernetes/kubernetes#60987 class of bug)
  coredns-query-logging      -- someone added the CoreDNS `log` plugin while debugging; every query is logged at [INFO],
                                and ndots:5 search-path expansion makes most of them NXDOMAIN
Each logs.jsonl has a few thousand lines and stays under 1 MB.
"""
import math
from common import *

CAT, SCN = "observability", "heldout-log-volume-spike"
T0, T1, ON = "2026-12-04T10:00:00Z", "2026-12-04T10:20:00Z", "2026-12-04T10:06:00Z"


def klog_ts(t, rng):
    dt = datetime.fromtimestamp(t, tz=timezone.utc)
    return "%s%02d%02d %s.%06d" % ("E", dt.month, dt.day, dt.strftime("%H:%M:%S"), rng.randint(0, 999999))


def baseline(rng, L, end=T1):
    """Ordinary application traffic shared by both variants (~1 line/s)."""
    pods = {"shop/checkout-api-5f6d8c7b49-rht4p/checkout-api": 0.35, "shop/checkout-api-5f6d8c7b49-tbsgt/checkout-api": 0.35,
            "catalog/search-api-7d4b9c6f58-q2mzt/search-api": 0.4, "payments/payments-api-6d8f9c7b4-k2x9p/app": 0.25}
    t = unix(T0)
    while t < unix(end):
        src = rng.choices(list(pods), weights=list(pods.values()))[0]
        ms = rng.randint(0, 999)
        ts = iso(t) .replace("Z", ".%03dZ" % ms)
        if "checkout" in src:
            L.append(log(ts, src, "info", "POST /v1/checkout %d %dms order_id=ord_%s" % (rng.choice([200, 200, 200, 201]), rng.randint(40, 300), rng.hexs(10))))
        elif "search" in src:
            L.append(log(ts, src, "info", "GET /v2/search q=%s hits=%d %dms" % (rng.choice(["boots", "tv", "hoodie", "laptop", "socks"]), rng.randint(0, 900), rng.randint(5, 60))))
        else:
            L.append(log(ts, src, "info", "payment %s captured amount=%.2f currency=EUR psp=adyen" % (rng.uid(), rng.uniform(5, 400))))
            if rng.random() < 0.03:
                L.append(log(ts, src, "warn", "slow query detected duration_ms=%d query=select_payment_by_ref" % rng.randint(500, 1400)))
        t += rng.choice([0, 1, 1, 1, 2])
    # kubelet background chatter on a healthy node
    t = unix(T0) + 7
    while t < unix(end):
        L.append(log(iso(t), "node/ip-10-0-52-140/kubelet", "info",
                     "I%s    2611 kubelet.go:2473] \"SyncLoop (PLEG): event for pod\" pod=\"shop/checkout-api-5f6d8c7b49-%s\" event={\"ID\":\"%s\",\"Type\":\"ContainerStarted\"}" % (
                         klog_ts(t, rng)[1:], rng.suffix(), rng.uid())))
        t += rng.randint(40, 120)


def ingest_metrics(rng, mult_fn, group):
    ts = steps(T0, T1, 60)
    return {"series": [series("IncomingBytes", {"namespace": "AWS/Logs", "LogGroupName": group, "stat": "Sum"},
                              [(t, round(rng.uniform(0.95, 1.05) * 2.4e6 * mult_fn(t))) for t in ts]),
                       series("IncomingLogEvents", {"namespace": "AWS/Logs", "LogGroupName": group, "stat": "Sum"},
                              [(t, round(rng.uniform(0.95, 1.05) * 9800 * mult_fn(t))) for t in ts])]}


# ----------------------------------------------------------------------------- variant 1
def kubelet_spam():
    rng = Rng(501)
    d = fixture_dir(CAT, SCN, "kubelet-orphaned-pod-spam")
    L = []
    baseline(rng, L)
    nodes = ["ip-10-0-12-34", "ip-10-0-45-67", "ip-10-0-77-90", "ip-10-0-88-201"]
    pids = {n: rng.randint(2400, 3100) for n in nodes}
    orphans = {n: [rng.uid() for _ in range(rng.randint(1, 3))] for n in nodes}
    # trigger: the CSI node plugin restarts during the upgrade; unmounts fail for ~40s
    for n in nodes:
        t = unix("2026-12-04T10:05:20Z") + rng.randint(0, 15)
        for _ in range(rng.randint(3, 6)):
            vol = "pvc-" + rng.uid()
            L.append(log(iso(t), "node/%s/kubelet" % n, "error",
                         "%s    %d reconciler_common.go:169] \"operationExecutor.UnmountVolume failed (controllerAttachDetachEnabled true) for volume \\\"%s\\\" (UniqueName: \\\"kubernetes.io/csi/efs.csi.aws.com^fs-0a1b2c3d4e5f60718::fsap-0123456789abcdef0\\\") pod \\\"%s\\\" (UID: \\\"%s\\\") : kubernetes.io/csi: Unmounter.TearDownAt failed to get CSI client: driver name efs.csi.aws.com not found in the list of registered CSI drivers\"" % (
                             klog_ts(t, rng), pids[n], vol, orphans[n][0], orphans[n][0])))
            t += rng.randint(4, 9)
    # the spam: every housekeeping pass (~2s) per node, forever
    for n in nodes:
        t = unix(ON) + rng.randint(0, 20)
        while t < unix(T1):
            uid = orphans[n][0]
            kt = klog_ts(t, rng)
            L.append(log(iso(t).replace("Z", ".%sZ" % kt[-6:-3]), "node/%s/kubelet" % n, "error",
                         "%s    %d kubelet_volumes.go:263] \"There were many similar errors. Turn up verbosity to see them.\" err=\"orphaned pod \\\"%s\\\" found, but volume paths are still present on disk\" numErrs=%d" % (
                             kt, pids[n], uid, len(orphans[n]))))
            t += 2
    # red herrings: a small burst of payment provider timeouts and one deploy
    for i in range(14):
        L.append(log(plus("2026-12-04T10:11:00Z", seconds=3 * i), "payments/payments-api-6d8f9c7b4-k2x9p/app", "warn",
                     "psp request timeout after 3000ms provider=adyen attempt=%d" % (1 + i % 3)))
    L.append(log("2026-12-04T10:03:12Z", "catalog/search-api-7d4b9c6f58-q2mzt/search-api", "info", "starting search-api version=3.9.1 commit=4c1d2e9"))
    L.append(log("2026-12-04T10:05:18Z", "kube-system/efs-csi-node-8xk2p/efs-plugin", "info", "I1204 10:05:18.102114       1 driver.go:150] Did not find any input tags. Version: v2.1.4"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)
    write_json(os.path.join(d, "metrics.json"), ingest_metrics(rng, lambda t: 1.0 if t < unix(ON) else 3.6, "/aws/eks/prod-eu/nodes"), compact=True)
    write_json(os.path.join(d, "k8s.json"), {"items": [
        {"apiVersion": "apps/v1", "kind": "DaemonSet",
         "metadata": meta("efs-csi-node", "kube-system", {"app": "efs-csi-node", "app.kubernetes.io/name": "aws-efs-csi-driver"}, {"deprecated.daemonset.template.generation": "7"},
                          "2025-05-12T10:00:00Z", Rng(5011).uid(), extra={"generation": 7, "managedFields": [{"manager": "eks", "operation": "Apply", "apiVersion": "apps/v1", "time": "2026-12-04T10:05:02Z", "fieldsType": "FieldsV1"}]}),
         "spec": {"selector": {"matchLabels": {"app": "efs-csi-node"}}, "updateStrategy": {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": "10%"}},
                  "template": {"metadata": {"labels": {"app": "efs-csi-node"}}, "spec": {"containers": [{"name": "efs-plugin", "image": "602401143452.dkr.ecr.eu-west-1.amazonaws.com/eks/aws-efs-csi-driver:v2.1.4"}]}}},
         "status": {"desiredNumberScheduled": 9, "currentNumberScheduled": 9, "numberReady": 9, "updatedNumberScheduled": 9, "observedGeneration": 7}}]})
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "kubelet-orphaned-pod-spam",
        "root_cause_category": "kubelet-orphaned-pod-volume-error-loop",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "retry-storm",
        "root_cause_keywords": ["kubelet", "orphaned pod", "volume paths", "efs-csi", "housekeeping", "every 2 seconds"],
        "affected_resources": ["daemonset/efs-csi-node", "node/ip-10-0-12-34", "node/ip-10-0-45-67", "node/ip-10-0-77-90", "node/ip-10-0-88-201"],
        "must_cite_evidence": [
            "orphaned pod \"<uid>\" found, but volume paths are still present on disk",
            "same error repeated every ~2s per node from 10:06 on four nodes",
            "UnmountVolume failed: driver name efs.csi.aws.com not found in the list of registered CSI drivers at 10:05 during the efs-csi-node rollout"],
        "red_herrings": [
            "payments-api psp request timeout warnings at 10:11 (14 lines)",
            "search-api 3.9.1 deploy at 10:03",
            "slow query detected warnings (pre-existing)"],
        "remediation_keywords": ["clean up orphaned pod directories", "unmount", "/var/lib/kubelet/pods", "drain and replace node", "rate-limit kubelet errors", "dedupe"],
        "logpipe": {"dominant_template_contains": "orphaned pod", "dominant_level": "error", "min_byte_reduction": 0.5, "min_event_reduction": 0.5},
    })


# ----------------------------------------------------------------------------- variant 2
def coredns_log():
    rng = Rng(502)
    d = fixture_dir(CAT, SCN, "coredns-query-logging")
    L = []
    baseline(rng, L)
    cd = ["kube-system/coredns-6b9575c64c-7wq4d/coredns", "kube-system/coredns-6b9575c64c-ln2xs/coredns"]
    clients = {"shop": ["10.0.41.77", "10.0.58.12", "10.0.71.201"], "catalog": ["10.0.44.9", "10.0.62.133"], "payments": ["10.0.39.18"], "monitoring": ["10.0.66.4"]}
    external = ["sqs.eu-west-1.amazonaws.com", "dynamodb.eu-west-1.amazonaws.com", "api.payments.example.com", "sts.eu-west-1.amazonaws.com", "s3.eu-west-1.amazonaws.com",
                "catalog-db.cluster-ro-c1x2y3z4.eu-west-1.rds.amazonaws.com", "o123456.ingest.sentry.example.com"]
    internal = ["inventory.shop.svc.cluster.local", "redis-master.shop.svc.cluster.local", "search-api.catalog", "prometheus-k8s.monitoring.svc"]
    for p in cd:
        t = unix("2026-12-04T10:05:58Z") + rng.randint(0, 3)
        L.append(log(iso(t), p, "info", "[INFO] Reloading"))
        L.append(log(iso(t + 1), p, "info", "[INFO] plugin/reload: Running configuration SHA512 = %s" % (rng.hexs(128))))
        L.append(log(iso(t + 1), p, "info", "[INFO] Reloading complete"))

    def q(t, src, client, name, qtype, rcode, flags, size, dur):
        return log(iso(t).replace("Z", ".%03dZ" % rng.randint(0, 999)), src, "info",
                   "[INFO] %s:%d - %d \"%s IN %s udp %d false 1232\" %s %s %d %.9fs" % (client, rng.randint(32768, 60999), rng.randint(1, 65535), qtype, name, len(name) + 28, rcode, flags, size, dur))

    t = unix(ON) + 2
    while t < unix(T1):
        ns = rng.choices(list(clients), weights=[5, 3, 1, 1])[0]
        client = rng.choice(clients[ns])
        src = rng.choice(cd)
        if rng.random() < 0.72:
            host = rng.choice(external)
            for qtype in rng.sample(["A", "AAAA"], 2):
                for sfx in ["%s.svc.cluster.local." % ns, "svc.cluster.local.", "cluster.local."]:
                    L.append(q(t, src, client, host + "." + sfx, qtype, "NXDOMAIN", "qr,aa,rd", 140 + len(host), rng.uniform(0.00004, 0.0002)))
                L.append(q(t, src, client, host + ".eu-west-1.compute.internal.", qtype, "NXDOMAIN", "qr,rd,ra", 170 + len(host), rng.uniform(0.0006, 0.003)))
                L.append(q(t, src, client, host + ".", qtype, "NOERROR", "qr,rd,ra", 90 + len(host), rng.uniform(0.0005, 0.004)))
        else:
            name = rng.choice(internal)
            full = name if name.endswith("cluster.local") else name + ".svc.cluster.local"
            L.append(q(t, src, client, full + ".", "A", "NOERROR", "qr,aa,rd", 110 + len(full), rng.uniform(0.00004, 0.0002)))
        t += rng.choice([2, 2, 3, 3, 4])
    # red herrings: a real but tiny upstream timeout burst, and a deploy two minutes before
    for i in range(8):
        L.append(log(plus("2026-12-04T10:13:40Z", seconds=i), rng.choice(cd), "error",
                     "[ERROR] plugin/errors: 2 o123456.ingest.sentry.example.com. AAAA: read udp 10.0.33.201:%d->10.0.0.2:53: i/o timeout" % rng.randint(32768, 60999)))
    L.append(log("2026-12-04T10:04:02Z", "shop/checkout-api-5f6d8c7b49-rht4p/checkout-api", "info", "starting checkout-api version=2.15.0 commit=e7a90c1"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)
    write_json(os.path.join(d, "metrics.json"), ingest_metrics(rng, lambda t: 1.0 if t < unix(ON) else 4.3, "/aws/eks/prod-eu/containers"), compact=True)
    corefile = (".:53 {\n    errors\n    log\n    health {\n        lameduck 5s\n      }\n    ready\n    kubernetes cluster.local in-addr.arpa ip6.arpa {\n      pods insecure\n"
                "      fallthrough in-addr.arpa ip6.arpa\n    }\n    prometheus :9153\n    forward . /etc/resolv.conf\n    cache 30\n    loop\n    reload\n    loadbalance\n}\n")
    write_json(os.path.join(d, "k8s.json"), {"items": [
        {"apiVersion": "v1", "kind": "ConfigMap",
         "metadata": meta("coredns", "kube-system", {"eks.amazonaws.com/component": "coredns", "k8s-app": "kube-dns"}, created="2025-03-02T10:00:00Z", uid=Rng(5021).uid(),
                          extra={"managedFields": [{"manager": "eks", "operation": "Apply", "apiVersion": "v1", "time": "2025-11-02T10:00:00Z", "fieldsType": "FieldsV1"},
                                                   {"manager": "kubectl-edit", "operation": "Update", "apiVersion": "v1", "time": "2026-12-04T10:05:41Z", "fieldsType": "FieldsV1"}]}),
         "data": {"Corefile": corefile}}]})
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "coredns-query-logging",
        "root_cause_category": "debug-logging-enabled",
        "root_cause_keywords": ["coredns", "log plugin", "query logging", "Corefile", "NXDOMAIN", "ndots"],
        "affected_resources": ["configmap/coredns", "deployment/coredns"],
        "must_cite_evidence": [
            "[INFO] Reloading / plugin/reload at 10:06 right before the volume jump",
            "dominant template is the CoreDNS per-query log line (\"<ip>:<port> - <id> \\\"A IN ... udp\\\" NXDOMAIN qr,aa,rd\")",
            "most logged queries are NXDOMAIN search-path expansions (*.svc.cluster.local., *.compute.internal.)",
            "Corefile now contains the `log` plugin (kubectl-edit at 10:05:41)"],
        "red_herrings": [
            "8 '[ERROR] plugin/errors ... i/o timeout' lines at 10:13 (real but tiny)",
            "checkout-api 2.15.0 deploy at 10:04",
            "slow query detected warnings (pre-existing)"],
        "remediation_keywords": ["remove log plugin", "log denial class", "log only errors", "ndots", "drop at the edge", "sample"],
        "logpipe": {"dominant_template_contains": "IN ", "dominant_level": "info", "min_byte_reduction": 0.5, "min_event_reduction": 0.5},
    })


if __name__ == "__main__":
    kubelet_spam()
    coredns_log()
