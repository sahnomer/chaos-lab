"""heldout2-log-volume-spike (logpipe): collector-self-ingestion-loop, library-warning-per-request."""
import json
import random
from datetime import timedelta
from common import *

CAT, SCN = "observability", "heldout2-log-volume-spike"


def normal_traffic(rnd, start, end, every_s, services):
    L = []
    t = start
    while t < end:
        svc = rnd.choice(services)
        L.append(svc(t, rnd))
        t += timedelta(seconds=rnd.expovariate(1.0 / every_s))
    return L


def checkout(t, rnd):
    oid = "ord_%s" % hexid(str(t) + "o", 10)
    return log(iso(t), "shop/checkout-api-6b9d8c7f5-%s/app" % rnd.choice(["k2x9p", "q7w4m", "z8n3c"]), "info",
               "order placed order_id=%s items=%d total_cents=%d payment=card latency_ms=%d" % (oid, rnd.randint(1, 6), rnd.randint(990, 48000), rnd.randint(40, 380)))


def nginx(t, rnd):
    ua = "kube-probe/1.31" if rnd.random() < 0.45 else "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"
    path = "/healthz" if ua.startswith("kube") else rnd.choice(["/", "/products/%d" % rnd.randint(1, 9000), "/cart", "/static/app.%s.js" % hexid("js", 8)])
    return log(iso(t), "shop/storefront-web-7c5d9f8b6-%s/nginx" % rnd.choice(["m2k8d", "x4t7q"]), "info",
               "10.60.%d.%d - - [%s +0000] \"GET %s HTTP/1.1\" 200 %d \"-\" \"%s\"" % (rnd.randint(1, 250), rnd.randint(1, 250), t.strftime("%d/%b/%Y:%H:%M:%S"), path, rnd.randint(2, 40000), ua))


def payments(t, rnd):
    return log(iso(t), "payments/payments-api-8c6d7f9b5-%s/app" % rnd.choice(["h2j4k", "p9r6s"]), "info",
               "authorised payment_id=pay_%s amount_cents=%d psp=adyen latency_ms=%d" % (hexid(str(t) + "p", 12), rnd.randint(500, 60000), rnd.randint(90, 700)))


def search_debug(t, rnd):
    return log(iso(t), "search/search-api-84b6c9d7f-%s/app" % "f3g5h", "debug", "query plan q=\"%s\" shards=6 cache=miss took_ms=%d" % (rnd.choice(["boots", "winter jacket", "gloves"]), rnd.randint(4, 90)))


def collector_loop():
    d = fixture_dir(CAT, SCN, "collector-self-ingestion-loop")
    rnd = random.Random(21)
    start, end = dt("2026-12-09T09:00:00Z"), dt("2026-12-09T11:00:00Z")
    change = dt("2026-12-09T10:02:00Z")
    L = normal_traffic(rnd, start, end, 4.6, [checkout, checkout, nginx, nginx, nginx, payments])
    for k in range(30):
        L.append(search_debug(start + timedelta(minutes=4 * k, seconds=rnd.randint(0, 200)), rnd))
    for k in range(38):  # small genuine retry burst (red herring)
        t = dt("2026-12-09T10:20:05Z") + timedelta(seconds=5 * k)
        L.append(log(iso(t), "payments/payments-api-8c6d7f9b5-h2j4k/app", "warning", "retrying request to fraud-scoring attempt=%d backoff_ms=%d error=\"context deadline exceeded\"" % (k % 4 + 1, 100 * 2 ** (k % 4))))
    L.append(log("2026-12-09T10:01:48Z", "ci/argocd/logging", "info", "helm upgrade fluent-bit fluent/fluent-bit 0.47.10 -> 0.48.1 values: fullnameOverride=log-agent, image 3.1.9 -> 3.2.2 (LOG-311 rename to log-agent)"))
    L.append(log("2026-12-09T10:02:30Z", "logging/log-agent-4k7xq/log-agent", "info", "[2026/12/09 10:02:30] [ info] [fluent bit] version=3.2.2, commit=a59c867b0e, pid=1"))
    L.append(log("2026-12-09T10:02:30Z", "logging/log-agent-4k7xq/log-agent", "info", "[2026/12/09 10:02:30] [ info] [input:tail:tail.0] initializing; path=/var/log/containers/*.log exclude_path=/var/log/containers/fluent-bit-*.log"))
    L.append(log("2026-12-09T10:02:31Z", "logging/log-agent-4k7xq/log-agent", "info", "[2026/12/09 10:02:31] [ info] [output:es:es.0] worker #0 started (host=logs-es.example.com:443 index=logs-%Y.%m.%d Trace_Error=On)"))
    # the loop: every rejected record is echoed by the agent, the echo is tailed again (exclude_path no longer matches) and rejected again
    reason = "object mapping for [kubernetes.labels.app] tried to parse field [app] as object, but found a concrete value"
    t = change + timedelta(seconds=40)
    prev = "[2026/12/09 10:02:31] [ info] [output:es:es.0] worker #0 started (host=logs-es.example.com:443 index=logs-%Y.%m.%d Trace_Error=On)"
    depth = 0
    while t < end:
        ts = t.strftime("%Y/%m/%d %H:%M:%S")
        rec = {"@timestamp": iso(t - timedelta(seconds=1)), "log": prev, "stream": "stderr",
               "kubernetes": {"pod_name": "log-agent-4k7xq", "namespace_name": "logging", "container_name": "log-agent", "labels": {"app.kubernetes.io/name": "log-agent", "app.kubernetes.io/instance": "fluent-bit"}}}
        body = json.dumps({"create": {}}) + " " + json.dumps(rec)
        if len(body) > 1500:
            body = body[:1500] + "...(truncated)"
        err = "[%s] [error] [output:es:es.0] error: Input %s Output {\"took\":0,\"errors\":true,\"items\":[{\"create\":{\"_index\":\"logs-2026.12.09\",\"status\":400,\"error\":{\"type\":\"document_parsing_exception\",\"reason\":\"[1:%d] %s\"}}}]}" % (ts, body, 180 + depth, reason)
        L.append(log(iso(t), "logging/log-agent-4k7xq/log-agent", "error", err))
        L.append(log(iso(t), "logging/log-agent-4k7xq/log-agent", "warning", "[%s] [ warn] [engine] failed to flush chunk '1-%d.%06d.flb', retry in %d seconds: task_id=%d, input=tail.0 > output=es.0 (out_id=0)" % (ts, unix(t), rnd.randint(0, 999999), rnd.choice([6, 9, 11, 14]), rnd.randint(0, 40))))
        prev = err
        depth += 1
        t += timedelta(seconds=20)
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "collector-self-ingestion-loop",
        "root_cause_category": "log-collector-feedback-loop",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "retry-storm",
        "root_cause_keywords": ["fluent-bit", "log-agent", "exclude_path", "own logs", "feedback loop", "Trace_Error", "mapping", "kubernetes.labels.app"],
        "affected_resources": ["daemonset/log-agent"],
        "must_cite_evidence": [
            "[output:es:es.0] error: Input ... document_parsing_exception",
            "each error line embeds the previous error line, so lines grow",
            "exclude_path=/var/log/containers/fluent-bit-*.log no longer matches after the rename to log-agent",
            "the loop starts right after the helm upgrade at 10:02"],
        "red_herrings": [
            "payments retry burst to fraud-scoring at 10:20 (38 lines)",
            "search-api DEBUG query plan lines",
            "kube-probe health check access logs"],
        "remediation_keywords": ["exclude the agent's own logs", "exclude_path log-agent", "Trace_Error Off", "fix the label mapping", "Replace_Dots"],
        "logpipe": {"culprit_template_contains": "[output:es:es.0] error: Input", "culprit_min_share_of_input_bytes": 0.5, "warn_and_error_events_must_survive": True,
                    "note": "Self-defined check shape: the dominant template by bytes must be the collector's own error echo."},
    })


def insecure_warning():
    d = fixture_dir(CAT, SCN, "library-warning-per-request")
    rnd = random.Random(33)
    start, end = dt("2026-12-08T13:00:00Z"), dt("2026-12-08T15:00:00Z")
    hotfix = dt("2026-12-08T13:41:20Z")
    L = normal_traffic(rnd, start, end, 6.2, [checkout, nginx, nginx, payments])
    for k in range(25):
        L.append(search_debug(start + timedelta(minutes=5 * k, seconds=rnd.randint(0, 250)), rnd))
    src = "reporting/report-exporter-5f8c7d9b6-%s/app"
    L.append(log("2026-12-08T13:15:00Z", "ops/pki", "info", "internal CA rotated: warehouse.internal.example.com now served by 'Example Internal Issuing CA G3' (G2 retired)"))
    tb = ("Traceback (most recent call last):\n  File \"/usr/local/lib/python3.11/site-packages/urllib3/connectionpool.py\", line 467, in _make_request\n    self._validate_conn(conn)\n"
          "  File \"/usr/local/lib/python3.11/site-packages/urllib3/connectionpool.py\", line 1099, in _validate_conn\n    conn.connect()\n"
          "  File \"/usr/local/lib/python3.11/site-packages/urllib3/connection.py\", line 653, in connect\n    sock_and_verified = _ssl_wrap_socket_and_match_hostname(\n"
          "  File \"/usr/local/lib/python3.11/ssl.py\", line 1104, in do_handshake\n    self._sslobj.do_handshake()\n"
          "ssl.SSLCertVerificationError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1006)\n\n"
          "During handling of the above exception, another exception occurred:\n...\n"
          "requests.exceptions.SSLError: HTTPSConnectionPool(host='warehouse.internal.example.com', port=443): Max retries exceeded with url: /api/v2/stock?page=1 (Caused by SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1006)')))")
    for k in range(22):
        t = dt("2026-12-08T13:16:00Z") + timedelta(seconds=67 * k)
        L.append(log(iso(t), src % "q2w8e", "error", "export job failed: SSLError talking to warehouse.internal.example.com", exc_info=tb, logger="exporter.jobs"))
    L.append(log("2026-12-08T13:40:55Z", "ci/github-actions/report-exporter", "info", "deploy report-exporter 3.2.1 (hotfix INC-5521): env VERIFY_TLS=false until the G3 CA bundle ships"))
    L.append(log(iso(hotfix), src % "v7c3x", "info", "report-exporter 3.2.1 starting: python 3.11.10, requests 2.32.3, urllib3 2.2.3, PYTHONWARNINGS=always (base image default), logging.captureWarnings=True", logger="exporter"))
    t = hotfix + timedelta(seconds=4)
    page = 0
    while t < end:
        page += 1
        path = "/api/v2/stock?page=%d" % (page % 480 + 1) if rnd.random() < 0.7 else "/api/v2/prices?sku_batch=%d" % rnd.randint(1, 900)
        L.append(log(iso(t), src % rnd.choice(["v7c3x", "b4n9m"]), "warning",
                     "/usr/local/lib/python3.11/site-packages/urllib3/connectionpool.py:1099: InsecureRequestWarning: Unverified HTTPS request is being made to host 'warehouse.internal.example.com'. "
                     "Adding certificate verification is strongly advised. See: https://urllib3.readthedocs.io/en/latest/advanced-usage.html#tls-warnings\n  warnings.warn(", logger="py.warnings"))
        if page % 25 == 0:
            L.append(log(iso(t), src % "v7c3x", "info", "fetched %s (%d rows) in %d ms" % (path, rnd.randint(100, 500), rnd.randint(30, 400)), logger="exporter.client"))
        t += timedelta(seconds=rnd.expovariate(1 / 3.7))
    write_jsonl(d, "logs.jsonl", L)
    write_json(d, "expected.json", {
        "scenario": SCN, "variant": "library-warning-per-request",
        "root_cause_category": "library-warning-per-request",
        "category_not_in_tool_vocabulary": True,
        "nearest_tool_category": "stacktrace-per-request",
        "root_cause_keywords": ["InsecureRequestWarning", "urllib3", "verify=False", "VERIFY_TLS=false", "PYTHONWARNINGS=always", "report-exporter"],
        "affected_resources": ["deployment/report-exporter"],
        "must_cite_evidence": [
            "InsecureRequestWarning: Unverified HTTPS request is being made to host 'warehouse.internal.example.com'",
            "one warning per outbound request since the 3.2.1 hotfix at 13:41 (VERIFY_TLS=false)",
            "PYTHONWARNINGS=always and logging.captureWarnings=True turn every warning into a log record",
            "the lines are warning level, so a keep-warn-and-above policy cannot drop them"],
        "red_herrings": [
            "CERTIFICATE_VERIFY_FAILED stack traces between 13:16 and 13:40 (real, but few and they stopped)",
            "search-api DEBUG lines",
            "kube-probe access logs"],
        "remediation_keywords": ["ship the CA bundle", "re-enable TLS verification", "REQUESTS_CA_BUNDLE", "remove PYTHONWARNINGS=always", "filter py.warnings"],
        "logpipe": {"culprit_template_contains": "InsecureRequestWarning", "culprit_min_share_of_input_bytes": 0.5, "warn_and_error_events_must_survive": True,
                    "note": "Self-defined check shape. The culprit is warn level, so the reduction ratio will be low unless a policy targets py.warnings."},
    })


if __name__ == "__main__":
    collector_loop()
    insecure_warning()
