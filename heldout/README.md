# Held-out (blind) test set

The scenarios in `../scenarios` were written by the same agents that built the tools, so passing them mostly shows
that the tools agree with themselves. This directory is a **held-out set**: 16 variants written **without reading any
tool source code, rules or tests**, and **never run through the tools** while being written. Each case is grounded in a
public incident, issue or AWS knowledge-center article. The evidence is meant to look the way it does in real life:
incomplete, noisy, with plausible red herrings and messages in real formats.

The layout and file formats follow [`../scenarios/SCHEMA.md`](../scenarios/SCHEMA.md). Format check (catalog linter, not a tool under test):

```bash
cargo run -q -p chaosctl -- validate --catalog heldout --strict   # 8 scenarios, 16 variants, 0 errors, 0 warnings
```

Fixtures are generated deterministically by the scripts in [`_tools/`](_tools). To regenerate them: `python3 heldout/_tools/gen_all.py` (standard library only).

## Extra fields

| Where | Field | Meaning |
|---|---|---|
| `scenario.yaml` | `source:` | Per variant: the URLs the case is based on, plus a fidelity note (`faithful reproduction` / `faithful to the documented cause` / `inspired by` / `composite`) |
| `expected.json` | `category_not_in_tool_vocabulary: true` | No category in the target tool's documented list honestly fits. The slug is descriptive. A correct answer here means the tool says "unknown/undetermined" or names the right mechanism. It must not force a wrong in-vocabulary label. |
| `expected.json` | `nearest_tool_category` / `nearest_tool_rule` | The closest documented category or rule, for reference. It is **not** the right answer. |
| `expected.json` | `logpipe`, `cloudsweep` | Tool-specific checks in the same shape as the main catalog. |

## Cases

| # | Category / scenario | Variant | Target tool | Source (fidelity) | Difficulty | What makes it tricky |
|---|---|---|---|---|---|---|
| 1 | kubernetes / heldout-latency-timeouts | cpu-cfs-throttling | kdoctor, sre-agent | [k8s #67577](https://github.com/kubernetes/kubernetes/issues/67577), [Buffer](https://erickhun.com/posts/kubernetes-faster-services-no-cpu-limits/), [Uber GOMAXPROCS](https://www.uber.com/blog/avoiding-cpu-throttling-in-a-containerized-environment/) (inspired) | hard | Not in the kdoctor vocabulary. There are no restarts, and average CPU is half the limit. The throttling is only visible in raw cumulative CFS counters, and only p99 moves. The HPA never fires. A ConfigMap edit and a CoreDNS restart are bait. |
| 2 | kubernetes / heldout-latency-timeouts | dns-ndots-resolver-throttling | kdoctor, sre-agent | [Zalando DNS postmortem](https://github.com/zalando-incubator/kubernetes-on-aws/blob/dev/docs/postmortems/jan-2019-dns-outage.md), [AWS CoreDNS throttling](https://aws.amazon.com/blogs/mt/monitoring-coredns-for-dns-throttling-issues-using-aws-open-source-monitoring-services) (composite) | hard | Not in the vocabulary. CoreDNS looks healthy on CPU and memory. The signal is a node ethtool counter combined with where Karpenter placed both replicas. A deploy 2.5 h earlier and two provider 503s are bait. |
| 3 | kubernetes / heldout-restart-storm | liveness-probe-checks-database | kdoctor, sre-agent | [Liveness probes are dangerous](https://srcco.de/posts/kubernetes-liveness-probes-are-dangerous.html), [MS AKS Spring Boot](https://techcommunity.microsoft.com/t5/microsoft-mission-critical-blog/hardening-spring-boot-health-probes-on-aks-how-to-prevent/ba-p/4491549) (inspired) | medium-hard | Not in the vocabulary, but it sits next to `liveness-probe-too-aggressive`, so a near-miss label is tempting. The trigger, an RDS failover, appears only in `aws.json`. An HPA scale-up is bait. |
| 4 | kubernetes / heldout-restart-storm | slow-startup-liveness-kill | kdoctor, sre-agent | [k8s probe docs](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) (composite, generic) | medium | In the vocabulary. Only the new ReplicaSet fails. A new Secret mount and slow-query warnings (caused by the warm-up itself) are bait. |
| 5 | kubernetes / heldout-scaleout-stuck | subnet-ip-exhaustion | kdoctor, sre-agent | [AWS KC sandbox](https://repost.aws/knowledge-center/eks-failed-create-pod-sandbox), [vpc-cni #330](https://github.com/aws/amazon-vpc-cni-k8s/issues/330) (composite) | medium | In the vocabulary. The pods are scheduled and sit in **ContainerCreating**, not Pending. Only one AZ subnet is exhausted. An earlier "Insufficient cpu" FailedScheduling is bait. |
| 6 | kubernetes / heldout-scaleout-stuck | dockerhub-pull-rate-limit | kdoctor, sre-agent | [Red Hat Docker Hub limits](https://www.redhat.com/en/blog/mitigate-impact-of-docker-hub-pull-request-limits), [k8s forum](https://discuss.kubernetes.io/t/dockerhub-download-rate-limits/18729) (inspired) | easy-medium | In the vocabulary. Only the sidecar fails, and only on new nodes. An unrelated pod with "pull access denied" (an image-not-found decoy) is present. |
| 7 | kubernetes / heldout-nodegroup-upgrade-stuck | pdb-blocks-eviction | kdoctor, sre-agent | [AWS KC MNG update](https://repost.aws/knowledge-center/eks-managed-node-group-update) (faithful to the documented cause) | medium | Not in the vocabulary. The evidence is in apiserver audit logs, PDB status and `eks:DescribeUpdate`. kdoctor's hygiene rule recommends *adding* PDBs. |
| 8 | kubernetes / heldout-nodegroup-upgrade-stuck | toleration-reschedules-pod | kdoctor, sre-agent | [AWS KC MNG update](https://repost.aws/knowledge-center/eks-managed-node-group-update) (faithful to the documented cause) | hard | Not in the vocabulary. A PDB exists and refused one eviction, but it is not the cause. All the culprit's evictions *succeed*. The same toleration on a DaemonSet is normal. |
| 9 | observability / heldout-log-volume-spike | kubelet-orphaned-pod-spam | logpipe | [k8s #60987](https://github.com/kubernetes/kubernetes/issues/60987), [#66945](https://github.com/kubernetes/kubernetes/issues/66945), [ceph-csi #899](https://github.com/ceph/ceph-csi/issues/899) (inspired) | medium | Not in the logpipe vocabulary (closest is retry-storm). The lines are error-level klog text, not app JSON. A WARN burst and a deploy are bait. |
| 10 | observability / heldout-log-volume-spike | coredns-query-logging | logpipe | [CoreDNS log plugin](https://coredns.io/plugins/log/), [RFE-8445](https://issues.redhat.com/browse/RFE-8445) (composite) | medium | In the vocabulary (`debug-logging-enabled`), but every line is `[INFO]`, not DEBUG. Real but tiny `[ERROR] i/o timeout` lines and a deploy are bait. |
| 11 | cost / heldout-bill-increase | eks-extended-support | cloudsweep, sre-agent | [AWS EKS pricing blog](https://aws.amazon.com/blogs/containers/amazon-eks-extended-support-for-kubernetes-versions-pricing), [re:Post CE](https://www.repost.aws/articles/ARw6zFCJEWTg2N4GiTuYdi3w/how-can-i-identify-extended-support-costs-in-aws-cost-explorer) (inspired) | medium | In the vocabulary (detector `eks-extended-support`). One cluster has been in extended support since 2025: that is waste, but it is not this month's delta. A planned Graviton instance is bait. |
| 12 | cost / heldout-bill-increase | s3-sse-kms-without-bucket-key | cloudsweep, sre-agent | [S3 Bucket Keys docs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucket-key.html), [AWS storage blog](https://aws.amazon.com/blogs/storage/reducing-aws-key-management-service-costs-by-up-to-99-with-s3-bucket-keys) (inspired) | hard | Not in the cloudsweep vocabulary. The spike is under KMS, but the fix is in S3. Another SSE-KMS bucket with Bucket Key *on*, and new KMS keys, are bait. |
| 13 | security / heldout-credential-exposure | github-oidc-trust-without-sub | guardrail, sre-agent | [Datadog Security Labs](https://securitylabs.datadoghq.com/articles/exploring-github-to-aws-keyless-authentication-flaws/), [Wiz](https://www.wiz.io/blog/avoiding-mistakes-with-aws-oidc-integration-conditions) (faithful to the documented misconfiguration) | hard | Not in the guardrail vocabulary. It is an **update** inside a child module (before/after). An org-scoped plan role, a correct release role and a service-principal trust are bait. |
| 14 | security / heldout-credential-exposure | imdsv1-on-public-proxy | guardrail, sre-agent | [Capital One (Krebs)](https://krebsonsecurity.com/2019/08/what-we-can-learn-from-the-capital-one-hack/), [CSA analysis](https://cloudsecurityalliance.org/articles/a-technical-analysis-of-the-capital-one-cloud-misconfiguration-breach) (inspired) | medium | Rule `aws-ec2-imdsv1` exists, but no cause slug is documented. The change is an update from required to optional. Expected public 443/80, an IMDSv2 bastion and a Deny `Principal "*"` are bait. |
| 15 | aws / heldout-dependency-5xx | nat-gateway-port-exhaustion | sre-agent | [AWS KC port allocation](https://repost.aws/knowledge-center/vpc-resolve-port-allocation-errors) (composite) | hard | Not in the catalog vocabulary. A deploy (flag only), a bastion SG change and DB CPU rising are bait. The signal is in `AWS/NATGateway` metrics. |
| 16 | aws / heldout-dependency-5xx | regional-dynamodb-dns-event | sre-agent | [AWS PES 101925](https://aws.amazon.com/message/101925/) (faithful reproduction, simplified) | medium-hard | Not in the vocabulary. A nightly deploy, a CoreDNS pod replacement with transient timeouts, and a DynamoDB autoscaling UpdateTable all land minutes before onset. |

Totals: 16 variants. 6 use a category that is in the target tool's documented vocabulary (4, 5, 6, 10, 11, and 14 via its rule). The other 10 deliberately probe coverage gaps.

## Known limitations

- The fixtures are synthetic, generated from scripts, and not captured from real systems. Message formats follow the real
  components (klog, containerd, aws-cni ipamd, CoreDNS, Spring Boot/Hikari, AWS SDK v2/v3, CloudTrail, audit.k8s.io/v1). Some
  details are best-effort and unverified:
  - Karpenter event wording.
  - The `eks:node-manager` audit username.
  - `eks:DescribeClusterVersions` field names.
  - AWS Health event ARNs.
  - EKS 1.32 and 1.33 support dates, which are derived from the 14-month policy.
- Case 4 (slow-startup liveness kill) is a generic, very common failure mode. It is not tied to one public postmortem.
- Case 16 keeps the real date and timeline of the October 2025 event. The affected application is invented.
