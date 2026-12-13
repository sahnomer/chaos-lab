"""heldout2-api-errors (sre-agent): secrets-rotation-stale-credentials, rds-gp2-burst-depleted."""
import json
import math
import random
from datetime import timedelta
from common import *
from k8s_common import *

CAT, SCN = "aws", "heldout2-api-errors"


def rotation():
    d = fixture_dir(CAT, SCN, "secrets-rotation-stale-credentials")
    region = "us-east-1"
    rot = dt("2026-12-08T03:00:07Z")
    restart = dt("2026-12-08T03:41:10Z")
    now = dt("2026-12-08T04:10:00Z")
    secret_arn = "arn:aws:secretsmanager:%s:%s:secret:prod/orders/db-orders_app-Xy7Kq2" % (region, ACCOUNT)
    lam = "arn:aws:lambda:%s:%s:function:SecretsManagerRDSPostgreSQLRotationSingleUser-orders" % (region, ACCOUNT)
    # ---- alert (CloudWatch alarm via SNS) ----
    write_json(d, "alert.json", {"Type": "Notification", "MessageId": uid("rot-alert"), "TopicArn": "arn:aws:sns:%s:%s:orders-oncall" % (region, ACCOUNT),
                                 "Subject": "ALARM: \"orders-api-target-5xx\" in US East (N. Virginia)",
                                 "Message": json.dumps({"AlarmName": "orders-api-target-5xx", "AlarmDescription": "orders-api returns 5xx (target generated)", "AWSAccountId": ACCOUNT,
                                                        "NewStateValue": "ALARM", "NewStateReason": "Threshold Crossed: 3 datapoints [212.0 (08/12/26 03:17:00), 164.0 (08/12/26 03:16:00), 121.0 (08/12/26 03:15:00)] were greater than the threshold (50.0) (minimum 3 datapoints for OK -> ALARM transition).",
                                                        "StateChangeTime": "2026-12-08T03:18:12.442+0000", "Region": "US East (N. Virginia)", "OldStateValue": "OK",
                                                        "Trigger": {"MetricName": "HTTPCode_Target_5XX_Count", "Namespace": "AWS/ApplicationELB", "StatisticType": "Statistic", "Statistic": "SUM", "Unit": None,
                                                                    "Dimensions": [{"value": "app/k8s-orders-orders-1f2e3d4c5b/0a9b8c7d6e5f4a3b", "name": "LoadBalancer"}, {"value": "targetgroup/k8s-orders-ordersap-6a7b8c9d0e/1a2b3c4d5e6f7a8b", "name": "TargetGroup"}],
                                                                    "Period": 60, "EvaluationPeriods": 3, "ComparisonOperator": "GreaterThanThreshold", "Threshold": 50.0}}),
                                 "Timestamp": "2026-12-08T03:18:12.512Z", "SignatureVersion": "1"})
    # ---- cloudtrail ----
    lam_role = assumed_role("SecretsManagerRDSPostgreSQLRotationSingleUser-orders-role", "SecretsManagerRDSPostgreSQLRotationSingleUser-orders", created="2026-12-08T03:00:08Z")
    ci = assumed_role("github-actions-deploy", "GitHubActions-orders-api-9921", created="2026-12-08T02:39:00Z")
    eso = {"type": "AssumedRole", "principalId": "AROAESOEXAMPLE:external-secrets", "arn": "arn:aws:sts::%s:assumed-role/external-secrets-orders/external-secrets" % ACCOUNT, "accountId": ACCOUNT,
           "sessionContext": {"sessionIssuer": {"type": "Role", "principalId": "AROAESOEXAMPLE", "arn": "arn:aws:iam::%s:role/external-secrets-orders" % ACCOUNT, "accountId": ACCOUNT, "userName": "external-secrets-orders"},
                              "webIdFederationData": {"federatedProvider": "arn:aws:iam::%s:oidc-provider/oidc.eks.us-east-1.amazonaws.com/id/0F1E2D3C4B5A69788796A5B4C3D2E1F0" % ACCOUNT, "attributes": {}},
                              "attributes": {"creationDate": "2026-12-07T14:04:58Z", "mfaAuthenticated": "false"}}}
    ct = [
        ct_record("2026-12-07T14:05:00Z", "secretsmanager.amazonaws.com", "GetSecretValue", region, eso, {"secretId": "prod/orders/db-orders_app", "versionStage": "AWSCURRENT"}, None, read_only=True, user_agent="external-secrets/v0.10.4 aws-sdk-go-v2/1.30.3", management=False),
        ct_record("2026-12-08T02:41:02Z", "ecr.amazonaws.com", "PutImage", region, ci, {"repositoryName": "orders-api", "imageTag": "2.14.1", "registryId": ACCOUNT}, {"image": {"repositoryName": "orders-api", "imageId": {"imageTag": "2.14.1", "imageDigest": "sha256:" + hexid("orders2141", 64)}}}, user_agent="aws-cli/2.22.10"),
        ct_record(iso(rot), "secretsmanager.amazonaws.com", "RotateSecret", region, aws_service("secretsmanager.amazonaws.com"), {"secretId": secret_arn}, None, source_ip="secretsmanager.amazonaws.com", user_agent="secretsmanager.amazonaws.com"),
        ct_record("2026-12-08T03:00:09Z", "lambda.amazonaws.com", "Invoke", region, aws_service("secretsmanager.amazonaws.com"), {"functionName": lam}, None, source_ip="secretsmanager.amazonaws.com", user_agent="secretsmanager.amazonaws.com", management=False),
        ct_record("2026-12-08T03:00:10Z", "secretsmanager.amazonaws.com", "GetSecretValue", region, lam_role, {"secretId": secret_arn, "versionStage": "AWSCURRENT"}, None, read_only=True, user_agent="Boto3/1.34.162 Python/3.12.7 exec-env/AWS_Lambda_python3.12", management=False),
        ct_record("2026-12-08T03:00:11Z", "secretsmanager.amazonaws.com", "GetRandomPassword", region, lam_role, {"excludeCharacters": "/@\"'\\"}, None, read_only=True, user_agent="Boto3/1.34.162 Python/3.12.7 exec-env/AWS_Lambda_python3.12"),
        ct_record("2026-12-08T03:00:11Z", "secretsmanager.amazonaws.com", "PutSecretValue", region, lam_role, {"secretId": secret_arn, "clientRequestToken": uid("rottoken"), "versionStages": ["AWSPENDING"]}, {"arn": secret_arn, "versionId": uid("rottoken"), "versionStages": ["AWSPENDING"]}, user_agent="Boto3/1.34.162 Python/3.12.7 exec-env/AWS_Lambda_python3.12"),
        ct_record("2026-12-08T03:00:18Z", "secretsmanager.amazonaws.com", "UpdateSecretVersionStage", region, lam_role, {"secretId": secret_arn, "versionStage": "AWSCURRENT", "moveToVersionId": uid("rottoken"), "removeFromVersionId": uid("oldversion")}, None, user_agent="Boto3/1.34.162 Python/3.12.7 exec-env/AWS_Lambda_python3.12"),
        ct_record("2026-12-08T01:00:00Z", "rds.amazonaws.com", "DescribePendingMaintenanceActions", region, assumed_role("trusted-advisor-reader", "ta-scan"), None, None, read_only=True),
    ]
    write_jsonl(d, "cloudtrail.jsonl", ct)
    # ---- aws.json ----
    aws = {
        "secretsmanager:DescribeSecret": {"ARN": secret_arn, "Name": "prod/orders/db-orders_app", "Description": "orders-api application user for orders-db", "RotationEnabled": True, "RotationLambdaARN": lam,
                                          "RotationRules": {"AutomaticallyAfterDays": 30, "ScheduleExpression": "cron(0 3 8 * ? *)", "Duration": "2h"},
                                          "LastRotatedDate": "2026-12-08T03:00:18.611000+00:00", "LastChangedDate": "2026-12-08T03:00:18.611000+00:00", "LastAccessedDate": "2026-12-08T00:00:00+00:00", "NextRotationDate": "2027-01-08T04:59:59+00:00",
                                          "VersionIdsToStages": {uid("rottoken"): ["AWSCURRENT"], uid("oldversion"): ["AWSPREVIOUS"]}, "CreatedDate": "2024-07-08T10:00:00+00:00",
                                          "Tags": [{"Key": "app", "Value": "orders-api"}]},
        "rds:DescribeDBInstances": {"DBInstances": [{"DBInstanceIdentifier": "orders-db", "DBInstanceClass": "db.r6g.xlarge", "Engine": "postgres", "EngineVersion": "15.8", "DBInstanceStatus": "available",
                                                     "Endpoint": {"Address": "orders-db.c1a2b3c4d5e6.us-east-1.rds.amazonaws.com", "Port": 5432}, "MultiAZ": True, "StorageType": "gp3", "AllocatedStorage": 400,
                                                     "PreferredMaintenanceWindow": "sun:05:00-sun:05:30", "PendingModifiedValues": {}, "LatestRestorableTime": "2026-12-08T04:05:00+00:00"}]},
        "rds:DescribePendingMaintenanceActions": {"PendingMaintenanceActions": [{"ResourceIdentifier": "arn:aws:rds:%s:%s:db:orders-db" % (region, ACCOUNT),
                                                  "PendingMaintenanceActionDetails": [{"Action": "system-update", "AutoAppliedAfterDate": "2027-01-15T00:00:00+00:00", "Description": "New Operating System update is available"}]}]},
        "elbv2:DescribeTargetHealth": {"TargetHealthDescriptions": [{"Target": {"Id": "10.30.%d.%d" % (16 + 32 * (i % 3), 40 + i), "Port": 8080, "AvailabilityZone": "us-east-1" + "abc"[i % 3]}, "HealthCheckPort": "8080",
                                                                     "TargetHealth": {"State": "healthy"}} for i in range(4)]},
        "elbv2:DescribeTargetGroups": {"TargetGroups": [{"TargetGroupName": "k8s-orders-ordersap-6a7b8c9d0e", "Protocol": "HTTP", "Port": 8080, "HealthCheckPath": "/healthz/liveness", "TargetType": "ip", "Matcher": {"HttpCode": "200"}}]},
    }
    write_json(d, "aws.json", aws)
    # ---- k8s ----
    lab = {"app.kubernetes.io/name": "orders-api"}
    spec = {"serviceAccountName": "orders-api", "containers": [{"name": "app", "image": "%s.dkr.ecr.us-east-1.amazonaws.com/orders-api:2.14.1" % ACCOUNT,
            "env": [{"name": "SPRING_DATASOURCE_URL", "value": "jdbc:postgresql://orders-db.c1a2b3c4d5e6.us-east-1.rds.amazonaws.com:5432/orders"},
                    {"name": "SPRING_DATASOURCE_USERNAME", "valueFrom": {"secretKeyRef": {"name": "orders-db", "key": "username"}}},
                    {"name": "SPRING_DATASOURCE_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "orders-db", "key": "password"}}},
                    {"name": "SPRING_DATASOURCE_HIKARI_MAX_LIFETIME", "value": "1800000"}],
            "readinessProbe": {"httpGet": {"path": "/healthz/readiness", "port": 8080}}, "livenessProbe": {"httpGet": {"path": "/healthz/liveness", "port": 8080}}}]}
    items = [deployment("orders", "orders-api", spec, lab, 77, 4, "2024-07-08T10:00:00Z", {"observedGeneration": 78, "replicas": 4, "updatedReplicas": 4, "readyReplicas": 4, "availableReplicas": 4,
              "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-08T03:42:30Z", "lastTransitionTime": "2026-12-08T03:42:30Z"}]},
              annotations={"kubectl.kubernetes.io/restartedAt": "2026-12-08T03:41:10Z"}, generation=78),
             replicaset("orders", "orders-api", "7c9b8d6f5", 77, spec, lab, "2026-12-08T02:42:10Z", 0, 0, change_cause="orders-api 2.14.1 (flag: checkout.v2.banner)"),
             replicaset("orders", "orders-api", "5d8e7f9c6", 78, spec, lab, iso(restart), 4, 4, extra_ann={"kubectl.kubernetes.io/restartedAt": "2026-12-08T03:41:10Z"}),
             {"apiVersion": "external-secrets.io/v1beta1", "kind": "ExternalSecret", "metadata": {"name": "orders-db", "namespace": "orders", "uid": uid("es-orders")},
              "spec": {"refreshInterval": "24h", "secretStoreRef": {"name": "aws-secretsmanager", "kind": "ClusterSecretStore"}, "target": {"name": "orders-db", "creationPolicy": "Owner"},
                       "dataFrom": [{"extract": {"key": "prod/orders/db-orders_app"}}]},
              "status": {"refreshTime": "2026-12-07T14:05:00Z", "syncedResourceVersion": "1-8c1a9f2e3b4d5c6a7e8f9a0b1c2d3e4f",
                         "conditions": [{"type": "Ready", "status": "True", "reason": "SecretSynced", "message": "secret synced", "lastTransitionTime": "2024-07-08T10:01:00Z"}]}},
             {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "orders-db", "namespace": "orders", "uid": uid("sec-orders"), "managedFields": [{"manager": "external-secrets", "operation": "Update", "apiVersion": "v1", "time": "2026-12-07T14:05:00Z"}],
              "ownerReferences": [{"apiVersion": "external-secrets.io/v1beta1", "kind": "ExternalSecret", "name": "orders-db", "uid": uid("es-orders"), "controller": True, "blockOwnerDeletion": True}]}, "type": "Opaque", "data": {"(redacted)": ""}}]
    img = spec["containers"][0]["image"]
    for i in range(4):
        pn = "orders-api-5d8e7f9c6-%s" % podsuffix("ord%d" % i)
        st = iso(restart + timedelta(seconds=20 * i))
        items.append(pod("orders", pn, "orders-api-5d8e7f9c6", dict(lab, **{"pod-template-hash": "5d8e7f9c6"}), spec, "ip-10-30-%d-%d.ec2.internal" % (16 + 32 * (i % 3), 10 + i), st, "Running",
                         [running_status("app", img, img.split(":")[0] + "@sha256:" + hexid("orders2141", 64), st)], "10.30.%d.%d" % (16 + 32 * (i % 3), 40 + i), "10.30.%d.%d" % (16 + 32 * (i % 3), 10 + i), conditions=ready_conditions(add(st, seconds=40))))
    write_json(d, "k8s.json", {"items": items})
    # ---- logs ----
    L = [log("2026-12-08T02:40:55Z", "ci/github-actions/orders-api", "info", "deploy orders-api 2.14.1: enable flag checkout.v2.banner (copy change only)"),
         log("2026-12-08T03:41:10Z", "audit/kubectl", "info", "kubectl rollout restart deployment/orders-api -n orders by oncall@example.com"),
         log("2026-12-07T14:05:00Z", "external-secrets/external-secrets-6c8d9b7f5-p4x2z/external-secrets", "info", "reconciled secret ns=orders name=orders-db"),
         log("2026-12-08T02:00:04Z", "aws/rds/orders-db/postgresql", "info", "2026-12-08 02:00:04 UTC::@:[5512]:LOG:  automatic vacuum of table \"orders.public.order_events\": index scans: 1"),
         log("2026-12-08T03:00:10Z", "aws/lambda/SecretsManagerRDSPostgreSQLRotationSingleUser-orders", "info", "createSecret: Successfully put secret for ARN %s and version %s." % (secret_arn, uid("rottoken"))),
         log("2026-12-08T03:00:14Z", "aws/lambda/SecretsManagerRDSPostgreSQLRotationSingleUser-orders", "info", "setSecret: Successfully set password for user orders_app in PostgreSQL DB for secret arn %s." % secret_arn),
         log("2026-12-08T03:00:16Z", "aws/lambda/SecretsManagerRDSPostgreSQLRotationSingleUser-orders", "info", "testSecret: Successfully signed into PostgreSQL DB for secret arn %s." % secret_arn),
         log("2026-12-08T03:00:18Z", "aws/lambda/SecretsManagerRDSPostgreSQLRotationSingleUser-orders", "info", "finishSecret: Successfully set AWSCURRENT stage to version %s for secret %s." % (uid("rottoken"), secret_arn))]
    rnd = random.Random(4)
    t = dt("2026-12-08T03:02:00Z")
    while t < now:
        rate = min(1.0, (t - rot).total_seconds() / 1800.0) if t < restart else 1.0
        if rnd.random() < 0.35 + 0.6 * rate:
            L.append(log(iso(t), "aws/rds/orders-db/postgresql", "error", "%s UTC:10.30.%d.%d(%d):orders_app@orders:[%d]:FATAL:  password authentication failed for user \"orders_app\"" % (t.strftime("%Y-%m-%d %H:%M:%S"), 16 + 32 * rnd.randint(0, 2), rnd.randint(40, 43), rnd.randint(40000, 60000), rnd.randint(10000, 30000))))
        if rnd.random() < 0.2 + 0.7 * rate:
            pn = "orders-api-%s-%s" % ("7c9b8d6f5" if t < restart else "5d8e7f9c6", podsuffix("ord%d" % rnd.randint(0, 3)))
            L.append(log(iso(t), "orders/%s/app" % pn, "error", "HikariPool-1 - Connection is not available, request timed out after 30000ms.", exception="org.postgresql.util.PSQLException: FATAL: password authentication failed for user \"orders_app\"", logger="com.zaxxer.hikari.pool.HikariPool"))
        t += timedelta(seconds=rnd.randint(8, 25))
    L.append(log("2026-12-08T03:42:01Z", "orders/orders-api-5d8e7f9c6-%s/app" % podsuffix("ord0"), "error", "HikariPool-1 - Exception during pool initialization.", exception="org.postgresql.util.PSQLException: FATAL: password authentication failed for user \"orders_app\"", logger="com.zaxxer.hikari.pool.HikariPool"))
    L.append(log("2026-12-08T03:12:40Z", "orders/orders-api-7c9b8d6f5-%s/app" % podsuffix("ord1"), "warning", "Slow request GET /v2/checkout/banner took 1240ms"))
    write_jsonl(d, "logs.jsonl", L)
    # ---- metrics ----
    ms = []
    t = dt("2026-12-08T02:00:00Z")
    t5xx, req, conns, cpu, act = [], [], [], [], []
    while t <= now:
        r = 950 + 80 * math.sin(unix(t) / 900.0) + rnd.uniform(-30, 30)
        if t < rot:
            f = 0.002
        elif t < restart:
            f = min(0.92, ((t - rot).total_seconds() / 1800.0) ** 1.4 * 0.9)
        else:
            f = 0.97
        t5xx.append((unix(t), int(r * f)))
        req.append((unix(t), int(r)))
        c = 48 if t < rot else max(2, int(48 * (1 - min(1, (t - rot).total_seconds() / 1800.0))))
        conns.append((unix(t), c + rnd.randint(-2, 2) if c > 4 else c))
        cpu.append((unix(t), round((61 if dt("2026-12-08T02:00:00Z") <= t < dt("2026-12-08T02:25:00Z") else 22) + rnd.uniform(-3, 3) - (10 if t > rot + timedelta(minutes=20) else 0), 1)))
        act.append((unix(t), c))
        t += timedelta(minutes=1)
    lb = {"LoadBalancer": "app/k8s-orders-orders-1f2e3d4c5b/0a9b8c7d6e5f4a3b", "TargetGroup": "targetgroup/k8s-orders-ordersap-6a7b8c9d0e/1a2b3c4d5e6f7a8b"}
    ms += [series("AWS/ApplicationELB HTTPCode_Target_5XX_Count", lb, t5xx), series("AWS/ApplicationELB RequestCount", lb, req),
           series("AWS/ApplicationELB HealthyHostCount", lb, [(p[0], 4) for p in req]),
           series("AWS/RDS DatabaseConnections", {"DBInstanceIdentifier": "orders-db"}, conns), series("AWS/RDS CPUUtilization", {"DBInstanceIdentifier": "orders-db"}, cpu),
           series("hikaricp_connections_active", {"namespace": "orders", "app": "orders-api", "pool": "HikariPool-1"}, act)]
    write_json(d, "metrics.json", {"series": ms})
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "secrets-rotation-stale-credentials",
        "root_cause_category": "stale-credentials-after-rotation",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "other",
        "root_cause_keywords": ["Secrets Manager", "rotation", "RotateSecret", "ExternalSecret", "refreshInterval 24h", "stale password", "password authentication failed"],
        "affected_resources": ["deployment/orders-api", "secret prod/orders/db-orders_app", "externalsecret/orders-db"],
        "must_cite_evidence": [
            "RotateSecret at 03:00:07 and AWSCURRENT moved to the new version at 03:00:18",
            "FATAL: password authentication failed for user \"orders_app\"",
            "ExternalSecret orders-db refreshInterval 24h, last refreshed 2026-12-07T14:05:00Z",
            "errors grow over about 30 minutes as Hikari connections reach maxLifetime (1800000 ms)",
            "the 03:41 rollout restart made it worse: new pods read the same stale Kubernetes Secret"],
        "red_herrings": [
            "orders-api 2.14.1 deploy at 02:41 (feature flag only)",
            "RDS pending maintenance action (system-update, not applied)",
            "RDS CPU spike at 02:00 from autovacuum",
            "ALB targets stay healthy (the liveness path does not touch the DB)"],
        "remediation_keywords": ["force ExternalSecret refresh", "shorter refreshInterval", "multi-user rotation", "reload credentials on auth failure", "rotation-triggered sync"],
    })


def burst_balance():
    d = fixture_dir(CAT, SCN, "rds-gp2-burst-depleted")
    region = "eu-west-1"
    start = dt("2026-12-09T18:00:00Z")
    now = dt("2026-12-10T09:40:00Z")
    bf_start, bf_end = dt("2026-12-10T01:00:00Z"), dt("2026-12-10T06:02:00Z")
    deploy = dt("2026-12-10T08:12:00Z")
    rnd = random.Random(12)
    write_json(d, "alert.json", {"version": "4", "groupKey": "{}/{severity=\"page\"}:{alertname=\"BillingAPIHighLatency\"}", "truncatedAlerts": 0, "status": "firing", "receiver": "billing-pager",
                                 "groupLabels": {"alertname": "BillingAPIHighLatency"}, "commonLabels": {"alertname": "BillingAPIHighLatency", "service": "billing-api", "severity": "page", "cluster": "prod-euw1"},
                                 "commonAnnotations": {"summary": "billing-api p99 latency above 2s and 5xx above 2%", "runbook_url": "https://runbooks.example.com/billing-api/latency"},
                                 "externalURL": "https://alertmanager.example.com",
                                 "alerts": [{"status": "firing", "labels": {"alertname": "BillingAPIHighLatency", "service": "billing-api", "severity": "page", "namespace": "billing", "cluster": "prod-euw1"},
                                             "annotations": {"summary": "billing-api p99 latency above 2s and 5xx above 2%", "description": "p99 = 4.4s, 5xx ratio = 3.2% over 10m"},
                                             "startsAt": "2026-12-10T08:31:30Z", "endsAt": "0001-01-01T00:00:00Z", "generatorURL": "https://prometheus.example.com/graph?g0.expr=histogram_quantile%280.99%2C...%29", "fingerprint": hexid("bal-alert", 16)}]})
    # ---- metrics (5 min) ----
    bal, wiops, riops, qd, wlat, rlat, cpu, conns, p99, e5 = [], [], [], [], [], [], [], [], [], []
    credits = 5.4e6
    t = start
    while t <= now:
        h = t.hour + t.minute / 60.0
        day_demand = 540 + 1000 * max(0.0, math.sin(math.pi * (h - 7.2) / 13.0)) if 7.2 <= h <= 20.2 else 540
        bf = 2300 if bf_start <= t < bf_end else 0
        demand_w = day_demand * 0.7 + bf + rnd.uniform(-30, 30)
        demand_r = day_demand * 0.3 + (180 if bf else 0) + rnd.uniform(-15, 15)
        demand = demand_w + demand_r
        cap = 3000 if credits > 0 else 600
        served = min(demand, cap)
        credits = max(0.0, min(5.4e6, credits - (served - 600) * 300))
        scale = served / demand
        w, r = demand_w * scale, demand_r * scale
        sat = demand / cap
        q = 1.5 if sat < 0.8 else min(64, 1.5 + (sat - 0.8) * 40)
        bal.append((unix(t), round(100 * credits / 5.4e6, 2)))
        wiops.append((unix(t), round(w, 1)))
        riops.append((unix(t), round(r, 1)))
        qd.append((unix(t), round(q + rnd.uniform(-0.3, 0.3), 2)))
        wlat.append((unix(t), round(0.0018 if sat < 0.8 else min(0.12, 0.0018 + (sat - 0.8) * 0.07), 5)))
        rlat.append((unix(t), round(0.0011 if sat < 0.8 else min(0.09, 0.0011 + (sat - 0.8) * 0.05), 5)))
        cpu.append((unix(t), round(14 + day_demand / 80 + (9 if bf else 0) + rnd.uniform(-2, 2), 1)))
        busy = 7 <= h <= 20 and sat > 1.0
        conns.append((unix(t), int(50 + day_demand / 14 + (min(220, (sat - 1) * 300) if busy else 0) + (6 if bf else 0))))
        p99.append((unix(t), round(0.28 + (min(9.5, (sat - 1) * 9) if busy else 0) + rnd.uniform(-0.03, 0.03), 3)))
        e5.append((unix(t), round((min(9.0, (sat - 1) * 7) if busy else 0.05) + rnd.uniform(0, 0.05), 2)))
        t += timedelta(minutes=5)
    dim = {"DBInstanceIdentifier": "billing-db"}
    ms = [series("AWS/RDS BurstBalance", dim, bal), series("AWS/RDS WriteIOPS", dim, wiops), series("AWS/RDS ReadIOPS", dim, riops), series("AWS/RDS DiskQueueDepth", dim, qd),
          series("AWS/RDS WriteLatency", dim, wlat), series("AWS/RDS ReadLatency", dim, rlat), series("AWS/RDS CPUUtilization", dim, cpu), series("AWS/RDS DatabaseConnections", dim, conns),
          series("http_server_request_duration_seconds:p99", {"namespace": "billing", "service": "billing-api"}, p99),
          series("http_server_requests:5xx_ratio_percent", {"namespace": "billing", "service": "billing-api"}, e5)]
    write_json(d, "metrics.json", {"series": ms})
    aws = {"rds:DescribeDBInstances": {"DBInstances": [{"DBInstanceIdentifier": "billing-db", "DBInstanceClass": "db.r6g.large", "Engine": "mysql", "EngineVersion": "8.0.39", "DBInstanceStatus": "available",
                                                         "Endpoint": {"Address": "billing-db.cx9y8z7w6v5u.eu-west-1.rds.amazonaws.com", "Port": 3306}, "AllocatedStorage": 200, "StorageType": "gp2", "MultiAZ": True,
                                                         "PreferredBackupWindow": "03:10-03:40", "BackupRetentionPeriod": 7, "PerformanceInsightsEnabled": True, "InstanceCreateTime": "2022-02-14T09:00:00+00:00",
                                                         "StorageEncrypted": True, "MaxAllocatedStorage": 1000, "DBParameterGroups": [{"DBParameterGroupName": "billing-mysql80", "ParameterApplyStatus": "in-sync"}]}]},
           "rds:DescribeEvents": {"Events": [
               {"SourceIdentifier": "billing-db", "SourceType": "db-instance", "Message": "Backing up DB instance", "EventCategories": ["backup"], "Date": "2026-12-10T03:11:02+00:00", "SourceArn": "arn:aws:rds:%s:%s:db:billing-db" % (region, ACCOUNT)},
               {"SourceIdentifier": "billing-db", "SourceType": "db-instance", "Message": "Finished DB Instance backup", "EventCategories": ["backup"], "Date": "2026-12-10T03:38:40+00:00", "SourceArn": "arn:aws:rds:%s:%s:db:billing-db" % (region, ACCOUNT)}]},
           "pi:GetResourceMetrics": {"AlignedStartTime": "2026-12-10T08:30:00+00:00", "AlignedEndTime": "2026-12-10T09:40:00+00:00", "Identifier": "db-ABCDEFGHIJKLMNOPQRSTUVWXY0",
                                     "MetricList": [{"Key": {"Metric": "db.load.avg", "Dimensions": {"db.wait_event.name": "wait/io/table/sql/handler"}}, "DataPoints": [{"Timestamp": "2026-12-10T09:30:00+00:00", "Value": 11.4}]},
                                                    {"Key": {"Metric": "db.load.avg", "Dimensions": {"db.wait_event.name": "wait/io/file/innodb/innodb_data_file"}}, "DataPoints": [{"Timestamp": "2026-12-10T09:30:00+00:00", "Value": 9.8}]},
                                                    {"Key": {"Metric": "db.load.avg", "Dimensions": {"db.wait_event.name": "CPU"}}, "DataPoints": [{"Timestamp": "2026-12-10T09:30:00+00:00", "Value": 0.9}]}]}}
    write_json(d, "aws.json", aws)
    ci = assumed_role("github-actions-deploy", "GitHubActions-billing-api-5512", created="2026-12-10T08:55:00Z")
    ct = [ct_record("2026-12-10T08:11:31Z", "ecr.amazonaws.com", "PutImage", region, ci, {"repositoryName": "billing-api", "imageTag": "2.31.0", "registryId": ACCOUNT}, {"image": {"repositoryName": "billing-api", "imageId": {"imageTag": "2.31.0"}}}, user_agent="aws-cli/2.22.10"),
          ct_record("2026-12-09T16:02:10Z", "ecr.amazonaws.com", "PutImage", region, assumed_role("github-actions-deploy", "GitHubActions-invoice-tools-412"), {"repositoryName": "invoice-tools", "imageTag": "0.9.0", "registryId": ACCOUNT}, None, user_agent="aws-cli/2.22.10"),
          ct_record("2026-12-10T09:31:40Z", "rds.amazonaws.com", "DescribeDBInstances", region, assumed_role("oncall-readonly", "ana@example.com", mfa=True), {"dBInstanceIdentifier": "billing-db"}, None, read_only=True, source_ip="203.0.113.44", user_agent="console.amazonaws.com")]
    write_jsonl(d, "cloudtrail.jsonl", ct)
    items = []
    cj_spec = {"containers": [{"name": "backfill", "image": "%s.dkr.ecr.eu-west-1.amazonaws.com/invoice-tools:0.9.0" % ACCOUNT, "args": ["backfill-tax-codes", "--batch-size=5000", "--no-throttle"]}], "restartPolicy": "Never"}
    items.append({"apiVersion": "batch/v1", "kind": "CronJob", "metadata": {"name": "invoice-backfill", "namespace": "billing", "uid": uid("cj-bf"), "creationTimestamp": "2026-12-09T16:04:00Z", "labels": {"team": "billing-data"},
                  "annotations": {"description": "one-off backfill of tax_code for 2019-2025 invoices (BILL-1844), nightly window until done"}},
                  "spec": {"schedule": "0 1 * * *", "concurrencyPolicy": "Forbid", "jobTemplate": {"spec": {"template": {"spec": cj_spec}}}},
                  "status": {"lastScheduleTime": "2026-12-10T01:00:00Z", "lastSuccessfulTime": "2026-12-10T06:02:11Z"}})
    items.append({"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "invoice-backfill-29421180", "namespace": "billing", "uid": uid("job-bf"), "creationTimestamp": "2026-12-10T01:00:00Z",
                  "ownerReferences": [{"apiVersion": "batch/v1", "kind": "CronJob", "name": "invoice-backfill", "uid": uid("cj-bf"), "controller": True, "blockOwnerDeletion": True}]},
                  "spec": {"template": {"spec": cj_spec}, "backoffLimit": 1},
                  "status": {"startTime": "2026-12-10T01:00:02Z", "completionTime": "2026-12-10T06:02:11Z", "succeeded": 1,
                             "conditions": [{"type": "Complete", "status": "True", "lastProbeTime": "2026-12-10T06:02:11Z", "lastTransitionTime": "2026-12-10T06:02:11Z"}]}})
    lab = {"app.kubernetes.io/name": "billing-api"}
    bspec = {"containers": [{"name": "app", "image": "%s.dkr.ecr.eu-west-1.amazonaws.com/billing-api:2.31.0" % ACCOUNT, "env": [{"name": "DB_STATEMENT_TIMEOUT_MS", "value": "5000"}]}]}
    items.append(deployment("billing", "billing-api", bspec, lab, 140, 6, "2022-02-14T09:30:00Z", {"observedGeneration": 140, "replicas": 6, "updatedReplicas": 6, "readyReplicas": 6, "availableReplicas": 6,
                 "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-10T08:15:00Z", "lastTransitionTime": "2026-12-10T08:15:00Z"}]}))
    items.append(replicaset("billing", "billing-api", "6d7c8b9f5", 139, dict(bspec, containers=[dict(bspec["containers"][0], image=bspec["containers"][0]["image"].replace("2.31.0", "2.30.4"))]), lab, "2026-12-04T10:00:00Z", 0, 0, change_cause="billing-api 2.30.4"))
    items.append(replicaset("billing", "billing-api", "8f9e7d6c5", 140, bspec, lab, iso(deploy), 6, 6, change_cause="billing-api 2.31.0: PDF invoice footer localisation"))
    write_json(d, "k8s.json", {"items": items})
    L = [log("2026-12-09T16:04:00Z", "ci/github-actions/invoice-tools", "info", "kubectl apply cronjob/invoice-backfill -n billing (BILL-1844 tax_code backfill, ~41M rows, nightly 01:00 window)"),
         log(iso(deploy), "ci/github-actions/billing-api", "info", "deploy billing-api 2.31.0 (PDF invoice footer localisation)")]
    t = bf_start + timedelta(minutes=1)
    batch = 0
    while t < bf_end:
        batch += 1
        slow = t > dt("2026-12-10T01:55:00Z")
        L.append(log(iso(t), "billing/invoice-backfill-29421180-%s/backfill" % podsuffix("bf"), "info", "batch %d: updated 5000 invoices in %.1fs (cursor id=%d)" % (batch, (9.8 if slow else 2.1) + rnd.uniform(-0.4, 0.4), 1000000 + batch * 5000)))
        t += timedelta(seconds=(10.5 if slow else 2.8) * 18)
    L.append(log("2026-12-10T06:02:11Z", "billing/invoice-backfill-29421180-%s/backfill" % podsuffix("bf"), "info", "window closed: %d invoices updated this run; %d remaining; resuming tomorrow 01:00" % (batch * 5000, 41000000 - batch * 5000)))
    t = dt("2026-12-10T08:18:00Z")
    while t < now:
        sev = (t - dt("2026-12-10T08:18:00Z")).total_seconds() / 4920
        if rnd.random() < 0.3 + 0.6 * sev:
            pn = "billing-api-8f9e7d6c5-%s" % podsuffix("bapi%d" % rnd.randint(0, 5))
            L.append(log(iso(t), "billing/%s/app" % pn, "error", "GET /v1/invoices/%d failed: com.mysql.cj.jdbc.exceptions.MySQLTimeoutException: Statement cancelled due to timeout or client request" % rnd.randint(1, 9000000), logger="c.e.billing.api.InvoiceController"))
        if rnd.random() < 0.25:
            L.append(log(iso(t), "aws/rds/billing-db/slowquery", "warning", "# Query_time: %.2f  Lock_time: 0.000  Rows_sent: 1  Rows_examined: 1\nSELECT * FROM invoices WHERE id = %d;" % (2 + 6 * sev + rnd.uniform(0, 1), rnd.randint(1, 9000000))))
        t += timedelta(seconds=rnd.randint(10, 30))
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "rds-gp2-burst-depleted",
        "root_cause_category": "dependency-throttling",
        "expected_mechanism": "storage-burst-credits-exhausted: gp2 BurstBalance drained by a new backfill CronJob, storage throttled to the 600 IOPS baseline",
        "root_cause_keywords": ["gp2", "BurstBalance", "burst credits", "baseline IOPS", "600 IOPS", "200 GiB", "invoice-backfill", "DiskQueueDepth"],
        "affected_resources": ["rds billing-db", "cronjob/invoice-backfill", "deployment/billing-api"],
        "must_cite_evidence": [
            "BurstBalance fell from about 87% to 0 between 01:00 and 02:00 during the first invoice-backfill run and only refilled to about 5% before the morning ramp",
            "billing-db is gp2 200 GiB, so the baseline is 600 IOPS; total IOPS is pinned at about 600 since then",
            "DiskQueueDepth and read/write latency rise with the morning load while CPU stays near 30%",
            "Performance Insights load is IO waits, not CPU"],
        "red_herrings": [
            "billing-api 2.31.0 deploy at 08:12, minutes before the latency rise",
            "slow query log entries for primary-key lookups (a consequence of IO waits)",
            "automated backup 03:11-03:38",
            "DatabaseConnections climbing (a consequence)"],
        "remediation_keywords": ["migrate to gp3", "provisioned IOPS", "increase allocated storage", "throttle the backfill", "alarm on BurstBalance"],
    })


if __name__ == "__main__":
    rotation()
    burst_balance()
