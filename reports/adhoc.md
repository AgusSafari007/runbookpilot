# Triage report - adhoc: ad-hoc alert

- **Severity:** SEV2 (classified as 'service outage' in production)
- **Classification (SIE):** service outage 1.0
- **Error signals (SIE extract):** NXDOMAIN, SERVFAIL
- **Inference backend:** local-fallback
- **Escalation:** Notify platform-oncall in the incident channel now.

## Runbook match (SIE encode -> cosine, then SIE score rerank)

| Runbook | Retrieval | Rerank |
|---|---|---|
| rb-dns - DNS resolution failures in the cluster | 0.225 | 0.533 **<= chosen** |
| rb-disk - Node disk pressure and full disk | 0.030 | 0.150 |
| rb-oom - Pod OOMKilled and memory pressure | 0.021 | 0.100 |
| rb-db-conn - Database connection pool exhaustion | 0.023 | 0.050 |

## Response plan (guardrail-checked; nothing is auto-executed)

1. **[OK]** Check CoreDNS pod status and restarts
   `kubectl get pods -n kube-system -l k8s-app=kube-dns`
2. **[OK]** Test resolution of a cluster service from a debug pod
   `kubectl run dns-test --rm -it --image=busybox -- nslookup kubernetes.default`
3. **[OK]** Read CoreDNS logs for SERVFAIL spikes
   `kubectl logs -n kube-system -l k8s-app=kube-dns --tail=200`
4. **[CAUTION]** Restart the CoreDNS deployment
   `kubectl rollout restart deployment/coredns -n kube-system`
   _Guardrail: restarting shared infrastructure affects every service._

## Agent trace

- [OBSERVE] incident adhoc: ad-hoc alert (backend: local-fallback)
- [EXTRACT] 2 entities via SIE extract (services=-, error signals=['NXDOMAIN', 'SERVFAIL'])
- [CLASSIFY] top type 'service outage' score=1.0 via SIE classify
- [CLASSIFY] severity SEV2: classified as 'service outage' in production
- [RETRIEVE] top-4 by embedding cosine: rb-dns=0.225, rb-disk=0.030, rb-db-conn=0.023, rb-oom=0.021
- [RERANK] reranked: rb-dns=0.533, rb-disk=0.150, rb-oom=0.100, rb-db-conn=0.050
- [RERANK] chosen runbook: rb-dns (confident)
- [PLAN] 4 steps assembled from rb-dns
- [VERIFY] guardrails: 3 auto-ok, 1 caution, 0 need human approval
- [REPORT] escalation: Notify platform-oncall in the incident channel now.
