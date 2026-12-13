"""Regenerate every held-out fixture deterministically: python3 heldout/_tools/gen_all.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_k8s_latency, gen_k8s_restarts, gen_k8s_scaleout, gen_k8s_nodegroup, gen_logs, gen_cost, gen_security, gen_aws

gen_k8s_latency.cpu_throttling(); gen_k8s_latency.dns_throttling()
gen_k8s_restarts.liveness_db(); gen_k8s_restarts.slow_startup()
gen_k8s_scaleout.subnet_exhaustion(); gen_k8s_scaleout.dockerhub()
gen_k8s_nodegroup.pdb_blocks(); gen_k8s_nodegroup.toleration()
gen_logs.kubelet_spam(); gen_logs.coredns_log()
gen_cost.eks_extended(); gen_cost.kms_bucket_key()
gen_security.oidc(); gen_security.imds()
gen_aws.nat_ports(); gen_aws.ddb_dns()
print("ok")
