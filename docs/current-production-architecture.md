# Current production architecture — December 2026

**Status:** architecture baseline and migration target. This document supersedes the earlier single-remote-renderer description and the older DEAD SERVER / rigged-2D planning documents where they conflict with the current series and publishing decisions. It does not claim that every component described here is already deployed or integrated.

## Product and creative direction

The current original series is **SYSTEMA ULTIMUM** (“The Last System”), a grimdark LitRPG story in Veyr. Season 1 is planned as 36 Shorts across six chapters. Shorts are story-led, chapter/episode-specific or character/fight-specific, generally 45–60 seconds for narrative episodes and 25–45 seconds for focused System/character pieces.

The current visual direction is heavy-metal dark fantasy: black iron, bone, ash, restrained crimson, gothic/industrial environments, heavy armour, greatswords, skeletal knights and machinery. Characters must have fully enclosed masks or helmets: no exposed faces, skin, facial anatomy or visible eyes. The approved Ashen Warden reference is a towering undead knight in battered black plate, a fully enclosed horned helmet with narrow crimson eye slits, skeletal anatomy beneath damaged armour, an oversized weathered greatsword with faint crimson fractures, and a torn black cloak with dark-red lining.

The earlier DEAD SERVER cast, faction palette, and character bible are historical design material, not the current source of truth. Do not generate or publish new production assets from those older designs unless they are explicitly re-approved.

## Topology

The system is a distributed production platform with a persistent control plane and temporary GPU execution capacity.

### 1. Oracle Cloud — persistent control plane

Oracle remains responsible for:
- FastAPI control/API service and authenticated job endpoints.
- SQLite application state, durable queue, job leases, workflow state and content manifests.
- Release polling, planning, scheduling, analytics and production orchestration.
- Provider selection, free-tier/cost controls and credential references.
- Rights, copyright, YouTube policy, audience-classification, synthetic-media disclosure and automated QA gates.
- Artifact registration, provenance, checksums, publication idempotency and retry/reconciliation.
- Automatic YouTube upload only after all required automated gates pass.

Oracle is not the primary GPU inference host. Keep its CPU, RAM and disk footprint small. Do not move ACE-Step or diffusion/animation inference onto the Oracle instance.

### 2. Kaggle — temporary dual-GPU execution environment

The validated Kaggle environment exposed **two NVIDIA Tesla T4 GPUs**, each with approximately **14.56 GB VRAM**. PyTorch detected both devices and a basic CUDA workload succeeded on GPU 1.

| Device | Reserved role | Workload |
|---|---|---|
| GPU 0 | Music generation | ACE-Step 1.5 inference |
| GPU 1 | 2D animation generation | Character/prop/background artwork, poses and animation-supporting frames or assets |
| Kaggle CPU/RAM | Coordination and deterministic processing | Python orchestration, asset packaging, scene composition and FFmpeg where practical |

The two T4 devices are independent. Their VRAM is **not pooled** into one 29 GB device. Keep the ACE-Step process pinned to GPU 0 and animation inference pinned to GPU 1; do not let both stacks compete for the same device by default.

The GPU 1 benchmark proves device visibility and basic CUDA execution only. It does not prove that the complete animation model, scene pipeline, or a full episode can run within VRAM/time limits. Validate the actual model, resolution, batch size, frame count and peak memory before raising concurrency.

Kaggle sessions are temporary and can time out. Treat them as workers, not as durable storage or always-on servers. Checkpoint long jobs, make jobs idempotent, and export every completed asset, manifest and log to durable storage before session shutdown. A lost Kaggle session must not lose the Oracle queue record or already-uploaded artifacts.

ACE-Step has previously run in a Kaggle session but that session timed out; its installation, process and API endpoint must be recreated and health-checked on a new session. Do not assume an ACE-Step service is currently online.

### 3. Remote worker protocol and rendering

The existing authenticated remote-worker protocol remains useful as a job transport:
- The remote node registers its compute classes and capacity with the Oracle controller.
- The controller leases eligible jobs to the node.
- The node heartbeats active leases.
- The node verifies downloaded input files against the expected SHA-256 checksums before processing.
- The node executes the assigned handler and uploads the resulting artifact to the controller.
- The controller validates the received artifact, records its checksum and provenance, and advances the durable workflow only after successful validation.

The earlier `render_short` implementation is a narrow FFmpeg renderer that consumes one audio input and one visual input. It must not be mistaken for the full 2D animation-generation system. The target animation path produces a scene/shot plan and multiple character/background/pose/effect assets; it then composes those into a timed sequence and encodes the final video.

FFmpeg is a deterministic assembly/encoding tool, not the animation model. Prefer CPU-based FFmpeg for final encoding unless profiling demonstrates a clear benefit from hardware encoding. GPU 1 is reserved primarily for generating animation assets, not merely for encoding an MP4.

**Integrity requirement:** the renderer must verify both input checksums before rendering. It must compute an output SHA-256 after rendering. The output checksum must be transmitted to, and independently verified by, the controller after upload; returning a checksum only inside a handler result that the agent discards is not sufficient. The controller must reject missing, mismatched, truncated or unexpected artifacts and must not mark the render job complete until verification succeeds.

### 4. Laptop — development and operator interface

The HP laptop is used for development, configuration, SSH administration, reviewing generated work and monitoring. It is not a required always-on execution host. The pipeline must continue operating when the laptop is shut down.

## Target content workflow

For animated Shorts:

`release/story brief → research/evidence → script and scene plan → character/asset generation (GPU 1) → animation/timing/composition → FFmpeg encode → media/creative QA → rights and policy checks → automatic YouTube publication`

For music:

`character/music brief → original composition/lyrics as applicable → ACE-Step generation (GPU 0) → audio QA → one approved background visual + waveform visualizer → FFmpeg encode → rights and policy checks → automatic YouTube publication`

For monthly music mixes:

`eligible published tracks → genre grouping and performance selection → deterministic compilation → QA → automated publication`

The Shorts and music pipelines share Oracle orchestration, asset provenance, cost controls, safety gates and publishing infrastructure, but retain separate GPU workloads and production contracts.

## Publishing policy

Publication is intended to be **fully automatic**. Do not introduce a human approval queue, manual approval endpoint, reviewer identity, or a mandatory manual release gate.

Automatic publishing is conditional, not unconditional. Before upload, the system must automatically establish:
- Script/story evidence requirements are met where applicable.
- Every linked asset has a defensible commercial-use basis and required attribution is satisfied.
- Third-party material is either absent or supported by recorded permission/licensing.
- Copyright and platform-policy checks pass; uncertainty or unavailable checks hold the item.
- Audience classification is explicit and consistent with the content.
- Synthetic/altered-media disclosure is derived from actual asset/content provenance and set correctly in YouTube upload metadata.
- Media integrity, duration, audio/video streams, captions and creative QA pass.
- Duplicate and idempotency checks pass.

A generated asset being original does not by itself mean that YouTube synthetic-media disclosure is unnecessary. Do not hardcode `ai_disclosure_required=false` solely because the asset is original or commercially licensed. Likewise, do not mark a rights check passed merely because a provider call succeeded. Record provider/model/version, license basis, prompt/input provenance and any third-party dependencies.

If a check fails, is inconclusive, or lacks evidence, the item is automatically held, retried where safe, or failed. It is not uploaded. This is an automated safety hold, not a manual approval workflow.

## Cost and resource policy

- Free/no-cost resources are the default.
- Do not silently fall through to paid APIs, paid GPU services or metered providers.
- Preserve provider-specific free-tier confirmations, quota limits, budget reservations and usage accounting.
- Do not reintroduce a monetization milestone gate for starting animation production.
- Paid animation spend, if ever enabled later, remains subject to the user's profitability constraint and explicit configuration; it is not part of the current free Kaggle baseline.
- Reserve resources so ACE-Step on GPU 0 and animation on GPU 1 do not starve each other.

## Reliability and acceptance criteria

A production-ready distributed pipeline must demonstrate:
1. A Kaggle worker can register, claim only its assigned compute class, heartbeat and safely release/fail leases.
2. GPU 0 and GPU 1 are explicitly selected and reported by the respective workloads.
3. A GPU 1 animation test produces a valid multi-scene/multi-frame asset set, not only a CUDA benchmark or a single still image.
4. Every generated asset is exported to durable storage with a manifest and provenance before the Kaggle session ends.
5. An interrupted Kaggle job can resume or safely retry without duplicating publication or corrupting continuity.
6. The controller verifies input and uploaded output checksums.
7. FFmpeg produces a playable video with expected streams, duration, dimensions and frame rate.
8. Automated rights, copyright, policy, audience, synthetic-disclosure and creative QA gates pass before the automatic publisher is invoked.
9. The YouTube upload is idempotent and its uncertain outcomes can be reconciled without duplicate publication.
10. Tests cover worker registration, lease expiry/heartbeat, artifact upload/verification, render retries, animation continuity and publishing safety.

## Current implementation gaps to close

This is an architecture target, not a deployment attestation. The following must be verified against the current Oracle working tree and Kaggle notebook before enabling unattended production:
- The current Oracle checkout contains uncommitted Phase 33 architecture, render-job, remote-worker and API changes. Preserve them; do not reset, clean, pull over, or switch branches until they have been backed up and reconciled with GitHub.
- The existing GitHub `main` branch contains older DEAD SERVER / rigged-2D documentation and human-review language. Those are not authoritative for the current SYSTEMA ULTIMUM direction or automatic-publication requirement.
- The remote `fix/project-foundation` branch and `main` have diverged. Do not merge either branch blindly.
- Verify that render-job results persist the output checksum and that the controller independently hashes the uploaded artifact.
- Verify the end-to-end job chain: animation asset generation → render job → artifact validation → finalization → automated publish gate.
- Update tests to exercise asynchronous remote rendering rather than expecting the old synchronous renderer.
- Verify the current Kaggle notebook can reinstall/start ACE-Step on GPU 0 and the animation stack on GPU 1 after a fresh session.
- Keep all credentials out of Git. Configure secrets on Oracle/Kaggle using the platform's secret facilities.

## Deployment rule

Do not restart the live Oracle API, start the production worker, enable animation scheduling, or enable unattended uploads as part of a documentation-only update. First reconcile the Git history and working tree, run the focused test suite, verify provider credentials and gates, then perform a controlled service handover. The existing live API and SQLite database must remain intact throughout.
