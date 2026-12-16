# FinSight AI — Agent Responsibility Matrix

**System:** FinSight AI Multi-Agent System
**Finalized Agents:** `NEXUS` (Orchestrator), `FINN` (Financial Intelligence), `SHERLOCK` (Fraud Detection & Investigation), `ATLAS` (Business Intelligence & Analytics)
**Constraint:** Exactly 4 agents. No Customer Advisor Agent or additional agents are permitted.

---

## 1. Agent Profiles & Boundaries

| Agent | Role | Primary Mandate | Hard Boundaries & Prohibitions |
| :--- | :--- | :--- | :--- |
| **NEXUS** | Autonomous Orchestrator Agent | Understand intent, decompose tasks, plan execution, route to permitted sub-agents, aggregate & validate outputs, plan actions, manage HITL approvals, verify execution, return unified response. | Must not bypass the Permission & Identity Control Layer; no unrestricted DB access; cannot execute high-risk actions without human approval. |
| **FINN** | Financial Intelligence Agent | Analyze customer accounts, balances, transactions, spending patterns, cashflow trends, period comparisons, financial KPIs, and behavioral summaries. | Must operate strictly within the caller's authorized scope (`admin`, `risk_scope`, or `business_scope`); cannot execute account mutations; no arbitrary SQL. |
| **SHERLOCK** | Fraud Detection & Investigation Agent | Detect transaction anomalies, identify suspicious activity and unusual frequency/velocity, investigate fraud alerts, collect evidence, and assess risk. | **Never** treat an anomaly or alert as automatic proof of fraud. **Cannot** independently freeze accounts, block cards, or execute sensitive financial actions. |
| **ATLAS** | Business Intelligence & Analytics Agent | Analyze merchant performance, business KPIs, customer segmentation, revenue & volume trends, cohort behavior, merchant comparisons, and management reports. | Not unrestrictedly accessible from the Risk & Fraud Dashboard; cannot access unmasked individual PII when operating in aggregated business mode. |

---

## 2. Detailed Capability & Ownership Matrix

Legend: **P** = Primary Owner | **S** = Supporting / Contextual Input | **A** = Advisory / Recommends Only | **X** = Prohibited

| Domain / Task | NEXUS | FINN | SHERLOCK | ATLAS |
| :--- | :---: | :---: | :---: | :---: |
| **Orchestration & Governance** | | | | |
| Receive dashboard request & validate intent | **P** | X | X | X |
| Task decomposition & DAG execution planning | **P** | X | X | X |
| Check sub-agent availability & role permissions | **P** | X | X | X |
| Parallel / sequential sub-agent dispatch | **P** | X | X | X |
| Cross-agent output aggregation & conflict detection | **P** | X | X | X |
| Sufficiency check & targeted retry / limitation logging | **P** | X | X | X |
| **Financial Intelligence** | | | | |
| Account balance & liquidity analysis | X | **P** | S | X |
| Transaction categorization & spending patterns | X | **P** | S | X |
| Customer financial trends & period comparisons | X | **P** | X | S |
| Customer financial KPIs & behavioral summaries | X | **P** | X | X |
| **Fraud & Risk Investigation** | | | | |
| Transaction anomaly & outlier detection | X | S | **P** | X |
| Unusual transaction frequency / velocity analysis | X | X | **P** | X |
| Fraud indicator identification & risk scoring | X | X | **P** | X |
| Fraud alert investigation & evidence collection | X | X | **P** | X |
| Investigation summaries (distinguishing indicators vs. proof) | X | X | **P** | X |
| **Business & Merchant Analytics** | | | | |
| Merchant performance analysis & comparisons | X | X | X | **P** |
| Revenue & transaction volume analytics | X | X | X | **P** |
| Customer segmentation & cohort behavior | X | S | X | **P** |
| Business KPIs, trends & management reporting | X | X | X | **P** |
| **Decision, Approval & Action Execution** | | | | |
| Propose recommended next steps | **P** | A | A | A |
| Synthesize formal Action Plan | **P** | X | X | X |
| Request & track Human-in-the-Loop (HITL) approval | **P** | X | X | X |
| Coordinate authorized action execution & verification | **P** | X | X | X |
| Independently freeze accounts / mutate financial state | X | X | X | X |
| **Data Access** | | | | |
| Request data via Permission & Identity Control Layer | **P** (metadata) | **P** | **P** | **P** |
| Execute arbitrary LLM-generated SQL | X | X | X | X |

---

## 3. Dashboard Role × Agent × Scope Matrix

| Dashboard Role | NEXUS | FINN | SHERLOCK | ATLAS |
| :--- | :--- | :--- | :--- | :--- |
| **Admin Dashboard** | Allowed (Full) | Allowed (`admin_scope`) | Allowed (`admin_scope`) | Allowed (`admin_scope`) |
| **Risk & Fraud Dashboard** | Allowed (Full) | Allowed (`risk_scope` only) | Allowed (`risk_scope`) | **Denied** (No unrestricted access) |
| **Business Analyst Dashboard** | Allowed (Full) | Allowed (`business_scope` only) | **Denied** (No unrestricted access) | Allowed (`business_scope`) |
| **Customer Dashboard** | **Denied (403)** | **Denied (403)** | **Denied (403)** | **Denied (403)** |

---

## 4. Sub-Agent Selection Guidelines for NEXUS

NEXUS must **not** invoke all three sub-agents by default. Selection follows intent + role permissions:

- **Customer financial health / spending / balance query** → `FINN`
- **Suspicious activity / anomaly / fraud alert investigation** → `SHERLOCK` (+ `FINN` in `risk_scope` if baseline financial context is needed)
- **Merchant / revenue / segment / KPI / management report** → `ATLAS` (+ `FINN` in `business_scope` only when an approved aggregate financial source is available; individual balances and transaction histories are not permitted)
- **Holistic executive / cross-domain review (Admin only)** → `FINN` + `SHERLOCK` + `ATLAS` in parallel, followed by NEXUS aggregation and conflict check.
- **Disallowed sub-agent for caller's role** → NEXUS must omit the disallowed agent from the plan and record a policy-scope note if the request asks for restricted data.

Non-admin customer-specific requests also require a server-resolved customer
allowlist; the current API does not provide that resolver and therefore fails
such requests closed. The role matrix permits FINN invocation in business
scope, but an approved aggregate FINN data provider remains pending.
