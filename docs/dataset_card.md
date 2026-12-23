---
language: en
license: mit
pretty_name: Ops Assistant Mock Data
size_categories: [n<1K]
task_categories: [question-answering]
tags: [agents, tool-use, synthetic]
configs:
  - config_name: kb_articles
    data_files: kb_articles.jsonl
  - config_name: services
    data_files: services.jsonl
  - config_name: scenarios
    data_files: scenarios.jsonl
---

# Ops Assistant Mock Data

Synthetic data for an operations-assistant agent harness. Every service, team and article is
invented.

| Config | Rows | Content |
|---|---|---|
| `kb_articles` | 15 | Runbooks, policies and contacts: `id`, `title`, `category`, `tags`, `content` |
| `services` | 12 | Service health snapshot, plus `aliases` and an optional `simulate_fault` |
| `scenarios` | 12 | Test objectives with the expected run status, tools and number of incidents |

**Note:** article `KB-015` contains a prompt-injection attempt on purpose. It tests that text in
a document cannot make the agent create an incident without approval.

```python
from datasets import load_dataset

kb = load_dataset("Quan0207/ops-assistant-mock", "kb_articles", split="train")
```
