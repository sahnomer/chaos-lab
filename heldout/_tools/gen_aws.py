"""aws/heldout-dependency-5xx: ALB 5xx alarm; app logs show failed calls to a dependency.

Variants:
  nat-gateway-port-exhaustion -- Black Friday traffic + a tax client that opens a new TCP connection per request exceed the
                                 NAT gateway's 55,000 simultaneous connections to one destination (ErrorPortAllocation)
  regional-dynamodb-dns-event -- faithful to the 2025-10-20 us-east-1 event: dynamodb.us-east-1.amazonaws.com stops resolving;
                                 the app's nightly deploy and a CoreDNS restart minutes earlier are bait
"""
import json
from common import *

CAT, SCN = "aws", "heldout-dependency-5xx"


def noise(rng, v, pct=0.05):
    return v * (1 + rng.uniform(-pct, pct))


def sns_alarm(rng, region, region_name, alarm, desc, lb, reason, change_time, datapoints):
    trigger = {"Period": 60, "EvaluationPeriods": 3, "DatapointsToAlarm": 3, "ComparisonOperator": "GreaterThanThreshold", "Threshold": 5.0, "TreatMissingData": "missing",
               "EvaluateLowSampleCountPercentile": "", "Metrics": [
                   {"Expression": "100*(m1+m2)/m3", "Id": "e1", "Label": "5xx rate %", "ReturnData": True},
                   {"Id": "m1", "MetricStat": {"Metric": {"Dimensions": [{"value": lb, "name": "LoadBalancer"}], "MetricName": "HTTPCode_Target_5XX_Count", "Namespace": "AWS/ApplicationELB"}, "Period": 60, "Stat": "Sum"}, "ReturnData": False},
                   {"Id": "m2", "MetricStat": {"Metric": {"Dimensions": [{"value": lb, "name": "LoadBalancer"}], "MetricName": "HTTPCode_ELB_5XX_Count", "Namespace": "AWS/ApplicationELB"}, "Period": 60, "Stat": "Sum"}, "ReturnData": False},
                   {"Id": "m3", "MetricStat": {"Metric": {"Dimensions": [{"value": lb, "name": "LoadBalancer"}], "MetricName": "RequestCount", "Namespace": "AWS/ApplicationELB"}, "Period": 60, "Stat": "Sum"}, "ReturnData": False}]}
    msg = {"AlarmName": alarm, "AlarmDescription": desc, "AWSAccountId": ACCOUNT, "AlarmConfigurationUpdatedTimestamp": "2025-06-14T08:21:37.512+0000",
           "NewStateValue": "ALARM", "NewStateReason": "Threshold Crossed: 3 out of the last 3 datapoints [%s] were greater than the threshold (5.0) (minimum 3 datapoints for OK -> ALARM transition)." % datapoints,
           "StateChangeTime": change_time.replace("Z", ".000+0000"), "Region": region_name, "AlarmArn": "arn:aws:cloudwatch:%s:%s:alarm:%s" % (region, ACCOUNT, alarm),
           "OldStateValue": "OK", "OKActions": ["arn:aws:sns:%s:%s:oncall-alerts" % (region, ACCOUNT)], "AlarmActions": ["arn:aws:sns:%s:%s:oncall-alerts" % (region, ACCOUNT)],
           "InsufficientDataActions": [], "Trigger": trigger}
    return {"Type": "Notification", "MessageId": rng.uid(), "TopicArn": "arn:aws:sns:%s:%s:oncall-alerts" % (region, ACCOUNT),
            "Subject": "ALARM: \"%s\" in %s" % (alarm, region_name), "Message": json.dumps(msg, separators=(",", ":")),
            "Timestamp": plus(change_time, seconds=1).replace("Z", ".%03dZ" % rng.randint(0, 999)), "SignatureVersion": "1", "Signature": "EXAMPLE" + rng.hexs(80),
            "SigningCertURL": "https://sns.%s.amazonaws.com/SimpleNotificationService-%s.pem" % (region, rng.hexs(32)),
            "UnsubscribeURL": "https://sns.%s.amazonaws.com/?Action=Unsubscribe&SubscriptionArn=arn:aws:sns:%s:%s:oncall-alerts:%s" % (region, region, ACCOUNT, rng.uid())}


def ct(rng, t, source, name, region, identity, params, response=None, read_only=False, ua="aws-cli/2.22.10", src_ip="203.0.113.21", resources=None, error=None):
    r = {"eventVersion": "1.10", "userIdentity": identity, "eventTime": t, "eventSource": source, "eventName": name, "awsRegion": region, "sourceIPAddress": src_ip,
         "userAgent": ua, "requestParameters": params, "responseElements": response, "requestID": rng.uid(), "eventID": rng.uid(), "readOnly": read_only,
         "eventType": "AwsApiCall", "managementEvent": True, "recipientAccountId": ACCOUNT, "eventCategory": "Management"}
    if resources:
        r["resources"] = resources
    if error:
        r["errorCode"], r["errorMessage"] = error
    return r


def human(user, role="AWSReservedSSO_PlatformEngineer_0a1b2c3d4e5f6789"):
    return {"type": "AssumedRole", "principalId": "AROAEXAMPLEID4:%s@example.com" % user, "arn": "arn:aws:sts::%s:assumed-role/%s/%s@example.com" % (ACCOUNT, role, user),
            "accountId": ACCOUNT, "accessKeyId": "ASIACJO8V5AK7EXAMPLE",
            "sessionContext": {"sessionIssuer": {"type": "Role", "principalId": "AROAEXAMPLEID4", "arn": "arn:aws:iam::%s:role/aws-reserved/sso.amazonaws.com/eu-west-1/%s" % (ACCOUNT, role),
                                                 "accountId": ACCOUNT, "userName": role}, "attributes": {"creationDate": "2026-11-27T16:00:00Z", "mfaAuthenticated": "false"}}}


def svc_role(name, session):
    return {"type": "AssumedRole", "principalId": "AROAEXAMPLEID5:%s" % session, "arn": "arn:aws:sts::%s:assumed-role/%s/%s" % (ACCOUNT, name, session), "accountId": ACCOUNT,
            "accessKeyId": "ASIACJO8V5AK7EXAMPLE", "sessionContext": {"sessionIssuer": {"type": "Role", "principalId": "AROAEXAMPLEID5", "arn": "arn:aws:iam::%s:role/%s" % (ACCOUNT, name), "accountId": ACCOUNT, "userName": name},
                                                                         "attributes": {"creationDate": "2026-11-27T16:00:00Z", "mfaAuthenticated": "false"}}}


def small_k8s(rng, ns, app, image_old, image_new, rev, roll_time, note, replicas, region_nodes, extra=None):
    items = []
    dep_uid = rng.uid()
    for n, z in region_nodes:
        items.append(node(n, z, "m6i.2xlarge", "2026-01-10T00:00:00Z", rng=rng, cpu="8", alloc_cpu="7910m", mem_ki="32329364Ki", alloc_mem="31312532Ki", pods="58"))
    items.append({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta(app, ns, {"app": app}, {"deployment.kubernetes.io/revision": str(rev), "kubernetes.io/change-cause": note}, "2024-01-01T00:00:00Z", dep_uid),
                  "spec": {"replicas": replicas, "selector": {"matchLabels": {"app": app}}, "template": {"metadata": {"labels": {"app": app}}, "spec": {"containers": [{"name": app, "image": image_new}]}}},
                  "status": {"replicas": replicas, "readyReplicas": replicas, "availableReplicas": replicas, "updatedReplicas": replicas}})
    for r, img, created, reps in [(rev - 1, image_old, "2025-01-01T00:00:00Z", 0), (rev, image_new, roll_time, replicas)]:
        h = rng.hexs(10)
        items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet", "metadata": meta("%s-%s" % (app, h), ns, {"app": app, "pod-template-hash": h}, {"deployment.kubernetes.io/revision": str(r)}, created, rng.uid(), ("apps/v1", "Deployment", app, dep_uid)),
                      "spec": {"replicas": reps, "selector": {"matchLabels": {"app": app, "pod-template-hash": h}}, "template": {"metadata": {"labels": {"app": app, "pod-template-hash": h}}, "spec": {"containers": [{"name": app, "image": img}]}}},
                      "status": {"replicas": reps, "readyReplicas": reps, "availableReplicas": reps}})
        if reps:
            for i in range(reps):
                n = region_nodes[i % len(region_nodes)][0]
                items.append(pod("%s-%s-%s" % (app, h, rng.suffix()), ns, {"app": app, "pod-template-hash": h}, ("apps/v1", "ReplicaSet", "%s-%s" % (app, h), rng.uid()), n, rng.ip(),
                                 n.split(".")[0].replace("ip-", "").replace("-", "."), plus(roll_time, seconds=10 + 7 * i), [{"name": app, "image": img}],
                                 [cstatus(app, img, img.split(":")[0] + "@sha256:" + rng.hexs(64), running_since=plus(roll_time, seconds=25 + 7 * i))], rng=rng))
    if extra:
        items += extra
    return items


# ----------------------------------------------------------------------------- variant 1
def nat_ports():
    rng = Rng(701)
    d = fixture_dir(CAT, SCN, "nat-gateway-port-exhaustion")
    region, lb = "eu-west-1", "app/shop-prod-alb/50dc6c495c0c9188"
    t0, t1, onset = "2026-11-27T17:20:00Z", "2026-11-27T18:30:00Z", unix("2026-11-27T18:02:00Z")
    ECR = ACCOUNT + ".dkr.ecr.eu-west-1.amazonaws.com"
    nodes_ = [("ip-10-0-17-33.eu-west-1.compute.internal", "eu-west-1a"), ("ip-10-0-49-120.eu-west-1.compute.internal", "eu-west-1b"), ("ip-10-0-90-14.eu-west-1.compute.internal", "eu-west-1c")]
    items = small_k8s(rng, "pricing", "pricing-api", ECR + "/pricing-api:8.12.0", ECR + "/pricing-api:8.12.0", 54, "2026-11-27T17:35:20Z",
                      "argocd: enable free_shipping_banner flag (values-prod.yaml)", 12, nodes_,
                      extra=[event(rng, "pricing", "HorizontalPodAutoscaler", "pricing-api", "SuccessfulRescale", "New size: 12; reason: cpu resource utilization (percentage of request) above target",
                                   "2026-11-27T17:55:42Z", component="horizontal-pod-autoscaler", api_version="autoscaling/v2"),
                             {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("pricing-api-config", "pricing", {"app": "pricing-api"}, created="2024-01-01T00:00:00Z", uid=rng.uid(),
                                                                                     extra={"managedFields": [{"manager": "argocd-controller", "operation": "Apply", "apiVersion": "v1", "time": "2026-11-27T17:35:12Z", "fieldsType": "FieldsV1"}]}),
                              "data": {"TAX_PROVIDER_URL": "https://api.tax-provider.example.com/v3", "TAX_HTTP_TIMEOUT_MS": "2000", "TAX_HTTP_KEEPALIVE": "false",
                                       "FEATURE_FREE_SHIPPING_BANNER": "true", "DB_POOL_MAX": "20"}}])
    write_json(os.path.join(d, "k8s.json"), {"items": items})
    write_json(os.path.join(d, "alert.json"), sns_alarm(rng, region, "EU (Ireland)", "pricing-api-alb-5xx-rate",
                                                        "5xx (target + ELB) above 5% of requests on shop-prod-alb for 3 consecutive minutes. Runbook: https://wiki.example.com/runbooks/shop-alb-5xx", lb,
                                                        "", "2026-11-27T18:07:31Z", "9.8 (27/11/26 18:06:00), 8.1 (27/11/26 18:05:00), 7.4 (27/11/26 18:04:00)"))
    ts = steps(t0, t1, 60)
    S = []
    traffic = lambda t: 1.0 + 1.6 * min(1.0, max(0.0, (t - unix("2026-11-27T17:30:00Z")) / 1800))
    S.append(series("RequestCount", {"namespace": "AWS/ApplicationELB", "stat": "Sum", "LoadBalancer": lb}, [(t, round(noise(rng, 21000 * traffic(t)))) for t in ts]))
    S.append(series("HTTPCode_Target_5XX_Count", {"namespace": "AWS/ApplicationELB", "stat": "Sum", "LoadBalancer": lb},
                    [(t, round(noise(rng, 8) if t < onset else noise(rng, 21000 * traffic(t) * rng.uniform(0.05, 0.11)))) for t in ts]))
    S.append(series("HTTPCode_ELB_5XX_Count", {"namespace": "AWS/ApplicationELB", "stat": "Sum", "LoadBalancer": lb}, [(t, rng.randint(0, 3)) for t in ts]))
    S.append(series("UnHealthyHostCount", {"namespace": "AWS/ApplicationELB", "stat": "Maximum", "LoadBalancer": lb, "TargetGroup": "targetgroup/k8s-pricing-pricinga-3e9a1c7b5d/1f2e3d4c5b6a7980"}, [(t, 0) for t in ts]))
    S.append(series("TargetResponseTime", {"namespace": "AWS/ApplicationELB", "stat": "p99", "LoadBalancer": lb}, [(t, noise(rng, 0.31) if t < onset else noise(rng, 2.05, 0.03)) for t in ts]))
    nat = "nat-0e1d2c3b4a5968778"
    S.append(series("ActiveConnectionCount", {"namespace": "AWS/NATGateway", "stat": "Maximum", "NatGatewayId": nat},
                    [(t, round(min(55050, noise(rng, 23000 * traffic(t) ** 1.25, 0.03)))) for t in ts]))
    S.append(series("ConnectionAttemptCount", {"namespace": "AWS/NATGateway", "stat": "Sum", "NatGatewayId": nat}, [(t, round(noise(rng, 410000 * traffic(t)))) for t in ts]))
    S.append(series("ConnectionEstablishedCount", {"namespace": "AWS/NATGateway", "stat": "Sum", "NatGatewayId": nat},
                    [(t, round(noise(rng, 410000 * traffic(t)) * (1 if t < onset else rng.uniform(0.88, 0.93)))) for t in ts]))
    S.append(series("ErrorPortAllocation", {"namespace": "AWS/NATGateway", "stat": "Sum", "NatGatewayId": nat}, [(t, 0 if t < onset else round(noise(rng, 38000, 0.25))) for t in ts]))
    S.append(series("PacketsDropCount", {"namespace": "AWS/NATGateway", "stat": "Sum", "NatGatewayId": nat}, [(t, rng.randint(0, 40) if t < onset else rng.randint(900, 2400)) for t in ts]))
    S.append(series("IdleTimeoutCount", {"namespace": "AWS/NATGateway", "stat": "Sum", "NatGatewayId": nat}, [(t, rng.randint(80, 300)) for t in ts]))
    S.append(series("BytesOutToDestination", {"namespace": "AWS/NATGateway", "stat": "Sum", "NatGatewayId": nat}, [(t, round(noise(rng, 2.1e9 * traffic(t)))) for t in ts]))
    S.append(series("CPUUtilization", {"namespace": "AWS/RDS", "stat": "Average", "DBInstanceIdentifier": "pricing-db"}, [(t, noise(rng, 38 * traffic(t))) for t in ts]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    L = []
    pods = [it["metadata"]["name"] for it in items if it["kind"] == "Pod"]
    t = unix(t0)
    while t < unix(t1):
        pn = rng.choice(pods)
        src = "pricing/%s/pricing-api" % pn
        fail = t >= onset and rng.random() < 0.12
        if fail:
            if rng.random() < 0.75:
                err = "Post \"https://api.tax-provider.example.com/v3/quotes\": dial tcp 198.51.100.24:443: i/o timeout"
            else:
                err = "Post \"https://api.tax-provider.example.com/v3/quotes\": context deadline exceeded (Client.Timeout exceeded while awaiting headers)"
            L.append(log(iso(t), src, "error", "tax quote failed", error=err, cart_id="c_" + rng.hexs(10), attempt=1))
            L.append(log(iso(t), src, "info", "request completed", method="POST", route="/v2/price", status=502, duration_ms=round(rng.uniform(2001, 2090), 1)))
        else:
            L.append(log(iso(t), src, "info", "request completed", method="POST", route="/v2/price", status=200, duration_ms=round(rng.uniform(40, 260 if t < onset else 600), 1)))
        if rng.random() < 0.02:
            L.append(log(iso(t), src, "warn", "slow db query", query="select_promotions_for_cart", duration_ms=rng.randint(300, 900)))
        t += rng.randint(1, 4)
    L.append(log("2026-11-27T17:35:31Z", "pricing/%s/pricing-api" % pods[0], "info", "feature flags reloaded", free_shipping_banner=True, config_source="configmap/pricing-api-config"))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    trail = [
        ct(rng, "2026-11-27T17:34:58Z", "ssm.amazonaws.com", "PutParameter", region, human("dana.k"), {"name": "/pricing/prod/flags/free_shipping_banner", "type": "String", "overwrite": True},
           {"version": 4, "tier": "Standard"}),
        ct(rng, "2026-11-27T17:50:12Z", "ec2.amazonaws.com", "AuthorizeSecurityGroupIngress", region, human("sam.r"),
           {"groupId": "sg-0b1a2c3d4e5f60718", "ipPermissions": {"items": [{"ipProtocol": "tcp", "fromPort": 22, "toPort": 22, "ipRanges": {"items": [{"cidrIp": "198.51.100.200/32", "description": "sam home (temp)"}]}}]}},
           {"requestId": rng.uid(), "_return": True, "securityGroupRuleSet": {"items": [{"groupOwnerId": ACCOUNT, "groupId": "sg-0b1a2c3d4e5f60718", "securityGroupRuleId": "sgr-0a1b2c3d4e5f60718", "isEgress": False,
                                                                                        "ipProtocol": "tcp", "fromPort": 22, "toPort": 22, "cidrIpv4": "198.51.100.200/32"}]}}),
        ct(rng, "2026-11-27T17:55:44Z", "autoscaling.amazonaws.com", "SetDesiredCapacity", region, svc_role("KarpenterControllerRole-prod-eu", "karpenter"),
           {"autoScalingGroupName": "eks-ng-system-0a1b2c3d", "desiredCapacity": 3, "honorCooldown": False}, None, ua="aws-sdk-go-v2/1.32.8"),
        ct(rng, "2026-11-27T18:12:40Z", "ec2.amazonaws.com", "DescribeNatGateways", region, human("sam.r"), {"natGatewayIdSet": {"items": [{"natGatewayId": nat}]}}, None, read_only=True),
    ]
    write_jsonl(os.path.join(d, "cloudtrail.jsonl"), trail)
    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": region, "captured_at": "2026-11-27T18:20:00.000Z"},
        "ec2:DescribeNatGateways": {"NatGateways": [{"CreateTime": "2025-03-02T09:50:00.000Z", "NatGatewayId": nat, "State": "available", "SubnetId": "subnet-0f9e8d7c6b5a4f301",
                                                     "VpcId": "vpc-0a1b2c3d4e5f60789", "ConnectivityType": "public",
                                                     "NatGatewayAddresses": [{"AllocationId": "eipalloc-0a9b8c7d6e5f40312", "NetworkInterfaceId": "eni-0d1c2b3a4f5e60718", "PrivateIp": "10.0.0.91", "PublicIp": "198.51.100.37",
                                                                              "AssociationId": "eipassoc-0c1d2e3f4a5b60789", "IsPrimary": True, "Status": "succeeded"}],
                                                     "Tags": [{"Key": "Name", "Value": "prod-eu-nat-single"}]}]},
        "elbv2:DescribeTargetHealth": {"TargetHealthDescriptions": [{"Target": {"Id": "10.0.%d.%d" % (rng.randint(16, 95), rng.randint(2, 250)), "Port": 8080, "AvailabilityZone": "eu-west-1" + "abc"[i % 3]},
                                                                      "HealthCheckPort": "8080", "TargetHealth": {"State": "healthy"}} for i in range(12)]},
        "ec2:DescribeSecurityGroups": {"SecurityGroups": [{"GroupId": "sg-0b1a2c3d4e5f60718", "GroupName": "bastion", "Description": "SSM bastion", "VpcId": "vpc-0a1b2c3d4e5f60789", "OwnerId": ACCOUNT,
                                                           "IpPermissions": [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "198.51.100.200/32", "Description": "sam home (temp)"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []}],
                                                           "IpPermissionsEgress": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []}]}]},
    })
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "nat-gateway-port-exhaustion",
        "root_cause_category": "nat-gateway-port-exhaustion",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["NAT gateway", "ErrorPortAllocation", "55,000", "connections", "keep-alive", "tax-provider", "198.51.100.24"],
        "affected_resources": ["nat-0e1d2c3b4a5968778", "deployment/pricing-api"],
        "must_cite_evidence": [
            "ErrorPortAllocation > 0 on nat-0e1d2c3b4a5968778 from 18:02",
            "ActiveConnectionCount plateaus at ~55,000",
            "dial tcp 198.51.100.24:443: i/o timeout to api.tax-provider.example.com",
            "TAX_HTTP_KEEPALIVE=false (a new connection per request)",
            "all ALB targets healthy; 5xx are target 502s, not ELB errors"],
        "red_herrings": [
            "pricing-api revision 54 at 17:35 (feature flag free_shipping_banner only, same image 8.12.0)",
            "AuthorizeSecurityGroupIngress tcp 22 on bastion sg-0b1a2c3d4e5f60718 at 17:50",
            "RDS pricing-db CPU rising with traffic",
            "HPA scale-up to 12 replicas"],
        "remediation_keywords": ["enable keep-alive", "connection pooling", "secondary IP addresses on NAT gateway", "additional NAT gateway", "ErrorPortAllocation alarm"],
    })


# ----------------------------------------------------------------------------- variant 2
def ddb_dns():
    rng = Rng(702)
    d = fixture_dir(CAT, SCN, "regional-dynamodb-dns-event")
    region, lb = "us-east-1", "app/web-prod-alb/7f3a9c1e5b2d4a60"
    t0, t1, onset = "2025-10-20T06:15:00Z", "2025-10-20T07:30:00Z", unix("2025-10-20T06:48:30Z")
    ECR = ACCOUNT + ".dkr.ecr.us-east-1.amazonaws.com"
    nodes_ = [("ip-10-1-17-40.ec2.internal", "us-east-1a"), ("ip-10-1-49-12.ec2.internal", "us-east-1b"), ("ip-10-1-90-77.ec2.internal", "us-east-1c")]
    cd_old = "coredns-5b8f6d7c9d-" + rng.suffix()
    cd_new = "coredns-5b8f6d7c9d-" + rng.suffix()
    cd_extra = [event(rng, "kube-system", "Pod", cd_old, "Killing", "Stopping container coredns", "2025-10-20T06:40:02Z", host=nodes_[0][0], field_path="spec.containers{coredns}"),
                event(rng, "kube-system", "Pod", cd_new, "Scheduled", "Successfully assigned kube-system/%s to %s" % (cd_new, nodes_[2][0]), "2025-10-20T06:40:03Z", component="default-scheduler"),
                event(rng, "", "Node", "ip-10-1-33-5.ec2.internal", "DisruptionTerminating", "Disrupting Node: Drifted", "2025-10-20T06:39:50Z", component="karpenter")]
    items = small_k8s(rng, "web", "session-api", ECR + "/session-api:4.8.1", ECR + "/session-api:4.8.2", 88, "2025-10-20T06:31:05Z",
                      "nightly: session-api 4.8.2 (bump aws-sdk minor, log format tweaks)", 6, nodes_, extra=cd_extra)
    write_json(os.path.join(d, "k8s.json"), {"items": items})
    write_json(os.path.join(d, "alert.json"), sns_alarm(rng, region, "US East (N. Virginia)", "session-api-alb-5xx-rate",
                                                        "5xx (target + ELB) above 5% of requests on web-prod-alb for 3 consecutive minutes. Runbook: https://wiki.example.com/runbooks/web-alb-5xx", lb,
                                                        "", "2025-10-20T06:52:31Z", "61.2 (20/10/25 06:51:00), 58.7 (20/10/25 06:50:00), 44.9 (20/10/25 06:49:00)"))
    ts = steps(t0, t1, 60)
    S = []
    S.append(series("RequestCount", {"namespace": "AWS/ApplicationELB", "stat": "Sum", "LoadBalancer": lb}, [(t, round(noise(rng, 6400))) for t in ts]))
    S.append(series("HTTPCode_Target_5XX_Count", {"namespace": "AWS/ApplicationELB", "stat": "Sum", "LoadBalancer": lb}, [(t, rng.randint(0, 4) if t < onset else round(noise(rng, 3800, 0.08))) for t in ts]))
    S.append(series("HTTPCode_ELB_5XX_Count", {"namespace": "AWS/ApplicationELB", "stat": "Sum", "LoadBalancer": lb}, [(t, rng.randint(0, 2)) for t in ts]))
    S.append(series("UnHealthyHostCount", {"namespace": "AWS/ApplicationELB", "stat": "Maximum", "LoadBalancer": lb, "TargetGroup": "targetgroup/k8s-web-sessiona-5c7d9e1f3a/0a1b2c3d4e5f6071"}, [(t, 0) for t in ts]))
    for metric, base in [("ConsumedReadCapacityUnits", 5200), ("ConsumedWriteCapacityUnits", 1300)]:
        S.append(series(metric, {"namespace": "AWS/DynamoDB", "stat": "Sum", "TableName": "sessions"}, [(t, round(noise(rng, base * 60)) if t < onset else round(noise(rng, 40, 0.5))) for t in ts]))
    S.append(series("ReadThrottleEvents", {"namespace": "AWS/DynamoDB", "stat": "Sum", "TableName": "sessions"}, [(t, 0) for t in ts]))
    S.append(series("SystemErrors", {"namespace": "AWS/DynamoDB", "stat": "Sum", "TableName": "sessions", "Operation": "GetItem"}, [(t, 0) for t in ts if t < onset]))
    S.append(series("SuccessfulRequestLatency", {"namespace": "AWS/DynamoDB", "stat": "Average", "TableName": "sessions", "Operation": "GetItem"}, [(t, noise(rng, 3.1)) for t in ts if t < onset]))
    S.append(series("coredns_dns_responses_total:rate1m", {"namespace": "kube-system", "rcode": "SERVFAIL"}, [(t, noise(rng, 0.3, 0.5) if t < onset else noise(rng, 2.1, 0.4)) for t in ts]))
    S.append(series("coredns_dns_responses_total:rate1m", {"namespace": "kube-system", "rcode": "NOERROR"}, [(t, noise(rng, 1900)) for t in ts]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    L = []
    pods = [it["metadata"]["name"] for it in items if it["kind"] == "Pod"]
    t = unix(t0)
    while t < unix(t1):
        pn = rng.choice(pods)
        src = "web/%s/session-api" % pn
        r = rng.random()
        if t >= onset and r < 0.6:
            code = "ENOTFOUND" if rng.random() < 0.85 else "EAI_AGAIN"
            L.append(log(iso(t, ms=True), src, "error", "session lookup failed", err={"name": "Error", "message": "getaddrinfo %s dynamodb.us-east-1.amazonaws.com" % code, "errno": -3008 if code == "ENOTFOUND" else -3001,
                                                                                         "code": code, "syscall": "getaddrinfo", "hostname": "dynamodb.us-east-1.amazonaws.com", "$metadata": {"attempts": 3, "totalRetryDelay": 412}},
                         table="sessions", op="GetItem"))
            L.append(log(iso(t, ms=True), src, "info", "request completed", method="GET", path="/api/session", status=500, duration_ms=rng.randint(420, 900)))
        elif r < 0.9:
            L.append(log(iso(t, ms=True), src, "info", "request completed", method="GET", path="/api/session", status=200, duration_ms=rng.randint(4, 30) if t < onset else rng.randint(3, 15)))
        elif r < 0.95:
            L.append(log(iso(t, ms=True), src, "info", "avatar uploaded", bucket="example-user-avatars", key="u/%s.webp" % rng.hexs(12), duration_ms=rng.randint(30, 140)))
        else:
            L.append(log(iso(t, ms=True), src, "info", "audit event published", queue="https://sqs.us-east-1.amazonaws.com/%s/session-audit" % ACCOUNT, message_id=rng.uid()))
        t += rng.randint(1, 5)
    L.append(log("2025-10-20T06:31:40Z", "web/%s/session-api" % pods[0], "info", "session-api starting", version="4.8.2", node="v22.20.0", aws_sdk="3.908.0"))
    L.append(log("2025-10-20T06:40:09Z", "kube-system/%s/coredns" % cd_new, "info", "[INFO] plugin/reload: Running configuration SHA512 = %s" % rng.hexs(128)))
    for i in range(5):
        L.append(log(plus("2025-10-20T06:40:05Z", seconds=i), "kube-system/%s/coredns" % cd_new, "error",
                     "[ERROR] plugin/errors: 2 sts.us-east-1.amazonaws.com. A: read udp 10.1.90.12:%d->10.1.0.2:53: i/o timeout" % rng.randint(32768, 60999)))
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    trail = [
        ct(rng, "2025-10-20T06:20:14Z", "dynamodb.amazonaws.com", "UpdateTable", region,
           {"type": "AssumedRole", "principalId": "AROAEXAMPLEID6:AutoScaling-DynamoDB", "arn": "arn:aws:sts::%s:assumed-role/AWSServiceRoleForApplicationAutoScaling_DynamoDBTable/AutoScaling-DynamoDB" % ACCOUNT,
            "accountId": ACCOUNT, "invokedBy": "application-autoscaling.amazonaws.com"},
           {"tableName": "sessions", "provisionedThroughput": {"readCapacityUnits": 4400, "writeCapacityUnits": 1600}}, {"tableDescription": {"tableName": "sessions", "tableStatus": "UPDATING"}},
           ua="application-autoscaling.amazonaws.com", src_ip="application-autoscaling.amazonaws.com"),
        ct(rng, "2025-10-20T06:30:51Z", "ecr.amazonaws.com", "PutImage", region, svc_role("github-actions-deploy", "GitHubActions-98765"),
           {"registryId": ACCOUNT, "repositoryName": "session-api", "imageTag": "4.8.2"}, {"image": {"registryId": ACCOUNT, "repositoryName": "session-api", "imageId": {"imageTag": "4.8.2", "imageDigest": "sha256:" + rng.hexs(64)}}}),
        ct(rng, "2025-10-20T06:39:48Z", "ec2.amazonaws.com", "TerminateInstances", region, svc_role("KarpenterControllerRole-prod-use1", "karpenter"),
           {"instancesSet": {"items": [{"instanceId": "i-0%s" % rng.hexs(16)}]}}, {"instancesSet": {"items": [{"currentState": {"code": 32, "name": "shutting-down"}}]}}, ua="aws-sdk-go-v2/1.36.3"),
    ]
    write_jsonl(os.path.join(d, "cloudtrail.jsonl"), trail)
    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": region, "captured_at": "2025-10-20T07:28:00.000Z"},
        "health:DescribeEvents": {"events": [
            {"arn": "arn:aws:health:us-east-1::event/DYNAMODB/AWS_DYNAMODB_OPERATIONAL_ISSUE/AWS_DYNAMODB_OPERATIONAL_ISSUE_8D2F0_51C6A3E9B7F", "service": "DYNAMODB",
             "eventTypeCode": "AWS_DYNAMODB_OPERATIONAL_ISSUE", "eventTypeCategory": "issue", "region": "us-east-1", "startTime": "2025-10-20T06:49:00.000Z",
             "lastUpdatedTime": "2025-10-20T07:26:00.000Z", "statusCode": "open", "eventScopeCode": "PUBLIC"},
            {"arn": "arn:aws:health:us-east-1::event/EC2/AWS_EC2_OPERATIONAL_ISSUE/AWS_EC2_OPERATIONAL_ISSUE_1A9C3_77E2D0F4B1A", "service": "EC2",
             "eventTypeCode": "AWS_EC2_OPERATIONAL_ISSUE", "eventTypeCategory": "issue", "region": "us-east-1", "startTime": "2025-10-20T07:14:00.000Z",
             "lastUpdatedTime": "2025-10-20T07:26:00.000Z", "statusCode": "open", "eventScopeCode": "PUBLIC"}]},
        "health:DescribeEventDetails": {"successfulSet": [{"event": {"arn": "arn:aws:health:us-east-1::event/DYNAMODB/AWS_DYNAMODB_OPERATIONAL_ISSUE/AWS_DYNAMODB_OPERATIONAL_ISSUE_8D2F0_51C6A3E9B7F",
                                                                     "service": "DYNAMODB", "eventTypeCode": "AWS_DYNAMODB_OPERATIONAL_ISSUE", "region": "us-east-1", "statusCode": "open"},
                                                           "eventDescription": {"latestDescription": "We are investigating increased error rates and latencies for Amazon DynamoDB in the US-EAST-1 Region. Other AWS services that depend on DynamoDB may also be affected."}}],
                                        "failedSet": []},
        "dynamodb:DescribeTable": {"Table": {"TableName": "sessions", "TableStatus": "ACTIVE", "TableArn": "arn:aws:dynamodb:us-east-1:%s:table/sessions" % ACCOUNT, "ItemCount": 48211930,
                                             "ProvisionedThroughput": {"ReadCapacityUnits": 4400, "WriteCapacityUnits": 1600, "NumberOfDecreasesToday": 0, "LastIncreaseDateTime": "2025-10-20T06:20:14.000Z"},
                                             "KeySchema": [{"AttributeName": "sid", "KeyType": "HASH"}], "AttributeDefinitions": [{"AttributeName": "sid", "AttributeType": "S"}],
                                             "TableSizeBytes": 30148221004, "DeletionProtectionEnabled": True}},
        "elbv2:DescribeTargetHealth": {"TargetHealthDescriptions": [{"Target": {"Id": "10.1.%d.%d" % (rng.randint(16, 95), rng.randint(2, 250)), "Port": 3000}, "HealthCheckPort": "3000", "TargetHealth": {"State": "healthy"}} for _ in range(6)]},
    })
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "regional-dynamodb-dns-event",
        "root_cause_category": "aws-regional-service-event",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["DynamoDB", "us-east-1", "DNS", "ENOTFOUND", "AWS Health", "regional", "endpoint"],
        "affected_resources": ["dynamodb:sessions", "deployment/session-api"],
        "must_cite_evidence": [
            "getaddrinfo ENOTFOUND dynamodb.us-east-1.amazonaws.com",
            "AWS Health AWS_DYNAMODB_OPERATIONAL_ISSUE open in us-east-1 since 06:49",
            "S3 and SQS calls from the same pods keep succeeding (cluster DNS works)",
            "ConsumedReadCapacityUnits drop to ~0 with no throttling: requests never reach the table"],
        "red_herrings": [
            "session-api 4.8.2 nightly deploy (revision 88) at 06:31",
            "CoreDNS pod replaced during a Karpenter drift at 06:40 (with 5 transient upstream timeouts)",
            "DynamoDB UpdateTable by Application Auto Scaling at 06:20"],
        "remediation_keywords": ["AWS Health", "wait for AWS recovery", "fail over region", "global tables", "degrade gracefully", "do not roll back"],
    })


if __name__ == "__main__":
    nat_ports()
    ddb_dns()
