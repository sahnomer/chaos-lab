"""kubernetes/heldout-scaleout-stuck: HPA scales out during a traffic event, new replicas never start.

Variants:
  subnet-ip-exhaustion       -- Karpenter put new nodes in a /24 subnet with 0 free IPs; aws-cni cannot assign pod IPs
                                (pods sit in ContainerCreating with FailedCreatePodSandBox, not Pending/unschedulable)
  dockerhub-pull-rate-limit  -- fresh nodes pull the envoy sidecar anonymously from Docker Hub through one NAT EIP and get 429
"""
from common import *

CAT, SCN = "kubernetes", "heldout-scaleout-stuck"
ECR = ACCOUNT + ".dkr.ecr.eu-west-1.amazonaws.com"
NS, APP = "web", "storefront"


def noise(rng, v, pct=0.06):
    return v * (1 + rng.uniform(-pct, pct))


def base_cluster(rng, items, new_zones, variant):
    old = [("ip-10-0-17-33.eu-west-1.compute.internal", "eu-west-1a"), ("ip-10-0-49-120.eu-west-1.compute.internal", "eu-west-1b"),
           ("ip-10-0-90-14.eu-west-1.compute.internal", "eu-west-1c"), ("ip-10-0-21-208.eu-west-1.compute.internal", "eu-west-1a")]
    new = []
    for i, z in enumerate(new_zones):
        third = {"eu-west-1a": 22, "eu-west-1b": 48, "eu-west-1c": 93}[z]
        new.append(("ip-10-0-%d-%d.eu-west-1.compute.internal" % (third, rng.randint(20, 250)), z))
    for n, z in old:
        items.append(node(n, z, "m6i.2xlarge", "2026-11-20T04:00:00Z", rng=rng, cpu="8", alloc_cpu="7910m", mem_ki="32329364Ki", alloc_mem="31312532Ki", pods="58",
                          labels_extra={"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "on-demand", "karpenter.k8s.aws/instance-family": "m6i"}))
    for n, z in new:
        items.append(node(n, z, "c6i.4xlarge", "2026-11-27T19:01:%02dZ" % rng.randint(10, 50), rng=rng, cpu="16", alloc_cpu="15890m", mem_ki="32329364Ki", alloc_mem="30500000Ki", pods="234",
                          labels_extra={"karpenter.sh/nodepool": "general", "karpenter.sh/capacity-type": "spot", "karpenter.k8s.aws/instance-family": "c6i",
                                        "karpenter.sh/registered": "true", "karpenter.sh/initialized": "true"}))
    return old, new


def storefront_objects(rng, items, sidecar_image, rev_note):
    dep_uid, rs_uid = rng.uid(), rng.uid()
    containers = [
        {"name": APP, "image": ECR + "/storefront:5.3.0", "imagePullPolicy": "IfNotPresent", "ports": [{"name": "http", "containerPort": 3000, "protocol": "TCP"}],
         "resources": {"requests": {"cpu": "750m", "memory": "768Mi"}, "limits": {"memory": "768Mi"}},
         "readinessProbe": {"httpGet": {"path": "/api/health", "port": 3000}, "periodSeconds": 5, "timeoutSeconds": 2, "failureThreshold": 3}},
        {"name": "envoy", "image": sidecar_image, "imagePullPolicy": "IfNotPresent", "args": ["-c", "/etc/envoy/envoy.yaml", "--log-level", "warn"],
         "ports": [{"name": "proxy", "containerPort": 8443, "protocol": "TCP"}, {"name": "admin", "containerPort": 9901, "protocol": "TCP"}],
         "resources": {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"memory": "256Mi"}},
         "volumeMounts": [{"name": "envoy-config", "mountPath": "/etc/envoy"}]}]
    spec = {"containers": containers, "volumes": [{"name": "envoy-config", "configMap": {"name": "storefront-envoy"}}], "serviceAccountName": APP}
    items.append({"apiVersion": "apps/v1", "kind": "Deployment",
                  "metadata": meta(APP, NS, {"app": APP}, {"deployment.kubernetes.io/revision": "41", "kubernetes.io/change-cause": rev_note}, "2023-03-01T09:00:00Z", dep_uid, extra={"generation": 120}),
                  "spec": {"replicas": 30, "selector": {"matchLabels": {"app": APP}}, "template": {"metadata": {"labels": {"app": APP}}, "spec": spec}},
                  "status": {"observedGeneration": 120, "replicas": 30, "updatedReplicas": 30, "readyReplicas": 19, "availableReplicas": 19, "unavailableReplicas": 11}})
    items.append({"apiVersion": "apps/v1", "kind": "ReplicaSet",
                  "metadata": meta("storefront-6d5f8b9c7", NS, {"app": APP, "pod-template-hash": "6d5f8b9c7"}, {"deployment.kubernetes.io/revision": "41"}, "2026-11-27T18:40:03Z", rs_uid, ("apps/v1", "Deployment", APP, dep_uid)),
                  "spec": {"replicas": 30, "selector": {"matchLabels": {"app": APP, "pod-template-hash": "6d5f8b9c7"}}, "template": {"metadata": {"labels": {"app": APP, "pod-template-hash": "6d5f8b9c7"}}, "spec": spec}},
                  "status": {"replicas": 30, "readyReplicas": 19, "availableReplicas": 19}})
    items.append({"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": meta(APP, NS, created="2023-03-01T09:00:00Z", uid=rng.uid()),
                  "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": APP}, "minReplicas": 12, "maxReplicas": 40,
                           "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 60}}}]},
                  "status": {"currentReplicas": 30, "desiredReplicas": 30, "lastScaleTime": "2026-11-27T19:00:10Z",
                             "currentMetrics": [{"type": "Resource", "resource": {"name": "cpu", "current": {"averageUtilization": 97, "averageValue": "731m"}}}]}})
    items.append({"apiVersion": "v1", "kind": "Service", "metadata": meta(APP, NS, {"app": APP}, created="2023-03-01T09:00:00Z", uid=rng.uid()),
                  "spec": {"type": "ClusterIP", "clusterIP": "172.20.14.9", "selector": {"app": APP}, "ports": [{"name": "http", "port": 80, "targetPort": "proxy", "protocol": "TCP"}]}})
    items.append(event(rng, NS, "HorizontalPodAutoscaler", APP, "SuccessfulRescale", "New size: 30; reason: cpu resource utilization (percentage of request) above target", "2026-11-27T19:00:10Z",
                       component="horizontal-pod-autoscaler", api_version="autoscaling/v2"))
    items.append(event(rng, NS, "Deployment", APP, "ScalingReplicaSet", "Scaled up replica set storefront-6d5f8b9c7 from 12 to 30", "2026-11-27T19:00:10Z", component="deployment-controller"))
    return containers, rs_uid


def metrics_common(rng, ready_series):
    ts = steps("2026-11-27T18:30:00Z", "2026-11-27T19:25:00Z", 30)
    S = [series("http_requests_per_second", {"namespace": NS, "service": APP}, [(t, noise(rng, 900 if t < unix("2026-11-27T18:58:00Z") else 2350)) for t in ts]),
         series("kube_deployment_status_replicas_available", {"namespace": NS, "deployment": APP}, [(t, ready_series(t)) for t in ts]),
         series("kube_horizontalpodautoscaler_status_desired_replicas", {"namespace": NS, "horizontalpodautoscaler": APP}, [(t, 12 if t < unix("2026-11-27T19:00:10Z") else 30) for t in ts]),
         series("http_requests_errors_per_second", {"namespace": NS, "service": APP, "code": "5xx"}, [(t, noise(rng, 0.5 if t < unix("2026-11-27T19:00:00Z") else 140, 0.2)) for t in ts]),
         series("nginx_ingress_controller_request_duration_seconds:p99", {"ingress": APP, "namespace": NS}, [(t, noise(rng, 0.18 if t < unix("2026-11-27T19:00:00Z") else 2.6)) for t in ts])]
    return S, ts


# ----------------------------------------------------------------------------- variant 1
def subnet_exhaustion():
    rng = Rng(301)
    d = fixture_dir(CAT, SCN, "subnet-ip-exhaustion")
    items = []
    old, new = base_cluster(rng, items, ["eu-west-1b", "eu-west-1b", "eu-west-1b", "eu-west-1c"], "cni")
    containers, rs_uid = storefront_objects(rng, items, "public.ecr.aws/envoyproxy/envoy:v1.31.2", "argocd: storefront 5.3.0 (black-friday banner copy)")
    items.append({"apiVersion": "apps/v1", "kind": "DaemonSet",
                  "metadata": meta("aws-node", "kube-system", {"k8s-app": "aws-node", "app.kubernetes.io/name": "aws-node"}, created="2025-03-02T10:00:00Z", uid=rng.uid()),
                  "spec": {"selector": {"matchLabels": {"k8s-app": "aws-node"}}, "template": {"metadata": {"labels": {"k8s-app": "aws-node"}}, "spec": {"hostNetwork": True, "containers": [
                      {"name": "aws-node", "image": "602401143452.dkr.ecr.eu-west-1.amazonaws.com/amazon-k8s-cni:v1.19.2-eksbuild.1",
                       "env": [{"name": "ADDITIONAL_ENI_TAGS", "value": "{}"}, {"name": "AWS_VPC_CNI_NODE_PORT_SUPPORT", "value": "true"}, {"name": "AWS_VPC_ENI_MTU", "value": "9001"},
                               {"name": "AWS_VPC_K8S_CNI_CUSTOM_NETWORK_CFG", "value": "false"}, {"name": "AWS_VPC_K8S_CNI_EXTERNALSNAT", "value": "false"},
                               {"name": "ENABLE_PREFIX_DELEGATION", "value": "false"}, {"name": "WARM_ENI_TARGET", "value": "1"}, {"name": "WARM_PREFIX_TARGET", "value": "1"},
                               {"name": "ENABLE_POD_ENI", "value": "false"}, {"name": "MINIMUM_IP_TARGET", "value": ""}, {"name": "WARM_IP_TARGET", "value": ""}]}]}}},
                  "status": {"currentNumberScheduled": 8, "desiredNumberScheduled": 8, "numberReady": 8, "numberAvailable": 8, "updatedNumberScheduled": 8}})
    items.append({"apiVersion": "karpenter.k8s.aws/v1", "kind": "EC2NodeClass", "metadata": meta("default", created="2025-03-02T10:00:00Z", uid=rng.uid()),
                  "spec": {"amiSelectorTerms": [{"alias": "al2023@latest"}], "role": "KarpenterNodeRole-prod-eu",
                           "subnetSelectorTerms": [{"tags": {"karpenter.sh/discovery": "prod-eu"}}], "securityGroupSelectorTerms": [{"tags": {"karpenter.sh/discovery": "prod-eu"}}]},
                  "status": {"subnets": [{"id": "subnet-0a1f2e3d4c5b6a701", "zone": "eu-west-1a", "zoneID": "euw1-az1"}, {"id": "subnet-0b2e3d4c5b6a7f802", "zone": "eu-west-1b", "zoneID": "euw1-az2"},
                                         {"id": "subnet-0c3d4c5b6a7f8e903", "zone": "eu-west-1c", "zoneID": "euw1-az3"}]}})
    pods = []
    placed = [old[i % 4][0] for i in range(12)] + [new[3][0]] * 7 + [new[i % 3][0] for i in range(11)]
    for i, nn in enumerate(placed):
        nm = "storefront-6d5f8b9c7-" + rng.suffix()
        hip = nn.split(".")[0].replace("ip-", "").replace("-", ".")
        created = "2026-11-2%sZ" % ("6T07:12:%02d" % rng.randint(0, 59) if i < 12 else "7T19:00:%02d" % rng.randint(10, 14))
        if i < 19:
            sts = [cstatus(c["name"], c["image"], c["image"].split(":")[0] + "@sha256:" + rng.hexs(64), running_since=plus(created, seconds=55 if i >= 12 else 9)) for c in containers]
            p = pod(nm, NS, {"app": APP, "pod-template-hash": "6d5f8b9c7"}, ("apps/v1", "ReplicaSet", "storefront-6d5f8b9c7", rs_uid), nn, rng.ip(), hip, created, containers, sts, rng=rng, sa=APP)
        else:
            sts = [cstatus(c["name"], c["image"], "", ready=False, started=False, waiting={"reason": "ContainerCreating"}) for c in containers]
            conds = [{"type": "PodReadyToStartContainers", "status": "False", "lastProbeTime": None, "lastTransitionTime": created},
                     {"type": "Initialized", "status": "True", "lastProbeTime": None, "lastTransitionTime": created},
                     {"type": "Ready", "status": "False", "lastProbeTime": None, "lastTransitionTime": created, "reason": "ContainersNotReady", "message": "containers with unready status: [storefront envoy]"},
                     {"type": "ContainersReady", "status": "False", "lastProbeTime": None, "lastTransitionTime": created, "reason": "ContainersNotReady", "message": "containers with unready status: [storefront envoy]"},
                     {"type": "PodScheduled", "status": "True", "lastProbeTime": None, "lastTransitionTime": "2026-11-27T19:01:58Z"}]
            p = pod(nm, NS, {"app": APP, "pod-template-hash": "6d5f8b9c7"}, ("apps/v1", "ReplicaSet", "storefront-6d5f8b9c7", rs_uid), nn, None, hip, created, containers, sts,
                    phase="Pending", ready=False, rng=rng, sa=APP, conditions=conds)
            uid = p["metadata"]["uid"]
            items.append(event(rng, NS, "Pod", nm, "FailedScheduling", "0/4 nodes are available: 4 Insufficient cpu. preemption: 0/4 nodes are available: 4 No preemption victims found for incoming pod.",
                               "2026-11-27T19:00:12Z", count=2, etype="Warning", component="default-scheduler", uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Nominated", "Pod should schedule on: nodeclaim/general-%s" % rng.suffix(), "2026-11-27T19:00:15Z", component="karpenter", uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Scheduled", "Successfully assigned web/%s to %s" % (nm, nn), "2026-11-27T19:01:58Z", component="default-scheduler", uid=uid))
            items.append(event(rng, NS, "Pod", nm, "FailedCreatePodSandBox",
                               "Failed to create pod sandbox: rpc error: code = Unknown desc = failed to setup network for sandbox \"%s\": plugin type=\"aws-cni\" name=\"aws-cni\" failed (add): add cmd: failed to assign an IP address to container" % rng.hexs(64),
                               "2026-11-27T19:02:0%dZ" % rng.randint(0, 9), "2026-11-27T19:2%d:%02dZ" % (rng.randint(0, 2), rng.randint(0, 59)), count=rng.randint(55, 90), etype="Warning", host=nn, uid=uid))
        pods.append(p); items.append(p)
    items.append(event(rng, NS, "HorizontalPodAutoscaler", APP, "FailedGetResourceMetric", "failed to get cpu utilization: unable to get metrics for resource cpu: no metrics returned from resource metrics API",
                       "2026-11-27T19:01:40Z", "2026-11-27T19:20:10Z", count=37, etype="Warning", component="horizontal-pod-autoscaler", api_version="autoscaling/v2"))
    items.append(event(rng, "kube-system", "Pod", "coredns-6b9575c64c-" + rng.suffix(), "Unhealthy", "Readiness probe failed: HTTP probe failed with statuscode: 503", "2026-11-26T03:12:40Z", count=2, etype="Warning"))
    write_json(os.path.join(d, "k8s.json"), {"items": items})

    def subnet(sid, az, azid, cidr, free, name):
        return {"AvailabilityZone": az, "AvailabilityZoneId": azid, "AvailableIpAddressCount": free, "CidrBlock": cidr, "DefaultForAz": False, "MapPublicIpOnLaunch": False,
                "State": "available", "SubnetId": sid, "VpcId": "vpc-0a1b2c3d4e5f60789", "OwnerId": ACCOUNT, "AssignIpv6AddressOnCreation": False, "Ipv6CidrBlockAssociationSet": [],
                "Tags": [{"Key": "Name", "Value": name}, {"Key": "karpenter.sh/discovery", "Value": "prod-eu"}, {"Key": "kubernetes.io/role/internal-elb", "Value": "1"}],
                "SubnetArn": "arn:aws:ec2:eu-west-1:%s:subnet/%s" % (ACCOUNT, sid), "EnableDns64": False, "Ipv6Native": False,
                "PrivateDnsNameOptionsOnLaunch": {"HostnameType": "ip-name", "EnableResourceNameDnsARecord": False, "EnableResourceNameDnsAAAARecord": False}}
    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": "eu-west-1", "captured_at": "2026-11-27T19:21:00.000Z"},
        "ec2:DescribeSubnets": {"Subnets": [subnet("subnet-0a1f2e3d4c5b6a701", "eu-west-1a", "euw1-az1", "10.0.16.0/20", 3127, "prod-eu-private-eu-west-1a"),
                                            subnet("subnet-0b2e3d4c5b6a7f802", "eu-west-1b", "euw1-az2", "10.0.48.0/24", 0, "prod-eu-private-eu-west-1b"),
                                            subnet("subnet-0c3d4c5b6a7f8e903", "eu-west-1c", "euw1-az3", "10.0.80.0/20", 2954, "prod-eu-private-eu-west-1c")]},
        "eks:DescribeAddon": {"addon": {"addonName": "vpc-cni", "clusterName": "prod-eu", "status": "ACTIVE", "addonVersion": "v1.19.2-eksbuild.1", "health": {"issues": []},
                                        "addonArn": "arn:aws:eks:eu-west-1:%s:addon/prod-eu/vpc-cni/7ac9a1b2-0000-1111-2222-333344445555" % ACCOUNT,
                                        "createdAt": "2025-03-02T10:05:00.000Z", "modifiedAt": "2026-10-04T09:12:00.000Z", "configurationValues": ""}},
    })

    S, ts = metrics_common(rng, lambda t: 12 if t < unix("2026-11-27T19:01:05Z") else 19)
    for n, z in old + new:
        S.append(series("awscni_assigned_ip_addresses", {"instance": n}, [(t, (rng.randint(9, 14) if (n, z) in old else (8 if z == "eu-west-1c" else (2 if t > unix("2026-11-27T19:02:00Z") else 0)))) for t in ts[::4]]))
        S.append(series("awscni_total_ip_addresses", {"instance": n}, [(t, (29 if (n, z) in old else (29 if z == "eu-west-1c" else 3))) for t in ts[::4]]))
        S.append(series("awscni_ipamd_error_count", {"instance": n, "fn": "increaseIPPoolAllocENI", "error": "InsufficientFreeAddressesInSubnet"},
                        [(t, (max(0, (t - unix("2026-11-27T19:02:00Z")) // 30) if (z == "eu-west-1b" and (n, z) in new) else 0)) for t in ts[::4]]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    L = []
    for n, z in new[:3]:
        short = n.split(".")[0]
        t = unix("2026-11-27T19:02:00Z") + rng.randint(0, 9)
        while t < unix("2026-11-27T19:21:00Z"):
            L.append(log(iso(t, ms=True), "node/%s/aws-routed-eni/ipamd.log" % short, "error",
                         "Failed to increase pool size due to not able to allocate ENI AllocENI: error creating ENI: failed to create network interface: InsufficientFreeAddressesInSubnet: The specified subnet does not have enough free addresses to satisfy the request.\n\tstatus code: 400, request id: %s" % rng.uid(),
                         caller="ipamd/ipamd.go:932"))
            if rng.random() < 0.7:
                L.append(log(iso(t + 1, ms=True), "node/%s/aws-routed-eni/plugin.log" % short, "error",
                             "Error received from AddNetwork grpc call for containerID %s: rpc error: code = Unknown desc = AssignPodIPv4Address: no available IP/Prefix addresses" % rng.hexs(64), caller="routed-eni-cni-plugin/cni.go:283"))
            if rng.random() < 0.3:
                L.append(log(iso(t + 2, ms=True), "node/%s/aws-routed-eni/ipamd.log" % short, "debug", "IP pool stats: Total IPs/Prefixes = 3/0, AssignedIPs/CooldownIPs: 2/0, c.maxIPsPerENI = 29", caller="ipamd/ipamd.go:1254"))
            t += rng.randint(5, 12)
    t = unix("2026-11-27T18:30:00Z")
    while t < unix("2026-11-27T19:21:00Z"):
        st = 200 if (t < unix("2026-11-27T19:00:00Z") or rng.random() > 0.08) else rng.choice([502, 503, 504])
        L.append(log(iso(t), "ingress-nginx/ingress-nginx-controller-7d9f6c8b5-%s/controller" % rng.choice(["k2x9p", "w8m4z"]), "info",
                     "%s - - [27/Nov/2026:%s +0000] \"GET %s HTTP/2.0\" %d %d \"-\" \"Mozilla/5.0\" 512 %.3f [web-storefront-80] [] %s:8443 %d %.3f %d %s" % (
                         rng.ip("203.0"), iso(t)[11:19], rng.choice(["/", "/deals", "/p/sku-%d" % rng.randint(1000, 9999)]), st, rng.randint(900, 40000),
                         rng.uniform(0.02, 0.4) if st == 200 else rng.uniform(1, 5), rng.ip(), rng.randint(900, 40000), rng.uniform(0.02, 0.4), st, rng.hexs(32))))
        t += rng.randint(2, 6)
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "subnet-ip-exhaustion",
        "root_cause_category": "vpc-cni-ip-exhaustion",
        "root_cause_keywords": ["subnet", "IP", "aws-cni", "InsufficientFreeAddressesInSubnet", "eu-west-1b", "WARM_ENI_TARGET", "prefix delegation"],
        "affected_resources": ["subnet-0b2e3d4c5b6a7f802", "deployment/storefront", "daemonset/aws-node"],
        "must_cite_evidence": [
            "FailedCreatePodSandBox: failed to assign an IP address to container",
            "subnet-0b2e3d4c5b6a7f802 (10.0.48.0/24, eu-west-1b) AvailableIpAddressCount 0",
            "InsufficientFreeAddressesInSubnet in ipamd.log on the new eu-west-1b nodes",
            "stuck pods are scheduled (nodeName set) but ContainerCreating, only on the new eu-west-1b nodes"],
        "red_herrings": [
            "FailedScheduling 'Insufficient cpu' at 19:00:12 (resolved by Karpenter within two minutes)",
            "storefront rollout 5.3.0 (revision 41) at 18:40",
            "HPA FailedGetResourceMetric warnings for pods that never started"],
        "remediation_keywords": ["larger subnet", "secondary CIDR", "prefix delegation", "WARM_IP_TARGET", "MINIMUM_IP_TARGET", "karpenter subnetSelectorTerms", "exclude subnet"],
    })


# ----------------------------------------------------------------------------- variant 2
def dockerhub():
    rng = Rng(302)
    d = fixture_dir(CAT, SCN, "dockerhub-pull-rate-limit")
    items = []
    old, new = base_cluster(rng, items, ["eu-west-1a", "eu-west-1b", "eu-west-1c"], "hub")
    sidecar = "envoyproxy/envoy:v1.31.2"
    containers, rs_uid = storefront_objects(rng, items, sidecar, "argocd: storefront 5.3.0 (black-friday banner copy)")
    pods = []
    placed = [old[i % 4][0] for i in range(12)] + [new[i % 3][0] for i in range(18)]
    stuck_idx = set(rng.sample(range(12, 30), 11))
    for i, nn in enumerate(placed):
        nm = "storefront-6d5f8b9c7-" + rng.suffix()
        hip = nn.split(".")[0].replace("ip-", "").replace("-", ".")
        created = "2026-11-2%sZ" % ("6T07:12:%02d" % rng.randint(0, 59) if i < 12 else "7T19:00:%02d" % rng.randint(10, 14))
        if i not in stuck_idx:
            sts = [cstatus(c["name"], c["image"], ("docker.io/" + c["image"] if c["name"] == "envoy" else c["image"]).split(":")[0] + "@sha256:" + rng.hexs(64),
                           running_since=plus(created, seconds=70 if i >= 12 else 9)) for c in containers]
            p = pod(nm, NS, {"app": APP, "pod-template-hash": "6d5f8b9c7"}, ("apps/v1", "ReplicaSet", "storefront-6d5f8b9c7", rs_uid), nn, rng.ip(), hip, created, containers, sts, rng=rng, sa=APP)
        else:
            reason = rng.choice(["ImagePullBackOff", "ImagePullBackOff", "ErrImagePull"])
            sts = [cstatus(APP, containers[0]["image"], ECR + "/storefront@sha256:" + rng.hexs(64), ready=False, running_since=plus(created, seconds=110)),
                   cstatus("envoy", "docker.io/" + sidecar, "", ready=False, started=False,
                           waiting={"reason": reason, "message": ("Back-off pulling image \"%s\"" % sidecar) if reason == "ImagePullBackOff" else
                                    "failed to pull and unpack image \"docker.io/%s\": failed to copy: httpReadSeeker: failed open: unexpected status code https://registry-1.docker.io/v2/envoyproxy/envoy/manifests/sha256:%s: 429 Too Many Requests - Server message: toomanyrequests: You have reached your unauthenticated pull rate limit. https://www.docker.com/increase-rate-limit" % (sidecar, rng.hexs(64))})]
            p = pod(nm, NS, {"app": APP, "pod-template-hash": "6d5f8b9c7"}, ("apps/v1", "ReplicaSet", "storefront-6d5f8b9c7", rs_uid), nn, rng.ip(), hip, created, containers, sts,
                    phase="Pending", ready=False, rng=rng, sa=APP)
            uid = p["metadata"]["uid"]
            fp = "spec.containers{envoy}"
            items.append(event(rng, NS, "Pod", nm, "FailedScheduling", "0/4 nodes are available: 4 Insufficient cpu. preemption: 0/4 nodes are available: 4 No preemption victims found for incoming pod.",
                               "2026-11-27T19:00:12Z", count=2, etype="Warning", component="default-scheduler", uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Scheduled", "Successfully assigned web/%s to %s" % (nm, nn), "2026-11-27T19:01:%02dZ" % rng.randint(50, 59), component="default-scheduler", uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Pulled", "Successfully pulled image \"%s\" in 9.812s (9.812s including waiting). Image size: 141250330 bytes." % containers[0]["image"],
                               "2026-11-27T19:02:1%dZ" % rng.randint(0, 9), host=nn, field_path="spec.containers{storefront}", uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Pulling", "Pulling image \"%s\"" % sidecar, "2026-11-27T19:02:2%dZ" % rng.randint(0, 9), "2026-11-27T19:1%d:%02dZ" % (rng.randint(4, 9), rng.randint(0, 59)),
                               count=rng.randint(5, 7), host=nn, field_path=fp, uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Failed",
                               "Failed to pull image \"%s\": failed to pull and unpack image \"docker.io/%s\": failed to copy: httpReadSeeker: failed open: unexpected status code https://registry-1.docker.io/v2/envoyproxy/envoy/manifests/sha256:%s: 429 Too Many Requests - Server message: toomanyrequests: You have reached your unauthenticated pull rate limit. https://www.docker.com/increase-rate-limit" % (sidecar, sidecar, rng.hexs(64)),
                               "2026-11-27T19:02:3%dZ" % rng.randint(0, 9), "2026-11-27T19:1%d:%02dZ" % (rng.randint(4, 9), rng.randint(0, 59)), count=rng.randint(5, 7), etype="Warning", host=nn, field_path=fp, uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Failed", "Error: ErrImagePull", "2026-11-27T19:02:3%dZ" % rng.randint(0, 9), count=rng.randint(5, 7), etype="Warning", host=nn, field_path=fp, uid=uid))
            items.append(event(rng, NS, "Pod", nm, "BackOff", "Back-off pulling image \"%s\"" % sidecar, "2026-11-27T19:02:5%dZ" % rng.randint(0, 9), "2026-11-27T19:2%d:%02dZ" % (rng.randint(0, 1), rng.randint(0, 59)),
                               count=rng.randint(30, 70), host=nn, field_path=fp, uid=uid))
            items.append(event(rng, NS, "Pod", nm, "Failed", "Error: ImagePullBackOff", "2026-11-27T19:02:5%dZ" % rng.randint(0, 9), count=rng.randint(30, 70), etype="Warning", host=nn, field_path=fp, uid=uid))
        pods.append(p); items.append(p)
    # corroboration: a CronJob pod on a new node pulling bitnami/kubectl from Docker Hub fails the same way
    cj = "cache-warmer-29404380-" + rng.suffix()
    cjp = pod(cj, NS, {"job-name": "cache-warmer-29404380", "batch.kubernetes.io/job-name": "cache-warmer-29404380"}, ("batch/v1", "Job", "cache-warmer-29404380", rng.uid()), new[1][0], rng.ip(),
              new[1][0].split(".")[0].replace("ip-", "").replace("-", "."), "2026-11-27T19:00:00Z",
              [{"name": "kubectl", "image": "bitnami/kubectl:1.31", "command": ["/bin/sh", "-c", "kubectl -n web rollout status deploy/storefront && curl -fsS http://storefront.web/api/warm"]}],
              [cstatus("kubectl", "docker.io/bitnami/kubectl:1.31", "", ready=False, started=False, waiting={"reason": "ImagePullBackOff", "message": "Back-off pulling image \"bitnami/kubectl:1.31\""})],
              phase="Pending", ready=False, rng=rng, sa="cache-warmer", spec_extra={"restartPolicy": "OnFailure"})
    items.append(cjp)
    items.append(event(rng, NS, "Pod", cj, "Failed",
                       "Failed to pull image \"bitnami/kubectl:1.31\": failed to pull and unpack image \"docker.io/bitnami/kubectl:1.31\": failed to copy: httpReadSeeker: failed open: unexpected status code https://registry-1.docker.io/v2/bitnami/kubectl/manifests/sha256:%s: 429 Too Many Requests - Server message: toomanyrequests: You have reached your unauthenticated pull rate limit. https://www.docker.com/increase-rate-limit" % rng.hexs(64),
                       "2026-11-27T19:03:12Z", "2026-11-27T19:15:40Z", count=6, etype="Warning", host=new[1][0], field_path="spec.containers{kubectl}", uid=cjp["metadata"]["uid"]))
    # red herring: an unrelated debug pod with a typo'd image name
    dbg = pod("netshoot-debug", "default", {"run": "netshoot-debug"}, None, old[0][0], rng.ip(), "10.0.17.33", "2026-11-27T16:22:09Z",
              [{"name": "netshoot-debug", "image": "nicolaka/netshot:latest", "command": ["sleep", "infinity"]}],
              [cstatus("netshoot-debug", "nicolaka/netshot:latest", "", ready=False, started=False, waiting={"reason": "ImagePullBackOff", "message": "Back-off pulling image \"nicolaka/netshot:latest\""})],
              phase="Pending", ready=False, rng=rng, qos="BestEffort")
    items.append(dbg)
    items.append(event(rng, "default", "Pod", "netshoot-debug", "Failed",
                       "Failed to pull image \"nicolaka/netshot:latest\": failed to pull and unpack image \"docker.io/nicolaka/netshot:latest\": failed to resolve reference \"docker.io/nicolaka/netshot:latest\": pull access denied, repository does not exist or may require authorization: server message: insufficient_scope: authorization failed",
                       "2026-11-27T16:22:11Z", "2026-11-27T19:18:02Z", count=42, etype="Warning", host=old[0][0], field_path="spec.containers{netshoot-debug}", uid=dbg["metadata"]["uid"]))
    write_json(os.path.join(d, "k8s.json"), {"items": items})

    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": "eu-west-1", "captured_at": "2026-11-27T19:21:00.000Z"},
        "ec2:DescribeNatGateways": {"NatGateways": [{"CreateTime": "2025-03-02T09:50:00.000Z", "NatGatewayId": "nat-0e1d2c3b4a5968778", "State": "available", "SubnetId": "subnet-0f9e8d7c6b5a4f301",
                                                     "VpcId": "vpc-0a1b2c3d4e5f60789", "ConnectivityType": "public",
                                                     "NatGatewayAddresses": [{"AllocationId": "eipalloc-0a9b8c7d6e5f40312", "NetworkInterfaceId": "eni-0d1c2b3a4f5e60718", "PrivateIp": "10.0.0.91",
                                                                              "PublicIp": "198.51.100.37", "AssociationId": "eipassoc-0c1d2e3f4a5b60789", "IsPrimary": True, "Status": "succeeded"}],
                                                     "Tags": [{"Key": "Name", "Value": "prod-eu-nat-single"}]}]},
        "ecr:DescribeRepositories": {"repositories": [{"repositoryArn": "arn:aws:ecr:eu-west-1:%s:repository/storefront" % ACCOUNT, "registryId": ACCOUNT, "repositoryName": "storefront",
                                                       "repositoryUri": ECR + "/storefront", "createdAt": "2023-03-01T08:40:00.000Z", "imageTagMutability": "IMMUTABLE"}]},
        "ecr:DescribePullThroughCacheRules": {"pullThroughCacheRules": []},
    })

    S, ts = metrics_common(rng, lambda t: 12 if t < unix("2026-11-27T19:01:15Z") else 19)
    S.append(series("kubelet_image_pull_errors_total:increase5m", {"image_registry": "registry-1.docker.io"}, [(t, 0 if t < unix("2026-11-27T19:02:00Z") else rng.randint(14, 31)) for t in ts[::2]]))
    S.append(series("kubelet_image_pull_errors_total:increase5m", {"image_registry": ACCOUNT + ".dkr.ecr.eu-west-1.amazonaws.com"}, [(t, 0) for t in ts[::2]]))
    write_json(os.path.join(d, "metrics.json"), {"series": S}, compact=True)

    L = []
    for n, z in new:
        short = n.split(".")[0]
        t = unix("2026-11-27T19:02:20Z") + rng.randint(0, 9)
        while t < unix("2026-11-27T19:20:00Z"):
            L.append(log(iso(t, ms=True), "node/%s/containerd" % short, "error",
                         "PullImage \"docker.io/%s\" failed" % sidecar,
                         error="rpc error: code = Unknown desc = failed to pull and unpack image \"docker.io/%s\": failed to copy: httpReadSeeker: failed open: unexpected status code https://registry-1.docker.io/v2/envoyproxy/envoy/manifests/sha256:%s: 429 Too Many Requests - Server message: toomanyrequests: You have reached your unauthenticated pull rate limit. https://www.docker.com/increase-rate-limit" % (sidecar, rng.hexs(64))))
            t += rng.randint(40, 130)
    t = unix("2026-11-27T18:30:00Z")
    while t < unix("2026-11-27T19:21:00Z"):
        st = 200 if (t < unix("2026-11-27T19:00:00Z") or rng.random() > 0.08) else rng.choice([502, 503, 504])
        L.append(log(iso(t), "ingress-nginx/ingress-nginx-controller-7d9f6c8b5-%s/controller" % rng.choice(["k2x9p", "w8m4z"]), "info",
                     "%s - - [27/Nov/2026:%s +0000] \"GET %s HTTP/2.0\" %d %d \"-\" \"Mozilla/5.0\" 512 %.3f [web-storefront-80] [] %s:8443 %d %.3f %d %s" % (
                         rng.ip("203.0"), iso(t)[11:19], rng.choice(["/", "/deals", "/p/sku-%d" % rng.randint(1000, 9999)]), st, rng.randint(900, 40000),
                         rng.uniform(0.02, 0.4) if st == 200 else rng.uniform(1, 5), rng.ip(), rng.randint(900, 40000), rng.uniform(0.02, 0.4), st, rng.hexs(32))))
        t += rng.randint(2, 6)
    L.sort(key=lambda r: r["ts"])
    write_jsonl(os.path.join(d, "logs.jsonl"), L)

    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "dockerhub-pull-rate-limit",
        "root_cause_category": "registry-rate-limit",
        "root_cause_keywords": ["docker hub", "rate limit", "toomanyrequests", "429", "unauthenticated", "envoy", "NAT"],
        "affected_resources": ["deployment/storefront", "nat-0e1d2c3b4a5968778"],
        "must_cite_evidence": [
            "429 Too Many Requests - toomanyrequests: You have reached your unauthenticated pull rate limit",
            "only the envoy sidecar (docker.io/envoyproxy/envoy:v1.31.2) fails; the ECR storefront image pulls fine",
            "failures only on the new Karpenter nodes (cold image cache); old nodes have the image",
            "all nodes egress through one NAT EIP 198.51.100.37"],
        "red_herrings": [
            "default/netshoot-debug ImagePullBackOff: 'pull access denied, repository does not exist' (typo'd image, unrelated)",
            "storefront rollout 5.3.0 (revision 41) at 18:40",
            "FailedScheduling 'Insufficient cpu' at 19:00:12 (resolved by Karpenter)"],
        "remediation_keywords": ["ECR pull through cache", "mirror image", "public.ecr.aws", "imagePullSecrets", "authenticate", "pre-pull"],
    })


if __name__ == "__main__":
    subnet_exhaustion()
    dockerhub()
