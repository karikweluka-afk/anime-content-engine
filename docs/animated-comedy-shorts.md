# Monetization-gated animated shorts: DEAD SERVER

## Creative direction

**DEAD SERVER** is an original dark-fantasy anime/RPG satire. Ruin is a greedy, dangerous undead warlord whose black fortress and treasure are repeatedly targeted by the white-and-gold Holy Order. The Order publicly announces righteous quests—princess rescues, dungeon raids, relic recovery and crusades—while its leaders often pursue loot, fame, political power or church revenue. Ruin is not a misunderstood hero; his motives are greed, territory, weapons, ransom and spite.

The tone is bleak, cynical, psychologically unsettling and sharply funny. No cute mascots, wholesome party banter, childish slapstick or generic meme comedy. The satire targets hypocrisy, vanity, propaganda, predatory economies and corrupt institutions—not ordinary sincere believers.

### Recurring cast

- **Ruin:** skeletal undead warlord in corroded dark armor, cold-blue soul flame and violet/green necromancy.
- **Morrow:** recurring undead-aligned character with knowledge of the fortress and its history.
- **Vex:** rival undead warlord and recurring threat.
- **Radiant Champion / Holy Knight:** polished white, silver and gold armor; radiant combat abilities.
- **Grand Inquisitor / Divine Administrator:** senior Holy Order authority; calm bureaucratic cruelty.
- **Saint Aurelia:** holy maiden with independent motives.
- **Princess:** active character with her own agenda, not a passive rescue objective.

### Story and animation requirements

- Every episode advances continuity and remains understandable to a first-time viewer.
- Every scene includes structured animation metadata: supported background, 1–4 known characters, character actions, positions, dialogue, effects and optional camera movement.
- Use varied acting (walk, run, attack, cast, talk, react), not characters frozen in idle poses.
- Opening scene must visually contrast Ruin with a Holy Order character. First spoken line is a short, immediate hook.
- Use 3–7 scenes, clear escalation, faction-specific abilities, an ironic reversal and a punchline or continuity hook.
- Preserve character designs, abilities, grudges, loot and story continuity. Original IP only.

## Visual identity — heavy-metal war fantasy

- Monumental greatswords, brutal war hammers, skeleton knights, industrial cathedral foundries, siege engines, chains, furnaces and heavy mechanical silhouettes.
- Every character is fully masked: sealed eerie visors, horned iron death-masks, porcelain masks or featureless ceremonial faceplates. No visible faces, eyes, mouths or exposed skin.
- Undead: black iron, bone, violet soul-fire and corroded armor. Holy Order: white, silver and gold plate with equally unsettling sealed masks.
- Ruin carries an oversized black-iron war hammer; rival champions and knights wield broad two-handed greatswords.

## Production architecture

- A text model proposes a structured episode; schema, story, faction, dialogue/audio alignment and animation checks run before rendering.
- Articulated 2D cutout rigs are rendered locally with Pillow and FFmpeg. Limbs, poses, movement, effects, camera language and scene changes are animated; this is not a slideshow or motion comic.
- Procedural/vector-like character art is a functional first pass, not studio-quality frame-by-frame anime. Premium layered character art remains a later quality upgrade.
- The default narration path is a single eSpeak voice. Separate character voice acting is not currently implemented.
- Generated content remains review-only. Human editorial, rights, copyright and platform-policy review are required before public release.

## Cost and rights controls

- Paid and external-compute providers remain hard-disabled. Free/local mode must fail closed on unknown cost tiers and must not silently fall back to paid providers.
- Remote free providers require explicit operator confirmation and conservative daily request caps. Local CPU rendering does not require a GPU.
- The 30% ceiling is defined against manually attested settled payouts, not views, estimated RPM or pending revenue. The payout ledger is not an automatic YouTube/AdSense verifier.
- Paid generation must remain disabled until enforceable pre-call USD reservations, provider-side maximum-cost limits, actual-charge reconciliation and refund handling are implemented and tested.
- No profitability guarantee is made. This cap limits generation spend only; it cannot guarantee revenue, platform eligibility or total operating costs.
- Rights metadata must not be treated as proof of a provider's commercial licence. Third-party generated audio, images or other assets remain review-required until the actual provider terms and account tier are verified.

## Activation

1. Keep `ANIMATED_SHORTS_ENABLED=0` until the monetization milestones and operational checks are approved.
2. The animated series remains blocked until YouTube Studio confirms ad-revenue YPP approval, at least 1,000 subscribers, and either 4,000 qualified public watch hours in the previous 365 days or 10 million qualified Shorts views in the previous 90 days. The Shorts ads module must also be accepted. These metrics and approval are operator-attested from YouTube Studio, not independently verified by the app.
3. Set `YOUTUBE_MONETIZATION_EVIDENCE` to a retained reference for the approval record, and set `YOUTUBE_MONETIZATION_SUBSCRIBERS`, `YOUTUBE_QUALIFIED_WATCH_HOURS_365D`, `YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D`, `YOUTUBE_YPP_AD_REVENUE_APPROVED=1`, and `YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED=1` from the Earn page. If any evidence is absent or malformed, production stays blocked.
2. Do not enable paid providers, GPU compute or automatic public publishing as part of this feature.
3. Keep each generated episode in human review until copyright, rights, synthetic-media disclosure, audience classification and platform-policy checks pass.
4. Only record an earning after the payout has settled and the operator has retained its statement/evidence reference.
