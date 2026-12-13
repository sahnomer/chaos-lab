"""heldout2-external-traffic-failing: nlb-healthcheck-nodeport-blocked, cert-renewal-dns01-denied."""
import json
import random
from datetime import timedelta
from common import *
from k8s_common import *

CAT, SCN = "kubernetes", "heldout2-external-traffic-failing"


def nlb_local():
    d = fixture_dir(CAT, SCN, "nlb-healthcheck-nodeport-blocked")
    region = "us-west-2"
    now = dt("2026-12-10T14:00:00Z")
    change = dt("2026-12-10T13:02:18Z")
    items = []
    nodes = []
    for i in range(9):
        n = "ip-10-90-%d-%d.us-west-2.compute.internal" % (32 + (i % 3) * 32, 10 + i)
        nodes.append(n)
        items.append(node(n, "us-west-2" + "abc"[i % 3], "c6i.xlarge", "2026-12-0%dT09:00:00Z" % (1 + i % 6), labels={"eks.amazonaws.com/nodegroup": "edge"},
                          internal_ip="10.90.%d.%d" % (32 + (i % 3) * 32, 10 + i), unschedulable=(i == 7),
                          taints=[{"key": "node.kubernetes.io/unschedulable", "effect": "NoSchedule", "timeAdded": "2026-12-10T11:30:00Z"}] if i == 7 else None))
    svc = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "gateway", "namespace": "edge", "uid": uid("gwsvc"), "creationTimestamp": "2025-03-04T10:00:00Z",
           "annotations": {"service.beta.kubernetes.io/aws-load-balancer-type": "external", "service.beta.kubernetes.io/aws-load-balancer-nlb-target-type": "instance",
                           "service.beta.kubernetes.io/aws-load-balancer-scheme": "internet-facing", "service.beta.kubernetes.io/aws-load-balancer-manage-backend-security-group-rules": "false",
                           "service.beta.kubernetes.io/aws-load-balancer-security-groups": "sg-0d4c3b2a1f0e9d8c7"},
           "finalizers": ["service.k8s.aws/resources"], "labels": {"app.kubernetes.io/name": "gateway"}},
           "spec": {"type": "LoadBalancer", "externalTrafficPolicy": "Local", "healthCheckNodePort": 32118, "internalTrafficPolicy": "Cluster", "clusterIP": "172.20.91.4", "loadBalancerClass": "service.k8s.aws/nlb",
                    "selector": {"app.kubernetes.io/name": "gateway"}, "ports": [{"name": "https", "port": 443, "protocol": "TCP", "targetPort": 8443, "nodePort": 31443}], "sessionAffinity": "None"},
           "status": {"loadBalancer": {"ingress": [{"hostname": "k8s-edge-gateway-4f1c2a9b7e-0a1b2c3d4e5f6789.elb.us-west-2.amazonaws.com"}]}}}
    items.append(svc)
    lab = {"app.kubernetes.io/name": "gateway"}
    spec = {"containers": [{"name": "envoy", "image": "docker.io/envoyproxy/envoy:v1.32.2", "ports": [{"containerPort": 8443, "name": "https"}],
                            "readinessProbe": {"httpGet": {"path": "/ready", "port": 9901}, "periodSeconds": 5}, "resources": {"requests": {"cpu": "1", "memory": "1Gi"}, "limits": {"memory": "1Gi"}}}],
            "affinity": {"podAntiAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 100, "podAffinityTerm": {"labelSelector": {"matchLabels": lab}, "topologyKey": "kubernetes.io/hostname"}}]}}}
    items.append(deployment("edge", "gateway", spec, lab, 23, 3, "2025-03-04T10:00:00Z", {
        "observedGeneration": 23, "replicas": 3, "updatedReplicas": 3, "readyReplicas": 3, "availableReplicas": 3,
        "conditions": [{"type": "Available", "status": "True", "reason": "MinimumReplicasAvailable", "message": "Deployment has minimum availability.", "lastUpdateTime": "2026-12-10T12:41:30Z", "lastTransitionTime": "2026-12-10T12:41:30Z"},
                       {"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable", "message": "ReplicaSet \"gateway-7f9d8c6b5\" has successfully progressed.", "lastUpdateTime": "2026-12-10T12:43:02Z", "lastTransitionTime": "2026-12-10T12:40:11Z"}]},
        strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}))
    items.append(replicaset("edge", "gateway", "7f9d8c6b5", 23, spec, lab, "2026-12-10T12:40:11Z", 3, 3, change_cause="envoy v1.32.1 -> v1.32.2"))
    eps = []
    img = "docker.io/envoyproxy/envoy:v1.32.2"
    for i, nn in enumerate([nodes[0], nodes[4], nodes[8]]):
        pn = "gateway-7f9d8c6b5-%s" % podsuffix("gw%d" % i)
        st = iso(dt("2026-12-10T12:40:12Z") + timedelta(seconds=45 * i))
        ip = "10.90.%d.%d" % (32 + ([0, 4, 8][i] % 3) * 32, 150 + i)
        eps.append((pn, ip, nn))
        items.append(pod("edge", pn, "gateway-7f9d8c6b5", dict(lab, **{"pod-template-hash": "7f9d8c6b5"}), spec, nn, st, "Running",
                         [dict(running_status("envoy", img, "docker.io/envoyproxy/envoy@sha256:" + hexid("envoy1322", 64), add(st, seconds=4)), name="envoy")], ip, "10.90.%d.%d" % (32 + ([0, 4, 8][i] % 3) * 32, 10 + [0, 4, 8][i]),
                         conditions=ready_conditions(add(st, seconds=12))))
        items.append(event("edge", "Pod", pn, "Unhealthy", "Readiness probe failed: Get \"http://%s:9901/ready\": dial tcp %s:9901: connect: connection refused" % (ip, ip), add(st, seconds=5), add(st, seconds=10), 2, host=nn))
    items.append({"apiVersion": "discovery.k8s.io/v1", "kind": "EndpointSlice", "metadata": {"name": "gateway-q2w8z", "namespace": "edge", "labels": {"kubernetes.io/service-name": "gateway", "endpointslice.kubernetes.io/managed-by": "endpointslice-controller.k8s.io"}},
                  "addressType": "IPv4", "ports": [{"name": "https", "port": 8443, "protocol": "TCP"}],
                  "endpoints": [{"addresses": [ip], "conditions": {"ready": True, "serving": True, "terminating": False}, "nodeName": nn, "zone": "us-west-2" + "abc"[[0, 4, 8][k] % 3], "targetRef": {"kind": "Pod", "namespace": "edge", "name": pn}} for k, (pn, ip, nn) in enumerate(eps)]})
    tg_arn = "arn:aws:elasticloadbalancing:%s:%s:targetgroup/k8s-edge-gateway-5e2a7c1d9b/0f1e2d3c4b5a6978" % (region, ACCOUNT)
    items.append({"apiVersion": "elbv2.k8s.aws/v1beta1", "kind": "TargetGroupBinding", "metadata": {"name": "k8s-edge-gateway-5e2a7c1d9b", "namespace": "edge", "uid": uid("tgb")},
                  "spec": {"serviceRef": {"name": "gateway", "port": 443}, "targetGroupARN": tg_arn, "targetType": "instance", "ipAddressType": "ipv4", "networking": {}},
                  "status": {"observedGeneration": 1}})
    items.append(event("edge", "Service", "gateway", "SuccessfullyReconciled", "Successfully reconciled", "2026-12-10T12:40:20Z", etype="Normal", source="service"))
    items.append(event("default", "Node", nodes[7], "NodeNotSchedulable", "Node %s status is now: NodeNotSchedulable" % nodes[7], "2026-12-10T11:30:00Z", etype="Normal", host=nodes[7]))
    write_json(d, "k8s.json", {"items": items})

    node_sg = "sg-0b1a2c3d4e5f60718"
    inst = ["i-0%s" % hexid("edge%d" % i, 16) for i in range(9)]
    aws = {
        "elbv2:DescribeLoadBalancers": {"LoadBalancers": [{"LoadBalancerArn": "arn:aws:elasticloadbalancing:%s:%s:loadbalancer/net/k8s-edge-gateway-4f1c2a9b7e/0a1b2c3d4e5f6789" % (region, ACCOUNT),
                                        "DNSName": "k8s-edge-gateway-4f1c2a9b7e-0a1b2c3d4e5f6789.elb.us-west-2.amazonaws.com", "LoadBalancerName": "k8s-edge-gateway-4f1c2a9b7e", "Scheme": "internet-facing",
                                        "VpcId": "vpc-0123456789abcdef0", "State": {"Code": "active"}, "Type": "network", "IpAddressType": "ipv4", "SecurityGroups": ["sg-0d4c3b2a1f0e9d8c7"],
                                        "AvailabilityZones": [{"ZoneName": "us-west-2" + z, "SubnetId": "subnet-0pub%s1234567890" % z} for z in "abc"]}]},
        "elbv2:DescribeTargetGroups": {"TargetGroups": [{"TargetGroupArn": tg_arn, "TargetGroupName": "k8s-edge-gateway-5e2a7c1d9b", "Protocol": "TCP", "Port": 31443, "VpcId": "vpc-0123456789abcdef0",
                                       "HealthCheckProtocol": "HTTP", "HealthCheckPort": "32118", "HealthCheckEnabled": True, "HealthCheckIntervalSeconds": 10, "HealthCheckTimeoutSeconds": 6,
                                       "HealthyThresholdCount": 2, "UnhealthyThresholdCount": 2, "HealthCheckPath": "/healthz", "Matcher": {"HttpCode": "200-399"},
                                       "LoadBalancerArns": ["arn:aws:elasticloadbalancing:%s:%s:loadbalancer/net/k8s-edge-gateway-4f1c2a9b7e/0a1b2c3d4e5f6789" % (region, ACCOUNT)], "TargetType": "instance", "IpAddressType": "ipv4"}]},
        "elbv2:DescribeTargetHealth": {"TargetHealthDescriptions": [{"Target": {"Id": inst[i], "Port": 31443}, "HealthCheckPort": "32118",
                                       "TargetHealth": {"State": "unhealthy", "Reason": "Target.FailedHealthChecks", "Description": "Health checks failed"}} for i in range(9)]},
        "elbv2:DescribeTargetGroupAttributes": {"Attributes": [{"Key": "preserve_client_ip.enabled", "Value": "true"}, {"Key": "deregistration_delay.timeout_seconds", "Value": "300"},
                                                {"Key": "target_health_state.unhealthy.connection_termination.enabled", "Value": "true"}, {"Key": "load_balancing.cross_zone.enabled", "Value": "false"}]},
        "ec2:DescribeSecurityGroups": {"SecurityGroups": [
            {"GroupId": node_sg, "GroupName": "eks-edge-usw2-node", "Description": "EKS edge node group", "VpcId": "vpc-0123456789abcdef0", "OwnerId": ACCOUNT,
             "IpPermissions": [
                 {"IpProtocol": "tcp", "FromPort": 31443, "ToPort": 31443, "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "gateway NodePort (NLB, client IP preserved)"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []},
                 {"IpProtocol": "-1", "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": node_sg, "UserId": ACCOUNT, "Description": "node to node"}]},
                 {"IpProtocol": "tcp", "FromPort": 10250, "ToPort": 10250, "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": "sg-0c0c0c0c0c0c0c0c0", "UserId": ACCOUNT, "Description": "control plane"}]},
                 {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": [{"GroupId": "sg-0c0c0c0c0c0c0c0c0", "UserId": ACCOUNT, "Description": "control plane"}]}],
             "IpPermissionsEgress": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}], "Ipv6Ranges": [], "PrefixListIds": [], "UserIdGroupPairs": []}],
             "Tags": [{"Key": "Name", "Value": "eks-edge-usw2-node"}, {"Key": "managed-by", "Value": "terraform"}]}]},
    }
    write_json(d, "aws.json", aws)
    tf = assumed_role("terraform-network-apply", "atlantis-4411", created="2026-12-10T12:55:00Z")
    ua = "APN/1.0 HashiCorp/1.0 Terraform/1.9.8 terraform-provider-aws/5.80.0"
    ct = [ct_record(iso(change), "ec2.amazonaws.com", "RevokeSecurityGroupIngress", region, tf, {"groupId": node_sg, "ipPermissions": {"items": [{"ipProtocol": "tcp", "fromPort": 30000, "toPort": 32767, "ipRanges": {"items": [{"cidrIp": "0.0.0.0/0"}]}}]}}, {"_return": True}, user_agent=ua),
          ct_record(add(iso(change), seconds=1), "ec2.amazonaws.com", "AuthorizeSecurityGroupIngress", region, tf, {"groupId": node_sg, "ipPermissions": {"items": [{"ipProtocol": "tcp", "fromPort": 31443, "toPort": 31443, "ipRanges": {"items": [{"cidrIp": "0.0.0.0/0", "description": "gateway NodePort (NLB, client IP preserved)"}]}}]}}, {"_return": True}, user_agent=ua),
          ct_record("2026-12-10T12:40:20Z", "elasticloadbalancing.amazonaws.com", "RegisterTargets", region, assumed_role("aws-load-balancer-controller", "1765370420000000000"), {"targetGroupArn": tg_arn, "targets": [{"id": inst[i], "port": 31443} for i in range(9)]}, None, user_agent="elbv2.k8s.aws/v2.10.1 aws-sdk-go-v2/1.32.6"),
          ct_record("2026-12-10T11:29:58Z", "ssm.amazonaws.com", "SendCommand", region, assumed_role("ops-patching", "patch-run-7781"), {"documentName": "AWS-RunPatchBaseline", "instanceIds": [inst[7]]}, {"command": {"commandId": hexid("cmd", 8) + "-1111-2222-3333-" + hexid("cmd2", 12)}})]
    write_jsonl(d, "cloudtrail.jsonl", ct)
    L = [log("2026-12-10T12:55:40Z", "ci/atlantis/network", "info", "atlantis apply -p edge-usw2 (SEC-2210 restrict world-open NodePort range to the published gateway port): ~ aws_security_group.edge_node: - ingress tcp 30000-32767 0.0.0.0/0, + ingress tcp 31443 0.0.0.0/0"),
         log("2026-12-10T12:40:10Z", "argocd/application-controller", "info", "app=edge-gateway sync: envoy v1.32.1 -> v1.32.2"),
         log("2026-12-10T12:10:31Z", "edge/gateway-6c8b9d7f4-%s/envoy" % podsuffix("gwold"), "warning", "[2026-12-10T12:10:31.004Z] \"GET /api/catalog/items HTTP/2\" 503 UF 0 91 2003 - \"203.0.113.77\" \"Mozilla/5.0\" upstream_reset_before_response_started{connection_failure}"),
         log("2026-12-10T11:30:00Z", "ops/patching", "info", "cordoned %s for kernel patch (AWS-RunPatchBaseline)" % nodes[7])]
    rnd = random.Random(5)
    t = dt("2026-12-10T12:00:00Z")
    while t <= now:
        ok = rnd.random() > (0.66 if t >= change + timedelta(seconds=20) else 0.0)
        if ok:
            L.append(log(iso(t), "synthetics/canary/edge-gateway-https", "info", "GET https://api.example.com/healthz 200 in %dms" % rnd.randint(38, 95)))
        else:
            L.append(log(iso(t), "synthetics/canary/edge-gateway-https", "error", "GET https://api.example.com/healthz failed: connect ETIMEDOUT 34.%d.%d.%d:443 after 10000ms" % (rnd.choice([210, 211, 212]), rnd.randint(1, 250), rnd.randint(1, 250))))
        t += timedelta(minutes=1)
    write_jsonl(d, "logs.jsonl", L)
    ms = []
    hh, uh, flows, ok_pct, envoy_rps = [], [], [], [], []
    t = dt("2026-12-10T12:00:00Z")
    while t <= now:
        after = t >= change + timedelta(seconds=20)
        hh.append((unix(t), 0 if after else 3))
        uh.append((unix(t), 9 if after else 6))
        f = 5200 + rnd.uniform(-300, 300)
        flows.append((unix(t), int(f * (1.25 if after else 1))))
        ok_pct.append((unix(t), round(34 + rnd.uniform(-6, 6), 1) if after else 100.0))
        envoy_rps.append((unix(t), round((1450 if not after else 520) + rnd.uniform(-60, 60), 1)))
        t += timedelta(minutes=1)
    tg_dim = {"TargetGroup": "targetgroup/k8s-edge-gateway-5e2a7c1d9b/0f1e2d3c4b5a6978", "LoadBalancer": "net/k8s-edge-gateway-4f1c2a9b7e/0a1b2c3d4e5f6789"}
    ms += [series("AWS/NetworkELB HealthyHostCount", tg_dim, hh), series("AWS/NetworkELB UnHealthyHostCount", tg_dim, uh),
           series("AWS/NetworkELB NewFlowCount", {"LoadBalancer": tg_dim["LoadBalancer"]}, flows),
           series("CloudWatchSynthetics SuccessPercent", {"CanaryName": "edge-gateway-https"}, ok_pct),
           series("envoy_http_downstream_rq_total:rate1m", {"namespace": "edge", "envoy_http_conn_manager_prefix": "ingress_https"}, envoy_rps)]
    write_json(d, "metrics.json", {"series": ms})
    write_json(d, "alert.json", {"Type": "Notification", "MessageId": uid("nlb-alert"), "TopicArn": "arn:aws:sns:%s:%s:edge-oncall" % (region, ACCOUNT),
                                 "Subject": "ALARM: \"edge-gateway-https-canary\" in US West (Oregon)",
                                 "Message": json.dumps({"AlarmName": "edge-gateway-https-canary", "AlarmDescription": "Synthetics canary success below 90% for public API", "AWSAccountId": ACCOUNT,
                                                        "NewStateValue": "ALARM", "NewStateReason": "Threshold Crossed: 3 out of the last 3 datapoints [33.3 (10/12/26 13:05:00), 36.7 (10/12/26 13:04:00), 30.0 (10/12/26 13:03:00)] were less than the threshold (90.0) (minimum 3 datapoints for OK -> ALARM transition).",
                                                        "StateChangeTime": "2026-12-10T13:06:04.217+0000", "Region": "US West (Oregon)", "OldStateValue": "OK",
                                                        "Trigger": {"MetricName": "SuccessPercent", "Namespace": "CloudWatchSynthetics", "StatisticType": "Statistic", "Statistic": "AVERAGE", "Unit": None,
                                                                    "Dimensions": [{"value": "edge-gateway-https", "name": "CanaryName"}], "Period": 60, "EvaluationPeriods": 3, "ComparisonOperator": "LessThanThreshold", "Threshold": 90.0}}),
                                 "Timestamp": "2026-12-10T13:06:04.301Z", "SignatureVersion": "1"})
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "nlb-healthcheck-nodeport-blocked",
        "root_cause_category": "lb-health-check-port-blocked",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "networkpolicy-deny",
        "root_cause_keywords": ["externalTrafficPolicy: Local", "healthCheckNodePort", "32118", "security group", "NLB", "fail open", "all targets unhealthy"],
        "affected_resources": ["service/gateway", "sg-0b1a2c3d4e5f60718", "targetgroup/k8s-edge-gateway-5e2a7c1d9b"],
        "must_cite_evidence": [
            "RevokeSecurityGroupIngress 30000-32767 and AuthorizeSecurityGroupIngress only 31443 on the node security group at 13:02",
            "target group health check port is 32118 (the healthCheckNodePort) and all 9 targets are unhealthy",
            "HealthyHostCount drops from 3 to 0 at 13:02",
            "with every target unhealthy the NLB fails open and sends flows to all 9 nodes, but only 3 nodes run a gateway pod (externalTrafficPolicy Local)",
            "canary success falls to about one third"],
        "red_herrings": [
            "envoy v1.32.1 -> v1.32.2 rollout at 12:40 (finished 20 minutes before the drop)",
            "node ip-10-90-96-17 cordoned for kernel patching",
            "upstream 503 UF for /api/catalog at 12:10",
            "6 unhealthy targets before the change (normal with externalTrafficPolicy Local)"],
        "remediation_keywords": ["allow the healthCheckNodePort", "32118", "VPC CIDR", "manage-backend-security-group-rules", "IP target type"],
    })


def cert_dns01():
    d = fixture_dir(CAT, SCN, "cert-renewal-dns01-denied")
    now = dt("2026-12-10T07:10:00Z")
    expiry = "2026-12-10T06:12:00Z"
    zone_pub, zone_int = "Z04517231ABCDEFGHIJK", "Z0890123LMNOPQRSTUV"
    role_arn = "arn:aws:iam::%s:role/cert-manager-route53" % ACCOUNT
    items = []
    items.append({"apiVersion": "cert-manager.io/v1", "kind": "ClusterIssuer", "metadata": {"name": "letsencrypt-prod", "uid": uid("ci-le")},
                  "spec": {"acme": {"server": "https://acme-v02.api.letsencrypt.org/directory", "email": "platform@example.com", "privateKeySecretRef": {"name": "letsencrypt-prod-account"},
                                    "solvers": [{"selector": {"dnsZones": ["example.com"]}, "dns01": {"route53": {"region": "us-east-1"}}},
                                                {"selector": {"dnsNames": ["api.example.com"]}, "http01": {"ingress": {"ingressClassName": "nginx"}}}]}},
                  "status": {"acme": {"uri": "https://acme-v02.api.letsencrypt.org/acme/acct/1234567890", "lastRegisteredEmail": "platform@example.com"},
                             "conditions": [{"type": "Ready", "status": "True", "reason": "ACMEAccountRegistered", "message": "The ACME account was registered with the ACME server", "lastTransitionTime": "2024-02-01T10:00:00Z", "observedGeneration": 2}]}})
    items.append({"apiVersion": "cert-manager.io/v1", "kind": "Certificate", "metadata": {"name": "shop-example-com", "namespace": "shop", "uid": uid("cert-shop"), "generation": 1,
                  "ownerReferences": [{"apiVersion": "networking.k8s.io/v1", "kind": "Ingress", "name": "shop-web", "uid": uid("ing-shop"), "controller": True, "blockOwnerDeletion": True}]},
                  "spec": {"secretName": "shop-example-com-tls", "dnsNames": ["shop.example.com", "www.shop.example.com"], "issuerRef": {"group": "cert-manager.io", "kind": "ClusterIssuer", "name": "letsencrypt-prod"}, "usages": ["digital signature", "key encipherment"]},
                  "status": {"notBefore": "2026-09-11T06:12:01Z", "notAfter": expiry, "renewalTime": "2026-11-10T06:12:00Z", "revision": 9, "failedIssuanceAttempts": 6, "lastFailureTime": "2026-12-09T14:12:44Z",
                             "conditions": [{"type": "Ready", "status": "False", "reason": "Expired", "message": "Certificate expired on Thu, 10 Dec 2026 06:12:00 UTC", "lastTransitionTime": expiry, "observedGeneration": 1},
                                            {"type": "Issuing", "status": "False", "reason": "Failed", "message": "The certificate request has failed to complete and will be retried: Failed to wait for order resource \"shop-example-com-1-3021928841\" to become ready: order is in \"expired\" state", "lastTransitionTime": "2026-12-09T14:12:44Z", "observedGeneration": 1}]}})
    items.append({"apiVersion": "cert-manager.io/v1", "kind": "Certificate", "metadata": {"name": "api-example-com", "namespace": "api", "uid": uid("cert-api"), "generation": 1},
                  "spec": {"secretName": "api-example-com-tls", "dnsNames": ["api.example.com"], "issuerRef": {"group": "cert-manager.io", "kind": "ClusterIssuer", "name": "letsencrypt-prod"}},
                  "status": {"notBefore": "2026-11-25T09:40:12Z", "notAfter": "2027-02-23T09:40:11Z", "renewalTime": "2027-01-24T09:40:11Z", "revision": 12,
                             "conditions": [{"type": "Ready", "status": "True", "reason": "Ready", "message": "Certificate is up to date and has not expired", "lastTransitionTime": "2026-11-25T09:40:20Z", "observedGeneration": 1}]}})
    err = ("Error presenting challenge: failed to change Route 53 record set: operation error Route 53: ChangeResourceRecordSets, https response error StatusCode: 403, RequestID: %s, "
           "api error AccessDenied: User: arn:aws:sts::%s:assumed-role/cert-manager-route53/1765346821731112233 is not authorized to perform: route53:ChangeResourceRecordSets "
           "on resource: arn:aws:route53:::hostedzone/%s because no identity-based policy allows the route53:ChangeResourceRecordSets action") % (uid("r53req"), ACCOUNT, zone_pub)
    items.append({"apiVersion": "acme.cert-manager.io/v1", "kind": "Order", "metadata": {"name": "shop-example-com-1-3021928847", "namespace": "shop", "uid": uid("ord")},
                  "spec": {"issuerRef": {"group": "cert-manager.io", "kind": "ClusterIssuer", "name": "letsencrypt-prod"}, "dnsNames": ["shop.example.com", "www.shop.example.com"], "request": "LS0tLS1CRUdJTi...(truncated)"},
                  "status": {"state": "pending", "url": "https://acme-v02.api.letsencrypt.org/acme/order/1234567890/331122334455",
                             "authorizations": [{"identifier": "shop.example.com", "initialState": "pending", "url": "https://acme-v02.api.letsencrypt.org/acme/authz-v3/440011223344", "wildcard": False,
                                                 "challenges": [{"type": "dns-01", "token": "(redacted)", "url": "https://acme-v02.api.letsencrypt.org/acme/chall-v3/440011223344/AbCdEf"}]}]}})
    items.append({"apiVersion": "acme.cert-manager.io/v1", "kind": "Challenge", "metadata": {"name": "shop-example-com-1-3021928847-1517239864", "namespace": "shop", "uid": uid("chal"), "creationTimestamp": "2026-12-10T06:41:02Z"},
                  "spec": {"type": "DNS-01", "dnsName": "shop.example.com", "key": "(redacted)", "url": "https://acme-v02.api.letsencrypt.org/acme/chall-v3/440011223344/AbCdEf",
                           "issuerRef": {"group": "cert-manager.io", "kind": "ClusterIssuer", "name": "letsencrypt-prod"}, "solver": {"selector": {"dnsZones": ["example.com"]}, "dns01": {"route53": {"region": "us-east-1"}}}},
                  "status": {"presented": False, "processing": True, "state": "pending", "reason": err}})
    items.append({"apiVersion": "networking.k8s.io/v1", "kind": "Ingress", "metadata": {"name": "shop-web", "namespace": "shop", "uid": uid("ing-shop"),
                  "annotations": {"cert-manager.io/cluster-issuer": "letsencrypt-prod", "nginx.ingress.kubernetes.io/force-ssl-redirect": "true"}},
                  "spec": {"ingressClassName": "nginx", "tls": [{"hosts": ["shop.example.com", "www.shop.example.com"], "secretName": "shop-example-com-tls"}],
                           "rules": [{"host": "shop.example.com", "http": {"paths": [{"path": "/", "pathType": "Prefix", "backend": {"service": {"name": "shop-web", "port": {"number": 80}}}}]}}]},
                  "status": {"loadBalancer": {"ingress": [{"hostname": "k8s-ingressn-ingressn-1a2b3c4d5e-6f7a8b9c0d1e2f34.elb.eu-west-1.amazonaws.com"}]}}})
    items.append({"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "cert-manager", "namespace": "cert-manager", "uid": uid("sa-cm"), "annotations": {"eks.amazonaws.com/role-arn": role_arn}}})
    items.append(event("shop", "Certificate", "shop-example-com", "Failed", "The certificate request has failed to complete and will be retried: Failed to wait for order resource \"shop-example-com-1-3021928841\" to become ready", "2026-11-10T07:12:40Z", "2026-12-09T14:12:44Z", 6, source="cert-manager-certificates-issuing", api_version="cert-manager.io/v1"))
    items.append(event("shop", "Challenge", "shop-example-com-1-3021928847-1517239864", "PresentError", err, "2026-12-10T06:41:03Z", "2026-12-10T07:09:31Z", 14, source="cert-manager-challenges", api_version="acme.cert-manager.io/v1"))
    items.append(event("shop", "Certificate", "shop-example-com", "Issuing", "Renewing certificate as renewal was scheduled at 2026-11-10 06:12:00 +0000 UTC", "2026-11-10T06:12:00Z", etype="Normal", source="cert-manager-certificates-trigger", api_version="cert-manager.io/v1"))
    items.append(event("ingress-nginx", "Pod", "ingress-nginx-controller-5d8f7c9b6-%s" % podsuffix("ingx"), "RELOAD", "NGINX reload triggered due to a change in configuration", "2026-12-09T22:04:18Z", etype="Normal", source="nginx-ingress-controller"))
    cm_lab = {"app.kubernetes.io/name": "cert-manager", "app.kubernetes.io/component": "controller"}
    cimg = "quay.io/jetstack/cert-manager-controller:v1.16.2"
    items.append(pod("cert-manager", "cert-manager-6f9b8d7c5-%s" % podsuffix("cm"), "cert-manager-6f9b8d7c5", cm_lab, {"serviceAccountName": "cert-manager", "containers": [{"name": "cert-manager-controller", "image": cimg}]},
                     "ip-10-10-33-21.eu-west-1.compute.internal", "2026-12-09T22:01:00Z", "Running", [dict(running_status("cert-manager-controller", cimg, "quay.io/jetstack/cert-manager-controller@sha256:" + hexid("cm", 64), "2026-12-09T22:01:09Z"), name="cert-manager-controller")],
                     "10.10.33.88", "10.10.33.21", conditions=ready_conditions("2026-12-09T22:01:15Z")))
    write_json(d, "k8s.json", {"items": items})
    policy = {"Version": "2012-10-17", "Statement": [
        {"Sid": "GetChange", "Effect": "Allow", "Action": "route53:GetChange", "Resource": "arn:aws:route53:::change/*"},
        {"Sid": "ChangeRecords", "Effect": "Allow", "Action": ["route53:ChangeResourceRecordSets", "route53:ListResourceRecordSets"], "Resource": ["arn:aws:route53:::hostedzone/%s" % zone_int]},
        {"Sid": "ListZones", "Effect": "Allow", "Action": "route53:ListHostedZonesByName", "Resource": "*"}]}
    old_policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "route53:GetChange", "Resource": "arn:aws:route53:::change/*"},
        {"Effect": "Allow", "Action": ["route53:ChangeResourceRecordSets", "route53:ListResourceRecordSets"], "Resource": "arn:aws:route53:::hostedzone/*"},
        {"Effect": "Allow", "Action": "route53:ListHostedZonesByName", "Resource": "*"}]}
    aws = {"iam:GetRolePolicy": {"RoleName": "cert-manager-route53", "PolicyName": "route53-dns01", "PolicyDocument": json.dumps(policy)},
           "iam:GetRole": {"Role": {"RoleName": "cert-manager-route53", "Arn": role_arn, "CreateDate": "2024-02-01T09:55:00Z", "RoleLastUsed": {"LastUsedDate": "2026-12-10T07:09:30Z", "Region": "us-east-1"},
                                    "Tags": [{"Key": "terraform-module", "Value": "platform/irsa-dns@v3.0.1"}],
                                    "AssumeRolePolicyDocument": json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": "arn:aws:iam::%s:oidc-provider/oidc.eks.eu-west-1.amazonaws.com/id/1A2B3C4D5E6F7A8B9C0D1E2F3A4B5C6D" % ACCOUNT},
                                                                                                                   "Action": "sts:AssumeRoleWithWebIdentity", "Condition": {"StringEquals": {"oidc.eks.eu-west-1.amazonaws.com/id/1A2B3C4D5E6F7A8B9C0D1E2F3A4B5C6D:sub": "system:serviceaccount:cert-manager:cert-manager", "oidc.eks.eu-west-1.amazonaws.com/id/1A2B3C4D5E6F7A8B9C0D1E2F3A4B5C6D:aud": "sts.amazonaws.com"}}}]})}},
           "route53:ListHostedZonesByName": {"HostedZones": [{"Id": "/hostedzone/%s" % zone_pub, "Name": "example.com.", "CallerReference": "terraform-20220301", "Config": {"PrivateZone": False}, "ResourceRecordSetCount": 412},
                                                             {"Id": "/hostedzone/%s" % zone_int, "Name": "internal.example.com.", "CallerReference": "terraform-20230904", "Config": {"PrivateZone": True}, "ResourceRecordSetCount": 96}],
                                             "DNSName": "example.com.", "IsTruncated": False, "MaxItems": "100"}}
    write_json(d, "aws.json", aws)
    tf = assumed_role("terraform-platform-apply", "gitlab-ci-80112", created="2026-11-03T16:00:00Z")
    web = {"type": "AssumedRole", "principalId": "AROACERTMGREXAMPLE:1765346821731112233", "arn": "arn:aws:sts::%s:assumed-role/cert-manager-route53/1765346821731112233" % ACCOUNT, "accountId": ACCOUNT,
           "sessionContext": {"sessionIssuer": {"type": "Role", "principalId": "AROACERTMGREXAMPLE", "arn": role_arn, "accountId": ACCOUNT, "userName": "cert-manager-route53"},
                              "webIdFederationData": {"federatedProvider": "arn:aws:iam::%s:oidc-provider/oidc.eks.eu-west-1.amazonaws.com/id/1A2B3C4D5E6F7A8B9C0D1E2F3A4B5C6D" % ACCOUNT, "attributes": {}},
                              "attributes": {"creationDate": "2026-12-10T06:41:00Z", "mfaAuthenticated": "false"}}}
    ct = [ct_record("2026-11-03T16:14:22Z", "iam.amazonaws.com", "PutRolePolicy", "us-east-1", tf, {"roleName": "cert-manager-route53", "policyName": "route53-dns01", "policyDocument": json.dumps(policy)}, None,
                    user_agent="APN/1.0 HashiCorp/1.0 Terraform/1.9.7 terraform-provider-aws/5.74.0")]
    attempts = ["2026-11-10T06:12:05Z", "2026-11-10T07:12:30Z", "2026-11-10T09:12:35Z", "2026-11-10T13:12:38Z", "2026-11-10T21:12:40Z", "2026-11-11T13:12:41Z", "2026-11-12T21:12:41Z", "2026-11-14T05:12:42Z",
                "2026-11-15T13:12:42Z", "2026-11-16T21:12:43Z", "2026-11-18T05:12:43Z", "2026-11-25T09:40:01Z", "2026-11-28T13:12:43Z", "2026-12-04T05:12:44Z", "2026-12-09T14:12:44Z", "2026-12-10T06:41:03Z", "2026-12-10T07:09:31Z"]
    for a in attempts:
        if a.startswith("2026-11-25"):
            continue
        ct.append(ct_record(a, "route53.amazonaws.com", "ChangeResourceRecordSets", "us-east-1", web,
                            {"hostedZoneId": zone_pub, "changeBatch": {"changes": [{"action": "UPSERT", "resourceRecordSet": {"name": "_acme-challenge.shop.example.com", "type": "TXT", "tTL": 10, "resourceRecords": [{"value": "\"(redacted)\""}]}}]}},
                            None, error_code="AccessDenied", error_message="User: arn:aws:sts::%s:assumed-role/cert-manager-route53/1765346821731112233 is not authorized to perform: route53:ChangeResourceRecordSets on resource: arn:aws:route53:::hostedzone/%s because no identity-based policy allows the route53:ChangeResourceRecordSets action" % (ACCOUNT, zone_pub),
                            user_agent="cert-manager-challenges/v1.16.2 (linux/amd64) cert-manager/f3e4a1b9 aws-sdk-go-v2/1.32.2", source_ip="52.18.10.44"))
    ct.append(ct_record("2026-08-12T06:12:10Z", "route53.amazonaws.com", "ChangeResourceRecordSets", "us-east-1", web,
                        {"hostedZoneId": zone_pub, "changeBatch": {"changes": [{"action": "UPSERT", "resourceRecordSet": {"name": "_acme-challenge.shop.example.com", "type": "TXT", "tTL": 10}}]}},
                        {"changeInfo": {"id": "/change/C0123456789ABCDEFGHIJ", "status": "PENDING", "submittedAt": "Aug 12, 2026 6:12:10 AM"}}, user_agent="cert-manager-challenges/v1.15.3 aws-sdk-go-v2/1.30.3", source_ip="52.18.10.44"))
    write_jsonl(d, "cloudtrail.jsonl", ct)
    L = [log("2026-11-03T16:13:50Z", "ci/gitlab/platform-iam", "info", "terraform apply: module.irsa_cert_manager upgraded platform/irsa-dns v2.4.0 -> v3.0.1 (zones now passed via var.managed_zone_ids = [data.aws_route53_zone.internal.zone_id])"),
         log("2026-12-09T22:00:31Z", "ci/argocd/ingress-nginx", "info", "helm upgrade ingress-nginx 4.11.3 -> 4.12.0 (controller v1.12.0)"),
         log("2026-12-09T22:01:00Z", "ops/eks-upgrade", "info", "managed node group system-v5 rolling update: cert-manager rescheduled"),
         log("2026-11-25T09:40:12Z", "cert-manager/cert-manager-6f9b8d7c5-old/cert-manager-controller", "info", "\"certificate issued\" logger=\"cert-manager.controller\" resource_namespace=\"api\" resource_name=\"api-example-com-1\" (http-01)")]
    for a in attempts[-3:]:
        L.append(log(a, "cert-manager/cert-manager-6f9b8d7c5-%s/cert-manager-controller" % podsuffix("cm"), "error", "\"error presenting challenge\" err=\"%s\" logger=\"cert-manager.controller\" resource_name=\"shop-example-com-1-3021928847-1517239864\" resource_namespace=\"shop\" dnsName=\"shop.example.com\" type=\"DNS-01\"" % err.replace("Error presenting challenge: ", "")))
    rnd = random.Random(9)
    t = dt("2026-12-10T05:50:00Z")
    while t <= now:
        if t < dt(expiry):
            L.append(log(iso(t), "synthetics/canary/shop-https", "info", "GET https://shop.example.com/ 200 in %dms (cert notAfter 2026-12-10T06:12:00Z, 0 days left)" % rnd.randint(80, 160)))
        else:
            L.append(log(iso(t), "synthetics/canary/shop-https", "error", "GET https://shop.example.com/ failed: tls: failed to verify certificate: x509: certificate has expired or is not yet valid: current time %s is after 2026-12-10T06:12:00Z" % iso(t)))
        t += timedelta(minutes=5)
    for day in ("2026-11-30", "2026-12-03", "2026-12-06", "2026-12-09"):
        L.append(log("%sT08:00:00Z" % day, "alertmanager", "warning", "alert CertManagerCertExpirySoon shop/shop-example-com expires in < 10d routed to receiver 'null' (team label missing)"))
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "cert-renewal-dns01-denied",
        "root_cause_category": "certificate-renewal-failed",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "none in kdoctor; expired-tls-certificate in the sre-agent catalog",
        "root_cause_keywords": ["cert-manager", "DNS-01", "Route 53", "ChangeResourceRecordSets", "AccessDenied", "IAM policy", "hosted zone", "renewal"],
        "affected_resources": ["certificate/shop-example-com", "ingress/shop-web", "iam role cert-manager-route53"],
        "must_cite_evidence": [
            "Certificate shop-example-com expired at 2026-12-10T06:12:00Z; renewal was scheduled at 2026-11-10",
            "Challenge error: not authorized to perform route53:ChangeResourceRecordSets on hostedzone/Z04517231ABCDEFGHIJK",
            "PutRolePolicy on 2026-11-03 scoped ChangeResourceRecordSets to the internal.example.com zone only",
            "the last successful DNS-01 change for shop.example.com was in August with the old policy",
            "expiry-soon alerts were routed to the null receiver"],
        "red_herrings": [
            "ingress-nginx upgrade 4.11.3 -> 4.12.0 the evening before the expiry",
            "cert-manager pod rescheduled during the node group update",
            "api-example-com renewed fine on 2026-11-25 (HTTP-01 solver, no Route 53 involved)",
            "force-ssl-redirect annotation on the Ingress (matters only for HTTP-01)"] ,
        "remediation_keywords": ["restore route53:ChangeResourceRecordSets on the example.com zone", "fix var.managed_zone_ids", "cmctl renew", "route expiry alerts", "alert on failed challenges"],
    })


if __name__ == "__main__":
    nlb_local()
    cert_dns01()
