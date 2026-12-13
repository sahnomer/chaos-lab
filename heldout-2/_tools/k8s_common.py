"""Small builders that emit real Kubernetes object JSON shapes."""
import copy
from common import uid, hexid


def deployment(ns, name, template_spec, labels, revision, replicas, created, status, annotations=None,
               generation=None, strategy=None, managed_by="Helm", extra_meta=None):
    ann = {"deployment.kubernetes.io/revision": str(revision)}
    if annotations:
        ann.update(annotations)
    meta = {"name": name, "namespace": ns, "uid": uid(ns + name), "generation": generation or revision,
            "creationTimestamp": created, "labels": dict(labels, **{"app.kubernetes.io/managed-by": managed_by}),
            "annotations": ann}
    if extra_meta:
        meta.update(extra_meta)
    return {
        "apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta,
        "spec": {"replicas": replicas, "revisionHistoryLimit": 10,
                 "selector": {"matchLabels": {"app.kubernetes.io/name": labels["app.kubernetes.io/name"]}},
                 "strategy": strategy or {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": "25%"}},
                 "template": {"metadata": {"labels": copy.deepcopy(labels)}, "spec": copy.deepcopy(template_spec)}},
        "status": status,
    }


def replicaset(ns, deploy_name, pod_hash, revision, template_spec, labels, created, replicas, ready,
               change_cause=None, extra_ann=None):
    lab = dict(labels, **{"pod-template-hash": pod_hash})
    ann = {"deployment.kubernetes.io/revision": str(revision), "deployment.kubernetes.io/desired-replicas": str(max(replicas, 1)),
           "deployment.kubernetes.io/max-replicas": str(max(replicas, 1) + 1)}
    if change_cause:
        ann["kubernetes.io/change-cause"] = change_cause
    if extra_ann:
        ann.update(extra_ann)
    return {
        "apiVersion": "apps/v1", "kind": "ReplicaSet",
        "metadata": {"name": "%s-%s" % (deploy_name, pod_hash), "namespace": ns, "uid": uid(ns + deploy_name + pod_hash),
                     "creationTimestamp": created, "labels": lab, "annotations": ann,
                     "ownerReferences": [{"apiVersion": "apps/v1", "kind": "Deployment", "name": deploy_name,
                                          "uid": uid(ns + deploy_name), "controller": True, "blockOwnerDeletion": True}]},
        "spec": {"replicas": replicas, "selector": {"matchLabels": {"app.kubernetes.io/name": labels["app.kubernetes.io/name"], "pod-template-hash": pod_hash}},
                 "template": {"metadata": {"labels": copy.deepcopy(lab)}, "spec": copy.deepcopy(template_spec)}},
        "status": {"replicas": replicas, "fullyLabeledReplicas": replicas, "readyReplicas": ready, "availableReplicas": ready,
                   "observedGeneration": 1},
    }


def pod(ns, name, rs_name, labels, spec, node, created, phase, container_statuses, pod_ip, host_ip,
        conditions=None, init_statuses=None, annotations=None, owner_kind="ReplicaSet", qos="Burstable"):
    spec = copy.deepcopy(spec)
    if node:
        spec["nodeName"] = node
    meta = {"name": name, "namespace": ns, "uid": uid(ns + name), "creationTimestamp": created, "labels": labels,
            "ownerReferences": [{"apiVersion": "apps/v1", "kind": owner_kind, "name": rs_name, "uid": uid(ns + rs_name),
                                 "controller": True, "blockOwnerDeletion": True}]}
    if annotations:
        meta["annotations"] = annotations
    st = {"phase": phase, "qosClass": qos, "startTime": created}
    if pod_ip:
        st["podIP"] = pod_ip
        st["podIPs"] = [{"ip": pod_ip}]
    if host_ip:
        st["hostIP"] = host_ip
        st["hostIPs"] = [{"ip": host_ip}]
    if conditions is not None:
        st["conditions"] = conditions
    if container_statuses is not None:
        st["containerStatuses"] = container_statuses
    if init_statuses is not None:
        st["initContainerStatuses"] = init_statuses
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec, "status": st}


def ready_conditions(t, ready=True, scheduled=True, reason=None, message=None):
    conds = []
    if scheduled:
        conds += [{"type": "PodReadyToStartContainers", "status": "True", "lastProbeTime": None, "lastTransitionTime": t},
                  {"type": "Initialized", "status": "True", "lastProbeTime": None, "lastTransitionTime": t}]
        r = {"type": "Ready", "status": "True" if ready else "False", "lastProbeTime": None, "lastTransitionTime": t}
        c = {"type": "ContainersReady", "status": "True" if ready else "False", "lastProbeTime": None, "lastTransitionTime": t}
        if not ready:
            r["reason"] = c["reason"] = "ContainersNotReady"
            r["message"] = c["message"] = message or "containers with unready status: [app]"
        conds += [r, c, {"type": "PodScheduled", "status": "True", "lastProbeTime": None, "lastTransitionTime": t}]
    else:
        conds.append({"type": "PodScheduled", "status": "False", "lastProbeTime": None, "lastTransitionTime": t,
                      "reason": reason or "Unschedulable", "message": message or ""})
    return conds


def running_status(name, image, image_id, started, restarts=0, last_term=None, ready=True):
    s = {"name": name, "image": image, "imageID": image_id, "ready": ready, "started": True, "restartCount": restarts,
         "containerID": "containerd://" + hexid(name + started, 64), "state": {"running": {"startedAt": started}},
         "lastState": {}}
    if last_term:
        s["lastState"] = {"terminated": last_term}
    return s


def terminated(reason, exit_code, started, finished, message=None):
    t = {"exitCode": exit_code, "reason": reason, "startedAt": started, "finishedAt": finished,
         "containerID": "containerd://" + hexid(reason + started, 64)}
    if message:
        t["message"] = message
    return t


def waiting_status(name, image, reason, message, restarts=0, last_term=None, image_id=""):
    s = {"name": name, "image": image, "imageID": image_id, "ready": False, "started": False, "restartCount": restarts,
         "state": {"waiting": {"reason": reason, "message": message}}, "lastState": {}}
    if last_term:
        s["lastState"] = {"terminated": last_term}
    return s


def node(name, zone, instance_type, created, labels=None, taints=None, alloc_cpu="7910m", alloc_mem="29207928Ki",
         capacity_pods="58", internal_ip="10.0.0.1", provider_id=None, unschedulable=False, ready=True,
         kubelet="v1.31.4-eks-aeac579", extra_conditions=None):
    lab = {"kubernetes.io/hostname": name, "kubernetes.io/os": "linux", "kubernetes.io/arch": "amd64",
           "node.kubernetes.io/instance-type": instance_type, "topology.kubernetes.io/zone": zone,
           "topology.kubernetes.io/region": zone[:-1], "failure-domain.beta.kubernetes.io/zone": zone}
    if labels:
        lab.update(labels)
    spec = {"providerID": provider_id or "aws:///%s/i-0%s" % (zone, hexid(name, 16))}
    if taints:
        spec["taints"] = taints
    if unschedulable:
        spec["unschedulable"] = True
    conds = [
        {"type": "MemoryPressure", "status": "False", "reason": "KubeletHasSufficientMemory", "lastHeartbeatTime": created, "lastTransitionTime": created},
        {"type": "DiskPressure", "status": "False", "reason": "KubeletHasNoDiskPressure", "lastHeartbeatTime": created, "lastTransitionTime": created},
        {"type": "PIDPressure", "status": "False", "reason": "KubeletHasSufficientPID", "lastHeartbeatTime": created, "lastTransitionTime": created},
        {"type": "Ready", "status": "True" if ready else "Unknown", "reason": "KubeletReady" if ready else "NodeStatusUnknown",
         "message": "kubelet is posting ready status" if ready else "Kubelet stopped posting node status.", "lastHeartbeatTime": created, "lastTransitionTime": created},
    ]
    if extra_conditions:
        conds = extra_conditions + conds
    return {
        "apiVersion": "v1", "kind": "Node",
        "metadata": {"name": name, "uid": uid(name), "creationTimestamp": created, "labels": lab},
        "spec": spec,
        "status": {"capacity": {"cpu": "8", "memory": "32386040Ki", "pods": capacity_pods, "ephemeral-storage": "83873772Ki"},
                   "allocatable": {"cpu": alloc_cpu, "memory": alloc_mem, "pods": capacity_pods, "ephemeral-storage": "76224326324"},
                   "conditions": conds,
                   "addresses": [{"type": "InternalIP", "address": internal_ip}, {"type": "Hostname", "address": name}],
                   "nodeInfo": {"kubeletVersion": kubelet, "kubeProxyVersion": kubelet, "containerRuntimeVersion": "containerd://1.7.23",
                                "osImage": "Amazon Linux 2023.6.20241212", "kernelVersion": "6.1.119-129.201.amzn2023.x86_64",
                                "architecture": "amd64", "operatingSystem": "linux"}},
    }
