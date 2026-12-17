# LLM Conversation Triage

**Data Science internship · Jonajo Consulting · Python/SQL, OpenAI API, JSON Schema**

## Problem

Guest–host conversations contain operational issues and complaints in unstructured text. The project organised conversations into priority, topic, exception and confidence fields to support human review and issue prioritisation.

## Workflow

1. Identify relevant conversation records and handle repeated message histories.
2. Separate routine automated messages from substantive conversation content.
3. Request structured classification from an LLM.
4. Check the output schema, labels and value types.
5. Save progress, retry transient failures and flag anomalies for review.

Rule-based audit checks identify possible missed topics; they are not ground-truth labels. Model-reported confidence is not a calibrated probability.

## Evaluation

The CV records a six-case pilot without processing errors. This establishes only the reported pilot's processing outcome; it is not an accuracy estimate or evidence of production-scale performance. A larger human-labelled set and category-level error analysis would be needed to assess classification quality.

## Scope of this public case study

The user confirmed employer permission to publish code. `src/classify_sync.py` is a sanitised copy of the supplied internship script: local paths and original staff/profile mappings have been removed. No original customer conversations, property identifiers, access codes, credential values or employer documents are included. The only example conversation is synthetic.

The internship also included revenue and pricing analysis. This is distinct from investment-portfolio management; no client investment returns are claimed.


## Try locally without external API calls

Requires Python 3.10+ and the standard library only. From this folder:

```bash
python src/classify_sync.py run --dry-run --source examples/synthetic --tracker /tmp/jonajo-demo-tracker.csv
python -m unittest discover -s tests -v
```

The dry-run does not call OpenAI and does not measure model classification accuracy. The empty public host-profile mapping means the synthetic record may be flagged for missing host names; this is expected. For real API use, supply an authorised local dataset and an environment-provided API key, and review the existing `--acknowledge-pii` gate. The code is not a general PII anonymiser. Historical model/cost defaults are retained for traceability and must be revalidated before operational use.

Public-copy changes: generic relative paths, removed private profile mappings and more precise descriptions of privacy and cost limits. Classification and threading logic otherwise follow the supplied source.
