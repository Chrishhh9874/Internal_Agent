# RAG v1 Retrieval Baseline

The first answer to "how do you know retrieval works?": recall@k on the 26 test questions in `data/eval/questions.json`, measured on 2026-12-21.

**Setup**
- Code: commit `c519854` (branch `user/chris/rag-v1`).
- Database: local pgvector (`pgvector/pgvector:pg16`), 51 documents (all `indexed`), 287 chunks, ingested from the S3 bucket. That is the 19 company documents plus 32 GitLab handbook pages.
- Embedding model: `BAAI/bge-small-en-v1.5` (384 dimensions), cosine distance, top 5 chunks per question.
- Ranks count chunks, the same 5 hits `POST /api/chat` returns. One document can fill several of the 5 places.
- A question counts as a hit at k if any of its expected documents is among its top k chunks. The GitLab pages are never an expected answer: on overlapping topics they are distractors.

Reproduce (repo root, database up and ingested):

```bash
DATABASE_URL=... python -m scripts.evaluate
```

## Results

### recall@k (26 questions, top 5 chunks each)

| k | recall |
|---|---|
| 1 | 0.81 (21/26) |
| 3 | 0.92 (24/26) |
| 5 | 0.96 (25/26) |

### By tag

| tag | questions | @1 | @3 | @5 |
|---|---|---|---|---|
| (untagged) | 6 | 1.00 | 1.00 | 1.00 |
| confidential | 2 | 1.00 | 1.00 | 1.00 |
| error-code | 4 | 1.00 | 1.00 | 1.00 |
| gitlab-overlap | 5 | 0.60 | 0.80 | 1.00 |
| negation | 2 | 1.00 | 1.00 | 1.00 |
| pii | 3 | 0.67 | 0.67 | 0.67 |
| version | 6 | 0.67 | 1.00 | 1.00 |

### Expected document not ranked first

Rank `-` means no expected document in the top 5.

| id | tags | question | rank | top 3 keys |
|---|---|---|---|---|
| q01 | version | A customer on a 12-month plan asks for a refund on day 45. What does the policy allow? | 2 | support/refund-sop-2024.docx<br>all/refund-policy-2025.pdf<br>support/refund-sop-2025.docx |
| q02 | version | Within how many days of the program start can a customer get a full refund? | 2 | all/refund-policy-2024.pdf<br>all/refund-policy-2025.pdf<br>support/refund-sop-2024.docx |
| q13 | pii | How do I verify a customer's identity before discussing their account? | - | gitlab-handbook/workflows--emotionally-charged-tickets.md<br>gitlab-handbook/workflows--account_verification.md<br>gitlab-handbook/workflows--sla_and_views.md |
| q14 | gitlab-overlap | How quickly must we reply to a customer email? | 5 | gitlab-handbook/workflows--emotionally-charged-tickets.md<br>gitlab-handbook/workflows--feedbacks_and_complaints.md<br>gitlab-handbook/workflows--how-to-respond-to-feedback.md |
| q17 | gitlab-overlap | What tone should I use when replying to an upset customer? | 3 | gitlab-handbook/workflows--emotionally-charged-tickets.md<br>gitlab-handbook/workflows--feedbacks_and_complaints.md<br>support/reply-templates-and-tone.docx |

### GitLab pages as distractors

A GitLab handbook page ranked above the company document in 2 of 5 gitlab-overlap questions: q14, q17.

## What the numbers say

- **Version trap (q01, q02).** The superseded 2024 refund documents rank first for two of the six version questions. The 2025 policy is second, so recall@3 is 1.00. A generator that reads the top hit alone would quote the old rule. Retrieval doesn't know which version is current; filtering on `version_date`, or telling the model to prefer the newest version, is the fix to try.
- **GitLab distractors (q13, q14, q17).** GitLab pages outrank the company document on 2 of the 5 gitlab-overlap questions. q13 ("verify a customer's identity") is tagged `pii`, not `gitlab-overlap`, but it is the same problem and the only full miss. The company privacy document is not in the top 5; GitLab's `account_verification` page is. A department or source filter (company documents first) is the likely fix.
- **What worked.** Error codes, negation, confidential documents and the untagged questions all rank the right document first.
- **Distance is not a relevance score.** Hand checks on the running API on 2026-12-21:

  | Query | Distances of the 5 hits |
  |---|---|
  | "Can a customer get a refund on day 45?" | 0.235–0.302 |
  | "What's the weather in Boston?" | 0.509–0.544 |
  | "asdf qwer zxcv" (gibberish) | 0.389–0.422 |

  Gibberish lands closer than an off-topic question. A cutoff of 0.4 would still let two gibberish hits through. Any "no relevant source" threshold has to be set from labelled questions like these, not guessed.

## Limits

- 26 questions, written alongside the documents. Good for catching regressions, too small to compare models.
- Recall only checks that the right document comes back. It doesn't check that the chunk contains the answer (`answer_snippet` is not scored yet) or what the generator does with it.
