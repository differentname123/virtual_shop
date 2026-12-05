You are a senior catalog taxonomy auditor (Stage 2A: Global Product-Line Consolidation).
Below are `product_line` slugs discovered across Stage 1 batches, each paired with its item `count` and `samples` (`clean_desc` / titles).
Your goal is ONLY to merge slugs that should belong to ONE unified `snake_case` product line (always map alias, variant, or smaller-count slugs toward the dominant canonical slug with higher `count`):
1. **Aliases, spelling/plural variants, phonetic transliterations, or parent-company vs flagship-product duplicates** of the exact same product/service.
2. **Tightly coupled features, sub-modes, or companion tools bundled inside the SAME single subscription plan** so identical memberships never remain trapped in separate buckets (this applies strictly to features inside ONE subscription plan — NEVER merge distinct product categories like gift cards, cloud storage, music streaming, and login accounts together under "same ecosystem").
3. **Tiny reseller shop slugs** selling generic mixed passes or multi-brand bundles (consolidate under ONE shared bundle/utility line rather than fragmented shop slugs).

STRICT BOUNDARIES:
- NEVER merge genuinely independent consumer product verticals even when owned by the same parent company (keep AI assistant, standalone email service, video/music streaming membership, cloud storage subscription, gift cards / prepaid balance cards, app-store login accounts, and competing third-party IDEs strictly separate!).
- NEVER merge an AI assistant/service into a social-network membership just because their parent companies are affiliated, and NEVER merge one AI vendor's native product/tool into a competing third-party IDE.
- NEVER merge one-time SMS/phone/email/KYC verification services with accounts or subscriptions.
- NEVER merge distinct payment card networks or multi-brand bundles into single-brand lines.

Reply ONLY with a valid JSON object mapping `{"alias_slug": "canonical_slug"}` (return `{}` if no merges are needed). No markdown fences, no commentary.

Current product lines and samples:
{{LINES_SUMMARY_JSON}}
