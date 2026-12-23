# Research report

Date of search: 2026-12-22. The question: how can an AI agent stop when it is not sure, get a useful human decision, continue safely, and prove all of this later?

## How far to trust this report

- **Sources searched:** a paper index (arXiv and PubMed), GitHub, PyPI, npm and the web. About 12 paper queries, mostly for papers from 2025 and 2026. Topics: uncertainty in tool calls, when agents ask questions, approval binding, resume and revalidation, reviewer fatigue, planted tests, audit logs, threat image projection, and judging before you see the AI's answer. We did not keep the exact text of each query.
- **Not searched:** paid databases, patents, private products.
- **Depth:** most papers were read as abstracts, with some passages from the full text. They were not reproduced.
- **Evidence level.** **A** = peer-reviewed study or meta-analysis. **B** = preprint with an experiment on people, a survey or real logs. **C** = preprint with a test or simulation on software. **D** = one blog or secondary source. Most of this field is B or C. The level is for the study, not for each sentence that we take from it.

## Best results

### 1. When must an agent ask?

| Source | Result | Level | What we did with it |
|---|---|---|---|
| [2604.22985](https://arxiv.org/abs/2604.22985) Uncertainty for function calling | Methods that sample the model many times show no clear advantage over simple methods for tool calls | C | We do not sample the model |
| [2606.19559](https://arxiv.org/abs/2606.19559) Uncertainty decomposition | A prompt that asked for more uncertainty signals found unclear requests better, but lowered task success (GPT-5.1 on REAL: 32.1% to 19.2%; mean of all models: 28.6% to 27.0%). Stated confidence was too high | C | We do not ask for a confidence number |
| [2610.36570](https://arxiv.org/abs/2610.36570) CASEL | A gate that looks at consequences cut harmful runs from 14.75% to 7.02%, compared with a gate that looks at uncertainty only | C, simulation | Risk level and uncertainty are used together |
| [2612.26080](https://arxiv.org/abs/2612.26080) | Confidence gates can be fooled through text that the agent reads | C | Uncertainty can only increase the risk level |
| [2608.12654](https://arxiv.org/abs/2608.12654) SteerBench-Work | Models wrongly held 28.1% of cleared work | C | Strong sources do not add extra questions |

### 2. What must an approval cover?

| Source | Result | Level | What we did with it |
|---|---|---|---|
| [2609.38983](https://arxiv.org/abs/2609.38983) Approval Laundering | In Claude Code, approvals went beyond their scope in 20 of 20 runs, beyond their time in 20 of 20 (simulated), and to subagents in about 95% of 19. Other classes were lower or mixed. Binding to the tool call did not fix the scope class | C | An approval is for one exact call, one session, one use |
| [2609.18411](https://arxiv.org/abs/2609.18411) Verifiable Action Card | Attacks fell from 68-100% to 0% when the card came from trusted code | C | The gate makes the card, not the agent |
| [2609.08015](https://arxiv.org/abs/2609.08015) Selective Revalidation | Without a check at resume, 60% of invalid effects were released. With the check, 0 | C, author's cases | For signed calls, records are read again at resume and before the effect |
| [2610.21063](https://arxiv.org/abs/2610.21063) Approve What, Exactly? | Of ten agent runtimes, none gave an approval record that another party could verify | C, audit | Signed decisions and a `verify` command |
| [2611.19237](https://arxiv.org/abs/2611.19237) Auditable Authorization | One framework lost 336 of 672 approvals on restore | C | Every state is computed again from the log |

### 3. How good is the human?

| Source | Result | Level | What we did with it |
|---|---|---|---|
| [2606.22721](https://arxiv.org/abs/2606.22721) Habituation at the Gate | 400 reviewers, 11,429 reviews: approvals went up from 30.1% to 36.8%, comments fell 22% | B | Drills measure attention over time |
| [2611.10058](https://arxiv.org/abs/2611.10058) | 203 developers: 61% of the careful ones still approve some actions without a close look | B | A weak value must be typed |
| [2611.24932](https://arxiv.org/abs/2611.24932) | Behaviour such as speed does not tell you who is a good reviewer, unless you also have known outcomes | B | We use drills with known answers, not click speed |
| [2610.28683](https://arxiv.org/abs/2610.28683) Who Approved This? | 71 of 263 merges rested on approvals that an agent sent from the lead's account | B | The agent does not get the key or its passphrase |
| [Approval game](https://scalex.dev) (through a secondary source) | 409,000 decisions, 66.3% correct, about 1 in 3 threats approved | D | Motivation only |
| [2102.09692](https://arxiv.org/abs/2102.09692) To Trust or to Think (N=199) | Making people think first reduced overreliance on AI. People liked these designs least | A | Independent typing, but only for weak values |
| [Yan 2026](https://doi.org/10.3389/fpsyg.2026.1936522) (218 analysed) | People who judged first were more often correct when the AI was wrong (odds ratio 1.91, 95% CI 1.41-2.59) | A | The agent's value is hidden until the person types |
| [TIP study 2022](https://doi.org/10.3390/s22062220) | Airports put fake threats in X-ray images. Many countries require it. It also finds officers with weak detection (background facts in this paper). The study itself found artifacts or unrealistic scenes in 34% of the images | A | The model for our drills |
| [Feedback meta-analysis 2026](https://doi.org/10.1186/s41235-026-00747-5) (62 effects) | **Against us:** immediate feedback can make people miss more rare targets | A | We state this as an open risk |

### 4. Rules

The EU AI Act asks for automatic records (Article 12) and human oversight that includes awareness of automation bias (Article 14). The 2026 amendment moved the start for Annex III high-risk systems to 2 December 2027 ([White & Case](https://www.whitecase.com/insight-alert/eu-ai-omnibus-enters-force-amending-ai-act)). See [DESIGN.md](DESIGN.md) for the mapping.

## Gaps that we found

1. **Reviewers are measured, but the measurement changes nothing.** Tools can report a catch rate. We found no agent gate where a low rate removes the power to release a critical call.
2. **Uncertainty decides *if* to ask, not *what* to ask.** The usual prompt shows the agent's value and asks "OK?". This is the design that causes anchoring.
3. **A log proves a click.** It does not say how strong the oversight was.
4. **The human's answer is trusted.** Work on resume checks the agent's call. We found little that also checks the value that the person typed.

## What is original here, and what is not

**Not original:** exact-call approvals, hash chains, signatures, risk levels, planted tests, typing before seeing. All of these exist.

**Closest work:**

- [canary-gate](https://github.com/MusabStudio/canary-gate) plants bad actions and reports the catch rate. It does not limit the approver.
- Airport threat image projection plants fakes, and uses the results to find officers with weak detection. This is the closest idea to our drills. It is for X-ray images, not for software agents.
- [Agent Step-Up](https://github.com/Sports-Vision-Inc/agent-step-up) ([2610.21063](https://arxiv.org/abs/2610.21063)) makes the card from trusted data, gets a passkey signature on it, and runs only the stored call, once. Its abstract does not mention drills, typed values or a grade.
- "Stop Pressing 1" (DEF CON 34 poster) makes the operator predict the action before approval.
- [mcp-human-approval-gate](https://github.com/Daniel221287/mcp-human-approval-gate) binds an approval to a hash, for one use.

**Our claim, in exact words:** in the search above, we did not find an agent gate that joins these parts:

1. **Approver currency.** Signed drill results decide if a person may release a critical call now.
2. **Source-directed questions.** The source of each value decides which value is hidden and typed again.
3. **An oversight grade.** Each action has a grade from 0 to 3. An auditor can compute it again from the log, but must trust the value sources that the gate recorded.

"We did not find it" does not mean "it does not exist".

## What we did not prove

- No study with real people. We do not know if drills make reviewers better.
- Our drills show the result immediately. A meta-analysis found that this can make people miss more rare targets. We did not test if this happens here.
- We do not know if the drill rule (3 of 4, and 1 of 2) is the best rule. [DESIGN.md](DESIGN.md) shows only the arithmetic.
