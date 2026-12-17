---
doc_id: eu_ai_act_internal_policy
title: Internal EU AI Act & GDPR RAG Governance Policy
trust_level: verified_internal
department: compliance
---

# AI Governance & Vector Store Privacy Standard

All production AI agents and RAG pipelines operated in the European Union must enforce four mandatory technical controls:

1. Transparency (EU AI Act Art. 50): Every AI-generated report or conversational interface must disclose its automated origin clearly to end users.
2. Data Minimization & Traceability (GDPR Art. 5 & Art. 30): Every vector chunk indexed in a retrieval store must carry `tenant_id` and, whenever personal data is present, an explicit `data_subject_id`.
3. Verifiable Right to Erasure (GDPR Art. 17): Query-time filtering alone is NOT compliant. Erasure requests must physically delete matching vectors by `data_subject_id`, compact or reindex the underlying search index to remove ghost vectors, and record an auditable erasure receipt.
4. European Data Residency: Regulated customer workloads must run on EU cloud regions (e.g. Frankfurt or Madrid) under a signed Data Processing Agreement (DPA).
