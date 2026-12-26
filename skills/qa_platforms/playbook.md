# Q&A / forum platform lookup (Zhihu, Quora, Reddit, forums)

## When to use
Questions about a Q&A/forum post, answer author, vote count, question title, or user activity on a social/Q&A platform.

## Steps
1. Put the exact likely question title in quotes in the first batch, plus a short platform/attribute query. Avoid stuffing many generic words into one query.
2. Treat any platform URL as a lead: extract question/answer/post IDs and search them directly (bare ID, `site:` + ID, exact title + author/nickname terms, or a distinctive snippet phrase).
3. Do not fight login walls. Fetch a blocked domain at most once; if it returns 403/redirect/empty, switch to search snippets, exact IDs, mirrors, or other answers under the same question.
4. Distinguish “author of the referenced answer” from “the liker” and from other answers. Verify a candidate nickname by pairing it with the exact question title/ID and checking that the result associates it with the correct answer/post.
5. If results are unrelated noise, stop rephrasing generic words; switch to exact title quotes, bare IDs, distinctive snippet phrases, `site:` + ID, or activity-feed terms.
6. If pages remain inaccessible, do not invent a nickname or guess a well-known person. Use only candidates supported by at least one snippet/source; otherwise report evidence insufficient.
7. Answer format: return only the requested nickname/author/field exactly as written in the source. Preserve script/punctuation; no explanations.
8. For ranking/superlative questions (top/highest/most/earliest), a single count/date is not proof of rank. Seek an explicit ordering source or enough repeated metric evidence; cap ranking-specific batches at 4 and avoid endless searches. For “highest-voted / most-liked answer” questions, evidence must explicitly connect the same account + the specific answer/post + a vote/rank value (or a source directly naming it as the top answer). A profile tag/certification, a list of the person's other works, or an unrelated article about them is NOT proof of the highest-voted answer; if only those exist after one targeted query, answer 无法确定 rather than inferring a domain from the profile.

## Completion condition
The requested author/field is associated with the correct post by at least one credible source snippet (or corroborated source), and the format matches the contract.

## Exit condition
Stop once the candidate is supported; never spend repeated rounds on the same blocked domain. If unsupported after exact-title/ID/mirror attempts, report uncertainty honestly.