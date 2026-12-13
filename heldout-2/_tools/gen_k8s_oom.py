"""heldout2-oomkilled: jvm-heap-sized-to-limit, memory-backed-emptydir-fill."""
import math
import random
from datetime import timedelta
from common import *
from k8s_common import *

CAT, SCN = "kubernetes", "heldout2-oomkilled"
MI = 1024 * 1024


# ---------------------------------------------------------------- variant 1: JVM heap pinned to (almost) the limit
def jvm():
    d = fixture_dir(CAT, SCN, "jvm-heap-sized-to-limit")
    ns, name = "ledger", "ledger-stream"
    img = "%s.dkr.ecr.eu-west-1.amazonaws.com/ledger-stream:5.8.2" % ACCOUNT
    img_id = img.split(":")[0] + "@sha256:" + hexid("ledger-img", 64)
    labels = {"app.kubernetes.io/name": name, "app.kubernetes.io/part-of": "ledger"}

    def spec(java_opts):
        return {
            "serviceAccountName": "ledger-stream",
            "terminationGracePeriodSeconds": 60,
            "containers": [{
                "name": "app", "image": img,
                "env": [{"name": "JAVA_TOOL_OPTIONS", "value": java_opts},
                        {"name": "KAFKA_BOOTSTRAP", "value": "b-1.ledger-msk.example.kafka.eu-west-1.amazonaws.com:9098"},
                        {"name": "STATE_DIR", "value": "/var/lib/kafka-streams"}],
                "envFrom": [{"configMapRef": {"name": "ledger-stream-config"}}],
                "ports": [{"name": "metrics", "containerPort": 9404, "protocol": "TCP"}],
                "resources": {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"memory": "2Gi"}},
                "readinessProbe": {"httpGet": {"path": "/health/ready", "port": 8080}, "periodSeconds": 10, "failureThreshold": 3},
                "livenessProbe": {"httpGet": {"path": "/health/live", "port": 8080}, "periodSeconds": 20, "failureThreshold": 6, "initialDelaySeconds": 90},
                "volumeMounts": [{"name": "state", "mountPath": "/var/lib/kafka-streams"}],
            }],
            "volumes": [{"name": "state", "emptyDir": {"sizeLimit": "20Gi"}}],
        }

    old_opts = "-XX:MaxRAMPercentage=60.0 -XX:+UseG1GC -XX:+ExitOnOutOfMemoryError -Xlog:gc*:stdout:time,level,tags"
    new_opts = "-Xms1792m -Xmx1792m -XX:+UseG1GC -XX:+ExitOnOutOfMemoryError -Xlog:gc*:stdout:time,level,tags"
    now = "2026-12-07T09:30:00Z"
    rollout = "2026-12-03T10:20:00Z"

    # ---- metrics (simulation at 5 min, exported at 15 min + the sample before each kill) ----
    start = dt("2026-11-30T00:00:00Z")
    end = dt(now)
    ro = dt(rollout)
    rnd = random.Random(7)

    def load(t):  # daily settlement peaks around 09 and 18 UTC; weekends are quieter
        h = t.hour + t.minute / 60.0
        base = 1.0
        for c in (9.0, 18.0):
            base += 2.6 * math.exp(-((h - c) ** 2) / 0.9)
        if t.weekday() >= 5:
            base = 1.0 + (base - 1.0) * 0.38
        return base

    old = {k: [] for k in ("ws", "hu", "hc", "nh", "db")}
    new = {k: [] for k in ("ws", "hu", "hc", "nh", "db", "rs")}
    rate = []
    oom_a = []
    t = start
    last_start = ro
    while t <= end:
        l = load(t)
        export = (t.minute % 15 == 0)
        if export:
            rate.append((unix(t), round(1450 * l + rnd.uniform(-60, 60), 1)))
        if t < ro:
            hu = 420 + 520 * (l - 1) / 2.6 + rnd.uniform(-90, 160)
            hc = min(1228, hu + 260)
            nh = 238 + rnd.uniform(-4, 6)
            db = 85 + 60 * (l - 1) + rnd.uniform(-10, 10)
            ws = hc + nh + db + 70 + rnd.uniform(-10, 10)
            if export:
                for k, v in (("ws", ws), ("hu", hu), ("hc", hc), ("nh", nh), ("db", db)):
                    old[k].append((unix(t), int(v * MI)))
        else:
            age_min = (t - last_start).total_seconds() / 60.0
            touched = min(1792, 600 + age_min * 9.5)  # Xms=Xmx: 1792M committed up front, pages touched as G1 cycles regions
            hu = 430 + 540 * (l - 1) / 2.6 + rnd.uniform(-90, 170)
            nh = 241 + rnd.uniform(-4, 6)
            db = 88 + 64 * (l - 1) + rnd.uniform(-10, 12)
            ws = touched + nh + db - 190 + rnd.uniform(-8, 8)
            if ws >= 2048:
                kill = t - timedelta(seconds=rnd.randint(20, 280))
                oom_a.append(iso(kill))
                new["ws"].append((unix(kill) - 15, int(2047.6 * MI)))
                last_start = kill + timedelta(seconds=2)
                ws = 600 + nh + db - 190
            if export:
                for k, v in (("ws", ws), ("hu", hu), ("hc", 1792), ("nh", nh), ("db", db)):
                    new[k].append((unix(t), int(v * MI)))
                new["rs"].append((unix(t), len(oom_a)))
        t += timedelta(minutes=5)
    new["ws"].sort()
    lbl_old = {"namespace": ns, "pod": name + "-7f6b9d4c8-k2mzt", "container": "app"}
    lbl_new = {"namespace": ns, "pod": name + "-6d9c7b8f5d-x8kqv", "container": "app"}
    ms = [series("container_memory_working_set_bytes", lbl_old, old["ws"]),
          series("container_memory_working_set_bytes", lbl_new, new["ws"]),
          series("kube_pod_container_resource_limits", dict(lbl_new, resource="memory", unit="byte"), [(unix(ro), 2048 * MI), (unix(end), 2048 * MI)]),
          series("kube_pod_container_resource_limits", dict(lbl_old, resource="memory", unit="byte"), [(unix(start), 2048 * MI), (unix(ro), 2048 * MI)])]
    for lbl, dd in ((lbl_old, old), (lbl_new, new)):
        pl = {"namespace": ns, "pod": lbl["pod"], "job": "ledger-stream"}
        ms += [series("jvm_memory_used_bytes", dict(pl, area="heap"), dd["hu"]),
               series("jvm_memory_committed_bytes", dict(pl, area="heap"), dd["hc"]),
               series("jvm_memory_used_bytes", dict(pl, area="nonheap"), dd["nh"]),
               series("jvm_buffer_memory_used_bytes", dict(pl, id="direct"), dd["db"])]
    ms.append(series("kafka_consumer_fetch_manager_records_consumed_rate", {"namespace": ns, "app": name, "client_id": "ledger-stream-StreamThread-1-consumer"}, rate))
    ms.append(series("kube_pod_container_status_restarts_total", lbl_new, new["rs"]))
    write_json(d, "metrics.json", {"series": ms})
    print("jvm OOM kills (x8kqv):", oom_a)

    items = []
    items.append(deployment(ns, name, spec(new_opts), labels, 14, 3, "2025-06-02T08:00:00Z", {
        "observedGeneration": 14, "replicas": 3, "updatedReplicas": 3, "readyReplicas": 3, "availableReplicas": 3,
        "conditions": [
            {"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"ledger-stream-6d9c7b8f5d\" has successfully progressed.", "lastUpdateTime": "2026-12-03T10:24:41Z", "lastTransitionTime": "2026-12-03T10:20:00Z"},
            {"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-03T10:24:41Z", "lastTransitionTime": "2026-12-03T10:24:41Z"}]},
        annotations={"meta.helm.sh/release-name": "ledger-stream", "meta.helm.sh/release-namespace": ns},
        strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}))
    items.append(replicaset(ns, name, "7f6b9d4c8", 13, spec(old_opts), labels, "2026-11-12T13:41:00Z", 0, 0,
                            change_cause="helm upgrade ledger-stream 5.8.2"))
    items.append(replicaset(ns, name, "6d9c7b8f5d", 14, spec(new_opts), labels, rollout, 3, 3,
                            change_cause="helm upgrade ledger-stream: tune heap - pin Xms=Xmx to stop heap resizing (LEDG-412)"))
    last = oom_a[-1]
    t2 = iso(dt(last) + timedelta(minutes=37))   # the other two replicas die a little later in the same peak
    t3 = iso(dt(oom_a[-2]) + timedelta(minutes=12))
    pods = [("6d9c7b8f5d-x8kqv", "ip-10-40-11-23.eu-west-1.compute.internal", "10.40.11.23", "10.40.11.87", len(oom_a),
             (iso(dt(oom_a[-2]) + timedelta(seconds=2)), last), add(last, seconds=2), True),
            ("6d9c7b8f5d-m2tzn", "ip-10-40-42-170.eu-west-1.compute.internal", "10.40.42.170", "10.40.42.15", len(oom_a) - 1,
             (t3, t2), add(t2, seconds=2), True),
            ("6d9c7b8f5d-qd7wl", "ip-10-40-73-9.eu-west-1.compute.internal", "10.40.73.9", "10.40.73.201", len(oom_a),
             (iso(dt(oom_a[-2]) + timedelta(minutes=3)), iso(dt(last) + timedelta(minutes=9))), iso(dt(last) + timedelta(minutes=9, seconds=2)), True)]
    for suf, nodename, hip, pip, restarts, (ts, tf), started, ready in pods:
        pn = "%s-%s" % (name, suf)
        lt = terminated("OOMKilled", 137, ts, tf)
        items.append(pod(ns, pn, "%s-6d9c7b8f5d" % name, dict(labels, **{"pod-template-hash": "6d9c7b8f5d"}), spec(new_opts),
                         nodename, add(rollout, seconds=60 * pods.index((suf, nodename, hip, pip, restarts, (ts, tf), started, ready))),
                         "Running", [running_status("app", img, img_id, started, restarts, lt, ready)], pip, hip,
                         conditions=ready_conditions(started, ready, message="containers with unready status: [app]")))
    items.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "ledger-stream-config", "namespace": ns, "uid": uid("lsc"),
                  "creationTimestamp": "2025-06-02T08:00:00Z", "resourceVersion": "882193311",
                  "annotations": {"meta.helm.sh/release-name": "ledger-stream"},
                  "managedFields": [{"manager": "helm", "operation": "Update", "apiVersion": "v1", "time": "2026-12-05T13:02:10Z"}]},
                  "data": {"COMMIT_INTERVAL_MS": "1000", "NUM_STREAM_THREADS": "4", "CACHE_MAX_BYTES_BUFFERING": "67108864",
                           "ROCKSDB_BLOCK_CACHE_MB": "64", "TOPIC_IN": "ledger.postings.v3", "TOPIC_OUT": "ledger.balances.v3"}})
    items.append({"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": {"name": name, "namespace": ns, "uid": uid("lshpa"), "creationTimestamp": "2025-06-02T08:00:00Z"},
                  "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": name}, "minReplicas": 3, "maxReplicas": 3,
                           "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}}}]},
                  "status": {"currentReplicas": 3, "desiredReplicas": 3, "currentMetrics": [{"type": "Resource", "resource": {"name": "cpu", "current": {"averageUtilization": 41, "averageValue": "412m"}}}]}})
    hx = "ip-10-40-11-23.eu-west-1.compute.internal"
    ev = [
        event(ns, "Pod", name + "-6d9c7b8f5d-x8kqv", "Unhealthy", "Readiness probe failed: Get \"http://10.40.11.87:8080/health/ready\": dial tcp 10.40.11.87:8080: connect: connection refused", add(last, seconds=12), add(last, seconds=52), 5, host=hx),
        event(ns, "Pod", name + "-6d9c7b8f5d-x8kqv", "Pulled", "Container image \"%s\" already present on machine" % img, add(last, seconds=1), etype="Normal", host=hx),
        event(ns, "Pod", name + "-6d9c7b8f5d-x8kqv", "Created", "Created container: app", add(last, seconds=1), etype="Normal", host=hx),
        event(ns, "Pod", name + "-6d9c7b8f5d-x8kqv", "Started", "Started container app", add(last, seconds=2), etype="Normal", host=hx),
        event(ns, "Pod", name + "-6d9c7b8f5d-m2tzn", "Unhealthy", "Readiness probe failed: HTTP probe failed with statuscode: 503", add(t2, seconds=15), add(t2, seconds=45), 4, host="ip-10-40-42-170.eu-west-1.compute.internal"),
    ]
    items += ev
    write_json(d, "k8s.json", {"items": items})

    # ---- logs ----
    L = []
    src_new = "%s/%s-6d9c7b8f5d-x8kqv/app" % (ns, name)
    src_old = "%s/%s-7f6b9d4c8-k2mzt/app" % (ns, name)
    L.append(log("2026-11-12T13:42:05Z", src_old, "info", "Picked up JAVA_TOOL_OPTIONS: " + old_opts))
    L.append(log("2026-11-12T13:42:05Z", src_old, "info", "[2026-11-12T13:42:05.611+0000][info][gc,init] Heap Max Capacity: 1228M"))
    L.append(log("2026-11-12T13:42:05Z", src_old, "info", "[2026-11-12T13:42:05.611+0000][info][gc,init] Heap Initial Capacity: 32M"))
    L.append(log("2026-12-03T10:19:30Z", "ci/argo-workflows/deploy-ledger-stream", "info", "helm upgrade ledger-stream ./chart -n ledger -f values-prod.yaml (revision 14): values changed jvm.opts \"-XX:MaxRAMPercentage=60.0 ...\" -> \"-Xms1792m -Xmx1792m ...\"; resources unchanged"))
    starts = [rollout] + [add(x, seconds=2) for x in oom_a]
    for s in starts:
        L.append(log(add(s, seconds=1), src_new, "info", "Picked up JAVA_TOOL_OPTIONS: " + new_opts))
        L.append(log(add(s, seconds=1), src_new, "info", "[%s.402+0000][info][gc,init] Heap Max Capacity: 1792M" % s[:-1]))
        L.append(log(add(s, seconds=1), src_new, "info", "[%s.402+0000][info][gc,init] Heap Initial Capacity: 1792M" % s[:-1]))
        L.append(log(add(s, seconds=14), src_new, "info", "stream-client [ledger-stream-6d9c7b8f5d] State transition from CREATED to REBALANCING"))
        L.append(log(add(s, seconds=41), src_new, "info", "stream-client [ledger-stream-6d9c7b8f5d] State transition from REBALANCING to RUNNING"))
    for x in oom_a:
        node = "ip-10-40-11-23.eu-west-1.compute.internal"
        L.append(log(add(x, seconds=-31), src_new, "info", "[%s.118+0000][info][gc] GC(%d) Pause Young (Normal) (G1 Evacuation Pause) 1611M->742M(1792M) 38.112ms" % (add(x, seconds=-31)[:-1], 4100 + oom_a.index(x) * 37)))
        L.append(log(x, "node/%s/kernel" % node, "warning", "Memory cgroup out of memory: Killed process %d (java) total-vm:6718244kB, anon-rss:2086912kB, file-rss:23104kB, shmem-rss:0kB, UID:1001 pgtables:4536kB oom_score_adj:-997" % (30000 + oom_a.index(x) * 911)))
        L.append(log(add(x, seconds=19), "%s/ledger-reconciler-5b7c9d8f4-wq2lp/app" % ns, "warning", "[Consumer clientId=ledger-reconciler-1, groupId=ledger-reconciler] Request joining group due to: group is already rebalancing"))
    # peak-time GC lines from the old revision: heap busy, no kills
    for day in ("2026-11-30", "2026-12-01", "2026-12-02"):
        for hh in ("09:05:12", "18:02:40"):
            L.append(log("%sT%sZ" % (day, hh), src_old, "info", "[%sT%s.003+0000][info][gc] GC(%d) Pause Young (Normal) (G1 Evacuation Pause) 1104M->468M(1228M) 31.870ms" % (day, hh, random.Random(day + hh).randint(800, 3000))))
    L.append(log("2026-12-05T13:02:10Z", "ci/argo-workflows/deploy-ledger-stream", "info", "helm upgrade ledger-stream (configmap only): COMMIT_INTERVAL_MS 500 -> 1000"))
    for hh in ("08:31:00", "08:46:00", "17:52:00"):
        L.append(log("2026-12-06T%sZ" % hh, "%s/ledger-api-7d4f6c9b8-zz2kf/app" % ns, "warning", "balance lag for partition ledger.balances.v3-7 is 41532 records (> 10000)"))
    write_jsonl(d, "logs.jsonl", L)

    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "jvm-heap-sized-to-limit",
        "root_cause_category": "memory-limit-too-low",
        "expected_mechanism": "jvm-heap-sized-to-container-limit: the limit did not change, the JVM flags did; heap (Xmx 1792m) plus non-heap and direct memory no longer fit in 2Gi at peak",
        "root_cause_keywords": ["Xmx", "Xms", "JAVA_TOOL_OPTIONS", "heap", "non-heap", "direct", "1792m", "2Gi"],
        "affected_resources": ["deployment/ledger-stream"],
        "must_cite_evidence": [
            "OOMKilled exit code 137",
            "revision 14 changed JAVA_TOOL_OPTIONS from -XX:MaxRAMPercentage=60.0 to -Xms1792m -Xmx1792m",
            "memory limit unchanged at 2Gi",
            "heap used stays well below the 1792M max while container working set reaches 2Gi",
            "direct buffer and non-heap memory add on top of the heap during peaks",
            "the same daily peak did not cause OOM kills before revision 14"],
        "red_herrings": [
            "daily settlement peak in records consumed (same shape as the previous week)",
            "ConfigMap ledger-stream-config COMMIT_INTERVAL_MS change on 2026-12-05",
            "consumer group rebalances and balance lag warnings (consequences of the restarts)"],
        "remediation_keywords": ["MaxRAMPercentage", "lower Xmx", "headroom", "non-heap", "MaxDirectMemorySize", "raise the limit"],
    })


# ---------------------------------------------------------------- variant 2: memory-backed emptyDir fills up
def tmpfs():
    d = fixture_dir(CAT, SCN, "memory-backed-emptydir-fill")
    ns, name = "media", "thumbnailer"
    img = "%s.dkr.ecr.eu-west-1.amazonaws.com/thumbnailer:2.19.0" % ACCOUNT
    img_id = img.split(":")[0] + "@sha256:" + hexid("thumb-img", 64)
    labels = {"app.kubernetes.io/name": name, "app.kubernetes.io/part-of": "media-pipeline"}

    def spec(mem_scratch):
        return {
            "serviceAccountName": "thumbnailer",
            "containers": [{
                "name": "app", "image": img, "command": ["python", "-m", "thumbnailer.worker"],
                "env": [{"name": "TMPDIR", "value": "/scratch"}, {"name": "MAGICK_TMPDIR", "value": "/scratch"},
                        {"name": "CONVERT_TIMEOUT_SECONDS", "value": "120"}, {"name": "QUEUE_URL", "value": "https://sqs.eu-west-1.amazonaws.com/%s/media-thumbnails" % ACCOUNT}],
                "resources": {"requests": {"cpu": "500m", "memory": "512Mi"}, "limits": {"memory": "1536Mi"}},
                "ports": [{"name": "metrics", "containerPort": 9100, "protocol": "TCP"}],
                "livenessProbe": {"httpGet": {"path": "/healthz", "port": 9100}, "periodSeconds": 15, "failureThreshold": 4},
                "volumeMounts": [{"name": "scratch", "mountPath": "/scratch"}, {"name": "magick-policy", "mountPath": "/etc/ImageMagick-6/policy.xml", "subPath": "policy.xml"}],
            }],
            "volumes": [{"name": "scratch", "emptyDir": ({"medium": "Memory"} if mem_scratch else {})},
                        {"name": "magick-policy", "configMap": {"name": "thumbnailer-magick-policy"}}],
        }

    now = dt("2026-12-08T11:00:00Z")
    items = [deployment(ns, name, spec(True), labels, 22, 2, "2024-03-11T10:00:00Z", {
        "observedGeneration": 22, "replicas": 2, "updatedReplicas": 2, "readyReplicas": 1, "availableReplicas": 1, "unavailableReplicas": 1,
        "conditions": [{"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"thumbnailer-5c8d9f7b6\" has successfully progressed.", "lastUpdateTime": "2026-11-28T15:04:10Z", "lastTransitionTime": "2026-11-28T15:02:00Z"},
                       {"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-11-28T15:04:10Z", "lastTransitionTime": "2026-11-28T15:04:10Z"}]},
        annotations={"meta.helm.sh/release-name": name, "meta.helm.sh/release-namespace": ns})]
    items.append(replicaset(ns, name, "79f4b6d5c", 21, spec(False), labels, "2026-11-20T09:31:00Z", 0, 0, change_cause="thumbnailer 2.19.0: pillow-simd 9.5 -> 10.4"))
    items.append(replicaset(ns, name, "5c8d9f7b6", 22, spec(True), labels, "2026-11-28T15:02:00Z", 2, 1, change_cause="scratch volume on tmpfs (PR #418: 3x faster resize of large originals)"))
    items.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "thumbnailer-magick-policy", "namespace": ns, "uid": uid("tmp-pol"), "creationTimestamp": "2024-03-11T10:00:00Z",
                  "managedFields": [{"manager": "kubectl-edit", "operation": "Update", "apiVersion": "v1", "time": "2026-12-06T10:03:44Z"}]},
                  "data": {"policy.xml": "<policymap>\n  <policy domain=\"resource\" name=\"memory\" value=\"512MiB\"/>\n  <policy domain=\"resource\" name=\"map\" value=\"1GiB\"/>\n  <policy domain=\"resource\" name=\"disk\" value=\"4GiB\"/>\n  <policy domain=\"resource\" name=\"width\" value=\"32KP\"/>\n  <policy domain=\"resource\" name=\"height\" value=\"32KP\"/>\n  <policy domain=\"coder\" rights=\"none\" pattern=\"PS,PDF,XPS\"/>\n</policymap>\n"}})

    # ---- simulation of both pods (1 min steps) ----
    rnd = random.Random(11)
    limit_mb = 1536
    leftovers = {
        "h7wqk": [("2026-12-04T10:12:00Z", 270, "up_9f2c1e"), ("2026-12-04T16:40:00Z", 240, "up_a1b9d0"), ("2026-12-05T09:05:00Z", 221, "up_c77e12"),
                  ("2026-12-05T13:50:00Z", 256, "up_d0e4a8"), ("2026-12-06T08:15:00Z", 110, "up_e5f310"), ("2026-12-07T15:31:00Z", 205, "up_f61b77")],
        "p2xvd": [("2026-12-05T11:20:00Z", 318, "up_1b2c3d"), ("2026-12-06T14:02:00Z", 291, "up_2c3d4e"), ("2026-12-07T09:44:00Z", 276, "up_3d4e5f")],
    }
    created = {"h7wqk": dt("2026-12-02T09:00:00Z"), "p2xvd": dt("2026-12-01T22:14:00Z")}
    nodes = {"h7wqk": ("ip-10-40-23-77.eu-west-1.compute.internal", "10.40.23.77", "10.40.23.140"),
             "p2xvd": ("ip-10-40-61-12.eu-west-1.compute.internal", "10.40.61.12", "10.40.61.33")}
    start = dt("2026-12-04T00:00:00Z")
    sims = {}
    for p in ("h7wqk", "p2xvd"):
        lo = [(dt(a), b, c) for a, b, c in leftovers[p]]
        t = start
        proc = 330.0
        tmp = 0.0
        alive_since = created[p]
        down_until = None
        backoff = 10
        restarts = 0
        last_term = None
        pts = {"ws": [], "rss": [], "cache": [], "proc": [], "restarts": []}
        oom_times = []
        while t <= now:
            if down_until and t < down_until:
                t += timedelta(minutes=1)
                continue
            if down_until:
                alive_since = t
                proc = 120.0
                down_until = None
            for (lt, sz, up) in lo:
                if lt <= t < lt + timedelta(minutes=1):
                    tmp += sz
            age = (t - alive_since).total_seconds() / 60
            proc = min(330.0, 120 + age * 25)
            r = rnd.random()
            spike = rnd.uniform(90, 230) if r < 0.03 else (rnd.uniform(15, 60) if r < 0.25 else 0)
            ws = proc + spike + tmp + 18 + rnd.uniform(-5, 5)
            if ws >= limit_mb:
                restarts += 1
                oom_times.append((alive_since, t))
                pts["ws"].append((unix(t) - 5, int(limit_mb * MI)))
                if (t - alive_since).total_seconds() > 600:
                    backoff = 10
                down_until = t + timedelta(seconds=max(60, backoff))
                backoff = min(300, backoff * 2)
                tmp_keep = tmp  # tmpfs content survives a container restart
                t += timedelta(minutes=1)
                continue
            if t.minute % 10 == 0:
                pts["ws"].append((unix(t), int(ws * MI)))
                pts["rss"].append((unix(t), int((proc + spike) * MI)))
                pts["cache"].append((unix(t), int((tmp + 18) * MI)))
                pts["proc"].append((unix(t), int((proc + spike - 12) * MI)))
                pts["restarts"].append((unix(t), restarts))
            t += timedelta(minutes=1)
        sims[p] = (pts, oom_times, restarts, alive_since, down_until)

    ms = []
    for p, (pts, ooms, restarts, alive_since, down_until) in sims.items():
        lbl = {"namespace": ns, "pod": "%s-5c8d9f7b6-%s" % (name, p), "container": "app"}
        ms += [series("container_memory_working_set_bytes", lbl, pts["ws"]),
               series("container_memory_rss", lbl, pts["rss"]),
               series("container_memory_cache", lbl, pts["cache"]),
               series("process_resident_memory_bytes", {"namespace": ns, "pod": lbl["pod"], "job": "thumbnailer"}, pts["proc"]),
               series("kube_pod_container_status_restarts_total", lbl, pts["restarts"]),
               series("kube_pod_container_resource_limits", dict(lbl, resource="memory", unit="byte"), [(unix(start), limit_mb * MI), (unix(now), limit_mb * MI)])]
    jobs = []
    t = start
    while t <= now:
        h = t.hour
        jobs.append((unix(t), round((3.2 if 7 <= h <= 20 else 0.9) + random.Random(unix(t)).uniform(-0.3, 0.3), 2)))
        t += timedelta(minutes=15)
    ms.append(series("thumbnailer_jobs_completed_rate", {"namespace": ns, "app": name}, jobs))
    write_json(d, "metrics.json", {"series": ms})

    # pods
    for p, (pts, ooms, restarts, alive_since, down_until) in sims.items():
        nn, hip, pip = nodes[p]
        pn = "%s-5c8d9f7b6-%s" % (name, p)
        last = ooms[-1] if ooms else None
        lt = terminated("OOMKilled", 137, iso(last[0]), iso(last[1])) if last else None
        if down_until and down_until > now:
            cs = waiting_status("app", img, "CrashLoopBackOff", "back-off 5m0s restarting failed container=app pod=%s_%s(%s)" % (pn, ns, uid(ns + pn)), restarts, lt, img_id)
            conds = ready_conditions(iso(last[1]), False)
        else:
            cs = running_status("app", img, img_id, iso(alive_since), restarts, lt, True)
            conds = ready_conditions(iso(alive_since), True)
        items.append(pod(ns, pn, name + "-5c8d9f7b6", dict(labels, **{"pod-template-hash": "5c8d9f7b6"}), spec(True), nn, iso(created[p]), "Running", [cs], pip, hip, conditions=conds))
        if restarts > 2:
            items.append(event(ns, "Pod", pn, "BackOff", "Back-off restarting failed container app in pod %s_%s(%s)" % (pn, ns, uid(ns + pn)),
                               iso(ooms[2][1]), iso(now - timedelta(minutes=3)), restarts * 3, host=nn, field_path="spec.containers{app}"))
        items.append(event(ns, "Pod", pn, "Pulled", "Container image \"%s\" already present on machine" % img, iso(ooms[-1][1]) if ooms else iso(created[p]), etype="Normal", host=nn, count=max(1, restarts)))
    items.append(event("kube-system", "Node", "ip-10-40-23-77.eu-west-1.compute.internal", "NodeHasSufficientMemory", "Node ip-10-40-23-77.eu-west-1.compute.internal status is now: NodeHasSufficientMemory", "2026-12-02T08:58:00Z", etype="Normal"))
    write_json(d, "k8s.json", {"items": items})

    # ---- logs ----
    L = [log("2026-11-28T15:01:40Z", "ci/github-actions/thumbnailer-deploy", "info", "helm upgrade thumbnailer (revision 22): volumes.scratch.emptyDir {} -> {medium: Memory}; PR #418 'tmpfs scratch for 3x faster resizes'"),
         log("2026-11-20T09:30:55Z", "ci/github-actions/thumbnailer-deploy", "info", "helm upgrade thumbnailer (revision 21): image 2.18.4 -> 2.19.0 (pillow-simd 10.4)"),
         log("2026-12-06T10:03:44Z", "audit/kubectl", "info", "kubectl edit configmap thumbnailer-magick-policy -n media by user sre-oncall@example.com: policy memory 256MiB -> 512MiB")]
    for p, (pts, ooms, restarts, alive_since, down_until) in sims.items():
        src = "%s/%s-5c8d9f7b6-%s/app" % (ns, name, p)
        for (a, b) in ooms:
            L.append(log(iso(b + timedelta(minutes=1)), src, "info", "thumbnailer worker starting: TMPDIR=/scratch MAGICK_TMPDIR=/scratch convert_timeout=120s queue=media-thumbnails"))
            L.append(log(iso(b + timedelta(minutes=1, seconds=2)), src, "info", "connected to SQS queue media-thumbnails, prefetch=4"))
        for (lt, sz, up) in leftovers[p]:
            tt = dt(lt)
            L.append(log(iso(tt - timedelta(seconds=121)), src, "info", "job %s: converting s3://example-media-originals/acme-print/%s.tif (%.1f MB, 21600x14400) -> 4 sizes" % (up, up, sz / 2.9)))
            L.append(log(iso(tt - timedelta(seconds=1)), src, "error", "job %s: convert timed out after 120s, sent SIGKILL to pid %d; message returned to queue (receive count %d)" % (up, 4000 + int(sz), 1 + leftovers[p].index((lt, sz, up)) % 3)))
            L.append(log(iso(tt), src, "warning", "job %s: convert-im6.q16: cache resources exhausted `/scratch/in-%s.tif' @ error/cache.c/OpenPixelCache/4095." % (up, up)))
        for i in range(60):
            tt = start + timedelta(minutes=97 * i + 13)
            if tt > now:
                break
            L.append(log(iso(tt), src, "info", "job up_%s: done 4 sizes in %d ms" % (hexid(p + str(i), 6), random.Random(i).randint(380, 2900))))
    write_jsonl(d, "logs.jsonl", L)

    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "memory-backed-emptydir-fill",
        "root_cause_category": "memory-backed-emptydir-fill",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "application-memory-leak",
        "root_cause_keywords": ["emptyDir", "medium: Memory", "tmpfs", "/scratch", "temp files", "leftover", "counted against the memory limit"],
        "affected_resources": ["deployment/thumbnailer"],
        "must_cite_evidence": [
            "OOMKilled",
            "revision 22 changed the scratch emptyDir to medium: Memory with no sizeLimit",
            "TMPDIR and MAGICK_TMPDIR point at /scratch",
            "container_memory_cache grows in steps while container_memory_rss and process_resident_memory_bytes stay flat",
            "memory does not reset after a container restart, so restarts come faster and faster",
            "convert timed out and was SIGKILLed, leaving its pixel cache in /scratch"],
        "red_herrings": [
            "thumbnailer-magick-policy ConfigMap edit raising the ImageMagick memory policy to 512MiB (after the first OOM kill)",
            "image 2.19.0 / pillow-simd upgrade in revision 21",
            "process RSS looks healthy (the app itself is not leaking)"],
        "remediation_keywords": ["sizeLimit", "disk-backed emptyDir", "clean up temp files", "delete the pod", "account tmpfs in the memory limit"],
    })


if __name__ == "__main__":
    jvm()
    tmpfs()
