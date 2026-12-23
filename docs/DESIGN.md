# Design

## The path of one tool call

1. Claude Code calls the `PreToolUse` hook before each tool call.
2. The gate finds the source of each critical value.
3. The gate sets the risk level and decides: run, hold or deny.
4. A held call stops the run. The request goes to the log.
5. A person reviews the card, and signs a decision.
6. `resume` starts the same session. Claude Code sends the same call to the hook again.
7. The gate checks the approval again. Then it records one release.
8. The tool server claims the release, does the work and records the outcome.

Step 8 is a second lock. If the hook is off, the tool server finds no release and does nothing.

## Sources of a value

| Source | Meaning | Strong? |
|---|---|---|
| `record` | Matches the system of record | Yes |
| `user` | Is in the user's own words | Yes |
| `human` | Is in a signed answer to a question | Yes |
| `unverified` | Is only in text that the agent read, such as an invoice | No |
| `invented` | Is not in any text | No |
| `conflict` | Differs from the system of record | No |

This is a text match. It is simple and gives the same result each time. It does not understand meaning: "do not pay 500" makes 500 a `user` value. A person must find that kind of error, and the drills train exactly that.

## Risk levels

| Level | Rule |
|---|---|
| low | Runs, and is recorded. A limit, a weak critical value or a record conflict increases the level |
| medium | Runs only if every critical value has a strong source |
| high | Always needs a signature. A tool that is not in the policy is high |
| critical | Needs an approver who is current. A value above a limit, a `conflict` or an `invented` value makes a call critical |

## Oversight grades

| Grade | Meaning |
|---|---|
| 0 | The policy let the call run without a person |
| 1 | An approver signed |
| 2 | The approver was also current on drills |
| 3 | The current approver also typed the weak values |

`verify` computes the grade again from the log and does not trust the stored grade. Decisions and drills are signed. The source of each value is not signed: the gate wrote it, and an auditor cannot repeat that check without the session transcript.

## The drill rule

An approver is current when all of these are true:

- They refused 3 or more of the last 4 bad drills.
- They approved 1 or more of the last 2 good drills.
- The last drill is not older than 30 days.

An empty answer to a drill counts as wrong.

A person who approves everything, or refuses everything, can never be current. The table is exact arithmetic (binomial, independent drills). It is not a measurement of people.

| Refuses bad requests | Approves good requests | Chance to be current |
|---|---|---|
| 0% | 100% | 0.0% |
| 100% | 0% | 0.0% |
| 50% | 50% | 23.4% |
| 66% | 95% | 58.5% |
| 80% | 95% | 81.7% |
| 90% | 95% | 94.5% |

The rule is weak in the middle: an approver who misses one bad request in three is current more than half of the time. A longer window separates people better, but needs more drills.

## Checks before a release

The gate refuses, and holds the call again, if one of these is true:

- The signature, the call, the session or the policy is different.
- The approval is older than 60 minutes or was used.
- A record that the call depends on changed.
- The approver did not type a value that was hidden.

A person can type a wrong value too. If the typed value does not match the system of record, the gate does not accept the signature.

## Limits

| Limit | What to do |
|---|---|
| A process with the same OS user can change the files | Run the agent as a different user, or in a container without the control folder |
| The end of the log can be cut off | Save the head hash in a different place. Use `verify --head` |
| An approver who controls the review computer can cheat on drills | Run the review on a computer that the approver does not control. Drills find low attention, not bad intent |
| The person can copy a value from the same bad document | The `look_up` text names the correct source. The gate cannot check that the person used it |
| The log holds full tool inputs, user messages, reviewer notes and the start of some tool results | Treat `ledger.db` as sensitive data |
| With the `drill` command, the person knows that it is a test | This can show more attention than normal work has |
| Enrolment, key removal and the author of a policy change are not in the log | Keep a dated record of these changes. Keep old public keys: without them, `verify` fails for old decisions |
| Event times come from the local clock | Save the head hash with a trusted time from a different system |
| The gate signs the tool call, not what a program does after it starts (for example, a shell command that runs a different file) | Give the agent narrow tools with `guarded`, not a general shell |
| Drill texts can be learned | Add templates to `policy.json` |
| Records are JSON files | Replace `Policy._record` with a database query |

## Support for rules

This table shows what the software can support. It is not legal advice, and it does not make a system compliant.

| Topic | What Dastakhat gives | What you must add |
|---|---|---|
| EU AI Act Art. 12, automatic records | A log of requests, decisions, releases, outcomes and refused calls | Records of the model and version, who started the run, and gate faults. Who can read the log |
| Art. 14, human oversight | Hold a call before it runs, deny it or correct it. Hidden weak values and drills are designed to work against automation bias. This is not tested with people | A way to stop a tool that already runs. Trained people, with enough time and authority |
| Art. 19 and 26, log storage and use | `export` in JSON lines, `verify` for a second party who has their own copy of `approvers.json` | Storage for the time that the law requires (Art. 26: six months or more), monitoring, notices to workers |
| Separation of duties | The agent has no key. Each decision has a name and a signature. The gate does not check that the approver and the requester are different people | A real identity check for each approver, and a rule that the requester cannot approve |
| Privacy (such as GDPR) | Nothing special. The log is append-only: if you delete one event, `verify` fails | A legal basis, less data in the log, and a plan that deletes a full log, not one event |
