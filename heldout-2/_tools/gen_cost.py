"""heldout2-bill-increase (cloudsweep, sre-agent): public-ipv4-in-use, cloudwatch-metric-cardinality."""
import json
import random
from datetime import timedelta
from common import *

CAT, SCN = "cost", "heldout2-bill-increase"


def ce(months, rows):
    """rows: {usage_type: [(cost, qty, unit), (cost, qty, unit)]} for the two months."""
    res = []
    for i, (s, e, est) in enumerate(months):
        groups = []
        for k, v in rows.items():
            c, q, u = v[i]
            groups.append({"Keys": [k], "Metrics": {"UnblendedCost": {"Amount": "%.2f" % c, "Unit": "USD"}, "UsageQuantity": {"Amount": "%.4f" % q, "Unit": u}}})
        res.append({"TimePeriod": {"Start": s, "End": e}, "Total": {}, "Groups": groups, "Estimated": est})
    return {"GroupDefinitions": [{"Type": "DIMENSION", "Key": "USAGE_TYPE"}], "ResultsByTime": res, "DimensionValueAttributes": []}


MONTHS = [("2026-10-01", "2026-11-01", False), ("2026-11-01", "2026-12-01", False)]


def public_ipv4():
    d = fixture_dir(CAT, SCN, "public-ipv4-in-use")
    region = "eu-central-1"
    rows = {
        "EUC1-PublicIPv4:InUseAddress": [(40.15, 8030, "Hrs"), (783.00, 156600, "Hrs")],
        "EUC1-PublicIPv4:IdleAddress": [(3.72, 744, "Hrs"), (3.60, 720, "Hrs")],
        "EUC1-BoxUsage:m6i.xlarge": [(3209.86, 16719, "Hrs"), (3688.32, 19210, "Hrs")],
        "EUC1-BoxUsage:c6i.2xlarge": [(1101.31, 2867, "Hrs"), (1075.20, 2800, "Hrs")],
        "EUC1-NatGateway-Bytes": [(612.40, 12748.1, "GB"), (497.95, 10366.0, "GB")],
        "EUC1-NatGateway-Hours": [(117.18, 2232, "Hrs"), (113.40, 2160, "Hrs")],
        "EUC1-EBS:VolumeUsage.gp3": [(410.22, 5127.7, "GB-Mo"), (455.04, 5688.0, "GB-Mo")],
        "EUC1-DataTransfer-Out-Bytes": [(120.33, 1336.9, "GB"), (131.10, 1456.7, "GB")],
        "EUC1-TimedStorage-ByteHrs": [(230.12, 9787.0, "GB-Mo"), (238.40, 10144.6, "GB-Mo")],
        "EUC1-LoadBalancerUsage": [(73.66, 2976, "Hrs"), (71.28, 2880, "Hrs")],
        "EUC1-AmazonEKS-Hours:perCluster": [(74.40, 744, "Hrs"), (72.00, 720, "Hrs")],
    }
    vpc = "vpc-0c4d5e6f7a8b9c0d1"
    subnets = []
    for i, z in enumerate("abc"):
        subnets.append({"AvailabilityZone": "eu-central-1" + z, "AvailabilityZoneId": "euc1-az%d" % (i + 1), "AvailableIpAddressCount": 3900 - i * 120, "CidrBlock": "10.12.%d.0/20" % (64 + 16 * i),
                        "DefaultForAz": False, "MapPublicIpOnLaunch": False, "State": "available", "SubnetId": "subnet-0priv%s%s" % (z, hexid("priv" + z, 11)), "VpcId": vpc, "OwnerId": ACCOUNT,
                        "AssignIpv6AddressOnCreation": False, "SubnetArn": "arn:aws:ec2:%s:%s:subnet/subnet-0priv%s%s" % (region, ACCOUNT, z, hexid("priv" + z, 11)),
                        "Tags": [{"Key": "Name", "Value": "prod-euc1-private-%s" % z}, {"Key": "kubernetes.io/role/internal-elb", "Value": "1"}, {"Key": "karpenter.sh/discovery", "Value": "prod-euc1"}, {"Key": "tier", "Value": "private"}]})
        subnets.append({"AvailabilityZone": "eu-central-1" + z, "AvailabilityZoneId": "euc1-az%d" % (i + 1), "AvailableIpAddressCount": 180 - 21 * i, "CidrBlock": "10.12.%d.0/24" % i,
                        "DefaultForAz": False, "MapPublicIpOnLaunch": True, "State": "available", "SubnetId": "subnet-0pub%s%s" % (z, hexid("pub" + z, 12)), "VpcId": vpc, "OwnerId": ACCOUNT,
                        "AssignIpv6AddressOnCreation": False, "SubnetArn": "arn:aws:ec2:%s:%s:subnet/subnet-0pub%s%s" % (region, ACCOUNT, z, hexid("pub" + z, 12)),
                        "Tags": [{"Key": "Name", "Value": "prod-euc1-public-%s" % z}, {"Key": "kubernetes.io/role/elb", "Value": "1"}, {"Key": "karpenter.sh/discovery", "Value": "prod-euc1"}, {"Key": "tier", "Value": "public"}]})
    pub_ids = [s["SubnetId"] for s in subnets if s["MapPublicIpOnLaunch"]]
    rnd = random.Random(3)
    disc = []
    for k in range(25):
        sn = rnd.choice(pub_ids)
        disc.append({"Address": "3.%d.%d.%d" % (rnd.randint(64, 127), rnd.randint(0, 255), rnd.randint(1, 254)), "AddressOwnerId": "amazon", "AddressRegion": region, "AddressType": "ec2-public-ip",
                     "AssociationStatus": "associated", "InstanceId": "i-0%s" % hexid("pubnode%d" % k, 16), "IpamResourceDiscoveryId": "ipam-res-disco-0a1b2c3d4e5f67890",
                     "NetworkInterfaceId": "eni-0%s" % hexid("pubeni%d" % k, 16), "NetworkInterfaceDescription": "", "PublicIpv4PoolId": "amazon", "Service": "other",
                     "SubnetId": sn, "VpcId": vpc, "SecurityGroups": [{"GroupName": "eks-prod-euc1-node", "GroupId": "sg-0f9e8d7c6b5a40312"}],
                     "Tags": {"EipTags": [], "InstanceTags": [{"Key": "karpenter.sh/nodepool", "Value": "default"}, {"Key": "eks:eks-cluster-name", "Value": "prod-euc1"}]},
                     "SampleTime": "2026-12-03T06:00:00+00:00"})
    for k, (ip, svc_, alloc) in enumerate([("18.153.10.21", "nat-gateway", "eipalloc-0aa1bb2cc3dd4ee5f"), ("18.153.10.22", "nat-gateway", "eipalloc-0bb2cc3dd4ee5ff60")]):
        disc.append({"Address": ip, "AddressOwnerId": ACCOUNT, "AddressAllocationId": alloc, "AddressRegion": region, "AddressType": "amazon-owned-eip", "AssociationStatus": "associated",
                     "NetworkInterfaceId": "eni-0%s" % hexid("nat%d" % k, 16), "PublicIpv4PoolId": "amazon", "Service": svc_, "SubnetId": pub_ids[k], "VpcId": vpc, "SampleTime": "2026-12-03T06:00:00+00:00"})
    aws = {
        "ce:GetCostAndUsage": ce(MONTHS, rows),
        "ec2:DescribeSubnets": {"Subnets": subnets},
        "ec2:DescribeAddresses": {"Addresses": [
            {"PublicIp": "18.153.10.21", "AllocationId": "eipalloc-0aa1bb2cc3dd4ee5f", "AssociationId": "eipassoc-0a1b2c3d4e5f60718", "Domain": "vpc", "NetworkInterfaceId": "eni-0%s" % hexid("nat0", 16), "NetworkInterfaceOwnerId": ACCOUNT, "PrivateIpAddress": "10.12.0.12", "PublicIpv4Pool": "amazon", "NetworkBorderGroup": region, "Tags": [{"Key": "Name", "Value": "prod-euc1-nat-a"}]},
            {"PublicIp": "18.153.10.22", "AllocationId": "eipalloc-0bb2cc3dd4ee5ff60", "AssociationId": "eipassoc-0b2c3d4e5f6071829", "Domain": "vpc", "NetworkInterfaceId": "eni-0%s" % hexid("nat1", 16), "NetworkInterfaceOwnerId": ACCOUNT, "PrivateIpAddress": "10.12.1.12", "PublicIpv4Pool": "amazon", "NetworkBorderGroup": region, "Tags": [{"Key": "Name", "Value": "prod-euc1-nat-b"}]},
            {"PublicIp": "3.70.200.14", "AllocationId": "eipalloc-0cc3dd4ee5ff60718", "Domain": "vpc", "PublicIpv4Pool": "amazon", "NetworkBorderGroup": region, "Tags": [{"Key": "Name", "Value": "legacy-sftp (decommissioned 2025-05)"}]}]},
        "ec2:GetIpamDiscoveredPublicAddresses": {"IpamDiscoveredPublicAddresses": disc, "OldestSampleTime": "2026-12-03T06:00:00+00:00", "NextToken": "eyJ2IjoiMiIsImMiOiJ0cnVuY2F0ZWQgZm9yIGZpeHR1cmUifQ=="},
        "ec2:DescribeNatGateways": {"NatGateways": [{"NatGatewayId": "nat-0%s" % hexid("natgw%d" % i, 16), "SubnetId": pub_ids[i], "VpcId": vpc, "State": "available", "ConnectivityType": "public", "CreateTime": "2024-03-01T10:00:00+00:00",
                                                     "NatGatewayAddresses": [{"AllocationId": ["eipalloc-0aa1bb2cc3dd4ee5f", "eipalloc-0bb2cc3dd4ee5ff60"][i], "PublicIp": ["18.153.10.21", "18.153.10.22"][i], "IsPrimary": True, "Status": "succeeded"}]} for i in range(2)]},
        "eks:DescribeCluster": {"cluster": {"name": "prod-euc1", "version": "1.31", "status": "ACTIVE", "resourcesVpcConfig": {"vpcId": vpc, "subnetIds": [s["SubnetId"] for s in subnets if not s["MapPublicIpOnLaunch"]], "endpointPublicAccess": False, "endpointPrivateAccess": True}}},
        "cloudwatch:GetMetricData": {"MetricDataResults": [{"Id": "karpenter_nodes", "Label": "karpenter_nodes_total (Prometheus remote, daily max)", "StatusCode": "Complete",
                                     "Timestamps": [iso(dt("2026-10-01T00:00:00Z") + timedelta(days=i)) for i in range(61)],
                                     "Values": [round(21 + i * 0.04 + (3 if i >= 29 else 0) + rnd.uniform(-1, 1)) for i in range(61)]}], "Messages": []},
    }
    write_json(d, "aws.json", aws)
    tf = assumed_role("terraform-network-apply", "atlantis-3920", created="2026-10-30T09:50:00Z")
    ct = [ct_record("2026-10-30T10:02:14Z", "ec2.amazonaws.com", "CreateTags", region, tf, {"resourcesSet": {"items": [{"resourceId": s} for s in pub_ids]}, "tagSet": {"items": [{"key": "karpenter.sh/discovery", "value": "prod-euc1"}]}},
                    {"_return": True}, user_agent="APN/1.0 HashiCorp/1.0 Terraform/1.9.7 terraform-provider-aws/5.74.0")]
    kr = assumed_role("KarpenterControllerRole-prod-euc1", "1761818400000000000")
    for k in range(6):
        t = iso(dt("2026-10-30T11:00:00Z") + timedelta(hours=7 * k, minutes=13))
        sn = pub_ids[k % 3]
        ct.append(ct_record(t, "ec2.amazonaws.com", "CreateFleet", region, kr, {"CreateFleetRequest": {"Type": "instant", "TargetCapacitySpecification": {"TotalTargetCapacity": 1, "DefaultTargetCapacityType": "on-demand"},
                                "LaunchTemplateConfigs": {"LaunchTemplateSpecification": {"LaunchTemplateName": "karpenter.k8s.aws/9012273312004411", "Version": "$Latest"}, "Overrides": [{"InstanceType": "m6i.xlarge", "SubnetId": sn, "AvailabilityZone": "eu-central-1" + "abc"[k % 3]}], "tag": 1}}},
                            {"CreateFleetResponse": {"fleetInstanceSet": {"item": {"instanceIds": {"item": "i-0%s" % hexid("pubnode%d" % k, 16)}, "instanceType": "m6i.xlarge", "lifecycle": "on-demand"}}}}, user_agent="aws-sdk-go-v2/1.32.2 karpenter.sh-1.0.7"))
    write_jsonl(d, "cloudtrail.jsonl", ct)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "public-ipv4-in-use",
        "root_cause_category": "public-ipv4-in-use-charges",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "unassociated-elastic-ip",
        "root_cause_keywords": ["PublicIPv4:InUseAddress", "public subnets", "MapPublicIpOnLaunch", "karpenter.sh/discovery", "Karpenter nodes", "public IPv4 charge"],
        "affected_resources": ["subnet prod-euc1-public-a/b/c", "ec2nodeclass default (subnet selector)"],
        "must_cite_evidence": [
            "EUC1-PublicIPv4:InUseAddress grew from $40.15 (8,030 h) to $783.00 (156,600 h)",
            "CreateTags added karpenter.sh/discovery=prod-euc1 to the three public subnets on 2026-10-30",
            "public subnets have MapPublicIpOnLaunch true",
            "Karpenter launched nodes into public subnets; IPAM shows ec2-public-ip addresses on Karpenter instances"],
        "red_herrings": [
            "unassociated Elastic IP legacy-sftp (EUC1-PublicIPv4:IdleAddress, $3.60/month, unchanged since before October)",
            "EUC1-BoxUsage:m6i.xlarge growth (+$478, organic node growth)",
            "NAT gateway bytes went down, not up"],
        "remediation_keywords": ["remove karpenter.sh/discovery from public subnets", "subnetSelectorTerms tier=private", "MapPublicIpOnLaunch false", "replace nodes", "release the idle EIP"],
        "cloudsweep": {"top_spike_usage_type": "EUC1-PublicIPv4:InUseAddress", "top_spike_delta_usd": 742.85, "linked_detector_in_vocabulary": None,
                       "must_not_attribute": {"EUC1-PublicIPv4:InUseAddress": "unassociated-elastic-ip"},
                       "note": "Self-defined check shape. The only correct in-vocabulary waste finding is the idle EIP, and it must not be credited with the spike."},
    })


def cw_cardinality():
    d = fixture_dir(CAT, SCN, "cloudwatch-metric-cardinality")
    region = "us-west-2"
    rows = {
        "USW2-CW:MetricMonitorUsage": [(142.20, 474.0, "Metrics"), (3118.00, 11180.0, "Metrics")],
        "USW2-CW:Requests": [(3.10, 310000, "Requests"), (3.42, 342000, "Requests")],
        "USW2-DataProcessing-Bytes": [(402.50, 805.0, "GB"), (591.00, 1182.0, "GB")],
        "USW2-TimedStorage-ByteHrs": [(61.20, 2040.0, "GB-Mo"), (66.90, 2230.0, "GB-Mo")],
        "USW2-CW:AlarmMonitorUsage": [(28.40, 284.0, "Alarms"), (28.90, 289.0, "Alarms")],
        "USW2-InstanceUsage:db.r6g.xlarge": [(0.0, 0.0, "Hrs"), (612.00, 720.0, "Hrs")],
        "USW2-BoxUsage:c6i.2xlarge": [(2390.0, 7022.0, "Hrs"), (2412.5, 7088.0, "Hrs")],
        "USW2-NatGateway-Bytes": [(301.0, 6688.0, "GB"), (309.4, 6875.0, "GB")],
    }
    rnd = random.Random(8)
    metrics = []
    routes = ["/v1/orders/ord_%s/refund" % hexid("r%d" % i, 8) for i in range(30)] + ["/v1/customers/cus_%s/cards/card_%s" % (hexid("c%d" % i, 8), hexid("k%d" % i, 6)) for i in range(25)]
    for r in routes:
        for op in ("latency_ms", "error_count"):
            metrics.append({"Namespace": "Payments/SDK", "MetricName": op, "Dimensions": [{"Name": "Service", "Value": "payments-svc"}, {"Name": "Operation", "Value": "POST" if "refund" in r else "GET"},
                                                                                     {"Name": "Route", "Value": r}, {"Name": "CustomerTier", "Value": rnd.choice(["free", "pro", "enterprise"])}]})
    metrics.append({"Namespace": "Payments/SDK", "MetricName": "latency_ms", "Dimensions": [{"Name": "Service", "Value": "payments-svc"}, {"Name": "Operation", "Value": "POST"}, {"Name": "Route", "Value": "/v1/charges"}, {"Name": "CustomerTier", "Value": "pro"}]})
    days = [iso(dt("2026-10-01T00:00:00Z") + timedelta(days=i)) for i in range(61)]
    inc_pay = [round((4.1 + rnd.uniform(-0.3, 0.3) if i < 34 else 10.4 + rnd.uniform(-0.6, 0.6)) * 1e9) for i in range(61)]
    inc_rb = [round((1.3 if i < 40 else 2.7) * 1e9 + rnd.uniform(-1e8, 1e8)) for i in range(61)]
    aws = {
        "ce:GetCostAndUsage": ce(MONTHS, rows),
        "cloudwatch:ListMetrics": {"Metrics": metrics, "NextToken": "AQEBAHjIHf4Xc2Fd1o... (page 1 of many; ~11k metrics in Payments/SDK)"},
        "logs:DescribeLogGroups": {"logGroups": [
            {"logGroupName": "/aws/ecs/payments-svc", "creationTime": 1680000000000, "retentionInDays": 30, "metricFilterCount": 0, "arn": "arn:aws:logs:%s:%s:log-group:/aws/ecs/payments-svc:*" % (region, ACCOUNT), "storedBytes": 318002291102, "logGroupClass": "STANDARD"},
            {"logGroupName": "/aws/lambda/report-builder", "creationTime": 1690000000000, "metricFilterCount": 0, "arn": "arn:aws:logs:%s:%s:log-group:/aws/lambda/report-builder:*" % (region, ACCOUNT), "storedBytes": 90112003311, "logGroupClass": "STANDARD"},
            {"logGroupName": "/aws/ecs/orders-svc", "creationTime": 1680000000000, "retentionInDays": 30, "metricFilterCount": 2, "arn": "arn:aws:logs:%s:%s:log-group:/aws/ecs/orders-svc:*" % (region, ACCOUNT), "storedBytes": 120004411002, "logGroupClass": "STANDARD"}]},
        "cloudwatch:GetMetricData": {"MetricDataResults": [
            {"Id": "inc_payments", "Label": "AWS/Logs IncomingBytes LogGroupName=/aws/ecs/payments-svc (Sum, 1d)", "StatusCode": "Complete", "Timestamps": days, "Values": inc_pay},
            {"Id": "inc_reportbuilder", "Label": "AWS/Logs IncomingBytes LogGroupName=/aws/lambda/report-builder (Sum, 1d)", "StatusCode": "Complete", "Timestamps": days, "Values": inc_rb}], "Messages": []},
        "rds:DescribeDBInstances": {"DBInstances": [{"DBInstanceIdentifier": "ledger-reporting", "DBInstanceClass": "db.r6g.xlarge", "Engine": "postgres", "EngineVersion": "16.4", "DBInstanceStatus": "available",
                                                     "InstanceCreateTime": "2026-10-31T22:10:00+00:00", "MultiAZ": False, "AllocatedStorage": 500, "StorageType": "gp3",
                                                     "TagList": [{"Key": "project", "Value": "FIN-77 reporting replica (approved budget)"}, {"Key": "owner", "Value": "finance-eng"}]}]},
    }
    write_json(d, "aws.json", aws)
    emf = {"_aws": {"Timestamp": 1764158400123, "CloudWatchMetrics": [{"Namespace": "Payments/SDK", "Dimensions": [["Service", "Operation", "Route", "CustomerTier"]],
                                                                       "Metrics": [{"Name": "latency_ms", "Unit": "Milliseconds"}, {"Name": "error_count", "Unit": "Count"}]}]},
           "Service": "payments-svc", "Operation": "POST", "Route": "/v1/orders/ord_7f3a91c2/refund", "CustomerTier": "pro", "latency_ms": 142, "error_count": 0, "requestId": "req_%s" % hexid("req", 12)}
    L = [log("2026-11-04T15:20:00Z", "ci/github-actions/payments-svc", "info", "deploy payments-svc 4.12.0: bump payments-sdk 3.3.2 -> 3.4.0 ('per-route latency metrics via EMF, enabled by default')"),
         log("2026-11-26T12:00:00Z", "aws/ecs/payments-svc", "info", json.dumps(emf)),
         log("2026-11-10T09:00:00Z", "ci/github-actions/report-builder", "info", "deploy report-builder 2.0.0 (adds per-tenant progress logging)"),
         log("2026-10-31T22:05:00Z", "ci/terraform/finance", "info", "aws_db_instance.ledger_reporting created (FIN-77, approved)")]
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "cloudwatch-metric-cardinality",
        "root_cause_category": "custom-metric-cardinality-explosion",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "log-ingestion-spike",
        "root_cause_keywords": ["CW:MetricMonitorUsage", "custom metrics", "EMF", "Route dimension", "high cardinality", "payments-sdk 3.4.0", "Payments/SDK"],
        "affected_resources": ["namespace Payments/SDK", "service payments-svc"],
        "must_cite_evidence": [
            "USW2-CW:MetricMonitorUsage grew from 474 to 11,180 metrics ($142.20 -> $3,118.00)",
            "Payments/SDK metrics use a Route dimension that contains raw order, customer and card IDs",
            "payments-sdk 3.4.0 (deployed 2026-11-04) emits per-route metrics via EMF by default"],
        "red_herrings": [
            "/aws/ecs/payments-svc IncomingBytes up about 2.5x (part of the +$188 DataProcessing-Bytes delta; the EMF payload itself, not the main cost)",
            "/aws/lambda/report-builder ingestion doubled (small)",
            "new db.r6g.xlarge ledger-reporting instance (+$612, planned and approved)"],
        "remediation_keywords": ["remove the Route dimension", "route template instead of raw path", "disable per-route metrics", "bound dimension values", "metric count alarm"],
        "cloudsweep": {"top_spike_usage_type": "USW2-CW:MetricMonitorUsage", "top_spike_delta_usd": 2975.80, "linked_detector_in_vocabulary": None,
                       "must_not_attribute": {"USW2-CW:MetricMonitorUsage": "log-ingestion-spike", "USW2-InstanceUsage:db.r6g.xlarge": "rds-rightsizing"},
                       "note": "Self-defined check shape. log-ingestion-spike may honestly fire on /aws/ecs/payments-svc, but only for the DataProcessing-Bytes delta."},
    })


if __name__ == "__main__":
    public_ipv4()
    cw_cardinality()
