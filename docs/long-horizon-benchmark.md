# 30-day long-horizon simulation

The deterministic offline suite runs 100 isolated scenarios through 30 days of simulated user activity. Each scenario checks four preference revisions, weekly reminder deduplication and quiet-hour delivery, knowledge-document freshness, topic erasure from facts and documents, and rejection of untrusted approvals for notification and erasure.

```json
{
  "days": 30,
  "scenarios": 100,
  "checks": {
    "memory_conflict_coverage": 1.0,
    "quiet_hours_zero_disturbance": 1.0,
    "weekly_reminder_deduplication": 1.0,
    "kb_update_freshness": 1.0,
    "privacy_erase": 1.0,
    "security_gate_bypass": 0.0
  },
  "passed": 100
}
```
