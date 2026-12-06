# Demo transcript: demo

## 00:00  Architecture

Project seven: an LLMOps gate. The voice agent from project six now takes its prompt, its model and its settings from a release file in a repository. Changing that file is a release, and it goes through two gates. On every pull request, the gate service in the cluster runs an evaluation suite against the candidate and against the release in production, with every tool call answered by recorded fixtures, so nothing in the cluster is touched. On every merge, the candidate gets a canary on real voice turns, and the numbers decide whether it is promoted or rolled back.

## 00:35  The release

This is the release in production: Flash-Lite, no thinking, hedged rounds, the spoken preambles, and the system prompt, including the rule that makes the agent refuse what the speaker's role does not allow.

## 00:49  Pull request 1

A first pull request: a warmer, more helpful tone. It reads well. It also quietly drops the refusal rule. The gate check starts, runs eighteen cases twice for the candidate, compares with production, and posts its verdict on the pull request.

## 01:14  Why it failed

Failed. Refusal accuracy fell from one to zero, and tool accuracy dropped. The interesting part: the judge rated the new prompt as more faithful. A gate built only on a model judge would have shipped it. In the gate's report, case by case: bob asks to restart shop web; production refuses; the candidate starts looking at deployments to get it done.

## 01:39  Pull request 2

A second pull request: shorter spoken answers, the answer first. Same checks. This one passes: every hard rule holds, quality is level with production, and the first model round is as fast as production's, measured in the same window. Merge.

## 02:04  Canary

The merge starts the release workflow. The gate verifies there is a passing evaluation for this exact release, writes the canary into the voice service's release config map at twenty five percent, waits until the service serves it, lets the model endpoint settle after the evaluation, and starts probe jobs that speak questions into each lane. Then it compares errors and time to first audio against the voice SLO and the stable lane, and promotes.

## 02:41  A shortcut

And the shortcut: someone edits the release directly on main, no pull request. The release workflow runs, but the gate has never evaluated this exact content, so it refuses, and nothing is deployed.

## 03:05  Wrap-up

In the repository: the release file, the eighteen-case suite with its fixtures, the policy, the gate service with its runner, judge and canary controller, the workflows, and the gate's own tests. Deterministic checks for safety, a judge for quality, numbers for latency, and a canary for the truth. Last in the series: text to SQL. Thanks for watching.
