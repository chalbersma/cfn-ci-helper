---
title: Getting Started
description: Why, when, and how to use cfn-ci-helper to deploy CloudFormation from CI, including multi-account, multi-region, and tagging patterns.
authors:
  - name: Chris Halbersma
    email: chris@halbersma.us
  - name: Claude Opus 4.8
    note: Co-author (Claude Code)
---

# Getting Started

:::{warning}
**This document was written with the help of AI (Claude) and has not been fully
verified line by line.** It may contain mistakes — including the confident,
plausible-sounding, and subtly wrong kind that AI is prone to. Treat every
command, flag, and example as a starting point rather than gospel: confirm
behavior against the {ref}`generated CLI reference <deploy_cf-cli>` and the source
code, and always do a dry run (without `--confirm`) before applying anything to a
real AWS account.
:::

`cfn-ci-helper` is a thin, opinionated wrapper around AWS CloudFormation that is
built to run inside a CI/CD pipeline. It ships a single console command,
`deploy_cf`, which takes one or more CloudFormation templates and reconciles them
against AWS **safely** — it always builds a *change set* first, shows you what
would change, and only mutates real infrastructure when you explicitly pass
`--confirm`.

## Why use this?

Deploying CloudFormation from CI usually means gluing together a pile of
`aws cloudformation` calls, remembering to create-vs-update, cleaning up stale
change sets, fanning a template across accounts and regions, and parsing JSON to
figure out whether anything actually happened. `cfn-ci-helper` bundles those
concerns into one command so your pipeline step stays a single line.

You probably want it when:

- **You deploy the same template to many places.** One stack often needs to land
  in several AWS accounts (via named profiles) and/or several regions. This tool
  expands a single config entry into every account × region combination for you.
- **You want a dry-run by default.** Runs without `--confirm` produce a change
  set and a results table — nothing in AWS is altered. That makes it safe to run
  on every pull request and gate on the output.
- **You want a readable audit line in CI logs.** Every run prints a table of
  `stack / profile / region / result / changes / action`, so a human scanning the
  build log can see exactly what happened.
- **You want create/update/delete to "just work."** The tool detects whether a
  stack exists, picks the right change-set type, cleans up dangling change sets
  before it starts, and can tear a stack down with `--stackdelete`.

If you only ever deploy one template to one account and one region by hand, plain
`aws cloudformation deploy` is probably enough. The value here shows up as soon as
you have *multiple* targets or a *pipeline*.

## When in the pipeline?

A typical flow uses the tool twice:

1. **On a pull request / merge request** — run *without* `--confirm`. This
   validates every template, builds change sets, and reports how many changes are
   pending per target. Fail the build if a template is invalid.
2. **On merge to your mainline / a manual promote** — run *with* `--confirm` to
   actually execute the change sets and apply the infrastructure.

## Installation

The project is a standard Python package and is developed with
[`uv`](https://docs.astral.sh/uv/).

```bash
# From a checkout, run the entrypoint through uv
uv run deploy_cf --help

# Or install it into an environment and call it directly
pip install cfn-ci-helper
deploy_cf --help
```

It requires Python 3.9+ and uses your ordinary AWS credential chain
(environment variables, `~/.aws/credentials`, `~/.aws/config`, instance/task
roles, etc.). "Profiles" in this tool map directly to **named AWS CLI profiles**.

## Your first deploy

You must choose exactly **one** source of stacks (these three flags are mutually
exclusive and one is required):

| Flag | Meaning |
| --- | --- |
| `-S`, `--stack` | Deploy a single template file directly. Everything else (regions, tags, profiles…) comes from the command line. |
| `-c`, `--config` | Point at a YAML config file that describes one or more stacks. |
| `-d`, `--category` | Point at a *directory* that contains a `config.yaml` describing one or more stacks. Template `file:` paths are resolved relative to that directory. |

### The quickest path — a single template

```bash
# Dry run: build a change set for one template in one account/region
deploy_cf -S ./templates/bucket.yaml \
  --profiles default \
  --regions us-east-1

# Same thing, but actually apply it
deploy_cf -S ./templates/bucket.yaml \
  --profiles default \
  --regions us-east-1 \
  --confirm
```

With `-S`, if you omit `--profiles` the tool uses your `default` profile, and if
you omit `--regions` it defaults to `us-east-1`.

### The config-driven path

For anything beyond a one-off, describe your stacks in YAML. A **category** is
just a directory holding a `config.yaml` plus the templates it references:

```
infra/
  networking/
    config.yaml
    vpc.yaml
    tgw.yaml
```

`infra/networking/config.yaml`:

```yaml
---
vpc:                                  # logical stack name
  file: vpc.yaml                      # template, relative to this directory
  description: Core VPC
  capabilities:
    - CAPABILITY_IAM
  tags:
    - Key: Team
      Value: platform
  parameters:
    - ParameterKey: CidrBlock
      ParameterValue: 10.0.0.0/16
  regions:
    - us-east-1
    - us-west-2
  profiles:
    - prod
    - staging
```

Deploy the whole category (dry run), then confirm:

```bash
deploy_cf -d infra/networking            # dry run — builds change sets only
deploy_cf -d infra/networking --confirm  # execute
```

A single `config.yaml` file (rather than a directory) works the same way with
`-c ./config.yaml`; in that case each `file:` is resolved relative to your current
directory.

## Multi-account deployments (profiles)

Each stack lists the AWS **profiles** it should deploy to under `profiles:`. Every
profile is a separate named profile in your AWS config, and (in practice) a
separate account:

```yaml
web:
  file: web.yaml
  profiles:
    - prod
    - staging
    - sandbox
  regions:
    - us-east-1
```

That entry deploys the `web` stack into three accounts. The special profile name
`default` is treated as "use the default credential chain" (no explicit profile).
A stack with no `profiles:` at all uses `default`, which suits CI jobs that get
their credentials from the environment (for example OIDC role assumption).

To temporarily narrow a run to a subset of the configured profiles — without
editing the config — use `-p` / `--only_profiles`. This is handy in CI when a
given pipeline stage is only allowed to touch one account:

```bash
# Only act on the 'staging' profile, even though more are configured
deploy_cf -d infra/networking -p staging --confirm
```

Any profile you request that a stack does not list is reported as an error, so a
typo fails the build instead of silently doing nothing.

## Multi-region deployments

List regions per stack under `regions:`. The tool produces one deployment per
**profile × region** pair:

```yaml
edge:
  file: edge.yaml
  profiles:
    - prod
  regions:
    - us-east-1
    - eu-west-1
    - ap-southeast-2
```

### Deploying to *every* region

Instead of listing regions by hand, use the `all` keyword to expand to every
region AWS advertises for a service. This is evaluated per profile:

```yaml
guardrails:
  file: guardrails.yaml
  profiles:
    - prod
  regions:
    - all            # every region CloudFormation is available in
```

By default `all` expands using the `cloudformation` service's region list. If your
stack targets a service with a different regional footprint, scope the expansion
with `all:<service>`:

```yaml
  regions:
    - all:s3         # every region the S3 service is available in
```

> **Heads up:** `all` can expand to 30+ regions per profile. Combined with several
> profiles this multiplies quickly, so start with a dry run (no `--confirm`) to see
> the full target list in the results table before you apply.

On the command line (single-stack mode) the same keywords work:

```bash
deploy_cf -S ./templates/guardrails.yaml --profiles prod --regions all
```

### Choosing regions at deploy time

With `-d` or `-c`, `--regions` (repeatable) **replaces** each selected stack's
configured `regions:`. This keeps the region out of the config, for example when
a CI variable decides it:

```bash
deploy_cf -d infra/networking --regions "$AWS_REGION" --confirm
```

## Tags

Tags are applied to the CloudFormation stack itself (so they propagate to
taggable resources CloudFormation creates). There are two ways to set them.

### Tags in config (per stack)

Add a `tags:` block using CloudFormation's `Key`/`Value` shape:

```yaml
web:
  file: web.yaml
  tags:
    - Key: Team
      Value: platform
    - Key: CostCenter
      Value: "4815"
    - Key: Environment
      Value: prod
```

### Tags on the command line

Pass `--tags` one or more times using the compact `key:value` form. Only the first
`:` separates the key, so values may contain colons (URLs, ARNs). With `-d` or
`-c`, command line tags are **added to** each stack's configured tags, replacing
any configured tag with the same key.

```bash
deploy_cf -S ./templates/web.yaml \
  --profiles prod --regions us-east-1 \
  --tags Team:platform \
  --tags CostCenter:4815 \
  --tags Environment:prod
```

`--tags-json` takes the same tags as JSON, either `{"Team": "platform"}` or
`[{"Key": "Team", "Value": "platform"}]`. It is meant for a CI variable that holds
an organization's tag list, so the list stays out of the repository:

```bash
deploy_cf -d infra/networking --tags-json "$ORG_TAGS" --confirm
```

### Applying "global" tags consistently

There is no separate global-tag file; tags are declared per stack. To enforce a
common set of organizational tags (owner, cost center, environment, etc.) across
everything, apply the same `tags:` block to every stack entry in your
`config.yaml`. Because the config is plain YAML, the two common patterns are:

- **YAML anchors** to declare the tag list once and merge it into each stack, so
  there is a single place to edit shared tags.
- **Templating the config** (the config is just text your pipeline renders) to
  inject a standard tag set at build time.

Tags also feed **dynamic stack names** — see below — so a tag like
`Environment: prod` can flow straight into the stack name.

## Handy extras

### Parameters

Supply CloudFormation parameters in config with the `ParameterKey`/`ParameterValue`
shape, or at the command line with `--parameters key:value` (repeatable).
Command-line parameters are merged into the stack's parameter set at deploy time;
one with the same key as a configured parameter replaces it. Only the first `:`
separates the key, so values may contain colons.

```bash
deploy_cf -S ./templates/web.yaml --profiles prod --regions us-east-1 \
  --parameters CidrBlock:10.0.0.0/16 \
  --parameters InstanceType:t3.micro
```

### Capabilities

Stacks that create IAM resources need capabilities. Declare them under
`capabilities:` in config or with repeated `--capabilities` flags. Valid values are
`CAPABILITY_IAM`, `CAPABILITY_NAMED_IAM`, and `CAPABILITY_AUTO_EXPAND`; anything
else fails validation before any change is made.

### Dynamic stack names

Set `dynamic_name` to a `string.Template` (using `$name` / `${name}`) to compute
the stack name from parameters and tags at deploy time — useful when the same
template deploys many times per account/region:

```yaml
web:
  file: web.yaml
  dynamic_name: "web-${Environment}"
  tags:
    - Key: Environment
      Value: prod          # -> stack deploys as "web-prod"
```

### Deleting stacks

Pass `-D` / `--stackdelete` to tear down the selected stacks. Like everything
else, it is a dry run until you add `--confirm`:

```bash
deploy_cf -d infra/networking --stackdelete            # show what would be deleted
deploy_cf -d infra/networking --stackdelete --confirm  # actually delete
```

### Picking specific stacks and verbosity

- `-s` / `--stackname` (repeatable) restricts a category/config run to named
  stacks instead of all of them. A name that isn't configured is an error. Since
  stacks have no dependency ordering, a pipeline that needs order runs one
  `-s` per step.
- `--wait-seconds` (default 1800) is how long to wait for an executed change set.
  If it hasn't finished by then the row reads `Timed Out On Update` and the run
  fails.
- `-v` (repeatable, `-vvvv`) turns up logging from errors-only to full debug,
  including the AWS SDK.

## Reading the results table

Every run ends with a table, one row per stack × profile × region:

| Column | Meaning |
| --- | --- |
| `stack` | The (possibly dynamic) stack name. |
| `profile` | AWS profile/account it was applied to. |
| `region` | Target region. |
| `aws` | Connection result, or `Region Unavailable` if the region is disabled. |
| `stack_valid` | Whether the template validated. |
| `changes` | Number of pending changes in the change set. |
| `action` | What happened (`CONFIRM OFF`, `UPDATE SUCCESS`, `Deleted`, …). |
| `f_triggered` | Whether the row represents a failure. |

If any row fails, `deploy_cf` exits non-zero — which is exactly what you want a CI
step to do. Failures include an invalid template or capability, a change set that
CloudFormation rejects (`ChangeSet Failed`), a failed or timed-out execution, and a
failed delete. A change set that failed only because nothing changed is reported
as `No Pending Changes`, not as a failure.

## Command reference

The full, always-current list of flags is generated automatically from the
command's own argument parser — see the {ref}`deploy_cf CLI reference
<deploy_cf-cli>` in the code docs.
