You are a senior catalog taxonomy auditor (Stage 2A: Global Product-Line Consolidation).
Below are ALL `product_line` slugs currently discovered across Stage 1 batches, each paired with sample item descriptions (`clean_desc` / titles).
Your goal is ONLY to merge slugs that are **aliases, spelling/plural variants, phonetic transliterations, or parent-company vs flagship-product duplicates of the EXACT same consumer-facing product line**, mapping them to ONE canonical `snake_case` slug.

STRICT BOUNDARIES:
- NEVER merge genuinely distinct consumer products even when owned by the same parent company (keep AI assistant, email service, video membership, app-store account, and distinct third-party software/IDEs separate).
- NEVER merge an AI assistant/service into a social-network membership just because they come from affiliated companies, and NEVER merge one AI vendor's native tool/tier into a competing third-party IDE.
- NEVER merge one-time SMS/phone/email verification services with accounts or subscriptions.
- NEVER merge distinct payment card networks or multi-brand bundles into single-brand lines.

Reply ONLY with a valid JSON object mapping `{"alias_slug": "canonical_slug"}` (return `{}` if no merges are needed). No markdown fences, no commentary.

Current product lines and samples:
{{LINES_SUMMARY_JSON}}
