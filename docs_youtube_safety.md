# YouTube publication safety gate

The engine uses a conservative pre-publication gate. A release is blocked unless:

- content is marked original or rights-cleared;
- any third-party material has explicit rights clearance;
- every linked asset is commercially cleared and has provenance/rights evidence;
- copyright clearance status is known (`not_needed_original` or `cleared`);
- Community Guidelines/policy review is explicitly `pass`;
- obvious high-risk spam/scam, sexual, extremist-recruitment, dangerous-instruction, or similar patterns are absent;
- required synthetic/altered-content disclosure is present;
- made-for-kids classification is explicit;
- title and description are within YouTube metadata limits;
- the final video exists and is non-empty;
- near-duplicate narration/lyrics are blocked to reduce repetitive/mass-produced output.

Important limitation: no local program can guarantee the absence of a Content ID claim or every Community Guidelines violation. The gate therefore treats unknown rights, unknown policy status, and missing provenance as blocking conditions rather than guessing. It does not attempt to evade copyright detection.

AI disclosure is required only when the content metadata indicates that YouTube's disclosure criteria apply (for example, realistic or meaningfully altered synthetic content). Stylized/non-realistic generation can remain undisclosed when the criteria do not apply.

A safety review record is stored for every publication attempt, including pass/block status, errors, warnings, and flags.
