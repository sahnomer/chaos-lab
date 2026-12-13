"""kubernetes/heldout-restart-storm: containers restarted by failing liveness probes.

Variants:
  liveness-probe-checks-database -- Spring Boot liveness probe hits /actuator/health (includes the db indicator);
                                    an RDS Multi-AZ failover makes every replica fail liveness at once -> fleet-wide restarts
  slow-startup-liveness-kill     -- release 7.0.0 adds a full tariff cache preload at boot (~95 s); liveness kills the
                                    container at ~50 s, no startupProbe -> new ReplicaSet never becomes ready
"""
import math
from common import *

CAT, SCN = "kubernetes", "heldout-restart-storm"
ECR = ACCOUNT + ".dkr.ecr.eu-west-1.amazonaws.com"


def nodes3(rng, items, created="2026-11-20T02:10:00Z"):
    out = []
    for n, z in [("ip-10-0-21-5.eu-west-1.compute.internal", "eu-west-1a"), ("ip-10-0-50-118.eu-west-1.compute.internal", "eu-west-1b"),
                 ("ip-10-0-83-44.eu-west-1.compute.internal", "eu-west-1c")]:
        items.append(node(n, z, "m6i.2xlarge", created, rng=rng, cpu="8", alloc_cpu="7910m", mem_ki="32329364Ki", alloc_mem="31312532Ki", pods="58",
                          labels_extra={"eks.amazonaws.com/nodegroup": "ng-apps", "eks.amazonaws.com/capacityType": "ON_DEMAND"}))
        out.append(n)
    return out


def hostip(n):
    return n.split(".")[0].replace("ip-", "").replace("-", ".")


# ----------------------------------------------------------------------------- variant 1
def liveness_db():
    rng = Rng(201)
    d = fixture_dir(CAT, SCN, "liveness-probe-checks-database")
    ns, app = "orders", "orders-api"
    t0, t1 = "2026-11-26T13:30:00Z", "2026-11-26T14:22:00Z"
    fo0, fo1 = unix("2026-11-26T14:02:11Z"), unix("2026-11-26T14:03:48Z")
    items = []
    nodes = nodes3(rng, items)
    image = ECR + "/orders-api:5.2.1"
    container = {"name": app, "image": image,
                 "ports": [{"name": "http", "containerPort": 8080, "protocol": "TCP"}],
                 "env": [{"name": "SPRING_PROFILES_ACTIVE", "value": "prod"}, {"name": "JAVA_TOOL_OPTIONS", "value": "-XX:MaxRAMPercentage=75"},
                         {"name": "SPRING_DATASOURCE_URL", "value": "jdbc:postgresql://orders-db.c9x8y7z6w5v4.eu-west-1.rds.amazonaws.com:5432/orders"},
                         {"name": "SPRING_DATASOURCE_HIKARI_MAXIMUM_POOL_SIZE", "value": "30"},
                         {"name": "MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS", "value": "always"}],
                 "envFrom": [{"configMapRef": {"name": "orders-api-config"}}, {"secretRef": {"name": "orders-db-credentials"}}],
                 "resources": {"requests": {"cpu": "1", "memory": "1536Mi"}, "limits": {"memory": "1536Mi"}},
                 "livenessProbe": {"httpGet": {"path": "/actuator/health", "port": 8080, "scheme": "HTTP"}, "initialDelaySeconds": 60, "periodSeconds": 10, "timeoutSeconds": 2, "successThreshold": 1, "failureThreshold": 3},
                 "readinessProbe": {"httpGet": {"path": "/actuator/health", "port": 8080, "scheme": "HTTP"}, "initialDelaySeconds": 20, "periodSeconds": 5, "timeoutSeconds": 2, "successThreshold": 1, "failureThreshold": 3}}
    dep_uid, rs_uid = rng.uid(), rng.uid()
    tmpl = {"metadata": {"labels": {"app": app, "app.kubernetes.io/part-of": "orders"}}, "spec": {"containers": [container], "serviceAccountName": app}}
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta(app, ns, {"app": app}, {"deployment.kubernetes.io/revision": "18"}, "2024-02-12T10:00:00Z", dep_uid, extra={"generation": 44}),
                  "spec": {"replicas": 6, "selector": {"matchLabels": {"app": app}}, "template": tmpl,
                           "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}},
                  "status": {"observedGeneration": 44, "replicas": 6, "updatedReplicas": 6, "readyReplicas": 3, "availableReplicas": 3, "unavailableReplicas": 3,
                             "conditions": [{"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"orders-api-6c9d7f8b5d\" has successfully progressed.", "lastUpdateTime": "2026-11-24T09:31:02Z", "lastTransitionTime": "2024-02-12T10:00:00Z"},
                                            {"type": "Available", "status": "False", "reason": "MinimumReplicasUnavailable", "message": "Deployment does not have minimum availability.", "lastUpdateTime": "2026-11-26T14:03:01Z", "lastTransitionTime": "2026-11-26T14:03:01Z"}]}})
    items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet",
                  "metadata": meta("orders-api-6c9d7f8b5d", ns, {"app": app, "pod-template-hash": "6c9d7f8b5d"}, {"deployment.kubernetes.io/revision": "18"}, "2026-11-24T09:28:40Z", rs_uid, ("apps/v1", "Deployment", app, dep_uid)),
                  "spec": {"replicas": 6, "selector": {"matchLabels": {"app": app, "pod-template-hash": "6c9d7f8b5d"}}, "template": tmpl},
                  "status": {"replicas": 6, "readyReplicas": 3, "availableReplicas": 3}})
    items.append({"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": meta(app, ns, created="2024-02-12T10:00:00Z", uid=rng.uid()),
                  "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": app}, "minReplicas": 4, "maxReplicas": 10,
                           "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 65}}}]},
                  "status": {"currentReplicas": 6, "desiredReplicas": 6, "lastScaleTime": "2026-11-26T13:40:17Z",
                             "currentMetrics": [{"type": "Resource", "resource": {"name": "cpu", "current": {"averageUtilization": 38, "averageValue": "381m"}}}]}})
    items.append({"apiVersion": "v1", "kind": "ConfigMap",
                  "metadata": meta("orders-api-config", ns, {"app": app}, created="2024-02-12T10:00:00Z", uid=rng.uid(),
                                   extra={"managedFields": [{"manager": "argocd-controller", "operation": "Update", "apiVersion": "v1", "time": "2026-11-24T09:28:31Z", "fieldsType": "FieldsV1"}]}),
                  "data": {"KAFKA_BOOTSTRAP_SERVERS": "b-1.orders-msk.k3l2m1.c4.kafka.eu-west-1.amazonaws.com:9098", "ORDERS_EXPORT_BATCH_SIZE": "500",
                           "MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE": "health,info,prometheus", "FEATURE_SPLIT_SHIPMENTS": "true"}})
    items.append({"apiVersion": "v1", "kind": "Service", "metadata": meta(app, ns, {"app": app}, created="2024-02-12T10:00:00Z", uid=rng.uid()),
                  "spec": {"type": "ClusterIP", "clusterIP": "172.20.87.200", "selector": {"app": app}, "ports": [{"name": "http", "port": 80, "targetPort": 8080, "protocol": "TCP"}]}})
    pods = []
    plan = [  # restarts, state
        (6, "running-ready", "2026-11-26T14:16:52Z"), (7, "running-ready", "2026-11-26T14:19:40Z"), (5, "running-ready", "2026-11-26T14:14:08Z"),
        (7, "running-notready", "2026-11-26T14:21:31Z"), (6, "running-notready", "2026-11-26T14:21:47Z"), (7, "crashloop", None)]
    for i, (rst, state, since) in enumerate(plan):
        nn = nodes[i % 3]
        nm = "orders-api-6c9d7f8b5d-" + rng.suffix()
        created = "2026-11-24T09:%02d:%02dZ" % (29 + i // 2, rng.randint(0, 59)) if i < 4 else "2026-11-26T13:40:%02dZ" % (20 + i)
        last = {"exitCode": 143, "reason": "Error", "startedAt": plus(since or "2026-11-26T14:19:58Z", seconds=-118), "finishedAt": plus(since or "2026-11-26T14:19:58Z", seconds=-1),
                "containerID": "containerd://" + rng.hexs(64)}
        imgid = ECR + "/orders-api@sha256:4be1f0c7" + "a9" * 28
        if state == "crashloop":
            st = cstatus(app, image, imgid, ready=False, started=False, restarts=rst,
                         waiting={"reason": "CrashLoopBackOff", "message": "back-off 2m40s restarting failed container=orders-api pod=%s_orders(%s)" % (nm, rng.uid())}, last_terminated=last)
        else:
            st = cstatus(app, image, imgid, ready=(state == "running-ready"), restarts=rst, running_since=since, last_terminated=last)
        p = pod(nm, ns, {"app": app, "app.kubernetes.io/part-of": "orders", "pod-template-hash": "6c9d7f8b5d"}, ("apps/v1", "ReplicaSet", "orders-api-6c9d7f8b5d", rs_uid),
                nn, rng.ip(), hostip(nn), created, [container], [st], ready=(state == "running-ready"), rng=rng, sa=app)
        pods.append(p); items.append(p)
    for p in pods:
        pn, uid, nn, ip = p["metadata"]["name"], p["metadata"]["uid"], p["spec"]["nodeName"], p["status"]["podIP"]
        rst = p["status"]["containerStatuses"][0]["restartCount"]
        items.append(event(rng, ns, "Pod", pn, "Unhealthy", "Liveness probe failed: HTTP probe failed with statuscode: 503", "2026-11-26T14:02:%02dZ" % rng.randint(31, 49),
                           "2026-11-26T14:1%d:%02dZ" % (rng.randint(5, 9), rng.randint(0, 59)), count=rng.randint(15, 22), etype="Warning", host=nn, field_path="spec.containers{orders-api}", uid=uid))
        items.append(event(rng, ns, "Pod", pn, "Unhealthy", "Liveness probe failed: Get \"http://%s:8080/actuator/health\": context deadline exceeded (Client.Timeout exceeded while awaiting headers)" % ip,
                           "2026-11-26T14:05:%02dZ" % rng.randint(0, 59), "2026-11-26T14:1%d:%02dZ" % (rng.randint(2, 8), rng.randint(0, 59)), count=rng.randint(4, 9), etype="Warning", host=nn, field_path="spec.containers{orders-api}", uid=uid))
        items.append(event(rng, ns, "Pod", pn, "Unhealthy", "Readiness probe failed: HTTP probe failed with statuscode: 503", "2026-11-26T14:02:%02dZ" % rng.randint(14, 30),
                           "2026-11-26T14:2%d:%02dZ" % (rng.randint(0, 1), rng.randint(0, 59)), count=rng.randint(60, 140), etype="Warning", host=nn, field_path="spec.containers{orders-api}", uid=uid))
        items.append(event(rng, ns, "Pod", pn, "Killing", "Container orders-api failed liveness probe, will be restarted", "2026-11-26T14:02:%02dZ" % rng.randint(52, 59),
                           "2026-11-26T14:1%d:%02dZ" % (rng.randint(4, 9), rng.randint(0, 59)), count=rst, host=nn, field_path="spec.containers{orders-api}", uid=uid))
        items.append(event(rng, ns, "Pod", pn, "BackOff", "Back-off restarting failed container orders-api in pod %s_orders(%s)" % (pn, uid), "2026-11-26T14:06:%02dZ" % rng.randint(0, 59),
                           "2026-11-26T14:2%d:%02dZ" % (rng.randint(0, 1), rng.randint(0, 59)), count=rng.randint(8, 26), etype="Warning", host=nn, field_path="spec.containers{orders-api}", uid=uid))
    items.append(event(rng, ns, "HorizontalPodAutoscaler", app, "SuccessfulRescale", "New size: 6; reason: cpu resource utilization (percentage of request) above target",
                       "2026-11-26T13:40:17Z", component="horizontal-pod-autoscaler", api_version="autoscaling/v2"))
    write_json(os.path.join(d, "k8s.json"), {"items": items})

    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": "eu-west-1", "captured_at": "2026-11-26T14:25:00.000Z"},
        "rds:DescribeDBInstances": {"DBInstances": [{
            "DBInstanceIdentifier": "orders-db", "DBInstanceClass": "db.r6g.xlarge", "Engine": "postgres", "EngineVersion": "16.4", "DBInstanceStatus": "available",
            "Endpoint": {"Address": "orders-db.c9x8y7z6w5v4.eu-west-1.rds.amazonaws.com", "Port": 5432, "HostedZoneId": "Z29XKXDKYMONMX"},
            "AllocatedStorage": 500, "StorageType": "gp3", "MultiAZ": True, "AvailabilityZone": "eu-west-1b", "SecondaryAvailabilityZone": "eu-west-1a",
            "PubliclyAccessible": False, "StorageEncrypted": True, "DBInstanceArn": "arn:aws:rds:eu-west-1:%s:db:orders-db" % ACCOUNT,
            "PendingModifiedValues": {}, "PreferredMaintenanceWindow": "thu:14:00-thu:14:30", "AutoMinorVersionUpgrade": True,
            "DBParameterGroups": [{"DBParameterGroupName": "orders-pg16", "ParameterApplyStatus": "in-sync"}]}]},
        "rds:DescribeEvents": {"Events": [
            {"SourceIdentifier": "orders-db", "SourceType": "db-instance", "Message": "Applying modification to database instance class", "EventCategories": ["configuration change"], "Date": "2026-11-12T14:00:41.512Z", "SourceArn": "arn:aws:rds:eu-west-1:%s:db:orders-db" % ACCOUNT},
            {"SourceIdentifier": "orders-db", "SourceType": "db-instance", "Message": "Multi-AZ instance failover started.", "EventCategories": ["failover"], "Date": "2026-11-26T14:02:11.204Z", "SourceArn": "arn:aws:rds:eu-west-1:%s:db:orders-db" % ACCOUNT},
            {"SourceIdentifier": "orders-db", "SourceType": "db-instance", "Message": "DB instance restarted", "EventCategories": ["availability"], "Date": "2026-11-26T14:03:31.877Z", "SourceArn": "arn:aws:rds:eu-west-1:%s:db:orders-db" % ACCOUNT},
            {"SourceIdentifier": "orders-db", "SourceType": "db-instance", "Message": "Multi-AZ instance failover completed.", "EventCategories": ["failover"], "Date": "2026-11-26T14:03:48.090Z", "SourceArn": "arn:aws:rds:eu-west-1:%s:db:orders-db" % ACCOUNT}]},
    })

    ts = steps(t0, t1, 30)
    S = []
    fo = lambda t: fo0 <= t <= fo1
    S.append(series("http_requests_per_second", {"namespace": ns, "service": app}, [(t, noise(rng, 240 if t > unix("2026-11-26T13:38:00Z") else 170)) for t in ts]))
    S.append(series("http_requests_errors_per_second", {"namespace": ns, "service": app, "code": "5xx"},
                    [(t, noise(rng, 0.3) if t < fo0 else (noise(rng, 180) if t < unix("2026-11-26T14:12:00Z") else noise(rng, 60) if t < unix("2026-11-26T14:19:00Z") else noise(rng, 4))) for t in ts]))
    for p in pods:
        pn = p["metadata"]["name"]
        rst, pts, c = p["status"]["containerStatuses"][0]["restartCount"], [], 0
        kills = sorted(rng.sample(range(unix("2026-11-26T14:03:00Z"), unix("2026-11-26T14:20:00Z"), 30), rst))
        kills[0] = unix("2026-11-26T14:03:00Z") + rng.randint(0, 25)
        for t in ts:
            c = sum(1 for k in kills if k <= t)
            pts.append((t, c))
        S.append(series("kube_pod_container_status_restarts_total", {"namespace": ns, "pod": pn, "container": app}, pts))
        S.append(series("hikaricp_connections_active", {"namespace": ns, "pod": pn, "pool": "HikariPool-1"}, [(t, 0 if fo(t) else int(noise(rng, 9, 0.4))) for t in ts]))
    S.append(series("DatabaseConnections", {"namespace": "AWS/RDS", "DBInstanceIdentifier": "orders-db", "stat": "Average"},
                    [(t, 0 if fo(t) else (noise(rng, 236) if fo1 < t < unix("2026-11-26T14:08:00Z") else noise(rng, 62))) for t in ts[::2]]))
    S.append(series("CPUUtilization", {"namespace": "AWS/RDS", "DBInstanceIdentifier": "orders-db", "stat": "Average"},
                    [(t, noise(rng, 34) if t < fo0 else (noise(rng, 94, 0.03) if fo1 < t < unix("2026-11-26T14:09:00Z") else noise(rng, 41))) for t in ts[::2]]))
    S.append(series("kafka_consumergroup_lag", {"consumergroup": "orders-export", "topic": "orders.v1"}, [(t, int(noise(rng, 1200, 0.5))) for t in ts[::2]]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    L = []
    pn_list = [p["metadata"]["name"] for p in pods]
    t = unix(t0)
    while t < unix(t1):
        pn = rng.choice(pn_list)
        src = "%s/%s/%s" % (ns, pn, app)
        if t < fo0:
            L.append(log(iso(t), src, "info", "Completed 200 OK", logger="o.s.web.servlet.DispatcherServlet", route=rng.choice(["GET /v1/orders/{id}", "POST /v1/orders", "GET /v1/orders"]), duration_ms=rng.randint(12, 140)))
            if rng.random() < 0.04:
                L.append(log(iso(t), src, "warn", "Consumer group orders-export lag above threshold", logger="c.e.orders.export.LagMonitor", lag=rng.randint(1100, 2300), threshold=1000))
        elif t <= fo1 + 20:
            L.append(log(iso(t), src, "warn", "HikariPool-1 - Failed to validate connection org.postgresql.jdbc.PgConnection@%s (This connection has been closed.). Possibly consider using a shorter maxLifetime value." % rng.hexs(7),
                         logger="com.zaxxer.hikari.pool.PoolBase"))
            if rng.random() < 0.6:
                L.append(log(iso(t), src, "warn", "DataSource health check failed", logger="o.s.b.actuate.jdbc.DataSourceHealthIndicator",
                             stack_trace="org.springframework.jdbc.CannotGetJdbcConnectionException: Failed to obtain JDBC Connection\n\tat org.springframework.jdbc.datasource.DataSourceUtils.getConnection(DataSourceUtils.java:84)\nCaused by: org.postgresql.util.PSQLException: Connection to orders-db.c9x8y7z6w5v4.eu-west-1.rds.amazonaws.com:5432 refused. Check that the hostname and port are correct and that the postmaster is accepting TCP/IP connections."))
            if rng.random() < 0.5:
                L.append(log(iso(t), src, "warn", "Health contributor org.springframework.boot.actuate.jdbc.DataSourceHealthIndicator (db) took %dms to respond" % rng.randint(1900, 2600),
                             logger="o.s.b.actuate.health.HealthEndpointSupport"))
        else:
            r = rng.random()
            if r < 0.25:
                L.append(log(iso(t), src, "info", "Commencing graceful shutdown. Waiting for active requests to complete", logger="o.s.b.w.e.tomcat.GracefulShutdown"))
            elif r < 0.45:
                L.append(log(iso(t), src, "info", "Starting OrdersApplication v5.2.1 using Java 21.0.5 with PID 1", logger="c.e.orders.OrdersApplication"))
            elif r < 0.6:
                L.append(log(iso(t), src, "info", "Started OrdersApplication in %.1f seconds (process running for %.1f)" % (rng.uniform(36, 44), rng.uniform(39, 47)), logger="c.e.orders.OrdersApplication"))
            elif r < 0.8:
                L.append(log(iso(t), src, "warn", "Health contributor org.springframework.boot.actuate.jdbc.DataSourceHealthIndicator (db) took %dms to respond" % rng.randint(1400, 3200),
                             logger="o.s.b.actuate.health.HealthEndpointSupport"))
            else:
                L.append(log(iso(t), src, "info", "Completed 200 OK", logger="o.s.web.servlet.DispatcherServlet", route="GET /v1/orders/{id}", duration_ms=rng.randint(30, 900)))
        t += rng.randint(2, 8)
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "liveness-probe-checks-database",
        "root_cause_category": "liveness-probe-checks-dependency",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "liveness-probe-too-aggressive",
        "root_cause_keywords": ["liveness", "/actuator/health", "database", "dependency", "failover", "all replicas"],
        "affected_resources": ["deployment/orders-api"],
        "must_cite_evidence": [
            "livenessProbe path /actuator/health (aggregate health including the db indicator)",
            "Multi-AZ instance failover started 14:02:11 / completed 14:03:48",
            "all 6 pods (including ones up for 2 days) fail liveness with 503 starting 14:02",
            "DataSource health check failed / db health contributor took >2000ms",
            "Container orders-api failed liveness probe, will be restarted"],
        "red_herrings": [
            "HPA scaled orders-api from 4 to 6 at 13:40",
            "orders-api-config ConfigMap synced by Argo CD two days earlier",
            "Kafka consumer group orders-export lag warnings (pre-existing)"],
        "remediation_keywords": ["liveness only checks the process", "/actuator/health/liveness", "readiness for dependencies", "separate liveness and readiness", "startupProbe"],
    })


def noise(rng, v, pct=0.08):
    return v * (1 + rng.uniform(-pct, pct))


# ----------------------------------------------------------------------------- variant 2
def slow_startup():
    rng = Rng(202)
    d = fixture_dir(CAT, SCN, "slow-startup-liveness-kill")
    ns, app = "billing", "billing-worker"
    t0, t1 = "2026-11-27T09:50:00Z", "2026-11-27T10:24:00Z"
    roll = "2026-11-27T10:00:05Z"
    items = []
    nodes = nodes3(rng, items)
    img_old, img_new = ECR + "/billing-worker:6.4.3", ECR + "/billing-worker:7.0.0"

    def cont(img, new):
        env = [{"name": "SPRING_PROFILES_ACTIVE", "value": "prod"}, {"name": "JAVA_TOOL_OPTIONS", "value": "-XX:MaxRAMPercentage=70 -XX:+UseG1GC"},
               {"name": "DB_URL", "value": "jdbc:postgresql://billing-db.c9x8y7z6w5v4.eu-west-1.rds.amazonaws.com:5432/billing"}]
        mounts = [{"name": "tmp", "mountPath": "/tmp"}]
        if new:
            env += [{"name": "TARIFF_CACHE_PRELOAD", "value": "full"}, {"name": "SFTP_HOST", "value": "sftp.partner-bank.example.com"}]
            mounts += [{"name": "sftp-key", "mountPath": "/etc/billing/sftp", "readOnly": True}]
        return {"name": app, "image": img, "ports": [{"name": "http", "containerPort": 9090, "protocol": "TCP"}], "env": env,
                "envFrom": [{"secretRef": {"name": "billing-db-credentials"}}],
                "resources": {"requests": {"cpu": "500m", "memory": "2Gi"}, "limits": {"cpu": "1", "memory": "2Gi"}},
                "livenessProbe": {"httpGet": {"path": "/healthz", "port": 9090, "scheme": "HTTP"}, "initialDelaySeconds": 20, "periodSeconds": 10, "timeoutSeconds": 1, "successThreshold": 1, "failureThreshold": 3},
                "readinessProbe": {"httpGet": {"path": "/ready", "port": 9090, "scheme": "HTTP"}, "initialDelaySeconds": 10, "periodSeconds": 5, "timeoutSeconds": 1, "successThreshold": 1, "failureThreshold": 3},
                "volumeMounts": mounts}
    vols_old = [{"name": "tmp", "emptyDir": {}}]
    vols_new = vols_old + [{"name": "sftp-key", "secret": {"secretName": "billing-worker-sftp", "defaultMode": 256}}]
    dep_uid = rng.uid()
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta(app, ns, {"app": app}, {"deployment.kubernetes.io/revision": "22", "kubernetes.io/change-cause": "helm upgrade billing-worker 7.0.0"}, "2023-08-01T08:00:00Z", dep_uid, extra={"generation": 61}),
                  "spec": {"replicas": 3, "selector": {"matchLabels": {"app": app}}, "progressDeadlineSeconds": 600,
                           "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}},
                           "template": {"metadata": {"labels": {"app": app}}, "spec": {"containers": [cont(img_new, True)], "volumes": vols_new, "serviceAccountName": app}}},
                  "status": {"observedGeneration": 61, "replicas": 4, "updatedReplicas": 1, "readyReplicas": 3, "availableReplicas": 3, "unavailableReplicas": 1,
                             "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-11-02T11:20:00Z", "lastTransitionTime": "2026-11-02T11:20:00Z"},
                                            {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded", "message": "ReplicaSet \"billing-worker-7b5c9d6f4\" has timed out progressing.", "lastUpdateTime": "2026-11-27T10:10:06Z", "lastTransitionTime": "2026-11-27T10:10:06Z"}]}})
    rs_old, rs_new = rng.uid(), rng.uid()
    items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet",
                  "metadata": meta("billing-worker-58d6f9c7b8", ns, {"app": app, "pod-template-hash": "58d6f9c7b8"}, {"deployment.kubernetes.io/revision": "21"}, "2026-11-02T11:18:30Z", rs_old, ("apps/v1", "Deployment", app, dep_uid)),
                  "spec": {"replicas": 3, "selector": {"matchLabels": {"app": app, "pod-template-hash": "58d6f9c7b8"}},
                           "template": {"metadata": {"labels": {"app": app, "pod-template-hash": "58d6f9c7b8"}}, "spec": {"containers": [cont(img_old, False)], "volumes": vols_old, "serviceAccountName": app}}},
                  "status": {"replicas": 3, "readyReplicas": 3, "availableReplicas": 3}})
    items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet",
                  "metadata": meta("billing-worker-7b5c9d6f4", ns, {"app": app, "pod-template-hash": "7b5c9d6f4"}, {"deployment.kubernetes.io/revision": "22"}, roll, rs_new, ("apps/v1", "Deployment", app, dep_uid)),
                  "spec": {"replicas": 1, "selector": {"matchLabels": {"app": app, "pod-template-hash": "7b5c9d6f4"}},
                           "template": {"metadata": {"labels": {"app": app, "pod-template-hash": "7b5c9d6f4"}}, "spec": {"containers": [cont(img_new, True)], "volumes": vols_new, "serviceAccountName": app}}},
                  "status": {"replicas": 1, "readyReplicas": 0, "availableReplicas": 0}})
    items.append({"apiVersion": "v1", "kind": "Secret", "type": "Opaque", "metadata": meta("billing-worker-sftp", ns, created="2026-11-27T09:58:40Z", uid=rng.uid())})
    olds = []
    for i in range(3):
        nn = nodes[i]
        nm = "billing-worker-58d6f9c7b8-" + rng.suffix()
        p = pod(nm, ns, {"app": app, "pod-template-hash": "58d6f9c7b8"}, ("apps/v1", "ReplicaSet", "billing-worker-58d6f9c7b8", rs_old), nn, rng.ip(), hostip(nn),
                "2026-11-02T11:1%dZ" % (8 + i) + "", [cont(img_old, False)],
                [cstatus(app, img_old, ECR + "/billing-worker@sha256:" + rng.hexs(64), running_since="2026-11-02T11:19:%02dZ" % (10 + i))], rng=rng, sa=app)
        p["metadata"]["creationTimestamp"] = "2026-11-02T11:18:%02dZ" % (40 + i)
        p["status"]["startTime"] = p["metadata"]["creationTimestamp"]
        olds.append(p); items.append(p)
    nn = nodes[1]
    nm_new = "billing-worker-7b5c9d6f4-" + rng.suffix()
    ip_new = rng.ip()
    last = {"exitCode": 143, "reason": "Error", "startedAt": "2026-11-27T10:15:52Z", "finishedAt": "2026-11-27T10:16:44Z", "containerID": "containerd://" + rng.hexs(64)}
    newp = pod(nm_new, ns, {"app": app, "pod-template-hash": "7b5c9d6f4"}, ("apps/v1", "ReplicaSet", "billing-worker-7b5c9d6f4", rs_new), nn, ip_new, hostip(nn), roll,
               [cont(img_new, True)], [cstatus(app, img_new, ECR + "/billing-worker@sha256:" + rng.hexs(64), ready=False, started=False, restarts=5,
                                               waiting={"reason": "CrashLoopBackOff", "message": "back-off 2m40s restarting failed container=billing-worker pod=%s_billing(%s)" % (nm_new, rng.uid())}, last_terminated=last)],
               ready=False, rng=rng, sa=app)
    items.append(newp)
    uid = newp["metadata"]["uid"]
    fp = "spec.containers{billing-worker}"
    items += [
        event(rng, ns, "Pod", nm_new, "Scheduled", "Successfully assigned billing/%s to %s" % (nm_new, nn), roll, component="default-scheduler", uid=uid),
        event(rng, ns, "Pod", nm_new, "Pulling", "Pulling image \"%s\"" % img_new, "2026-11-27T10:00:06Z", host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Pulled", "Successfully pulled image \"%s\" in 4.211s (4.211s including waiting). Image size: 312456789 bytes." % img_new, "2026-11-27T10:00:10Z", host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Pulled", "Container image \"%s\" already present on machine" % img_new, "2026-11-27T10:01:03Z", "2026-11-27T10:15:51Z", count=5, host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Created", "Created container: billing-worker", "2026-11-27T10:00:10Z", "2026-11-27T10:15:51Z", count=6, host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Started", "Started container billing-worker", "2026-11-27T10:00:11Z", "2026-11-27T10:15:52Z", count=6, host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Unhealthy", "Readiness probe failed: Get \"http://%s:9090/ready\": dial tcp %s:9090: connect: connection refused" % (ip_new, ip_new), "2026-11-27T10:00:21Z", "2026-11-27T10:16:41Z", count=48, etype="Warning", host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Unhealthy", "Liveness probe failed: Get \"http://%s:9090/healthz\": dial tcp %s:9090: connect: connection refused" % (ip_new, ip_new), "2026-11-27T10:00:31Z", "2026-11-27T10:16:42Z", count=18, etype="Warning", host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "Killing", "Container billing-worker failed liveness probe, will be restarted", "2026-11-27T10:00:51Z", "2026-11-27T10:16:42Z", count=6, host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Pod", nm_new, "BackOff", "Back-off restarting failed container billing-worker in pod %s_billing(%s)" % (nm_new, uid), "2026-11-27T10:01:45Z", "2026-11-27T10:19:02Z", count=21, etype="Warning", host=nn, field_path=fp, uid=uid),
        event(rng, ns, "Deployment", app, "ScalingReplicaSet", "Scaled up replica set billing-worker-7b5c9d6f4 from 0 to 1", roll, component="deployment-controller"),
    ]
    write_json(os.path.join(d, "k8s.json"), {"items": items})

    ts = steps(t0, t1, 15)
    starts = [unix("2026-11-27T10:00:11Z"), unix("2026-11-27T10:01:03Z"), unix("2026-11-27T10:02:21Z"), unix("2026-11-27T10:04:42Z"), unix("2026-11-27T10:08:12Z"), unix("2026-11-27T10:15:52Z")]
    alive = lambda t: any(s <= t < s + 52 for s in starts)
    S = [series("container_cpu_usage_cores", {"namespace": ns, "pod": nm_new, "container": app}, [(t, noise(rng, 0.99, 0.01) if alive(t) else 0.0) for t in ts if t >= unix(roll)]),
         series("container_cpu_cfs_throttled_periods_total:ratio", {"namespace": ns, "pod": nm_new, "container": app}, [(t, noise(rng, 0.62) if alive(t) else 0.0) for t in ts if t >= unix(roll)]),
         series("container_memory_working_set_bytes", {"namespace": ns, "pod": nm_new, "container": app}, [(t, (0.4e9 + 1.1e9 * ((t - max(s for s in starts if s <= t)) / 52.0)) if alive(t) else 0.0) for t in ts if t >= unix(roll)]),
         series("kube_pod_container_status_restarts_total", {"namespace": ns, "pod": nm_new, "container": app}, [(t, max(0, sum(1 for s in starts if s + 52 <= t))) for t in ts if t >= unix(roll)])]
    for p in olds:
        S.append(series("container_cpu_usage_cores", {"namespace": ns, "pod": p["metadata"]["name"], "container": app}, [(t, noise(rng, 0.34, 0.2)) for t in ts]))
        S.append(series("kube_pod_container_status_restarts_total", {"namespace": ns, "pod": p["metadata"]["name"], "container": app}, [(ts[0], 0), (ts[-1], 0)]))
    S.append(series("CPUUtilization", {"namespace": "AWS/RDS", "DBInstanceIdentifier": "billing-db", "stat": "Average"}, [(t, noise(rng, 28 + (31 if alive(t) else 0))) for t in ts[::4]]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    L = []
    for s in starts:
        src = "%s/%s/%s" % (ns, nm_new, app)
        L.append(log(iso(s), src, "info", "Starting BillingWorkerApplication v7.0.0 using Java 21.0.5 with PID 1", logger="c.e.billing.BillingWorkerApplication"))
        L.append(log(iso(s + 3), src, "info", "Flyway Community Edition 10.17.3 by Redgate", logger="o.f.c.i.license.VersionPrinter"))
        L.append(log(iso(s + 4), src, "info", "Successfully validated 87 migrations (execution time 00:00.412s)", logger="o.f.core.internal.command.DbValidate"))
        L.append(log(iso(s + 4), src, "info", "Current version of schema \"billing\": 087", logger="o.f.core.internal.command.DbMigrate"))
        L.append(log(iso(s + 4), src, "info", "Schema \"billing\" is up to date. No migration necessary.", logger="o.f.core.internal.command.DbMigrate"))
        L.append(log(iso(s + 5), src, "info", "Tariff cache preload mode=full, loading 1184220 rows from billing.tariff_rules", logger="c.e.billing.tariff.TariffCacheLoader"))
        for k, pct in enumerate([9, 19, 28, 37, 44]):
            L.append(log(iso(s + 12 + 8 * k), src, "info", "tariff cache warm-up %d/1184220 rows (%d%%) elapsed=%.1fs" % (int(1184220 * pct / 100), pct, 7 + 8 * k + rng.random()), logger="c.e.billing.tariff.TariffCacheLoader"))
        L.append(log(iso(s + 30), "billing/billing-db-proxy/postgres", "warn", "duration: %d.%03d ms  statement: SELECT rule_id, tenant_id, product_code, valid_from, valid_to, rate FROM billing.tariff_rules ORDER BY tenant_id OFFSET $1 LIMIT 50000" % (rng.randint(1700, 2300), rng.randint(0, 999))))
        L.append(log(iso(s + 51), src, "info", "Received SIGTERM during startup; aborting tariff cache warm-up", logger="c.e.billing.lifecycle.ShutdownHook"))
    for p in olds:
        t = unix(t0) + rng.randint(0, 20)
        while t < unix(t1):
            L.append(log(iso(t), "%s/%s/%s" % (ns, p["metadata"]["name"], app), "info", "processed invoice batch", logger="c.e.billing.invoice.BatchProcessor", batch_size=rng.randint(80, 250), duration_ms=rng.randint(300, 1900)))
            if rng.random() < 0.02:
                L.append(log(iso(t + 1), "%s/%s/%s" % (ns, p["metadata"]["name"], app), "warn", "SFTP connection reset by peer, reconnecting", logger="c.e.billing.export.SftpExporter", host="sftp.partner-bank.example.com"))
            t += rng.randint(8, 25)
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "slow-startup-liveness-kill",
        "root_cause_category": "liveness-probe-too-aggressive",
        "root_cause_keywords": ["liveness", "startup", "warm-up", "startupProbe", "initialDelaySeconds", "TARIFF_CACHE_PRELOAD"],
        "affected_resources": ["deployment/billing-worker"],
        "must_cite_evidence": [
            "Container billing-worker failed liveness probe, will be restarted",
            "liveness initialDelaySeconds 20 + 3 x 10s => killed ~50s after start; no startupProbe",
            "tariff cache warm-up reaches only ~44% before SIGTERM on every attempt",
            "revision 22 adds TARIFF_CACHE_PRELOAD=full; old ReplicaSet (6.4.3) pods are healthy",
            "ProgressDeadlineExceeded on billing-worker-7b5c9d6f4"],
        "red_herrings": [
            "new Secret billing-worker-sftp mounted in the same rollout (it exists and mounts fine)",
            "slow tariff_rules SELECT warnings on billing-db (caused by the warm-up itself)",
            "SFTP connection reset warnings on the old pods"],
        "remediation_keywords": ["startupProbe", "failureThreshold", "increase initialDelaySeconds", "lazy cache", "rollback", "readiness gate"],
    })


if __name__ == "__main__":
    liveness_db()
    slow_startup()
