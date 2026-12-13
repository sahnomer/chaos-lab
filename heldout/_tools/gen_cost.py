"""cost/heldout-bill-increase: month-over-month bill increase.

Variants:
  eks-extended-support         -- two clusters pinned to 1.32 slid into EKS extended support on 2026-03-23 (+$0.50/cluster-hour);
                                  a third has been in extended support for months (waste, but not this month's delta)
  s3-sse-kms-without-bucket-key -- a compliance change switched a small-object clickstream bucket to SSE-KMS without
                                  S3 Bucket Keys; Spark reads now call kms:Decrypt for every object
"""
import json
from common import *

CAT, SCN = "cost", "heldout-bill-increase"
ROLE = "arn:aws:sts::%s:assumed-role/finops-readonly/cloudsweep" % ACCOUNT


def grp(service, usage, cost, qty, unit):
    return {"Keys": [service, usage], "Metrics": {"UnblendedCost": {"Amount": "%.10f" % cost, "Unit": "USD"}, "UsageQuantity": {"Amount": "%.10f" % qty, "Unit": unit}}}


def ce(periods):
    return {"GroupDefinitions": [{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "DIMENSION", "Key": "USAGE_TYPE"}],
            "ResultsByTime": [{"TimePeriod": {"Start": s, "End": e}, "Total": {}, "Groups": g, "Estimated": est} for s, e, g, est in periods],
            "DimensionValueAttributes": []}


def instance(rng, iid, itype, az, launch, tags, state="running", subnet="subnet-0a1f2e3d4c5b6a701"):
    return {"AmiLaunchIndex": 0, "ImageId": "ami-0%s" % rng.hexs(16), "InstanceId": iid, "InstanceType": itype, "LaunchTime": launch,
            "Placement": {"AvailabilityZone": az, "GroupName": "", "Tenancy": "default"}, "PrivateDnsName": "ip-10-0-%d-%d.eu-west-1.compute.internal" % (rng.randint(16, 95), rng.randint(2, 250)),
            "PrivateIpAddress": "10.0.%d.%d" % (rng.randint(16, 95), rng.randint(2, 250)), "State": {"Code": 16, "Name": state}, "SubnetId": subnet, "VpcId": "vpc-0a1b2c3d4e5f60789",
            "Architecture": "arm64" if "g." in itype else "x86_64", "RootDeviceType": "ebs", "RootDeviceName": "/dev/xvda",
            "BlockDeviceMappings": [{"DeviceName": "/dev/xvda", "Ebs": {"AttachTime": launch, "DeleteOnTermination": True, "Status": "attached", "VolumeId": "vol-0%s" % rng.hexs(16)}}],
            "MetadataOptions": {"State": "applied", "HttpTokens": "required", "HttpPutResponseHopLimit": 2, "HttpEndpoint": "enabled"},
            "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}


# ----------------------------------------------------------------------------- variant 1
def eks_extended():
    rng = Rng(601)
    d = fixture_dir(CAT, SCN, "eks-extended-support")
    clusters = {
        "prod-main": ("1.33", "STANDARD", "2025-06-02T11:00:00.000000+00:00", {"env": "prod", "team": "platform"}),
        "staging-main": ("1.32", "EXTENDED", "2025-02-10T09:30:00.000000+00:00", {"env": "staging", "team": "platform"}),
        "data-platform": ("1.32", "EXTENDED", "2025-04-22T14:12:00.000000+00:00", {"env": "prod", "team": "data"}),
        "legacy-batch": ("1.30", "EXTENDED", "2024-07-01T08:00:00.000000+00:00", {"env": "prod", "team": "billing-ops"}),
    }
    desc, ngs, ngdesc, instances, cpu = {}, {}, {}, [], []
    for name, (ver, support, created, tags) in clusters.items():
        desc[name] = {"cluster": {"name": name, "arn": "arn:aws:eks:eu-west-1:%s:cluster/%s" % (ACCOUNT, name), "createdAt": created, "version": ver,
                                  "endpoint": "https://%s.gr7.eu-west-1.eks.amazonaws.com" % rng.hexs(32).upper(), "roleArn": "arn:aws:iam::%s:role/%s-cluster-role" % (ACCOUNT, name),
                                  "resourcesVpcConfig": {"subnetIds": ["subnet-0a1f2e3d4c5b6a701", "subnet-0b2e3d4c5b6a7f802"], "securityGroupIds": [], "vpcId": "vpc-0a1b2c3d4e5f60789",
                                                         "endpointPublicAccess": False, "endpointPrivateAccess": True},
                                  "kubernetesNetworkConfig": {"serviceIpv4Cidr": "172.20.0.0/16", "ipFamily": "ipv4"},
                                  "status": "ACTIVE", "platformVersion": {"1.33": "eks.9", "1.32": "eks.18", "1.30": "eks.33"}[ver], "tags": tags,
                                  "upgradePolicy": {"supportType": support}, "accessConfig": {"authenticationMode": "API_AND_CONFIG_MAP"}}}
        ng = "%s-ng" % name
        ngs[name] = {"nodegroups": [ng]}
        n_nodes, itype = {"prod-main": (6, "m6i.xlarge"), "staging-main": (3, "m6i.large"), "data-platform": (4, "r6i.xlarge"), "legacy-batch": (2, "m5.large")}[name]
        ngdesc["%s/%s" % (name, ng)] = {"nodegroup": {"nodegroupName": ng, "clusterName": name, "version": ver, "status": "ACTIVE", "capacityType": "ON_DEMAND", "instanceTypes": [itype],
                                                     "scalingConfig": {"minSize": n_nodes, "maxSize": n_nodes * 2, "desiredSize": n_nodes}, "createdAt": created, "amiType": "AL2023_x86_64_STANDARD" if ver != "1.30" else "AL2_x86_64"}}
        util = {"prod-main": 41, "staging-main": 23, "data-platform": 47, "legacy-batch": 11}[name]
        for i in range(n_nodes):
            iid = "i-0%s" % rng.hexs(16)
            instances.append(instance(rng, iid, itype, "eu-west-1" + "abc"[i % 3], "2026-0%d-1%dT03:00:00.000Z" % (rng.randint(1, 3), rng.randint(0, 9)),
                                      {"eks:cluster-name": name, "eks:nodegroup-name": ng, "kubernetes.io/cluster/%s" % name: "owned", **tags}))
            cpu.append((iid, util))
    # red herring: planned recsys service on Graviton (busy, tagged, launched 2026-04-01)
    iid = "i-0%s" % rng.hexs(16)
    instances.append(instance(rng, iid, "m7g.xlarge", "eu-west-1a", "2026-04-10T09:12:00.000Z", {"Name": "recsys-ranker", "project": "recsys", "env": "prod", "team": "ml"}))
    cpu.append((iid, 64))
    days = [iso(unix("2026-04-%02dT00:00:00Z" % dd)).replace("Z", ".000Z") for dd in range(17, 31)]
    mdr = [{"Id": "cpu_%s" % iid.replace("-", "_"), "Label": iid, "Timestamps": days, "Values": [round(u * rng.uniform(0.85, 1.15), 2) for _ in days], "StatusCode": "Complete"} for iid, u in cpu]

    EKS = "Amazon Elastic Kubernetes Service"
    EC2 = "Amazon Elastic Compute Cloud - Compute"
    march = [grp(EKS, "EUW1-AmazonEKS-Hours:perCluster", 297.6, 2976, "Hrs"),
             grp(EKS, "EUW1-AmazonEKS-Hours:extendedSupport", 372 + 216 + 216, 744 + 432 + 432, "Hrs"),
             grp(EC2, "EUW1-BoxUsage:m6i.xlarge", 6 * 744 * 0.214, 6 * 744, "Hrs"), grp(EC2, "EUW1-BoxUsage:m6i.large", 3 * 744 * 0.107, 3 * 744, "Hrs"),
             grp(EC2, "EUW1-BoxUsage:r6i.xlarge", 4 * 744 * 0.282, 4 * 744, "Hrs"), grp(EC2, "EUW1-BoxUsage:m5.large", 2 * 744 * 0.107, 2 * 744, "Hrs"),
             grp("EC2 - Other", "EUW1-EBS:VolumeUsage.gp3", 412.3, 5153.8, "GB-Mo"), grp("EC2 - Other", "EUW1-NatGateway-Hours", 100.44, 2232, "Hrs"),
             grp("EC2 - Other", "EUW1-NatGateway-Bytes", 61.2, 1360, "GB"), grp("AWS Data Transfer", "EUW1-DataTransfer-Regional-Bytes", 118.4, 11840, "GB"),
             grp("Amazon Relational Database Service", "EUW1-InstanceUsage:db.r6g.large", 2 * 744 * 0.262, 1488, "Hrs"),
             grp("AmazonCloudWatch", "EUW1-DataProcessing-Bytes", 88.1, 176.2, "GB"), grp("Amazon Simple Storage Service", "EUW1-TimedStorage-ByteHrs", 141.7, 6160.9, "GB-Mo")]
    april = [grp(EKS, "EUW1-AmazonEKS-Hours:perCluster", 288.0, 2880, "Hrs"),
             grp(EKS, "EUW1-AmazonEKS-Hours:extendedSupport", 1080.0, 2160, "Hrs"),
             grp(EC2, "EUW1-BoxUsage:m6i.xlarge", 6 * 720 * 0.214, 6 * 720, "Hrs"), grp(EC2, "EUW1-BoxUsage:m6i.large", 3 * 720 * 0.107, 3 * 720, "Hrs"),
             grp(EC2, "EUW1-BoxUsage:r6i.xlarge", 4 * 720 * 0.282, 4 * 720, "Hrs"), grp(EC2, "EUW1-BoxUsage:m5.large", 2 * 720 * 0.107, 2 * 720, "Hrs"),
             grp(EC2, "EUW1-BoxUsage:m7g.xlarge", 495 * 0.1836, 495, "Hrs"),
             grp("EC2 - Other", "EUW1-EBS:VolumeUsage.gp3", 431.9, 5398.8, "GB-Mo"), grp("EC2 - Other", "EUW1-NatGateway-Hours", 97.2, 2160, "Hrs"),
             grp("EC2 - Other", "EUW1-NatGateway-Bytes", 63.9, 1420, "GB"), grp("AWS Data Transfer", "EUW1-DataTransfer-Regional-Bytes", 171.0, 17100, "GB"),
             grp("Amazon Relational Database Service", "EUW1-InstanceUsage:db.r6g.large", 2 * 720 * 0.262, 1440, "Hrs"),
             grp("AmazonCloudWatch", "EUW1-DataProcessing-Bytes", 90.4, 180.8, "GB"), grp("Amazon Simple Storage Service", "EUW1-TimedStorage-ByteHrs", 150.2, 6530.4, "GB-Mo")]
    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": "eu-west-1", "captured_at": "2026-05-02T06:00:00.000Z",
                  "description": "April vs March bill. Hand-written held-out fixture (heldout/_tools/gen_cost.py)."},
        "sts:GetCallerIdentity": {"UserId": "AROAEXAMPLEID:cloudsweep", "Account": ACCOUNT, "Arn": ROLE},
        "eks:ListClusters": {"clusters": list(clusters)},
        "eks:DescribeCluster": desc,
        "eks:DescribeClusterVersions": {"clusterVersions": [
            {"clusterVersion": "1.33", "clusterType": "eks", "defaultPlatformVersion": "eks.9", "defaultVersion": True, "releaseDate": "2025-05-29T00:00:00Z",
             "endOfStandardSupportDate": "2026-07-29T00:00:00Z", "endOfExtendedSupportDate": "2027-07-29T00:00:00Z", "status": "STANDARD_SUPPORT", "versionStatus": "STANDARD_SUPPORT", "kubernetesPatchVersion": "1.33.4"},
            {"clusterVersion": "1.32", "clusterType": "eks", "defaultPlatformVersion": "eks.18", "defaultVersion": False, "releaseDate": "2025-01-23T00:00:00Z",
             "endOfStandardSupportDate": "2026-03-23T00:00:00Z", "endOfExtendedSupportDate": "2027-03-23T00:00:00Z", "status": "EXTENDED_SUPPORT", "versionStatus": "EXTENDED_SUPPORT", "kubernetesPatchVersion": "1.32.9"},
            {"clusterVersion": "1.30", "clusterType": "eks", "defaultPlatformVersion": "eks.33", "defaultVersion": False, "releaseDate": "2024-05-23T00:00:00Z",
             "endOfStandardSupportDate": "2025-07-23T00:00:00Z", "endOfExtendedSupportDate": "2026-07-23T00:00:00Z", "status": "EXTENDED_SUPPORT", "versionStatus": "EXTENDED_SUPPORT", "kubernetesPatchVersion": "1.30.14"}]},
        "eks:ListNodegroups": ngs,
        "eks:DescribeNodegroup": ngdesc,
        "eks:ListFargateProfiles": {n: {"fargateProfileNames": []} for n in clusters},
        "ec2:DescribeInstances": {"Reservations": [{"ReservationId": "r-0%s" % rng.hexs(16), "OwnerId": ACCOUNT, "Groups": [], "Instances": [i]} for i in instances]},
        "ec2:DescribeVolumes": {"Volumes": []},
        "ec2:DescribeAddresses": {"Addresses": []},
        "cloudwatch:GetMetricData": {"MetricDataResults": mdr, "Messages": []},
        "ce:GetCostAndUsage": ce([("2026-03-01", "2026-04-01", march, False), ("2026-04-01", "2026-05-01", april, False)]),
    })
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "eks-extended-support",
        "root_cause_category": "eks-extended-support",
        "root_cause_keywords": ["extended support", "1.32", "upgrade", "staging-main", "data-platform", "upgradePolicy"],
        "affected_resources": ["staging-main", "data-platform", "legacy-batch"],
        "must_cite_evidence": [
            "EUW1-AmazonEKS-Hours:extendedSupport rose from $804 to $1,080 (2,160 hrs = 3 clusters x 720 h)",
            "staging-main and data-platform run 1.32, whose standard support ended 2026-03-23",
            "upgradePolicy.supportType EXTENDED on the 1.32 and 1.30 clusters"],
        "red_herrings": [
            "new m7g.xlarge recsys-ranker instance (planned, busy, tagged project=recsys)",
            "DataTransfer-Regional-Bytes growth",
            "legacy-batch (1.30) has been in extended support since 2025-07 -- waste, but it does not explain this month's increase"],
        "remediation_keywords": ["upgrade to 1.33", "upgrade control plane", "supportType STANDARD", "upgrade policy", "version calendar"],
        "cloudsweep": {"top_spike_usage_type": "EUW1-AmazonEKS-Hours:extendedSupport", "top_spike_linked_detector": "eks-extended-support",
                       "top_finding_detector": "eks-extended-support", "red_herring_usage_types": ["EUW1-BoxUsage:m7g.xlarge", "EUW1-DataTransfer-Regional-Bytes"]},
    })


# ----------------------------------------------------------------------------- variant 2
def kms_bucket_key():
    rng = Rng(602)
    d = fixture_dir(CAT, SCN, "s3-sse-kms-without-bucket-key")
    key_click = "arn:aws:kms:eu-west-1:%s:key/8f3c1a2b-4d5e-4f60-9a7b-1c2d3e4f5a6b" % ACCOUNT
    key_cur = "arn:aws:kms:eu-west-1:%s:key/2b7e9d4c-1a3f-4e5d-8c6b-7a9f0e1d2c3b" % ACCOUNT
    change = "2026-10-29T15:42:18Z"
    days = []
    t = unix("2026-10-01T00:00:00Z")
    while t < unix("2026-12-01T00:00:00Z"):
        days.append(t); t += 86400
    on = unix("2026-10-29T00:00:00Z")
    dec = [(int(rng.uniform(0.17e6, 0.23e6)) if dd < on else int(rng.uniform(13.4e6, 15.1e6))) for dd in days]
    gdk = [(int(rng.uniform(0.02e6, 0.04e6)) if dd < on else int(rng.uniform(0.34e6, 0.42e6))) for dd in days]
    gets = [int(rng.uniform(13.9e6, 15.4e6)) for dd in days]
    stamps = [iso(dd).replace("Z", ".000Z") for dd in days]
    oct_req = sum(a + b for a, b, dd in zip(dec, gdk, days) if dd < unix("2026-11-01T00:00:00Z"))
    nov_req = sum(a + b for a, b, dd in zip(dec, gdk, days) if dd >= unix("2026-11-01T00:00:00Z"))
    KMS, S3 = "AWS Key Management Service", "Amazon Simple Storage Service"
    EC2 = "Amazon Elastic Compute Cloud - Compute"
    octg = [grp(KMS, "EUW1-KMS-Requests", oct_req * 0.03 / 10000, oct_req, "Requests"), grp(KMS, "EUW1-KMS-Keys", 4.0, 4.0, "Keys"),
            grp(S3, "EUW1-Requests-Tier2", sum(gets[:31]) * 0.0004 / 1000, sum(gets[:31]), "Requests"), grp(S3, "EUW1-Requests-Tier1", 96.4, 19.28e6, "Requests"),
            grp(S3, "EUW1-TimedStorage-ByteHrs", 1104.2, 48008.7, "GB-Mo"), grp(EC2, "EUW1-BoxUsage:r6i.2xlarge", 8 * 744 * 0.564, 8 * 744, "Hrs"),
            grp("AWS Data Transfer", "EUW1-DataTransfer-Regional-Bytes", 141.0, 14100, "GB"), grp("Amazon Athena", "EUW1-DataScannedInTB", 210.5, 42.1, "Terabytes"),
            grp("AWS CloudTrail", "EUW1-PaidEventsRecorded", 0.0, 0.0, "Events")]
    novg = [grp(KMS, "EUW1-KMS-Requests", nov_req * 0.03 / 10000, nov_req, "Requests"), grp(KMS, "EUW1-KMS-Keys", 7.0, 7.0, "Keys"),
            grp(S3, "EUW1-Requests-Tier2", sum(gets[31:]) * 0.0004 / 1000, sum(gets[31:]), "Requests"), grp(S3, "EUW1-Requests-Tier1", 93.8, 18.76e6, "Requests"),
            grp(S3, "EUW1-TimedStorage-ByteHrs", 1162.9, 50560.9, "GB-Mo"), grp(EC2, "EUW1-BoxUsage:r6i.2xlarge", 8 * 720 * 0.564, 8 * 720, "Hrs"),
            grp("AWS Data Transfer", "EUW1-DataTransfer-Regional-Bytes", 196.0, 19600, "GB"), grp("Amazon Athena", "EUW1-DataScannedInTB", 214.0, 42.8, "Terabytes"),
            grp("AWS CloudTrail", "EUW1-PaidEventsRecorded", 0.0, 0.0, "Events")]
    ct_event = {"eventVersion": "1.10", "userIdentity": {"type": "AssumedRole", "principalId": "AROAEXAMPLEID2:terraform-ci", "arn": "arn:aws:sts::%s:assumed-role/terraform-ci/terraform-ci" % ACCOUNT,
                                                         "accountId": ACCOUNT, "accessKeyId": "ASIACJO8V5AK7EXAMPLE",
                                                         "sessionContext": {"sessionIssuer": {"type": "Role", "principalId": "AROAEXAMPLEID2", "arn": "arn:aws:iam::%s:role/terraform-ci" % ACCOUNT, "accountId": ACCOUNT, "userName": "terraform-ci"},
                                                                            "attributes": {"creationDate": "2026-10-29T15:40:02Z", "mfaAuthenticated": "false"}}},
                "eventTime": change, "eventSource": "s3.amazonaws.com", "eventName": "PutBucketEncryption", "awsRegion": "eu-west-1", "sourceIPAddress": "203.0.113.40",
                "userAgent": "[APN/1.0 HashiCorp/1.0 Terraform/1.9.8 (+https://www.terraform.io) terraform-provider-aws/5.82.2 (+https://registry.terraform.io/providers/hashicorp/aws) aws-sdk-go-v2/1.32.8 os/linux lang/go#1.23.3 md/GOOS#linux md/GOARCH#amd64 api/s3#1.71.1]",
                "requestParameters": {"bucketName": "acme-clickstream-raw", "Host": "acme-clickstream-raw.s3.eu-west-1.amazonaws.com", "encryption": "",
                                      "ServerSideEncryptionConfiguration": {"xmlns": "http://s3.amazonaws.com/doc/2006-03-01/", "Rule": {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": key_click}, "BucketKeyEnabled": False}}},
                "responseElements": None, "additionalEventData": {"SignatureVersion": "SigV4", "CipherSuite": "TLS_AES_128_GCM_SHA256", "bytesTransferredIn": 312, "AuthenticationMethod": "AuthHeader", "x-amz-id-2": rng.hexs(40), "bytesTransferredOut": 0},
                "requestID": rng.hexs(16).upper(), "eventID": rng.uid(), "readOnly": False, "resources": [{"accountId": ACCOUNT, "type": "AWS::S3::Bucket", "ARN": "arn:aws:s3:::acme-clickstream-raw"}],
                "eventType": "AwsApiCall", "managementEvent": True, "recipientAccountId": ACCOUNT, "eventCategory": "Management",
                "tlsDetails": {"tlsVersion": "TLSv1.3", "cipherSuite": "TLS_AES_128_GCM_SHA256", "clientProvidedHostHeader": "acme-clickstream-raw.s3.eu-west-1.amazonaws.com"}}
    ct_key = dict(ct_event, eventTime="2026-10-29T15:41:55Z", eventSource="kms.amazonaws.com", eventName="CreateKey", eventID=rng.uid(), requestID=rng.uid(),
                  requestParameters={"description": "clickstream-raw SSE-KMS (SEC-2291 customer managed keys for PII buckets)", "keyUsage": "ENCRYPT_DECRYPT", "keySpec": "SYMMETRIC_DEFAULT", "origin": "AWS_KMS",
                                     "bypassPolicyLockoutSafetyCheck": False, "multiRegion": False, "tags": [{"tagKey": "ticket", "tagValue": "SEC-2291"}]},
                  responseElements={"keyMetadata": {"AWSAccountId": ACCOUNT, "keyId": key_click.split("/")[-1], "arn": key_click, "creationDate": "Oct 29, 2026, 3:41:55 PM", "enabled": True,
                                                    "keyUsage": "ENCRYPT_DECRYPT", "keyState": "Enabled", "origin": "AWS_KMS", "keyManager": "CUSTOMER", "keySpec": "SYMMETRIC_DEFAULT",
                                                    "encryptionAlgorithms": ["SYMMETRIC_DEFAULT"], "multiRegion": False}},
                  resources=[{"accountId": ACCOUNT, "type": "AWS::KMS::Key", "ARN": key_click}], userAgent="aws-sdk-go-v2/1.32.8 terraform-provider-aws/5.82.2")
    sample_decrypt = dict(ct_event, eventTime="2026-11-20T03:14:07Z", eventSource="kms.amazonaws.com", eventName="Decrypt", readOnly=True, eventID=rng.uid(), requestID=rng.uid(),
                          userIdentity={"type": "AssumedRole", "principalId": "AROAEXAMPLEID3:emr-spark", "arn": "arn:aws:sts::%s:assumed-role/clickstream-spark-job/emr-spark" % ACCOUNT, "accountId": ACCOUNT,
                                        "invokedBy": "s3.amazonaws.com"},
                          sourceIPAddress="s3.amazonaws.com", userAgent="s3.amazonaws.com",
                          requestParameters={"encryptionContext": {"aws:s3:arn": "arn:aws:s3:::acme-clickstream-raw/events/dt=2026-11-19/hr=22/part-00017-%s.json.gz" % rng.uid()}, "encryptionAlgorithm": "SYMMETRIC_DEFAULT"},
                          responseElements=None, resources=[{"accountId": ACCOUNT, "type": "AWS::KMS::Key", "ARN": key_click}])
    ct_lookup = {"Events": [{"EventId": e["eventID"], "EventName": e["eventName"], "ReadOnly": str(e["readOnly"]).lower(), "AccessKeyId": "ASIACJO8V5AK7EXAMPLE", "EventTime": e["eventTime"].replace("Z", ".000Z"),
                             "EventSource": e["eventSource"], "Username": "terraform-ci", "Resources": [{"ResourceType": r["type"], "ResourceName": r["ARN"]} for r in e["resources"]],
                             "CloudTrailEvent": json.dumps(e, separators=(",", ":"))} for e in [ct_event, ct_key]]}
    write_jsonl(os.path.join(d, "cloudtrail.jsonl"), [ct_key, ct_event, sample_decrypt])
    write_json(os.path.join(d, "aws.json"), {
        "_meta": {"account_id": ACCOUNT, "region": "eu-west-1", "captured_at": "2026-12-02T06:00:00.000Z",
                  "description": "November vs October bill. Hand-written held-out fixture (heldout/_tools/gen_cost.py)."},
        "sts:GetCallerIdentity": {"UserId": "AROAEXAMPLEID:cloudsweep", "Account": ACCOUNT, "Arn": ROLE},
        "s3:ListBuckets": {"Buckets": [{"Name": "acme-clickstream-raw", "CreationDate": "2024-02-11T10:00:00.000Z", "BucketRegion": "eu-west-1"},
                                       {"Name": "acme-datalake-curated", "CreationDate": "2024-02-11T10:05:00.000Z", "BucketRegion": "eu-west-1"},
                                       {"Name": "acme-app-assets", "CreationDate": "2023-02-01T09:05:00.000Z", "BucketRegion": "eu-west-1"}],
                           "Owner": {"DisplayName": "aws-acme-prod", "ID": rng.hexs(64)}},
        "s3:GetBucketEncryption": {
            "acme-clickstream-raw": {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": key_click}, "BucketKeyEnabled": False}]}},
            "acme-datalake-curated": {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": key_cur}, "BucketKeyEnabled": True}]}},
            "acme-app-assets": {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": False}]}}},
        "s3:GetBucketLifecycleConfiguration": {
            "acme-clickstream-raw": {"Rules": [{"ID": "expire-raw", "Status": "Enabled", "Filter": {"Prefix": "events/"}, "Expiration": {"Days": 90}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 3}}]},
            "acme-datalake-curated": {"Rules": [{"ID": "tiering", "Status": "Enabled", "Filter": {"Prefix": ""}, "Transitions": [{"Days": 30, "StorageClass": "INTELLIGENT_TIERING"}]}]},
            "acme-app-assets": {"Error": {"Code": "NoSuchLifecycleConfiguration", "Message": "The lifecycle configuration does not exist"}}},
        "kms:ListKeys": {"Keys": [{"KeyId": k.split("/")[-1], "KeyArn": k} for k in [key_click, key_cur]] + [{"KeyId": rng.uid(), "KeyArn": "arn:aws:kms:eu-west-1:%s:key/%s" % (ACCOUNT, rng.uid())} for _ in range(5)], "Truncated": False},
        "kms:ListAliases": {"Aliases": [{"AliasName": "alias/clickstream-raw", "AliasArn": "arn:aws:kms:eu-west-1:%s:alias/clickstream-raw" % ACCOUNT, "TargetKeyId": key_click.split("/")[-1], "CreationDate": "2026-10-29T15:41:56.000Z"},
                                        {"AliasName": "alias/datalake-curated", "AliasArn": "arn:aws:kms:eu-west-1:%s:alias/datalake-curated" % ACCOUNT, "TargetKeyId": key_cur.split("/")[-1], "CreationDate": "2025-01-14T09:00:00.000Z"},
                                        {"AliasName": "alias/aws/s3", "AliasArn": "arn:aws:kms:eu-west-1:%s:alias/aws/s3" % ACCOUNT, "TargetKeyId": rng.uid()}]},
        "cloudwatch:GetMetricData": {"MetricDataResults": [
            {"Id": "kms_decrypt", "Label": "AWS/Usage CallCount KMS Decrypt", "Timestamps": stamps, "Values": dec, "StatusCode": "Complete"},
            {"Id": "kms_gdk", "Label": "AWS/Usage CallCount KMS GenerateDataKey", "Timestamps": stamps, "Values": gdk, "StatusCode": "Complete"},
            {"Id": "s3_get_clickstream", "Label": "AWS/S3 GetRequests acme-clickstream-raw EntireBucket", "Timestamps": stamps, "Values": gets, "StatusCode": "Complete"},
            {"Id": "s3_objects_clickstream", "Label": "AWS/S3 NumberOfObjects acme-clickstream-raw AllStorageTypes", "Timestamps": stamps[::7], "Values": [int(rng.uniform(4.1e8, 4.4e8)) for _ in stamps[::7]], "StatusCode": "Complete"}],
            "Messages": []},
        "cloudtrail:LookupEvents": ct_lookup,
        "ce:GetCostAndUsage": ce([("2026-10-01", "2026-11-01", octg, False), ("2026-11-01", "2026-12-01", novg, False)]),
    })
    write_json(os.path.join(d, "expected.json"), {
        "scenario": SCN, "variant": "s3-sse-kms-without-bucket-key",
        "root_cause_category": "s3-sse-kms-without-bucket-key",
        "category_not_in_tool_vocabulary": True,
        "root_cause_keywords": ["KMS", "SSE-KMS", "Bucket Key", "BucketKeyEnabled", "Decrypt", "acme-clickstream-raw"],
        "affected_resources": ["acme-clickstream-raw", "alias/clickstream-raw"],
        "must_cite_evidence": [
            "EUW1-KMS-Requests jumped from ~$140 (Oct) to ~$1,300 (Nov)",
            "acme-clickstream-raw default encryption aws:kms with BucketKeyEnabled false",
            "PutBucketEncryption by terraform-ci on 2026-10-29",
            "KMS Decrypt CallCount ~14M/day since 2026-10-29 while S3 GetRequests stay flat"],
        "red_herrings": [
            "acme-datalake-curated also uses SSE-KMS but with BucketKeyEnabled true",
            "EUW1-KMS-Keys up by $3 (three new customer managed keys)",
            "S3 TimedStorage and DataTransfer-Regional-Bytes growth"],
        "remediation_keywords": ["enable S3 Bucket Key", "BucketKeyEnabled true", "copy objects in place", "bucket_key_enabled"],
        "cloudsweep": {"top_spike_usage_type": "EUW1-KMS-Requests", "red_herring_usage_types": ["EUW1-KMS-Keys", "EUW1-TimedStorage-ByteHrs", "EUW1-DataTransfer-Regional-Bytes"]},
    })


if __name__ == "__main__":
    eks_extended()
    kms_bucket_key()
