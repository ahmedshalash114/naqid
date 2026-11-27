# Open source and sustainability

naqid is open source and is meant to stay useful to people who never pay
anything. It is also meant to be maintainable for years, and that takes
income. This page is the plain statement of how the two fit together, so
nobody is surprised later.

> This page describes intent. It is not legal advice, and the legal documents
> in this repository (LICENSE, CLA.md, TRADEMARKS.md) are the ones that count.

## What is open, and under which terms

Everything in this repository is licensed under the
[Apache License 2.0](../LICENSE): the reviewer, the provider clients, the eval
harness, the rubric and the seed dataset.

Apache-2.0 was chosen over the alternatives for specific reasons:

| Licence | Why it was not chosen |
|---|---|
| MIT | Equally permissive but without an explicit patent grant, which matters to companies adopting a tool that sits in their delivery pipeline. |
| AGPL-3.0 | Strong protection against closed forks, but many companies ban AGPL tools outright. A reviewer nobody is allowed to install protects nothing. |
| Source-available (BSL, FSL, SSPL) | Not open source. It would undercut the main promise: you can inspect, run and measure everything. |

With Apache-2.0, anyone may use, modify, embed and sell naqid, including in
closed products, provided they keep the licence and notices. That is the price
of adoption, and it is paid deliberately.

## What keeps the project's options open

Three things, none of which restrict users:

1. **Copyright stays coherent.** Contributors keep their copyright and sign
   the [CLA](../CLA.md), which grants the maintainer the right to relicense
   contributions. Without it, a future dual licence or a commercial edition
   would need permission from every past contributor.
2. **The name is not part of the licence.** Apache-2.0 does not grant
   trademark rights. Forks are welcome under a different name; see
   [TRADEMARKS.md](../TRADEMARKS.md). The name is what lets a hosted or
   supported offering be recognisably the original.
3. **The quality bar is public.** The evals are open. Any paid offering has to
   earn its place on the same public benchmark as everything else.

## How this can earn money without closing the core

The usual open-core routes apply. None exists yet; they are listed so the
direction is clear.

| Possible offering | Why someone would pay | Stays free in the core |
|---|---|---|
| Hosted GitHub/GitLab app | No runner or key management, one-click install | The CLI, the Action and self-hosting |
| Team dashboard | Eval history across models and prompt versions, flow metrics (queue age, review latency, rework), drift alerts | Reports as JSON and Markdown, `eval compare`, gates |
| Organisation features | SSO, audit log, central policy, private rule packs | Project rules in plain Markdown |
| Curated eval packs | Reviewed, language- or domain-specific datasets (for example healthcare billing, fintech) | The seed dataset, the format and the harness |
| Support and onboarding | Help building a rubric and dataset from a company's own PR history | The rollout guide |

The line is drawn at **who the feature is for**. What an individual developer
or a small team needs to review code and measure the reviewer stays in the
open core. What a large organisation needs to run it for hundreds of people is
where a commercial offering makes sense.

## Before any of this is relied on

A few things only the owner can settle, and they are worth settling early:

- **Ownership of the code.** If the project was written during employment, on
  an employer's equipment or accounts, or in an area related to the employer's
  business, check the employment contract's intellectual-property clause and
  get written confirmation that the project is yours before taking money for it.
- **The CLA text.** It is a plain-language draft. Have a lawyer review it
  before a dual-licensing or fundraising decision depends on it.
- **The trademark.** It is unregistered. Registration in the markets that
  matter is what makes the trademark policy enforceable. Note that other
  projects on GitHub already use the name "naqid"; check for conflicts first.
- **Contributor consent.** Enforce the CLA from the first external pull
  request. It cannot be applied retroactively without asking each contributor.
