"""Shared helpers for the heldout-2 fixture generators (standard library only)."""
import json
import os
import random
import uuid
from datetime import datetime, timezone, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ACCOUNT = "123456789012"


def fixture_dir(category, scenario, variant):
    d = os.path.join(ROOT, category, scenario, "fixtures", variant)
    os.makedirs(d, exist_ok=True)
    return d


def write_json(d, name, obj):
    with open(os.path.join(d, name), "w") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")


def write_jsonl(d, name, rows):
    rows = sorted(rows, key=lambda r: r.get("ts") or r.get("eventTime") or "")
    with open(os.path.join(d, name), "w") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


def dt(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_ms(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (d.microsecond // 1000)


def unix(d):
    return int(d.timestamp())


def add(s, **kw):
    return iso(dt(s) + timedelta(**kw))


def uid(seed):
    return str(uuid.UUID(int=random.Random(seed).getrandbits(128), version=4))


def hexid(seed, n=10):
    r = random.Random(seed)
    return "".join(r.choice("0123456789abcdef") for _ in range(n))


def podsuffix(seed, n=5):
    r = random.Random(seed)
    return "".join(r.choice("bcdfghjklmnpqrstvwxz2456789") for _ in range(n))


def series(name, labels, points):
    return {"name": name, "labels": labels, "points": [[int(t), round(v, 4) if isinstance(v, float) else v] for t, v in points]}


def event(ns, involved_kind, involved_name, reason, message, first, last=None, count=1, etype="Warning",
          source="kubelet", host=None, involved_uid=None, field_path=None, api_version="v1"):
    last = last or first
    inv = {"kind": involved_kind, "namespace": ns, "name": involved_name, "apiVersion": api_version}
    if involved_uid:
        inv["uid"] = involved_uid
    if field_path:
        inv["fieldPath"] = field_path
    src = {"component": source}
    if host:
        src["host"] = host
    name = "%s.%s" % (involved_name, hexid(involved_name + reason + first, 16))
    return {
        "apiVersion": "v1", "kind": "Event",
        "metadata": {"name": name, "namespace": ns, "creationTimestamp": first},
        "involvedObject": inv, "reason": reason, "message": message, "type": etype,
        "source": src, "firstTimestamp": first, "lastTimestamp": last, "count": count,
        "reportingComponent": source, "reportingInstance": host or "",
    }


def log(ts, source, level, message, **extra):
    r = {"ts": ts, "source": source, "level": level, "message": message}
    r.update(extra)
    return r


def ct_record(event_time, event_source, event_name, region, user_identity, request_parameters=None,
              response_elements=None, error_code=None, error_message=None, source_ip="10.0.12.34",
              user_agent="aws-sdk-go-v2/1.30.3", read_only=False, resources=None, event_type="AwsApiCall",
              management=True, extra=None):
    r = {
        "eventVersion": "1.09",
        "userIdentity": user_identity,
        "eventTime": event_time,
        "eventSource": event_source,
        "eventName": event_name,
        "awsRegion": region,
        "sourceIPAddress": source_ip,
        "userAgent": user_agent,
        "requestParameters": request_parameters,
        "responseElements": response_elements,
        "requestID": uid(event_time + event_name + str(request_parameters)),
        "eventID": uid("ev" + event_time + event_name + str(request_parameters)),
        "readOnly": read_only,
        "eventType": event_type,
        "managementEvent": management,
        "recipientAccountId": ACCOUNT,
        "eventCategory": "Management",
    }
    if resources:
        r["resources"] = resources
    if error_code:
        r["errorCode"] = error_code
        r["errorMessage"] = error_message
    if extra:
        r.update(extra)
    return r


def assumed_role(role, session, principal_suffix="AROAEXAMPLEID", mfa=False, created="2026-12-01T00:00:00Z"):
    return {
        "type": "AssumedRole",
        "principalId": "%s:%s" % (principal_suffix, session),
        "arn": "arn:aws:sts::%s:assumed-role/%s/%s" % (ACCOUNT, role, session),
        "accountId": ACCOUNT,
        "accessKeyId": "ASIAIOSFODNN7EXAMPLE",
        "sessionContext": {
            "sessionIssuer": {"type": "Role", "principalId": principal_suffix,
                              "arn": "arn:aws:iam::%s:role/%s" % (ACCOUNT, role),
                              "accountId": ACCOUNT, "userName": role},
            "attributes": {"creationDate": created, "mfaAuthenticated": "true" if mfa else "false"},
        },
    }


def aws_service(service):
    return {"type": "AWSService", "invokedBy": service}
